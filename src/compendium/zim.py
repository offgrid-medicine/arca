"""Package content into Kiwix-servable ZIM files.

Three lanes:

- :func:`build_pdf_zim` stages PDFs next to a generated ``index.html``
  (a linked list of every PDF, with a source/license footer) and shells
  out to ``zimwriterfs``. The tool is looked up in the repo's pinned
  location (``data/tools/zimwriterfs``) first, then on ``PATH``; when it
  is missing everywhere, a :class:`ZimToolError` with install
  instructions is raised before any work is done.
- :func:`build_structured_zim` (content-quality wave) stages a
  sectioned course/book structure — item files plus generated
  ``index.html``, ``transcripts/<n>.html`` and ``pages/<n>.html`` —
  through the same zimwriterfs shell-out. It duck-types the structure
  records (OCW's ``CourseStructure`` and Borden's compatible records
  both feed it) so this module never imports the parsers.
- :func:`build_html_zim` (wave 2, controller ruling) writes pre-rendered
  HTML pages with the ``zimscraperlib`` Python API (openzim's official
  scraper library, built on python-libzim) — no subprocess.

The creator/attribution footer defaults to Hesperian (the original use
case); other sources (WHO, OpenStax, FDA/CDC, MedlinePlus) pass their own
``creator`` and ``attribution`` so no ZIM ships with another source's
license text.

Every page a builder *generates* (index pages, transcripts, info pages)
is audited by :mod:`compendium.audit` before it is written: an absolute
external link in generated content hard-fails the build (content-quality
Task 5). Per ruling CQ-R4 the attribution footer is excluded from the
audit — see :func:`_audit_generated_page`.
"""

import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

from zimscraperlib.zim import Creator, StaticItem

from compendium.audit import assert_no_external_links

if TYPE_CHECKING:
    from compendium.ocw_structure import CourseStructure
from zimscraperlib.zim.metadata import (
    CreatorMetadata,
    DateMetadata,
    DefaultIllustrationMetadata,
    DescriptionMetadata,
    LanguageMetadata,
    LicenseMetadata,
    NameMetadata,
    PublisherMetadata,
    StandardMetadataList,
    TitleMetadata,
)

SOURCE_NAME = "Hesperian Health Guides"
POLICY_URL = "https://hesperian.org/open-copyright-policy/"

DEFAULT_ATTRIBUTION = (
    f'<a href="{POLICY_URL}">Open Copyright Policy</a>. '
    "License: Hesperian Open Copyright License — free for "
    "non-commercial use with credit. Digital redistribution permission "
    "must be confirmed with Hesperian (permissions@hesperian.org) "
    "before this ZIM is redistributed."
)

# zimwriterfs is not installed system-wide; the pipeline keeps a pinned,
# sha256-recorded release binary here (see the task-4 report).
DEFAULT_TOOLS_DIR = Path("data/tools")

INSTALL_INSTRUCTIONS = (
    "zimwriterfs is required to build ZIM files but was not found in "
    f"{DEFAULT_TOOLS_DIR} or on PATH.\n"
    "Install it from the openZIM releases:\n"
    "  https://download.openzim.org/release/zimwriterfs/\n"
    "Download the linux-x86_64 tarball, extract the binary to "
    f"{DEFAULT_TOOLS_DIR}/zimwriterfs, and make it executable."
)

# zimwriterfs expects ISO 639-3 language codes.
_LANG_CODES = {"en": "eng", "es": "spa"}


class ZimToolError(Exception):
    """zimwriterfs is missing or failed while building a ZIM."""


# CQ-R4: generated pages are audited with the attribution footer stripped.
# The license gate mandates attribution strings that may link the source's
# policy page (e.g. Hesperian's open-copyright page) — a deliberate,
# reviewed exception to the offline rule, which targets navigation/content
# links. Stripping the footer block here (rather than auditing inside every
# renderer before it appends the footer) keeps the guard in one place.
#
# Only the TRAILING footer is stripped (final-review F1): the renderers
# append it as the last element before </body></html>, so the strip takes
# the LAST "<footer>" occurrence and only when everything from there to
# the end of the document is exactly that footer plus the closing tags.
# A <footer> injected earlier in the page (e.g. via an upstream title)
# stays in the audited text and cannot exempt anything after it — a
# greedy first-to-last strip could.
_TRAILING_FOOTER_RE = re.compile(
    r"<footer>.*</footer>\s*</body>\s*</html>\s*$", re.DOTALL | re.IGNORECASE
)


