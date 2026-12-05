"""Package PDF bundles into Kiwix-servable ZIM files via ``zimwriterfs``.

:func:`build_pdf_zim` stages the given PDFs next to a generated
``index.html`` (a linked list of every PDF, with a source/license footer)
and shells out to ``zimwriterfs``. When the binary is missing, a
:class:`ZimToolError` with install instructions is raised before any work
is done.
"""

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

SOURCE_NAME = "Hesperian Health Guides"
POLICY_URL = "https://hesperian.org/open-copyright-policy/"

INSTALL_INSTRUCTIONS = (
    "zimwriterfs is required to build ZIM files but was not found on PATH.\n"
    "Install it from the openZIM releases:\n"
    "  https://download.openzim.org/release/zimwriterfs/\n"
    "Download the binary for your platform, make it executable, and place "
    "it on your PATH (e.g. /usr/local/bin)."
)

# zimwriterfs expects ISO 639-3 language codes.
_LANG_CODES = {"en": "eng", "es": "spa"}


class ZimToolError(Exception):
    """zimwriterfs is missing or failed while building a ZIM."""


def build_pdf_zim(pdf_paths: list[Path], title: str, lang: str, out_path: Path) -> Path:
    """Build a ZIM from ``pdf_paths`` with a linked ``index.html`` welcome page."""
    tool = shutil.which("zimwriterfs")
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
            _render_index(pdf_paths, title), encoding="utf-8"
        )

        cmd = [
            tool,
            "--welcome",
            "index.html",
            "--language",
            _LANG_CODES.get(lang, lang),
            "--title",
            title,
            "--name",
            _zim_name(title),
            "--description",
            f"{title} — offline PDF bundle from {SOURCE_NAME}",
            "--creator",
            SOURCE_NAME,
            "--publisher",
            "compendium",
            "--format",
            "zim",
            str(staging_dir),
            str(out_path),
        ]
        try:
            subprocess.run(cmd, check=True)
        except (subprocess.CalledProcessError, OSError) as exc:
            raise ZimToolError(f"zimwriterfs failed for {out_path}: {exc}") from exc

    return out_path


def _render_index(pdf_paths: list[Path], title: str) -> str:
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
    <p>Source: {SOURCE_NAME},
       <a href="{POLICY_URL}">Open Copyright Policy</a></p>
    <p>License: Hesperian Open Copyright License — free for
       non-commercial use with credit. Digital redistribution permission
       must be confirmed with Hesperian (permissions@hesperian.org)
       before this ZIM is redistributed.</p>
  </footer>
</body>
</html>
"""


def _zim_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_")
