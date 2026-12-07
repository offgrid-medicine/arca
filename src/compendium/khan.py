"""Khan Academy channel extract lane (wave 3, Task 3 — ruling W3-R4).

The lane reads a Kolibri channel database downloaded from Kolibri Studio
(``GET https://studio.learningequality.org/content/databases/<channel_id>.sqlite3``;
channel ``c9d7f950ab6b5a1199e3d6c10d7f0103``, "Khan Academy (English - US
curriculum)", v5, 119.6 MB — access spike 2026-12-06) and turns the
redistributable slice of it into offline lesson pages plus staged media.
Everything here is pure extract/render: pipeline wiring is Task 4.

Facts verified against the real channel v5 sqlite and live storage
probes (2026-12-06):

- Schema: ``content_contentnode`` (id, title, description, kind ∈
  video/exercise/topic, parent_id, MPTT ``tree_id``/``lft``/``rght``,
  denormalized ``license_name``) and ``content_file`` (``checksum`` =
  md5 hex = the storage filename stem, ``extension``, ``file_size``,
  ``preset``, ``contentnode_id`` FK, ``lang_id``). ``content_file`` has
  duplicate rows; files are deduplicated by checksum.
- License strings are exactly ``'CC BY-NC-SA'``, ``'CC BY-NC-ND'``,
  ``'Special Permissions'``, and ``''`` (topics). The license filter in
  :func:`filter_redistributable` is THE compliance mechanism: only
  ``CC BY-NC-SA`` nodes are kept. All 9,072 exercises are College Board
  "Special Permissions", so the filter drops every exercise (ruling
  W3-R4); dropped nodes are never rendered or staged.
- Storage layout (Kolibri ``paths.py``: ``filename[0]/filename[1]/filename``,
  re-verified live — the two-char layout in the spike's example URL 404s):
  ``https://studio.learningequality.org/content/storage/<c1>/<c2>/<checksum>.<ext>``
  with c1/c2 the first and second checksum characters. About 1 in 30
  checksums 404s (stale rows): misses are logged and skipped, never fatal.
- Video preset is ``low_res_video`` only; subtitles are ``video_subtitle``
  (.vtt, one row per language via ``lang_id``). A staged subtitle is
  parsed to plain text (WEBVTT header and timestamps stripped) and
  rendered on the lesson page; pages render fine without one.

The offline rule is binding: rendered pages contain NO hyperlinks at
all. The video reference is a static placeholder block (media serving
arrives later), description markdown links are unwrapped to their anchor
text, and the mandatory notice ships verbatim as plain text in every
page footer: "All Khan Academy content is available for free at
www.khanacademy.org" plus "CC BY-NC-SA 4.0" and the fetch date.
"""

import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

import httpx

from compendium.medlineplus import HtmlPage

logger = logging.getLogger(__name__)

# THE compliance filter (ruling W3-R4): only this exact denormalized
# license_name is redistributable; everything else is dropped.
REDISTRIBUTABLE_LICENSE = "CC BY-NC-SA"

# Mandatory attribution (license terms): verbatim, plain text, every page.
NOTICE = "All Khan Academy content is available for free at www.khanacademy.org"
LICENSE_LABEL = "CC BY-NC-SA 4.0"

VIDEO_PLACEHOLDER = (
    "Video stored on this appliance — playback arrives with the media-serving update."
)

_FETCH_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)

_CHECKSUM_RE = re.compile(r"[0-9a-f]{32}|[0-9a-f]{64}")
_EXTENSION_RE = re.compile(r"[a-z0-9]+")

_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_TIMESTAMP_RE = re.compile(r"\d{1,2}:\d{2}(:\d{2})?[.,]\d{3}\s+-->")
_TAG_RE = re.compile(r"<[^>]+>")


class KhanError(Exception):
    """A channel-database read or storage-file staging failure."""


@dataclass
class ChannelFile:
    checksum: str
    extension: str
    size: int
    storage_relpath: str
    # Kolibri file preset (low_res_video / video_subtitle / ...), and the
    # subtitle language — render_lessons needs both to find the English
    # transcript among a node's files.
    preset: str = ""
    lang: str | None = None


@dataclass
class ChannelNode:
    node_id: str
    title: str
    description: str
    kind: str
    license_name: str
    topic_path: str
    files: list[ChannelFile] = field(default_factory=list)


