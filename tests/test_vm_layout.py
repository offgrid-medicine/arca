"""Layout tests for the x86 VM appliance path (VM appliance plan, Task 1).

These tests do not boot a VM (that is Task 2's live run); they verify that
image/build-vm.sh, the cloud-init seed templates, and the smoke test's port
overrides agree with the VM layout:

    data/vm/arca-vm.qcow2   overlay on the pinned Debian 12 genericcloud base
    data/vm/seed.iso        cloud-init seed rendered from image/vm/*.tmpl
    data/vm/ssh_key{,.pub}  ed25519 keypair, no passphrase, user `arca`

Host port forwards (user-mode networking, localhost only):
    127.0.0.1:2222 -> guest 22   (ssh)
    127.0.0.1:8080 -> guest 8080 (kiwix-serve)
    127.0.0.1:8081 -> guest 80   (hub)
"""

import os
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
IMAGE_DIR = REPO_ROOT / "image"

BUILD_VM = IMAGE_DIR / "build-vm.sh"
SMOKE_TEST = IMAGE_DIR / "smoke-test.sh"
USER_DATA_TMPL = IMAGE_DIR / "vm" / "user-data.tmpl"
META_DATA_TMPL = IMAGE_DIR / "vm" / "meta-data.tmpl"


def bash_syntax_ok(path: Path) -> None:
    result = subprocess.run(
        ["bash", "-n", str(path)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {path.name} failed: {result.stderr}"


def test_build_vm_script_syntax_strict_mode_and_preflight():
    assert BUILD_VM.is_file(), "missing image/build-vm.sh"
    assert os.access(BUILD_VM, os.X_OK), "build-vm.sh is not executable"
    bash_syntax_ok(BUILD_VM)
    text = BUILD_VM.read_text(encoding="utf-8")

    assert "set -euo pipefail" in text

    # One function per phase, in pipeline order.
    for func in (
        "preflight",
        "download_base_image",
        "generate_ssh_key",
        "create_overlay",
        "render_seed",
        "boot_vm",
        "stop_vm",
    ):
        assert re.search(rf"^{func}\(\)", text, re.MULTILINE), (
            f"build-vm.sh is missing phase function {func}()"
        )

    # Preflight checks every unprivileged tool the build depends on.
    preflight = text.split("preflight()", 1)[1]
    for tool in ("qemu-system-x86_64", "qemu-img", "genisoimage", "ssh-keygen"):
        assert tool in preflight, f"preflight does not check for {tool}"
    # KVM is required (no sudo on the host, so no TCG fallback in practice).
    assert "/dev/kvm" in preflight


def test_build_vm_pins_and_verifies_sha256():
    text = BUILD_VM.read_text(encoding="utf-8")

    # Debian 12 genericcloud amd64 qcow2, pinned URL + sha256. Debian only
    # publishes SHA512SUMS; the sha256 here was computed from the image after
    # verifying it against that published SHA512SUMS entry.
    assert re.search(
        r'^DEBIAN_IMAGE_URL="[^"]*cloud\.debian\.org/images/cloud/bookworm/[^"]*'
        r"genericcloud-amd64[^\"]*\.qcow2\"",
        text,
        re.MULTILINE,
    ), "DEBIAN_IMAGE_URL must pin a Debian 12 genericcloud amd64 qcow2"
    assert re.search(r'^DEBIAN_IMAGE_SHA256="[0-9a-f]{64}"', text, re.MULTILINE), (
        "Debian base image must have a pinned 64-hex sha256"
    )

    # Same kiwix pin pattern as build-image.sh, x86_64 flavour.
    assert re.search(r'^KIWIX_TOOLS_VERSION="\d+\.\d+\.\d+"', text, re.MULTILINE)
    assert "download.kiwix.org/release/kiwix-tools" in text
    assert "linux-x86_64" in text
    assert re.search(r'^KIWIX_TOOLS_SHA256="[0-9a-f]{64}"', text, re.MULTILINE)

    # Both downloads are verified: one sha256sum -c for the Debian base
    # image, one for the kiwix-tools tarball.
    assert text.count("sha256sum -c") >= 2


def test_build_vm_hostfwd_triple_and_boot_shape():
    text = BUILD_VM.read_text(encoding="utf-8")

    # Localhost-only user-mode forwards: ssh, kiwix-serve, hub.
    assert "hostfwd=tcp:127.0.0.1:2222-:22" in text
    assert "hostfwd=tcp:127.0.0.1:8080-:8080" in text
    assert "hostfwd=tcp:127.0.0.1:8081-:80" in text

    # Headless, KVM-accelerated, 2 vCPU / 4 GiB.
    assert "-enable-kvm" in text or "accel=kvm" in text
    assert re.search(r"-smp\s+2\b", text)
    assert re.search(r"-m\s+4096\b", text)
    assert "-display none" in text

    # The overlay disk and the cloud-init seed are both attached.
    assert "arca-vm.qcow2" in text
    assert "seed.iso" in text

    # The operator is told how to log in.
    assert re.search(r"ssh .*-p 2222", text), "build-vm.sh must print the ssh command"


def test_build_vm_ssh_key_and_stop_path():
    text = BUILD_VM.read_text(encoding="utf-8")

    # ed25519 keypair, no passphrase, generated into data/vm/.
    assert "ssh-keygen" in text and "-t ed25519" in text
    assert "ssh_key" in text

    # --stop shuts the VM down via the monitor socket or pidfile.
    assert "--stop" in text
    stop = text.split("stop_vm()", 1)[1]
    assert "pidfile" in stop.lower() or "PIDFILE" in stop
    assert "monitor" in stop.lower() or "MONITOR" in stop


def test_cloud_init_templates_create_arca_user():
    for path in (USER_DATA_TMPL, META_DATA_TMPL):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"

    user_data = USER_DATA_TMPL.read_text(encoding="utf-8")
    assert user_data.startswith("#cloud-config"), (
        "user-data.tmpl must start with #cloud-config"
    )
    # The build script substitutes the generated public key here.
    assert "{{SSH_PUBKEY}}" in user_data
    # Non-root `arca` user with passwordless sudo, key-only login.
    assert re.search(r"^\s*-\s*name:\s*arca\s*$", user_data, re.MULTILINE)
    assert "NOPASSWD" in user_data
    assert "ssh_authorized_keys" in user_data

    meta_data = META_DATA_TMPL.read_text(encoding="utf-8")
    assert "instance-id" in meta_data
    assert "local-hostname" in meta_data


def test_smoke_test_honors_port_overrides_with_same_defaults():
    text = SMOKE_TEST.read_text(encoding="utf-8")

    # Overridable ports, defaulting to the on-appliance layout (hub 80,
    # kiwix-serve 8080) so existing behavior is unchanged.
    assert 'HUB_PORT="${HUB_PORT:-80}"' in text
    assert 'KIWIX_PORT="${KIWIX_PORT:-8080}"' in text
    # The override values are actually used to build the request URLs.
    assert "${HUB_PORT}" in text.split('HUB_PORT="${HUB_PORT:-80}"', 1)[1]
    assert "${KIWIX_PORT}" in text.split('KIWIX_PORT="${KIWIX_PORT:-8080}"', 1)[1]
