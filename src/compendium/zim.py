"""Package content into Kiwix-servable ZIM files.

Two lanes:

- :func:`build_pdf_zim` stages PDFs next to a generated ``index.html``
  (a linked list of every PDF, with a source/license footer) and shells
  out to ``zimwriterfs``. The tool is looked up in the repo's pinned
  location (``data/tools/zimwriterfs``) first, then on ``PATH``; when it
  is missing everywhere, a :class:`ZimToolError` with install
  instructions is raised before any work is done.
- :func:`build_html_zim` (wave 2, controller ruling) writes pre-rendered
  HTML pages with the ``zimscraperlib`` Python API (openzim's official
  scraper library, built on python-libzim) — no subprocess.

The creator/attribution footer defaults to Hesperian (the original use
case); other sources (WHO, OpenStax, FDA/CDC, MedlinePlus) pass their own
``creator`` and ``attribution`` so no ZIM ships with another source's
license text.
"""

import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from datetime import UTC, datetime
from pathlib import Path

from zimscraperlib.zim import Creator, StaticItem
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
        (staging_dir / "index.html").write_text(
            _render_index(pdf_paths, title, creator, attribution), encoding="utf-8"
        )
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
        f'    <li><a href="{pdf.name}">{pdf.stem}</a></li>' for pdf in pdf_paths
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{title}</title>
</head>
<body>
  <h1>{title}</h1>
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
                content=_render_pages_index(pages, title, attribution, license_name),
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
        f'    <li><a href="{page.path}">{page.title}</a></li>'
        for page in sorted(pages, key=lambda p: p.title.lower())
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{title}</title>
</head>
<body>
  <h1>{title}</h1>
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