def load_channel(db_path: Path) -> list[ChannelNode]:
    """Read a Kolibri channel sqlite into :class:`ChannelNode` records.

    Topic nodes are containers, not content: they never appear in the
    result, they only build ``topic_path`` — the ``/``-joined topic
    titles from the top-level topic down to the node's parent. (The
    level-0 channel root is omitted: it is the channel itself, not a
    topic, and prefix selectors would otherwise have to carry the full
    channel title.) Files are deduplicated by checksum (real channel
    databases carry duplicate ``content_file`` rows). Nodes come back in
    tree order.
    """
    db_path = Path(db_path)
    if not db_path.is_file():
        raise KhanError(f"channel database not found: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT id, title, description, kind, parent_id, license_name"
            " FROM content_contentnode ORDER BY tree_id, lft"
        ).fetchall()
        file_rows = conn.execute(
            "SELECT contentnode_id, checksum, extension, file_size, preset,"
            " lang_id FROM content_file"
        ).fetchall()
    except sqlite3.Error as exc:
        raise KhanError(f"channel database {db_path} is unreadable: {exc}") from exc
    finally:
        conn.close()
    titles = {row[0]: (row[1], row[4]) for row in rows}  # id -> (title, parent)
    nodes = []
    for node_id, title, description, kind, parent_id, license_name in rows:
        if kind == "topic":
            continue
        nodes.append(
            ChannelNode(
                node_id=node_id,
                title=title or "",
                description=description or "",
                kind=kind,
                license_name=license_name or "",
                topic_path=_topic_path(node_id, titles),
            )
        )
    by_id = {node.node_id: node for node in nodes}
    seen = set()
    for node_id, checksum, extension, size, preset, lang in file_rows:
        node = by_id.get(node_id)
        if node is None or (node_id, checksum) in seen:
            continue
        seen.add((node_id, checksum))
        # Validate ONCE, at load time: checksum/extension are db-controlled
        # strings that flow into filesystem paths on every downstream use
        # (download staging AND the render-side transcript read), so a
        # hostile/malformed row must never become a ChannelFile.
        _require_plain_storage_name(
            checksum, extension, where=f"node {node_id} ({node.title!r})"
        )
        node.files.append(
            ChannelFile(
                checksum=checksum,
                extension=extension,
                size=size or 0,
                storage_relpath=_storage_relpath(checksum, extension),
                preset=preset,
                lang=lang,
            )
        )
    return nodes


def _topic_path(node_id: str, titles: dict) -> str:
    """Topic titles from the top-level topic down to the node's parent."""
    parts = []
    seen = set()
    current = titles.get(node_id, (None, None))[1]
    while current is not None and current in titles and current not in seen:
        seen.add(current)
        title, parent = titles[current]
        if parent is not None:  # skip the level-0 channel root
            parts.append(title)
        current = parent
    return "/".join(reversed(parts))


def storage_relpath(checksum: str, extension: str) -> str:
    """Kolibri storage layout: ``<c1>/<c2>/<checksum>.<ext>``."""
    return f"{checksum[0]}/{checksum[1]}/{checksum}.{extension}"


# Private alias retained so existing call sites keep working; new code
# (e.g. channel_emit) uses the public name.
_storage_relpath = storage_relpath


def select_topics(nodes: list[ChannelNode], topics: list[str]) -> list[ChannelNode]:
    """Subtree-select nodes whose ``topic_path`` starts at a selector.

    Matching is case-insensitive and stops at ``/`` segment boundaries
    (selector "science" does not match topic "Science & Engineering").
    An empty selector list selects everything.
    """
    selectors = [topic.strip().strip("/").lower() for topic in topics if topic.strip()]
    if not selectors:
        return list(nodes)
    return [
        node
        for node in nodes
        if any(
            node.topic_path.lower() == selector
            or node.topic_path.lower().startswith(selector + "/")
            for selector in selectors
        )
    ]


def filter_redistributable(
    nodes: list[ChannelNode],
) -> tuple[list[ChannelNode], int]:
    """Keep only CC BY-NC-SA nodes; return (kept, dropped_count).

    This is THE license-compliance mechanism (Review Focus 4): partner
    ("Special Permissions", College Board) and no-derivatives
    ("CC BY-NC-ND") nodes are NEVER returned, and the drop count is
    logged. Dropped nodes must never be rendered or staged.
    """
    kept = [node for node in nodes if node.license_name == REDISTRIBUTABLE_LICENSE]
    dropped = len(nodes) - len(kept)
    if dropped:
        logger.info(
            "khan: dropped %d node(s) not licensed %r (of %d)",
            dropped,
            REDISTRIBUTABLE_LICENSE,
            len(nodes),
        )
    return kept, dropped


