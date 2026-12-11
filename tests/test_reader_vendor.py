"""Reader wave (Task 1): vendored viewer assets match their pins.

scripts/fetch-reader-vendor.sh downloads the pinned pdfjs-dist (Apache-2.0),
epubjs (BSD-2-Clause), and jszip (MIT, epub.js's external dependency) dist
builds once at dev time into
``static/vendor/``; the appliance serves them and never fetches at runtime.
These tests are fully offline: they only parse
``scripts/reader-vendor-pins.yaml`` and check the in-tree files against the
recorded sha256 pins.
"""

import hashlib
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PINS_PATH = REPO_ROOT / "scripts" / "reader-vendor-pins.yaml"
FETCH_SCRIPT = REPO_ROOT / "scripts" / "fetch-reader-vendor.sh"
VENDOR_DIR = REPO_ROOT / "src" / "compendium" / "web" / "static" / "vendor"

EXPECTED_PACKAGES = {"pdfjs-dist", "epubjs", "jszip"}


@pytest.fixture(scope="module")
def pins():
    return yaml.safe_load(PINS_PATH.read_text(encoding="utf-8"))


def test_pins_yaml_parses_with_expected_shape(pins):
    assert set(pins) == EXPECTED_PACKAGES
    for package, pin in pins.items():
        assert pin["version"], f"{package}: missing version"
        assert pin["url"].startswith("https://"), f"{package}: bad url"
        assert pin["license"] in {"Apache-2.0", "BSD-2-Clause", "MIT"}
        for entry in pin["files"]:
            assert set(entry) == {"member", "dest", "sha256"}, entry
            assert len(entry["sha256"]) == 64


def test_pinned_files_exist_in_tree_with_matching_sha256(pins):
    for package, pin in pins.items():
        for entry in pin["files"]:
            dest = VENDOR_DIR / entry["dest"]
            assert dest.is_file(), f"{package}: {entry['dest']} not vendored"
            digest = hashlib.sha256(dest.read_bytes()).hexdigest()
            assert digest == entry["sha256"], (
                f"{package} {entry['dest']}: sha256 {digest} != "
                f"pin {entry['sha256']} (re-run scripts/fetch-reader-vendor.sh)"
            )


def test_fetch_script_syntax_ok():
    result = subprocess.run(
        ["bash", "-n", str(FETCH_SCRIPT)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {FETCH_SCRIPT.name}: {result.stderr}"
