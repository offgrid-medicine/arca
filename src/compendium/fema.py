"""FEMA Independent Study (EMI/NDEMU) complete-course-zip lane.

Each manifest ``payload: fema-is`` source is one hand-picked FEMA
Independent Study course whose complete-course zip is linked from the
course's official materials page (``courseMaterials.aspx?code=...`` on
training.fema.gov — the manifest pins the exact zip URL seen there, never a
guessed one). FEMA training course materials are works of the United States
Government (public domain within the US under 17 U.S.C. §105, per the EMI
FAQ, quoted per-source in ``manifest.yaml``), with official Español editions
for several courses. The pipeline downloads the course zip through the
generic fetcher (sha256-pinned per zip filename) and stages the course's
PDFs for the flat PDF ZIM lane (one
``fema_is_<code>_<lang>_<edition>.zim`` per course edition).

The complete-course zips nest their files one level deep in per-unit
folders (``03 SM/IS0100c_SM.pdf``); unlike OCW's ``static_resources/``
files, FEMA names carry no content-hash prefix, so names are preserved
verbatim (flattened to the basename).

Extraction mirrors the OCW lane's guards (Review Focus 4, binding):
absolute and ``..`` entry names are rejected (never written), the extracted
total is capped at :data:`MAX_COURSE_BYTES` per course, two distinct PDFs
colliding on the same flattened basename are a loud :class:`FemaError`
(never a silently overwritten file), and a zip containing no PDFs fails
loudly — never a silent empty ZIM.
"""

import zipfile
from pathlib import Path, PurePosixPath

# Per-course extracted-bytes cap (Review Focus 4). The largest vetted
# complete-course zip extracts ~38 MB of PDFs; 200 MB leaves generous
# headroom while stopping a hostile or corrupt archive from filling the disk.
MAX_COURSE_BYTES = 200_000_000

_CHUNK_SIZE = 1024 * 1024

_PDF_SUFFIXES = (".pdf",)


class FemaError(Exception):
    """A course-zip extraction failure (cap exceeded or nothing kept)."""


def extract_course_pdfs(
    zip_path: Path, dest_dir: Path, cap_bytes: int = MAX_COURSE_BYTES
) -> list[Path]:
    """Extract a complete-course zip's PDFs into ``dest_dir``; return paths.

    Every ``*.pdf`` entry (at any depth in the zip) with a safe name is
    extracted, flattened into the destination directory under its own
    basename — FEMA names carry no OCW-style content-hash prefix, so names
    pass through unchanged. Absolute and ``..`` entry names are rejected,
    never written. The extracted total is capped at ``cap_bytes`` —
    exceeding it raises :class:`FemaError` naming the limit, as does a zip
    containing no PDFs (never a silent empty ZIM).
    """
    zip_path = Path(zip_path)
    dest_dir = Path(dest_dir)
    extracted: dict[str, Path] = {}
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or not name.lower().endswith(_PDF_SUFFIXES):
                continue
            parts = PurePosixPath(name)
            if parts.is_absolute() or ".." in parts.parts:
                continue  # zip-slip guard: rejected, never written
            basename = parts.name
            if basename in extracted:
                raise FemaError(
                    f"{zip_path.name}: duplicate zip entries flatten to "
                    f"{basename!r}"
                )
            dest = dest_dir / basename
            dest_dir.mkdir(parents=True, exist_ok=True)
            size = 0
            with zf.open(info) as entry, open(dest, "wb") as out:
                while chunk := entry.read(_CHUNK_SIZE):
                    size += len(chunk)
                    total += len(chunk)
                    if total > cap_bytes:
                        dest.unlink(missing_ok=True)
                        raise FemaError(
                            f"{zip_path.name}: extracted PDF files exceed "
                            f"the {cap_bytes}-byte per-course cap"
                        )
                    out.write(chunk)
            extracted[basename] = dest
    if not extracted:
        raise FemaError(f"{zip_path.name}: no PDF entries found in course zip")
    return [extracted[name] for name in sorted(extracted)]