def render_lessons(
    nodes: list[ChannelNode],
    *,
    fetch_date: str,
    media_dir: Path | None = None,
    media_subdir: str = "khan",
) -> list[HtmlPage]:
    """Render one offline catalog page per node (``lessons/<node_id>.html``).

    Pages carry the title, the description (markdown links unwrapped to
    anchor text — the offline rule forbids hyperlinks), a static
    placeholder block for the video, and the mandatory Khan notice +
    ``CC BY-NC-SA 4.0`` + fetch date verbatim in the footer. When
    ``media_dir`` holds the node's staged English ``video_subtitle``
    file (under ``media_dir/media_subdir/``), its transcript is rendered
    as plain text; without it the page renders fine with no transcript.
    Exercises never reach this function (the license filter drops them
    all, ruling W3-R4).
    """
    return [
        HtmlPage(
            path=f"lessons/{node.node_id}.html",
            title=node.title,
            html=_render_lesson(node, fetch_date, media_dir, media_subdir),
        )
        for node in nodes
    ]


def _render_lesson(
    node: ChannelNode,
    fetch_date: str,
    media_dir: Path | None,
    media_subdir: str = "khan",
) -> str:
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{escape(node.title)}</title>",
        "</head>",
        "<body>",
        f"<h1>{escape(node.title)}</h1>",
    ]
    if node.topic_path:
        parts.append(f'<p class="topic-path">{escape(node.topic_path)}</p>')
    for paragraph in _description_paragraphs(node.description):
        parts.append(f"<p>{paragraph}</p>")
    if any(file.preset == "low_res_video" for file in node.files):
        parts.append(
            f'<div class="video-placeholder"><p>{escape(VIDEO_PLACEHOLDER)}</p></div>'
        )
    transcript = _load_transcript(node, media_dir, media_subdir)
    if transcript:
        cues = "\n".join(f"<p>{escape(cue)}</p>" for cue in transcript)
        parts.append(
            f'<section class="transcript">\n<h2>Transcript</h2>\n{cues}\n</section>'
        )
    parts.append(
        f"<footer><p>{escape(NOTICE)} — {escape(LICENSE_LABEL)} — "
        f"fetched {escape(fetch_date)}.</p></footer>"
    )
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def _description_paragraphs(description: str) -> list[str]:
    """Description text, markdown links unwrapped, split into paragraphs."""
    text = _MD_LINK_RE.sub(r"\1", description)
    return [
        escape(" ".join(paragraph.split()))
        for paragraph in re.split(r"\n\s*\n", text)
        if paragraph.strip()
    ]


def _load_transcript(
    node: ChannelNode, media_dir: Path | None, media_subdir: str = "khan"
) -> list[str]:
    """Plain-text transcript cues from the node's staged subtitle, if any."""
    if media_dir is None:
        return []
    subtitles = [file for file in node.files if file.preset == "video_subtitle"]
    subtitles.sort(key=lambda file: file.lang != "en")  # English first
    for subtitle in subtitles:
        staged = (
            Path(media_dir)
            / media_subdir
            / _topic_slug(node.topic_path)
            / f"{subtitle.checksum}.{subtitle.extension}"
        )
        if staged.is_file():
            return parse_vtt(staged.read_text(encoding="utf-8"))
    return []


def parse_vtt(text: str) -> list[str]:
    """Parse WebVTT into plain-text cues.

    The WEBVTT header, cue identifiers, and timestamp lines are dropped;
    cue text keeps its wording with any inline tags stripped, lines of
    one cue joined by spaces.
    """
    lines = text.splitlines()
    cues = []
    current = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            if current:
                cues.append(" ".join(current))
                current = []
            continue
        if index == 0 and stripped.startswith("WEBVTT"):
            continue
        if _TIMESTAMP_RE.search(stripped):
            continue
        if index + 1 < len(lines) and _TIMESTAMP_RE.search(lines[index + 1]):
            continue  # cue identifier line
        text_line = _TAG_RE.sub("", stripped).strip()
        if text_line:
            current.append(text_line)
    if current:
        cues.append(" ".join(current))
    return cues


