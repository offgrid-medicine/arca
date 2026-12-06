"""MIT OpenCourseWare course-zip lane (wave 2, Task 5).

Each manifest ``payload: ocw-zip`` source is one hand-picked, per-course
vetted OCW course (controller ruling W2-R7: course URLs stay
manifest-listed; no sitemap/API enumeration — the license gate requires a
per-course audit trail). The pipeline downloads the course zip through the
generic fetcher (sha256-pinned per zip filename) and
:func:`extract_course_pdfs` stages the course's PDFs for the existing PDF
ZIM lane (one ``ocw_<slug>_en_<edition>.zim`` per course).

OCW course zips carry the full course site (HTML, CSS, MathJax) with the
course's files under ``static_resources/``, prefixed with a 32-hex
content-hash (``<md5>_lecture1.pdf``). Videos are never in the zips
(upstream policy), so a course ZIM is PDFs-only.

Extraction is defensive (Review Focus 4, binding): absolute and ``..``
entry names are rejected, only ``*.pdf`` entries are kept, and a
per-course byte cap guards against oversized/hostile archives. PDFs are
flattened into the destination directory with the content-hash prefix
stripped for readable ZIM index pages; when two distinct files would
collide on the stripped name, the later one keeps its prefixed name.
"""

import re
import zipfile
from pathlib import Path, PurePosixPath

# Per-course extracted-bytes cap (Review Focus 4). The largest vetted
# course zip is ~59 MB compressed; 500 MB leaves generous headroom while
# stopping a hostile or corrupt archive from filling the disk.
MAX_COURSE_BYTES = 500_000_000

_CHUNK_SIZE = 1024 * 1024

# OCW prefixes static_resources filenames with a 32-hex content hash.
_HASH_PREFIX = re.compile(r"^[0-9a-f]{32}_")


class OcwError(Exception):
    """A course-zip extraction failure (cap exceeded or no PDFs found)."""


def extract_course_pdfs(
    zip_path: Path, dest_dir: Path, cap_bytes: int = MAX_COURSE_BYTES
) -> list[Path]:
    """Extract a course zip's PDFs into ``dest_dir``; return their paths.

    Only ``*.pdf`` entries with safe names are extracted (absolute and
    ``..`` entry names are rejected, never written). The extracted total
    is capped at ``cap_bytes`` — exceeding it raises :class:`OcwError`,
    as does a zip containing no PDFs (never a silent empty ZIM).
    """
    zip_path = Path(zip_path)
    dest_dir = Path(dest_dir)
    extracted: dict[str, Path] = {}
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or not name.lower().endswith(".pdf"):
                continue
            parts = PurePosixPath(name)
            if parts.is_absolute() or ".." in parts.parts:
                continue  # zip-slip guard: rejected, never written
            target_name = _HASH_PREFIX.sub("", parts.name)
            if target_name in extracted:
                # Two distinct files sharing a stripped name: keep the
                # content-hash-prefixed name for the later one.
                target_name = parts.name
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
                            f"{zip_path.name}: extracted PDFs exceed the "
                            f"{cap_bytes}-byte per-course cap"
                        )
                    out.write(chunk)
            extracted[target_name] = dest
    if not extracted:
        raise OcwError(f"{zip_path.name}: no PDF entries found in course zip")
    return [extracted[name] for name in sorted(extracted)]