def _strip_trailing_footer(html: str) -> str:
    start = html.rfind("<footer>")
    if start != -1 and _TRAILING_FOOTER_RE.fullmatch(html[start:]):
        return html[:start]
    return html


def _audit_generated_page(html: str, title: str, page_path: str) -> None:
    """Hard-fail the build if a page we generated links the live internet."""
    assert_no_external_links(
        _strip_trailing_footer(html), f"{title} — {page_path}"
    )


def find_zimwriterfs(tools_dir: Path | None = None) -> str | None:
    """Locate zimwriterfs: pinned binary in ``tools_dir`` first, then PATH."""
    tools_dir = DEFAULT_TOOLS_DIR if tools_dir is None else Path(tools_dir)
    candidate = tools_dir / "zimwriterfs"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return shutil.which("zimwriterfs")


def build_pdf_zim(
    pdf_paths: list[Path],
    title: str,
    lang: str,
    out_path: Path,
    *,
    creator: str = SOURCE_NAME,
    attribution: str = DEFAULT_ATTRIBUTION,
    tools_dir: Path | None = None,
) -> Path:
    """Build a ZIM from ``pdf_paths`` with a linked ``index.html`` welcome page."""
    tool = find_zimwriterfs(tools_dir)
    if tool is None:
        raise ZimToolError(INSTALL_INSTRUCTIONS)

    pdf_paths = [Path(p) for p in pdf_paths]
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="zimroot-") as staging:
        staging_dir = Path(staging)
        for pdf in pdf_paths:
            dest = staging_dir / pdf.name
            if dest.exists():
                raise ValueError(f"duplicate PDF basename in ZIM: {pdf.name}")
            shutil.copyfile(pdf, dest)
        index_html = _render_index(pdf_paths, title, creator, attribution)
        _audit_generated_page(index_html, title, "index.html")
        (staging_dir / "index.html").write_text(index_html, encoding="utf-8")
        # zimwriterfs requires a 48x48 PNG favicon.
        (staging_dir / "favicon.png").write_bytes(_favicon_png())

        cmd = [
            tool,
            "--welcome",
            "index.html",
            "--favicon",
            "favicon.png",
            "--language",
            _LANG_CODES.get(lang, lang),
            "--title",
            title,
            "--name",
            _zim_name(title),
            "--description",
            f"{title} — offline PDF bundle from {creator}",
            "--creator",
            creator,
            "--publisher",
            "compendium",
            str(staging_dir),
            str(out_path),
        ]
        try:
            subprocess.run(cmd, check=True)
        except (subprocess.CalledProcessError, OSError) as exc:
            raise ZimToolError(f"zimwriterfs failed for {out_path}: {exc}") from exc

    return out_path