def download_files(
    nodes: list[ChannelNode],
    base_url: str,
    media_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    media_subdir: str = "khan",
) -> list[Path]:
    """Stage every file of ``nodes`` under ``media_dir/<media_subdir>/<topic-slug>/``.

    Files dedupe by checksum (the checksum IS the Kolibri storage
    filename): each unique checksum is downloaded once, to
    ``<media_subdir>/<topic-slug>/<checksum>.<ext>``, via a ``.part``
    temp file renamed into place only after its digest verifies against
    the checksum (md5 for the channel's 32-hex checksums; sha256 for
    64-hex). A staged file whose digest still verifies is reused on
    re-run without a fetch. Stale-checksum 404s (~1/30 in the real
    channel) are logged and skipped, never fatal; a digest mismatch is a
    :class:`KhanError` naming the file.
    """
    base_url = base_url.rstrip("/")
    staged = []
    seen = set()
    with httpx.Client(
        transport=transport, follow_redirects=True, timeout=_FETCH_TIMEOUT
    ) as client:
        for node in nodes:
            dest_dir = Path(media_dir) / media_subdir / _topic_slug(node.topic_path)
            for file in node.files:
                if file.checksum in seen:
                    continue
                seen.add(file.checksum)
                # Defense in depth for hand-constructed nodes; rows from
                # load_channel were already validated at load time.
                _require_plain_storage_name(
                    file.checksum, file.extension, where=f"node {node.node_id}"
                )
                dest = dest_dir / f"{file.checksum}.{file.extension}"
                if dest.is_file() and _digest_matches(dest, file.checksum):
                    staged.append(dest)
                    continue
                url = f"{base_url}/{file.storage_relpath}"
                part = dest.with_name(dest.name + ".part")
                try:
                    with client.stream("GET", url) as response:
                        if response.status_code == 404:
                            logger.warning(
                                "khan: stale checksum %s (node %s %r) 404s at"
                                " %s — skipped",
                                file.checksum,
                                node.node_id,
                                node.title,
                                url,
                            )
                            continue
                        if response.status_code != 200:
                            raise KhanError(
                                f"khan: fetch of {file.checksum}.{file.extension} "
                                f"failed: HTTP {response.status_code} from {url}"
                            )
                        digest = _new_digest(file.checksum)
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        with part.open("wb") as handle:
                            for chunk in response.iter_bytes(chunk_size=1 << 20):
                                digest.update(chunk)
                                handle.write(chunk)
                except httpx.HTTPError as exc:
                    part.unlink(missing_ok=True)
                    raise KhanError(
                        f"khan: fetch of {file.checksum}.{file.extension} failed: {exc}"
                    ) from exc
                if digest.hexdigest() != file.checksum:
                    part.unlink()
                    raise KhanError(
                        f"khan: checksum mismatch for "
                        f"{file.checksum}.{file.extension}: downloaded bytes "
                        f"do not hash to the storage checksum — refusing to "
                        f"stage a corrupt file"
                    )
                part.rename(dest)
                staged.append(dest)
    return staged


def _require_plain_storage_name(checksum: str, extension: str, *, where: str) -> None:
    """Reject checksums/extensions that are not plain storage names.

    Checksum and extension flow into filesystem paths under
    ``media_dir/<media_subdir>/`` (download staging and the render-side
    transcript read) and into storage URLs; anything but lowercase hex + an
    alphanumeric extension would let a malformed channel database read or
    write outside the staging directory.
    """
    if not _CHECKSUM_RE.fullmatch(checksum or "") or not _EXTENSION_RE.fullmatch(
        extension or ""
    ):
        raise KhanError(
            f"khan: {where}: file entry checksum={checksum!r} "
            f"extension={extension!r} is not a plain storage name — "
            "refusing to let it escape the staging directory"
        )


def _new_digest(checksum: str):
    """The hash matching a Kolibri checksum: md5 (32-hex) or sha256 (64-hex)."""
    return hashlib.md5() if len(checksum) == 32 else hashlib.sha256()


def _digest_matches(path: Path, checksum: str) -> bool:
    digest = _new_digest(checksum)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest() == checksum


def _topic_slug(topic_path: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", topic_path.lower()).strip("-")
    return slug or "uncategorized"
