"""OCW course-structure parser (content-quality wave, Task 1).

Turns a flat MIT OCW course zip into a structured :class:`CourseStructure`
that the later ZIM-builder and pipeline tasks consume: course title and
description from the root ``data.json``, resources grouped into sections
by ``parent_title`` (missing → ``"Course Materials"``), items natural-
sorted within a section, and each resource typed as a ``pdf``, a
``transcript`` (plain text via :func:`compendium.khan.parse_vtt` for
WebVTT, raw text for ``.txt``), or an ``info`` page (HTML stripped,
links unwrapped to their anchor text).

A transcript whose slug/title carries a ``lec(?:ture)?[\\s_]*(\\d+)``
token matching exactly one lecture PDF is folded into that PDF's ``text``
instead of being listed separately; unmatched transcripts stay standalone,
as does a duplicate transcript whose PDF already has folded text (logged,
never silently overwritten).

Degrade signal (Review Focus 1): a zip with no ``resources/*/data.json``
entries returns ``None`` so callers can fall back to the flat PDF lane.
Resources whose ``file`` is absent from the zip's ``static_resources/``
are skipped with a logged warning; files the structure lane does not
model (videos and other non-PDF/non-transcript payloads) are skipped.

``CourseItem.file`` names come from
:func:`compendium.ocw.assign_staged_names` (controller ruling CQ-R5) over
the zip's full ``static_resources`` course-file listing — the same
order-independent mapping ``extract_course_files`` stages with, so every
item file exists under its staged name (the HST.151 ``2005_midterm.pdf``
collision regression).
"""

import json
import logging
import re
import zipfile
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path, PurePosixPath

from compendium.khan import parse_vtt
from compendium.ocw import COURSE_SUFFIXES, assign_staged_names

log = logging.getLogger(__name__)

_RESOURCE_DATA_RE = re.compile(r"^resources/[^/]+/data\.json$")
_STATIC_PREFIX = "static_resources/"

_LECTURE_TOKEN = re.compile(r"lec(?:ture)?[\s_]*(\d+)", re.IGNORECASE)
_DIGIT_RUN = re.compile(r"(\d+)")
_ANCHOR_RE = re.compile(r"<a\b[^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")

TRANSCRIPT_SUFFIXES = (".webvtt", ".vtt", ".txt")


@dataclass
class CourseItem:
    """One course resource: a PDF, a transcript, or an info page."""

    title: str
    kind: str  # "pdf" | "transcript" | "info"
    file: str | None = None  # staged filename for pdf/transcript
    text: str | None = None  # transcript/info plain text; folded transcript on a pdf
    resource_type: str = ""


@dataclass
class CourseSection:
    title: str
    items: list[CourseItem] = field(default_factory=list)


@dataclass
class CourseStructure:
    title: str
    description: str
    sections: list[CourseSection] = field(default_factory=list)


def natural_key(title: str) -> tuple:
    """Case-folded sort key with digit runs as ints ("Lecture 2" < "Lecture 10").

    Elements are tagged ``(0, text)`` / ``(1, int)`` pairs so keys never
    compare an int against a str, whatever shape the titles have.
    """
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part)
        for part in _DIGIT_RUN.split(title.casefold())
        if part
    )


