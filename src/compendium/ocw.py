"""MIT OpenCourseWare course-zip lane (wave 2, Task 5).

Each manifest ``payload: ocw-zip`` source is one hand-picked, per-course
vetted OCW course (controller ruling W2-R7: course URLs stay
manifest-listed; no sitemap/API enumeration — the license gate requires a
per-course audit trail). The pipeline downloads the course zip through the
generic fetcher (sha256-pinned per zip filename) and stages the course's
files for the ZIM lanes (one ``ocw_<slug>_en_<edition>.zim`` per course):
:func:`extract_course_files` keeps PDFs and transcript/text files for the
structured course ZIM (content-quality wave, Task 3), while
:func:`extract_course_pdfs` keeps the PDF-only staging the flat fallback
lane uses.

OCW course zips carry the full course site (HTML, CSS, MathJax) with the
course's files under ``static_resources/``, prefixed with a 32-hex
content-hash (``<md5>_lecture1.pdf``). Videos are never in the zips
(upstream policy), so a course ZIM never carries video.

Extraction is defensive (Review Focus 4, binding): only top-level
``static_resources/`` entries with an allowed suffix are kept (the exact
universe the structure parser sees — course-suffix files elsewhere in the
zip are ignored, so they can never shift the staged names), absolute and
``..`` entry names are rejected, and a per-course byte cap guards against
oversized/hostile archives.
Files are flattened into the destination directory with the content-hash
prefix stripped so staged names match the ``CourseItem.file`` names the
structure parser emits. Collisions follow controller ruling CQ-R5 via
:func:`assign_staged_names`, the shared order-independent rule both the
extractor and the parser use: strip the 32-hex prefix unless two distinct
files collide on the stripped name — then ALL colliding files keep their
full hash-prefixed names. (The extractor walks zip ``infolist()`` order
while the parser walks ``resources/*/data.json``, so any order-dependent
rule could make the two halves disagree — the HST.151 ``2005_midterm.pdf``
defect.)
"""

import re
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath

# Per-course extracted-bytes cap (Review Focus 4). The largest vetted
# course zip is ~59 MB compressed; 500 MB leaves generous headroom while
# stopping a hostile or corrupt archive from filling the disk.
MAX_COURSE_BYTES = 500_000_000

_CHUNK_SIZE = 1024 * 1024

# OCW prefixes static_resources filenames with a 32-hex content hash.
_HASH_PREFIX = re.compile(r"^[0-9a-f]{32}_")

# Course files live under static_resources/ in OCW zips; only top-level
# entries there are extraction candidates (the structure parser's universe).
_STATIC_PREFIX = "static_resources/"

_PDF_SUFFIXES = (".pdf",)
COURSE_SUFFIXES = (".pdf", ".webvtt", ".vtt", ".txt")


class OcwError(Exception):
    """A course-zip extraction failure (cap exceeded or nothing kept)."""


def assign_staged_names(names) -> dict[str, str]:
    """Map original zip basenames to staged names, order-independently.

    Controller ruling CQ-R5, shared by :func:`extract_course_files` and
    ``compendium.ocw_structure.parse_course_structure`` so both halves of
    the structured lane agree on ``CourseItem.file`` regardless of the
    order they walk the zip in. The 32-hex content-hash prefix is
    stripped unless two distinct files collide on the stripped name — in
    which case ALL colliding files keep their full hash-prefixed names
    (keeping one stripped would still collide with the other side's
    choice). Names without a hex prefix pass through unchanged.
    """
    unique = list(dict.fromkeys(names))
    stripped = {name: _HASH_PREFIX.sub("", name) for name in unique}
    counts = Counter(stripped.values())
    return {
        name: stripped_name if counts[stripped_name] == 1 else name
        for name, stripped_name in stripped.items()
    }


def extract_course_pdfs(
    zip_path: Path, dest_dir: Path, cap_bytes: int = MAX_COURSE_BYTES
) -> list[Path]:
    """Extract a course zip's PDFs into ``dest_dir``; return their paths.

    Only top-level ``static_resources/`` ``*.pdf`` entries with safe names
    are extracted (absolute and ``..`` entry names are rejected, never
    written). The extracted total
    is capped at ``cap_bytes`` — exceeding it raises :class:`OcwError`,
    as does a zip containing no PDFs (never a silent empty ZIM).
    """
    return _extract_files(zip_path, dest_dir, cap_bytes, _PDF_SUFFIXES, "PDF")


def extract_course_files(
    zip_path: Path, dest_dir: Path, cap_bytes: int = MAX_COURSE_BYTES
) -> list[Path]:
    """Extract a course zip's PDFs and transcript/text files into ``dest_dir``.

    Same guards as :func:`extract_course_pdfs` (safe names only, byte cap,
    loud-empty) but keeps ``.pdf``, ``.webvtt``, ``.vtt`` and ``.txt``
    entries, so the staged directory holds every file a structured course
    ZIM links. Staged names come from :func:`assign_staged_names` (CQ-R5)
    over the course-suffix file set — exactly the mapping the structure
    parser's ``CourseItem.file`` names use.
    """
    return _extract_files(zip_path, dest_dir, cap_bytes, COURSE_SUFFIXES, "PDF/transcript")


def _extract_files(
    zip_path: Path, dest_dir: Path, cap_bytes: int, suffixes: tuple, what: str
) -> list[Path]:
    zip_path = Path(zip_path)
    dest_dir = Path(dest_dir)
    extracted: dict[str, Path] = {}
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        candidates = []
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or not name.lower().endswith(suffixes):
                continue
            parts = PurePosixPath(name)
            if parts.is_absolute() or ".." in parts.parts:
                continue  # zip-slip guard: rejected, never written
            if not name.startswith(_STATIC_PREFIX) or "/" in name[len(_STATIC_PREFIX) :]:
                # Top-level static_resources/ files only — the exact set
                # the structure parser sees, so both sides compute
                # assign_staged_names over the same universe and a
                # same-basename file elsewhere in the zip can never flip
                # the staged names.
                continue
            candidates.append((info, parts.name))
        staged = assign_staged_names([basename for _, basename in candidates])
        for info, basename in candidates:
            target_name = staged[basename]
            if target_name in extracted:
                raise OcwError(
                    f"{zip_path.name}: duplicate zip entries for {target_name!r}"
                )
            dest = dest_dir / target_name
            dest_dir.mkdir(parents=True, exist_ok=True)
            size = 0
            with zf.open(info) as entry, open(dest, "wb") as out:
                while chunk := entry.read(_CHUNK_SIZE):
                    size += len(chunk)
                    total += len(chunk)
                    if total > cap_bytes:
                        dest.unlink(missing_ok=True)
                        raise OcwError(
                            f"{zip_path.name}: extracted {what} files exceed "
                            f"the {cap_bytes}-byte per-course cap"
                        )
                    out.write(chunk)
            extracted[target_name] = dest
    if not extracted:
        raise OcwError(f"{zip_path.name}: no {what} entries found in course zip")
    return [extracted[name] for name in sorted(extracted)]