def _render_index(
    pdf_paths: list[Path], title: str, creator: str, attribution: str
) -> str:
    items = "\n".join(
        f'    <li><a href="{escape(pdf.name, quote=True)}">'
        f"{escape(pdf.stem)}</a></li>"
        for pdf in pdf_paths
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{escape(title)}</title>
</head>
<body>
  <h1>{escape(title)}</h1>
  <ul>
{items}
  </ul>
  <footer>
    <p>Source: {creator}</p>
    <p>{attribution}</p>
  </footer>
</body>
</html>
"""


def _favicon_png() -> bytes:
    """A minimal valid 48x48 PNG (solid dark blue) — zimwriterfs requires one."""
    width = height = 48
    raw = b"".join(b"\x00" + bytes((31, 58, 95)) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _zim_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")


def build_html_zim(
    name: str,
    title: str,
    lang: str,
    pages: list,
    attribution: str,
    license_name: str,
    out_dir: Path,
    *,
    creator: str = "MedlinePlus.gov",
    publisher: str = "compendium",
) -> Path:
    """Build a ZIM from pre-rendered HTML pages via ``zimscraperlib``.

    ``pages`` are ``compendium.medlineplus.HtmlPage`` records (path,
    title, html); an ``index.html`` welcome page linking every page,
    with the ``attribution`` footer and license name, is generated here.
    ``name`` is the ZIM filename stem: the output is
    ``out_dir / f"{name}.zim"``.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{name}.zim"

    # openZIM caps Description at 80 graphemes; long creator names (the
    # CDC's full agency name) overflow it, and the Creator metadata field
    # already carries the attribution.
    description = f"{title} — offline HTML bundle from {creator}"
    if len(description) > 80:
        description = f"{title} — offline HTML bundle"

    index_html = _render_pages_index(pages, title, attribution, license_name)
    _audit_generated_page(index_html, title, "index.html")

    with Creator(out_path, main_path="index.html").config_metadata(
        StandardMetadataList(
            Name=NameMetadata(name),
            Language=LanguageMetadata(_LANG_CODES.get(lang, lang)),
            Title=TitleMetadata(title),
            Creator=CreatorMetadata(creator),
            Publisher=PublisherMetadata(publisher),
            Date=DateMetadata(datetime.now(UTC).date()),
            Illustration_48x48_at_1=DefaultIllustrationMetadata(_favicon_png()),
            Description=DescriptionMetadata(description),
            License=LicenseMetadata(license_name),
        )
    ) as zim:
        zim.add_item(
            StaticItem(
                content=index_html,
                path="index.html",
                title=title,
                mimetype="text/html",
            )
        )
        for page in pages:
            zim.add_item(
                StaticItem(
                    content=page.html,
                    path=page.path,
                    title=page.title,
                    mimetype="text/html",
                )
            )
    return out_path


def _render_pages_index(
    pages: list, title: str, attribution: str, license_name: str
) -> str:
    items = "\n".join(
        f'    <li><a href="{escape(page.path, quote=True)}">'
        f"{escape(page.title)}</a></li>"
        for page in sorted(pages, key=lambda p: p.title.lower())
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{escape(title)}</title>
</head>
<body>
  <h1>{escape(title)}</h1>
  <ul>
{items}
  </ul>
  <footer>
    <p>{attribution}</p>
    <p>License: {license_name}</p>
  </footer>
</body>
</html>
"""


def build_structured_zim(
    structure: "CourseStructure",
    files_dir: Path,
    title: str,
    lang: str,
    out_path: Path,
    *,
    creator: str,
    attribution: str,
    tools_dir: Path | None = None,
) -> Path:
    """Build a ZIM from a sectioned course/book structure.

    ``structure`` is duck-typed — ``sections`` of ``items`` carrying
    ``title``, ``kind``, ``file`` and ``text`` (see
    ``compendium.ocw_structure``; the Borden book lane builds compatible
    records). Every ``item.file`` is staged flat from ``files_dir``; a
    file missing there raises :class:`ZimToolError` naming it, so a ZIM
    never ships with dead links. Generated pages — ``index.html`` via
    :func:`render_structured_index`, ``transcripts/<n>.html`` for folded
    and standalone transcripts, ``pages/<n>.html`` for info items — are
    numbered in section-then-item iteration order, one shared counter
    per page type starting at 1. Shells out to zimwriterfs exactly like
    :func:`build_pdf_zim`.
    """
    tool = find_zimwriterfs(tools_dir)
    if tool is None:
        raise ZimToolError(INSTALL_INSTRUCTIONS)

    files_dir = Path(files_dir)
    out_path = Path(out_path)
    entries = _structured_entries(structure)
    missing = sorted(
        {
            item.file
            for _, section_entries in entries
            for item, _, _, _ in section_entries
            if item.file is not None and not (files_dir / item.file).is_file()
        }
    )
    if missing:
        raise ZimToolError(
            f"structured ZIM {title!r}: item file(s) missing from "
            f"{files_dir}: {', '.join(missing)}"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="zimroot-") as staging:
        staging_dir = Path(staging)
        for _, section_entries in entries:
            for item, _, transcript, page in section_entries:
                if item.file is not None:
                    dest = staging_dir / item.file
                    if dest.exists():
                        raise ValueError(
                            f"duplicate item basename in ZIM: {item.file}"
                        )
                    shutil.copyfile(files_dir / item.file, dest)
                if transcript is not None:
                    page_title = (
                        item.title
                        if item.kind == "transcript"
                        else f"{item.title} — Transcript"
                    )
                    transcript_html = _render_transcript_page(
                        page_title, item.text or ""
                    )
                    _audit_generated_page(
                        transcript_html, title, f"transcripts/{transcript}.html"
                    )
                    _write_generated_page(
                        staging_dir / "transcripts" / f"{transcript}.html",
                        transcript_html,
                    )
                if page is not None:
                    page_html = _render_info_page(item.title, item.text or "")
                    _audit_generated_page(page_html, title, f"pages/{page}.html")
                    _write_generated_page(
                        staging_dir / "pages" / f"{page}.html",
                        page_html,
                    )
        index_html = render_structured_index(structure, title, creator, attribution)
        _audit_generated_page(index_html, title, "index.html")
        (staging_dir / "index.html").write_text(index_html, encoding="utf-8")
        # zimwriterfs requires a 48x48 PNG favicon.
        (staging_dir / "favicon.png").write_bytes(_favicon_png())

        cmd = [
            tool,
            "--welcome",
            "index.html",
            "--favicon",
            "favicon.png",
            "--language",
            _LANG_CODES.get(lang, lang),
            "--title",
            title,
            "--name",
            _zim_name(title),
            "--description",
            f"{title} — offline structured bundle from {creator}",
            "--creator",
            creator,
            "--publisher",
            "compendium",
            str(staging_dir),
            str(out_path),
        ]
        try:
            subprocess.run(cmd, check=True)
        except (subprocess.CalledProcessError, OSError) as exc:
            raise ZimToolError(f"zimwriterfs failed for {out_path}: {exc}") from exc

    return out_path


def render_structured_index(
    structure: "CourseStructure", title: str, creator: str, attribution: str
) -> str:
    """Render the structured welcome page: one ``<h2>`` + ``<ol>`` per section.

    PDF items link their staged file with the item title as anchor; a
    PDF carrying folded transcript text gets a
    `` — <a href="transcripts/N.html">transcript</a>`` suffix; standalone
    transcript items and info items link their generated pages. Item
    titles and section titles are HTML-escaped and every href is a
    relative on-device path. The footer matches the flat lane's shape: a
    ``Source: <creator>`` line followed by the caller's ``attribution``
    paragraph.
    """
    blocks = []
    for section, entries in _structured_entries(structure):
        items = []
        for item, href, transcript, _ in entries:
            li = (
                f'<li><a href="{escape(href, quote=True)}">'
                f"{escape(item.title)}</a>"
            )
            if item.kind == "pdf" and transcript is not None:
                li += f' — <a href="transcripts/{transcript}.html">transcript</a>'
            items.append(li + "</li>")
        listing = "\n".join(f"      {item}" for item in items)
        blocks.append(
            f"  <h2>{escape(section.title)}</h2>\n  <ol>\n{listing}\n  </ol>"
        )
    sections_html = "\n".join(blocks)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{escape(title)}</title>
</head>
<body>
  <h1>{escape(title)}</h1>
{sections_html}
  <footer>
    <p>Source: {escape(creator)}</p>
    <p>{attribution}</p>
  </footer>
</body>
</html>
"""


def _structured_entries(structure: "CourseStructure") -> list:
    """Pair every item with its href and generated-page numbers.

    Numbering is deterministic: section-then-item iteration order, one
    shared counter per page type (``transcripts/``, ``pages/``) starting
    at 1. A PDF with folded transcript text consumes a transcript number
    for its suffix page; standalone transcript items link their own
    transcript page; info items link their info page.
    """
    transcript_no = 0
    page_no = 0
    sections = []
    for section in structure.sections:
        entries = []
        for item in section.items:
            transcript = None
            page = None
            if item.kind == "transcript":
                transcript_no += 1
                transcript = transcript_no
                href = f"transcripts/{transcript_no}.html"
            elif item.kind == "info":
                page_no += 1
                page = page_no
                href = f"pages/{page_no}.html"
            else:
                href = item.file
                if item.text is not None:
                    transcript_no += 1
                    transcript = transcript_no
            entries.append((item, href, transcript, page))
        sections.append((section, entries))
    return sections


def _write_generated_page(path: Path, html: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8")


def _render_transcript_page(title: str, text: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{escape(title)}</title>
</head>
<body>
  <h1>{escape(title)}</h1>
  <pre>{escape(text)}</pre>
</body>
</html>
"""


def _render_info_page(title: str, text: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{escape(title)}</title>
</head>
<body>
  <h1>{escape(title)}</h1>
  <p>{escape(text)}</p>
</body>
</html>
"""
