"""Layout tests for the appliance image assets (Task 8).

These tests do not build an image (no sudo/loop mounts in CI); they verify
that the build script, systemd units, smoke test, and README agree with each
other and with the on-appliance layout:

    /opt/compendium/formulary.db
    /opt/compendium/zims/*.zim
    /opt/compendium/library.xml
    /opt/compendium/venv/bin/python -m compendium.web

kiwix-serve listens on 8080, the hub on 80.
"""

import os
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
IMAGE_DIR = REPO_ROOT / "image"

BUILD_SCRIPT = IMAGE_DIR / "build-image.sh"
HUB_UNIT = IMAGE_DIR / "compendium-hub.service"
KIWIX_UNIT = IMAGE_DIR / "kiwix-serve.service"
SMOKE_TEST = IMAGE_DIR / "smoke-test.sh"
README = IMAGE_DIR / "README.md"

APP_DIR = "/opt/compendium"
VENV_PYTHON = f"{APP_DIR}/venv/bin/python"


def bash_syntax_ok(path: Path) -> None:
    result = subprocess.run(
        ["bash", "-n", str(path)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {path.name} failed: {result.stderr}"


def unit_exec_start(unit_text: str) -> str:
    match = re.search(r"^ExecStart=(.*)$", unit_text, re.MULTILINE)
    assert match, "unit has no ExecStart line"
    return match.group(1)


def test_build_script_syntax_strict_mode_and_phases():
    bash_syntax_ok(BUILD_SCRIPT)
    text = BUILD_SCRIPT.read_text(encoding="utf-8")

    assert "set -euo pipefail" in text

    # One function per phase, in pipeline order.
    for func in (
        "preflight",
        "download_base_image",
        "mount_image",
        "install_packages",
        "install_content",
        "install_units",
        "unmount_image",
    ):
        assert re.search(rf"^{func}\(\)", text, re.MULTILINE), (
            f"build-image.sh is missing phase function {func}()"
        )

    # Preflight refuses to run without sudo, zimwriterfs, and a reachable
    # pinned kiwix-tools release to download.
    preflight = text.split("preflight()", 1)[1]
    assert "sudo" in preflight
    assert "zimwriterfs" in preflight
    assert re.search(r"KIWIX_TOOLS_URL|kiwix-tools", preflight)

    # Pinned versions live in variables at the top of the script.
    assert re.search(
        r'^RASPBIOS_IMG="[^"]+raspios[^"]*arm64[^"]*\.img\.xz"', text, re.MULTILINE
    )
    assert re.search(r'^KIWIX_TOOLS_VERSION="\d+\.\d+\.\d+"', text, re.MULTILINE)
    assert "download.kiwix.org/release/kiwix-tools" in text
    assert "downloads.raspberrypi.com/raspios_lite_arm64" in text


def test_units_reference_existing_scripts_and_paths():
    for path in (HUB_UNIT, KIWIX_UNIT, BUILD_SCRIPT, SMOKE_TEST):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
    bash_syntax_ok(SMOKE_TEST)

    kiwix = KIWIX_UNIT.read_text(encoding="utf-8")
    kiwix_exec = unit_exec_start(kiwix)
    assert "/usr/local/bin/kiwix-serve" in kiwix_exec
    assert "--port 8080" in kiwix_exec
    assert f"--library {APP_DIR}/library.xml" in kiwix_exec

    hub = HUB_UNIT.read_text(encoding="utf-8")
    hub_exec = unit_exec_start(hub)
    assert hub_exec.startswith(VENV_PYTHON)
    assert f"--db {APP_DIR}/formulary.db" in hub_exec
    assert "--port 80" in hub_exec

    # The kiwix base URL must resolve for LAN clients, not just localhost.
    assert "--kiwix-base-url" in hub_exec
    assert "localhost" not in hub_exec and "127.0.0.1" not in hub_exec
    assert "COMPENDIUM_HOST" in hub

    # Both services run unprivileged as the appliance user.
    for unit in (kiwix, hub):
        assert "User=compendium" in unit
    # The hub binds port 80 without root via a capability.
    assert "CAP_NET_BIND_SERVICE" in hub

    # Paths the units expect are created by the build script. The script
    # builds them from its APP_DIR variable; resolve it first.
    build = BUILD_SCRIPT.read_text(encoding="utf-8")
    app_dir_var = re.search(r'^APP_DIR="([^"]+)"', build, re.MULTILINE)
    assert app_dir_var, "build-image.sh does not define APP_DIR"
    assert app_dir_var.group(1) == APP_DIR
    for suffix in ("formulary.db", "zims", "library.xml", "venv"):
        assert f"{APP_DIR}/{suffix}" in build or f"${{APP_DIR}}/{suffix}" in build, (
            f"build-image.sh never creates {APP_DIR}/{suffix}"
        )
    assert "/usr/local/bin/kiwix-serve" in build
    # The build is self-verifying: kiwix-serve --version runs inside the
    # qemu chroot after installation (the arm64 binary can't run on the
    # build host directly).
    assert "in_chroot /usr/local/bin/kiwix-serve --version" in build

    # The build script installs both units and the repo-side files it copies
    # actually exist in image/.
    assert "compendium-hub.service" in build
    assert "kiwix-serve.service" in build


def test_smoke_test_script_is_executable_and_checks_all_services():
    assert os.access(SMOKE_TEST, os.X_OK), "smoke-test.sh is not executable"
    text = SMOKE_TEST.read_text(encoding="utf-8")

    # Hub on port 80: home page and the drug search API.
    assert re.search(r"http://\$\{?HOST\}?/", text)
    assert "/api/drugs?q=paracetamol" in text
    # kiwix-serve on 8080: home page and one Wikipedia article.
    assert ":8080/" in text
    assert "/content/wikipedia_en_medicine_maxi_2026-10/" in text
    # kiwix-serve 3.x (libzim 8+) serves namespace-less paths: the article
    # is stored at "Paracetamol", not "A/Paracetamol".
    assert "/A/" not in text

    # HTTP errors fail the check and any failure exits non-zero.
    assert "curl" in text and re.search(r"curl .*-f", text)
    assert re.search(r"exit 1", text)


def test_readme_explains_flash_first_boot_and_smoke_test():
    text = README.read_text(encoding="utf-8").lower()
    for topic in (
        "flash",
        "first boot",
        "smoke",
        "compendium.local",
        "compendium_host",
    ):
        assert topic in text, f"image/README.md does not mention {topic}"


def test_no_hesperian_references_in_image_assets():
    # Hesperian ZIMs are excluded from the pilot bundle (license pending);
    # nothing the appliance ships or serves may reference them.
    for path in (KIWIX_UNIT, HUB_UNIT, SMOKE_TEST, README):
        assert "hesperian" not in path.read_text(encoding="utf-8").lower(), (
            f"{path.name} references Hesperian content"
        )
    # The build script is the exception: it must carry the license-gate
    # guard that refuses to ship Hesperian content by accident.
    build = BUILD_SCRIPT.read_text(encoding="utf-8").lower()
    assert "hesperian" in build and "refusing to ship" in build, (
        "build-image.sh lost its Hesperian license-gate guard"
    )