def parse_course_structure(zip_path: Path) -> CourseStructure | None:
    """Parse a course zip's data.json metadata into a CourseStructure.

    Returns ``None`` when the zip has no ``resources/*/data.json``
    entries — the degrade signal to fall back to the flat PDF lane.
    """
    zip_path = Path(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        resource_entries = sorted(
            name for name in names if _RESOURCE_DATA_RE.match(name)
        )
        if not resource_entries:
            return None
        root = _read_json(zf, "data.json") if "data.json" in names else {}
        static_names = {
            name[len(_STATIC_PREFIX) :]
            for name in names
            if name.startswith(_STATIC_PREFIX) and name != _STATIC_PREFIX
        }
        # Same universe extract_course_files stages from, so the shared
        # assignment agrees with the extractor for every item file.
        staged_names = assign_staged_names(
            sorted(
                name
                for name in static_names
                if name.lower().endswith(COURSE_SUFFIXES)
            )
        )
        pairs = []
        for entry in resource_entries:
            data = _read_json(zf, entry)
            if data is None:
                continue
            item = _build_item(zf, data, static_names, staged_names, zip_path)
            if item is not None:
                pairs.append((data.get("parent_title") or "", item))

    items = _fold_transcripts([item for _, item in pairs])
    kept = set(map(id, items))
    grouped: dict[str, list[CourseItem]] = {}
    for parent, item in pairs:
        if id(item) in kept:
            grouped.setdefault(parent.strip() or "Course Materials", []).append(item)
    sections = [
        CourseSection(
            title=parent,
            items=sorted(items, key=lambda item: natural_key(item.title)),
        )
        for parent, items in grouped.items()
    ]
    sections.sort(key=lambda section: natural_key(section.items[0].title))
    return CourseStructure(
        title=(root.get("course_title") or "").strip(),
        description=_strip_html(root.get("course_description") or ""),
        sections=sections,
    )


def _read_json(zf: zipfile.ZipFile, name: str) -> dict | None:
    try:
        data = json.loads(zf.read(name).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        log.warning("%s: unparseable %s (%s); skipped", zf.filename, name, exc)
        return None
    return data if isinstance(data, dict) else None


def _build_item(
    zf: zipfile.ZipFile,
    data: dict,
    static_names: set[str],
    staged_names: dict[str, str],
    zip_path: Path,
) -> CourseItem | None:
    title = (data.get("title") or "").strip() or "Untitled"
    resource_type = _resource_type(data)
    file_value = (data.get("file") or "").strip()
    if file_value:
        basename = PurePosixPath(file_value).name
        lowered = basename.lower()
        if lowered.endswith(".pdf"):
            kind = "pdf"
        elif lowered.endswith(TRANSCRIPT_SUFFIXES):
            kind = "transcript"
        else:
            return None  # videos and other payloads the structure lane skips
        if basename not in static_names:
            log.warning(
                "%s: resource %r file %r missing from zip; skipped",
                zip_path.name,
                title,
                basename,
            )
            return None
        text = None
        if kind == "transcript":
            raw = zf.read(_STATIC_PREFIX + basename).decode("utf-8", errors="replace")
            if lowered.endswith(".txt"):
                text = raw
            else:
                text = "\n".join(parse_vtt(raw))
        return CourseItem(
            title=title,
            kind=kind,
            file=staged_names[basename],
            text=text,
            resource_type=resource_type,
        )
    html = (data.get("content") or "").strip() or (data.get("body") or "").strip()
    if html:
        return CourseItem(
            title=title,
            kind="info",
            file=None,
            text=_strip_html(html),
            resource_type=resource_type,
        )
    return None


def _resource_type(data: dict) -> str:
    resource_type = (data.get("resourcetype") or "").strip()
    if resource_type:
        return resource_type
    types = data.get("learning_resource_types") or []
    if isinstance(types, str):
        return types
    return ", ".join(str(entry) for entry in types)


def _strip_html(html_text: str) -> str:
    """Tags stripped, anchors unwrapped to their text, whitespace collapsed."""
    text = _ANCHOR_RE.sub(r"\1", html_text)
    text = _TAG_RE.sub(" ", text)
    return " ".join(unescape(text).split())


def _lecture_token(*values: str) -> str | None:
    for value in values:
        match = _LECTURE_TOKEN.search(value)
        if match:
            return match.group(1)
    return None


def _fold_transcripts(items: list[CourseItem]) -> list[CourseItem]:
    """Fold each lecture-matched transcript into its single matching PDF."""
    pdfs = [item for item in items if item.kind == "pdf"]
    pdf_tokens = [_lecture_token(item.title, item.file or "") for item in pdfs]
    kept = []
    for item in items:
        if item.kind != "transcript":
            kept.append(item)
            continue
        token = _lecture_token(item.title, item.file or "")
        matches = [
            pdf
            for pdf, pdf_token in zip(pdfs, pdf_tokens, strict=True)
            if token is not None and pdf_token == token
        ]
        if len(matches) == 1 and matches[0].text is None:
            matches[0].text = item.text
        else:
            if len(matches) == 1:
                log.warning(
                    "transcript %r kept standalone: %r already has a folded "
                    "transcript",
                    item.title,
                    matches[0].title,
                )
            kept.append(item)
    return kept
