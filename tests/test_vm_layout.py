"""Layout tests for the x86 VM appliance path (VM appliance plan, Tasks 1-2).

These tests do not boot a VM; they verify that image/build-vm.sh, the
cloud-init seed templates, image/provision-vm.sh, the guest-side installer
image/vm/install-in-guest.sh, and the smoke test's port overrides agree with
the VM layout:

    data/vm/arca-vm.qcow2   overlay on the pinned Debian 12 genericcloud base
    data/vm/seed.iso        cloud-init seed rendered from image/vm/*.tmpl
    data/vm/ssh_key{,.pub}  ed25519 keypair, no passphrase, user `arca`

Host port forwards (user-mode networking, localhost only):
    127.0.0.1:2222 -> guest 22   (ssh)
    127.0.0.1:8081 -> guest 80   (hub)
    127.0.0.1:8082 -> guest 8082 (Kolibri university — binds the guest LAN
                                  per the Task 5 spike's port fallback)

kiwix-serve binds the guest's loopback (the hub's /content/ proxy is the
only reading path), so there is deliberately NO 8080 forward — a slirp
forward targets the guest's external address, which refuses; debug kiwix
over ssh instead.
"""

import os
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
IMAGE_DIR = REPO_ROOT / "image"

BUILD_VM = IMAGE_DIR / "build-vm.sh"
PROVISION_VM = IMAGE_DIR / "provision-vm.sh"
INSTALL_IN_GUEST = IMAGE_DIR / "vm" / "install-in-guest.sh"
SMOKE_TEST = IMAGE_DIR / "smoke-test.sh"
HUB_UNIT = IMAGE_DIR / "compendium-hub.service"
KIWIX_UNIT = IMAGE_DIR / "kiwix-serve.service"
UPDATE_SERVICE = IMAGE_DIR / "systemd" / "arca-update.service"
UPDATE_TIMER = IMAGE_DIR / "systemd" / "arca-update.timer"
POLKIT_RULE = IMAGE_DIR / "polkit" / "50-arca-update.rules"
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


def test_build_vm_hostfwd_and_boot_shape():
    text = BUILD_VM.read_text(encoding="utf-8")

    # Localhost-only user-mode forwards: ssh, the hub, and Kolibri (which
    # binds the guest LAN per the Task 5 spike's port fallback, so the
    # slirp forward reaches it). kiwix-serve binds the guest's loopback,
    # so no 8080 forward can work (slirp forwards to the guest's external
    # address, which refuses).
    assert "hostfwd=tcp:127.0.0.1:2222-:22" in text
    assert "hostfwd=tcp:127.0.0.1:8081-:80" in text
    assert "hostfwd=tcp:127.0.0.1:8082-:8082" in text
    assert "hostfwd=tcp:127.0.0.1:8080-:8080" not in text

    # Identity + notify pack forwards (Task 7): the people service (8084),
    # the notify /send API (8085), kanidm https (8443) + ldaps (3636), and
    # guest SMTP port 25 on host 8025 — the LAN-ingress path that lets the
    # host play a LAN client for the MDA round trip (slirp forwards arrive
    # from the gateway address, which the tagged port-25 listener accepts).
    assert "hostfwd=tcp:127.0.0.1:8084-:8084" in text
    assert "hostfwd=tcp:127.0.0.1:8085-:8085" in text
    assert "hostfwd=tcp:127.0.0.1:8443-:8443" in text
    assert "hostfwd=tcp:127.0.0.1:3636-:3636" in text
    assert "hostfwd=tcp:127.0.0.1:8025-:25" in text
    assert "hostfwd=tcp:127.0.0.1:25-:25" not in text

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


def test_build_vm_disk_size_has_university_headroom():
    # The university pack (Khan EN+ES media + Kolibri storage hardlinks)
    # left the 40G overlay without headroom; the overlay is sized 60G
    # (qcow2 sparse, so the host pays only for bytes written).
    text = BUILD_VM.read_text(encoding="utf-8")
    assert re.search(r'^VM_DISK_SIZE="60G"', text, re.MULTILINE), (
        "build-vm.sh must size the VM overlay disk at 60G"
    )
    # An existing smaller overlay is grown in place, never silently reused.
    overlay = text.split("create_overlay()", 1)[1]
    assert "qemu-img resize" in overlay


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

    # Final review finding 2: --stop must not trust the pidfile blindly.
    # Before signalling, it verifies the pid really is qemu (pid-reuse
    # guard) via /proc/<pid>/cmdline.
    assert re.search(r"/proc/\$\{?pid\}?/cmdline", stop), (
        "--stop must check /proc/<pid>/cmdline before killing the pidfile's pid"
    )
    # After SIGTERM's grace period it must escalate to SIGKILL if qemu
    # survives, and only remove the pidfile + report success once the
    # process is confirmed gone (non-zero exit if it still survives).
    assert re.search(r"kill\s+-(KILL|9)\b", stop), (
        "--stop must escalate to SIGKILL when SIGTERM is not enough"
    )
    sigkill_at = stop.index("SIGKILL")
    assert "kill -0" in stop[sigkill_at:], (
        "liveness must be re-checked after the SIGKILL escalation"
    )
    assert "exit 1" in stop[sigkill_at:], (
        "--stop must exit non-zero if qemu survives SIGKILL"
    )
    assert stop.index('rm -f "${PIDFILE}"', sigkill_at) > stop.index(
        "kill -0", sigkill_at
    ), "pidfile must only be removed after the final liveness check"

    # A fresh overlay means fresh guest host keys: the per-VM known_hosts
    # (used by provision-vm.sh) must be dropped so the next provision
    # re-learns them instead of failing host-key verification.
    overlay = text.split("create_overlay()", 1)[1].split("\n}", 1)[0]
    assert "known_hosts" in overlay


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


def test_smoke_test_honors_hub_port_override():
    text = SMOKE_TEST.read_text(encoding="utf-8")

    # Overridable hub port, defaulting to the on-appliance layout (hub 80)
    # so existing behavior is unchanged.
    assert 'HUB_PORT="${HUB_PORT:-80}"' in text
    # The override value is actually used to build the request URLs.
    assert "${HUB_PORT}" in text.split('HUB_PORT="${HUB_PORT:-80}"', 1)[1]
    # kiwix-serve is localhost-bound: no direct kiwix checks or port
    # override survive — content is reached through the hub's proxy.
    assert "KIWIX_PORT" not in text


# --- Task 2: provisioning + guest installer ---------------------------------


def test_provision_vm_script_syntax_strict_mode_and_args():
    assert PROVISION_VM.is_file(), "missing image/provision-vm.sh"
    assert os.access(PROVISION_VM, os.X_OK), "provision-vm.sh is not executable"
    bash_syntax_ok(PROVISION_VM)
    text = PROVISION_VM.read_text(encoding="utf-8")

    assert "set -euo pipefail" in text

    # Optional content-dir override, defaulting to the pipeline output dir.
    assert "--content-dir" in text

    # Connects to Task 1's VM: key data/vm/ssh_key, arca@127.0.0.1:2222.
    assert "ssh_key" in text
    assert "2222" in text
    assert "arca@" in text

    # Host keys live in a per-VM known_hosts under data/vm/, NOT the
    # operator's ~/.ssh/known_hosts: every fresh VM build regenerates the
    # guest host key, and a shared known_hosts would hard-fail the next
    # provision with "REMOTE HOST IDENTIFICATION HAS CHANGED" (seen live).
    assert "UserKnownHostsFile" in text

    # Pushes the wheel, the content, the guest installer, and the units.
    assert "dist/" in text or "compendium-*-py3-none-any.whl" in text
    assert "formulary.db" in text
    assert "install-in-guest.sh" in text
    assert "compendium-hub.service" in text
    assert "kiwix-serve.service" in text

    # Re-provision must not re-copy the ~2.2 GiB of ZIMs: the copy step
    # compares sizes against what a previous run already INSTALLED under
    # /opt/compendium (the installer moves content out of the staging dir).
    assert "/opt/compendium/zims/" in text

    # formulary.db must NOT be size-gated: a pipeline re-run can change the
    # sqlite without changing its byte size, and a skipped copy would serve
    # stale dosing data. It is ~11 MB over localhost, so it always copies,
    # same as the wheel (final review finding 1).
    assert not re.search(r"copy_if_changed[^\n]*formulary\.db", text), (
        "formulary.db must never go through the size-compare copy path"
    )
    assert '"${CONTENT_DIR}/formulary.db"' in text, (
        "formulary.db must be in the unconditional scp payload"
    )

    # The zims.json catalog (hub titles + language markers) is tiny and
    # must always be refreshed so hub metadata never goes stale.
    assert "zims.json" in text


def test_provision_vm_selects_the_newest_wheel():
    # dist/ accumulates builds; compgen|head -n1 picks an ARBITRARY
    # (possibly stale) wheel. Provisioning must select the newest by
    # mtime so the guest never gets a stale build (final review).
    text = PROVISION_VM.read_text(encoding="utf-8")
    assert 'wheel="$(compgen' not in text
    assert 'ls -t "${REPO_ROOT}"/dist/compendium-*-py3-none-any.whl' in text


def test_provision_vm_gates_on_cloud_init_before_installing():
    text = PROVISION_VM.read_text(encoding="utf-8")

    # Review Focus 2: cloud-init must be finished before any provisioning.
    assert "cloud-init status --wait" in text, (
        "provision-vm.sh must gate on `cloud-init status --wait`"
    )

    # ssh itself comes up asynchronously after boot: a bounded retry loop
    # (not a single shot, not an infinite wait).
    assert re.search(r"^(wait_for_ssh|wait_for_cloud_init)\(\)", text, re.MULTILINE)
    wait_section = text.split("wait_for_ssh()", 1)[1]
    assert re.search(r"for .* in .*seq|while .* -lt|attempt", wait_section), (
        "wait_for_ssh must be a bounded retry loop"
    )

    # The gate runs before anything is copied or installed: the main flow at
    # the bottom of the script calls the phases in pipeline order, with the
    # cloud-init gate ahead of the payload copy and the guest installer.
    for func in ("copy_payload", "run_installer"):
        assert re.search(rf"^{func}\(\)", text, re.MULTILINE), (
            f"provision-vm.sh is missing phase function {func}()"
        )
    main_flow = text[text.rindex("wait_for_ssh") :]
    assert (
        main_flow.index("wait_for_cloud_init")
        < main_flow.index("copy_payload")
        < main_flow.index("run_installer")
    ), (
        "main flow must be: wait_for_ssh, wait_for_cloud_init, copy_payload, run_installer"
    )


def test_install_in_guest_syntax_strict_mode_idempotent():
    assert INSTALL_IN_GUEST.is_file(), "missing image/vm/install-in-guest.sh"
    assert os.access(INSTALL_IN_GUEST, os.X_OK), "install-in-guest.sh not executable"
    bash_syntax_ok(INSTALL_IN_GUEST)
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")

    assert "set -euo pipefail" in text
    # Runs as root inside the guest (via the arca user's sudo).
    assert "EUID" in text or "id -u" in text
    # Idempotent user creation (safe to re-run the whole installer).
    assert re.search(r"getent passwd|id -u", text), (
        "compendium user creation must be guarded for idempotency"
    )

    # Re-runs must tolerate content already installed by a previous run
    # (provision-vm.sh skips re-copying it): payload-or-installed fallback.
    assert "already installed" in text

    # The zims.json catalog (hub titles + language markers) is installed
    # next to the ZIMs so the hub's --zims-dir picks it up.
    assert "zims.json" in text


def test_install_in_guest_kiwix_x86_pin_matches_build_vm():
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    build = BUILD_VM.read_text(encoding="utf-8")

    # The x86_64 kiwix pin lives in the guest installer and must be a real
    # 64-hex sha256 that matches the tarball build-vm.sh downloaded.
    match = re.search(r'^KIWIX_X86_SHA256="([0-9a-f]{64})"', text, re.MULTILINE)
    assert match, "install-in-guest.sh must pin KIWIX_X86_SHA256 (64 hex)"
    build_pin = re.search(r'^KIWIX_TOOLS_SHA256="([0-9a-f]{64})"', build, re.MULTILINE)
    assert build_pin and match.group(1) == build_pin.group(1), (
        "guest kiwix pin must equal build-vm.sh's verified tarball sha256"
    )

    # The copied tarball is re-verified inside the guest before install.
    assert "sha256sum -c" in text
    # Both kiwix binaries land where the kiwix-serve unit expects them.
    assert "/usr/local/bin" in text
    assert "kiwix-serve" in text and "kiwix-manage" in text


def test_install_in_guest_layout_matches_units():
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    hub_unit = HUB_UNIT.read_text(encoding="utf-8")
    kiwix_unit = KIWIX_UNIT.read_text(encoding="utf-8")

    # Normalize ${APP_DIR} references so the checks below see the real paths.
    app_dir = re.search(r'^APP_DIR="([^"]+)"', text, re.MULTILINE)
    assert app_dir, "install-in-guest.sh must define APP_DIR"
    norm = text.replace("${APP_DIR}", app_dir.group(1))

    # Content layout the units reference.
    assert "/opt/compendium/formulary.db" in hub_unit
    assert f"{app_dir.group(1)}/formulary.db" in norm
    assert f"{app_dir.group(1)}/zims" in norm
    assert "/opt/compendium/library.xml" in kiwix_unit
    assert "library.xml" in norm

    # The venv the installer creates must be exactly the one the hub unit's
    # ExecStart runs (reconciliation point: Pi unit vs Debian guest).
    exec_start = re.search(r"^ExecStart=(\S+)", hub_unit, re.MULTILINE)
    assert exec_start, "hub unit has no ExecStart"
    venv_python = exec_start.group(1)  # e.g. /opt/compendium/venv/bin/python
    venv_dir = str(Path(venv_python).parent.parent)
    norm_with_venv = norm.replace(
        "${VENV_DIR}", re.search(r'^VENV_DIR="([^"]+)"', norm, re.MULTILINE).group(1)
    )
    assert venv_dir in norm_with_venv, (
        f"installer must create the venv at {venv_dir} (hub unit ExecStart)"
    )

    # kiwix-manage rebuilds the catalog from the installed ZIMs.
    assert "kiwix-manage" in norm and " add " in norm


def test_unit_reconciliation_no_dropin_needed_with_loopback_proxy():
    # The hub's library links are same-origin /content/ URLs served by its
    # own proxy (the kiwix base URL is the loopback proxy target), so the
    # VM needs NO COMPENDIUM_HOST drop-in: the Pi units install verbatim.
    hub_unit = HUB_UNIT.read_text(encoding="utf-8")
    assert "COMPENDIUM_HOST" not in hub_unit, (
        "COMPENDIUM_HOST is dead: client-facing kiwix links are same-origin"
    )

    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    assert "Environment=COMPENDIUM_HOST" not in text
    assert "cat >/etc/systemd/system/compendium-hub.service.d" not in text, (
        "the guest installer must not write the COMPENDIUM_HOST drop-in"
    )
    # ...and re-provisioning converges: a drop-in left by an earlier
    # provision is removed.
    assert (
        "rm -f /etc/systemd/system/compendium-hub.service.d/compendium-host.conf"
        in text
    )

    # Both units are installed, enabled, and (re)started.
    assert "/etc/systemd/system" in text
    assert "daemon-reload" in text
    assert re.search(r"systemctl enable", text)
    assert re.search(r"systemctl (restart|start)", text)


def test_provision_vm_final_health_check_on_forwarded_ports():
    text = PROVISION_VM.read_text(encoding="utf-8")
    # After the guest installer finishes, the host-side script confirms the
    # hub answers through the localhost forward AND that the /content/
    # proxy chain (hub -> loopback kiwix) serves a real article.
    assert "8081" in text
    assert "/content/" in text
    assert "curl" in text


def test_reprovision_prunes_stale_guest_zims():
    # Final review finding: re-provisioning must converge the guest to the
    # content dir. provision-vm.sh ships the expected ZIM list; the guest
    # installer deletes /opt/compendium/zims/*.zim files not on it BEFORE
    # rebuilding library.xml (otherwise dropped ZIMs are served forever).
    provision = PROVISION_VM.read_text(encoding="utf-8")
    assert "zims.expected" in provision, (
        "provision-vm.sh must ship the expected-ZIM list (zims.expected)"
    )

    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    content_fn = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert "zims.expected" in content_fn
    prune_at = content_fn.index("zims.expected")
    catalog_at = content_fn.index("kiwix-manage")
    assert prune_at < catalog_at, (
        "stale-ZIM prune must run before the library.xml rebuild"
    )
    assert "rm -f" in content_fn[prune_at:catalog_at]


# --- Update timer (sources-wave3 Task 8) ------------------------------------


def test_provision_vm_ships_update_units_and_updater_inputs():
    for path in (UPDATE_SERVICE, UPDATE_TIMER, POLKIT_RULE):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"

    text = PROVISION_VM.read_text(encoding="utf-8")
    # The payload must carry the timer units, the polkit rule, and the
    # updater's license-gated inputs (manifest + licenses map).
    for name in (
        "arca-update.service",
        "arca-update.timer",
        "50-arca-update.rules",
        "manifest.yaml",
        "licenses.yaml",
    ):
        assert name in text, f"provision-vm.sh does not push {name}"


def test_install_in_guest_installs_and_enables_the_update_timer():
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    units_fn = text.split("install_units()", 1)[1].split("\n}", 1)[0]

    # Both units are installed and the TIMER is enabled (the service is
    # pulled in by the timer, never enabled on its own).
    assert "arca-update.service" in units_fn
    assert "arca-update.timer" in units_fn
    assert re.search(r"systemctl enable[^|&\n]*arca-update\.timer", units_fn), (
        "install_units must enable arca-update.timer"
    )
    # The timer is started so a long-running guest picks it up without a
    # reboot (same reasoning as the restart of the service units).
    assert re.search(r"systemctl (restart|start)[^|&\n]*arca-update\.timer", units_fn)

    # The updater runs unprivileged; its post-swap smoke check restarts
    # kiwix-serve via systemctl, which needs the scoped polkit rule and
    # the polkit daemon in the guest.
    assert "50-arca-update.rules" in units_fn
    assert "/etc/polkit-1/rules.d" in units_fn
    assert "polkitd" in text, (
        "install_packages must install polkitd so the update service's "
        "kiwix-serve restart can be authorized"
    )


def test_install_in_guest_installs_the_updater_manifest_and_licenses():
    # `compendium.updates apply --manifest /opt/compendium/manifest.yaml`
    # fails without the license-gated manifest + licenses map in the
    # guest; the installer must place them under APP_DIR.
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    content_fn = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert "manifest.yaml" in content_fn
    assert "licenses.yaml" in content_fn


def test_update_polkit_rule_scopes_the_restart_to_kiwix_serve():
    # The update service runs as the unprivileged compendium user; the
    # rule must authorize exactly `systemctl restart kiwix-serve` and
    # nothing broader.
    rule = POLKIT_RULE.read_text(encoding="utf-8")
    assert "org.freedesktop.systemd1.manage-units" in rule
    assert "kiwix-serve.service" in rule
    assert "compendium" in rule
    assert "restart" in rule
    assert "Result.YES" in rule


# --- Task 3: operator docs ----------------------------------------------------

RUNBOOK = REPO_ROOT / "docs" / "pilot-runbook.md"
IMAGE_README = IMAGE_DIR / "README.md"


def test_runbook_documents_vm_workflow():
    text = RUNBOOK.read_text(encoding="utf-8")

    # The operator workflow: build, provision, browse, smoke-test, stop.
    assert "build-vm.sh" in text
    assert "provision-vm.sh" in text
    assert "8081" in text
    assert "--stop" in text

    # The smoke test is run against the localhost forward with the hub
    # port override, exactly as build-vm.sh prints it.
    assert "HUB_PORT=8081" in text

    # The content dir contract: pipeline layout (formulary.db + zims/).
    assert "--content-dir" in text
    assert "formulary.db" in text

    # Resource and network requirements an operator must know up front.
    assert "4 GiB" in text
    assert "KVM" in text


def test_image_readme_links_vm_path():
    text = IMAGE_README.read_text(encoding="utf-8")

    # The README is Pi-first; it must point at the VM path for evaluation
    # and mini-PC deployments.
    assert "build-vm.sh" in text
    assert "8081" in text


def test_handoff_docs_warn_about_retained_ssh_trust():
    # Final review finding 3: the exported qcow2 retains user `arca` with
    # passwordless sudo AND the build host's ssh key, so the handoff docs
    # must warn the operator to strip authorized_keys (or rebuild the seed
    # with the recipient's key) before export.
    runbook = RUNBOOK.read_text(encoding="utf-8")
    handoff = runbook.split("Handing the appliance over as a VM", 1)[1]
    assert "authorized_keys" in handoff
    assert "passwordless sudo" in handoff

    readme = IMAGE_README.read_text(encoding="utf-8")
    assert "authorized_keys" in readme


def test_appliance_ships_and_serves_the_schools_curriculum():
    # Live validation (wave-2 Task 8) found the schools layer dead on the
    # appliance: the hub only loads curriculum.yaml when the file is next
    # to its working directory, and nothing shipped it to the guest. The
    # whole chain is pinned here: provision-vm.sh copies curriculum.yaml
    # into the payload, install-in-guest.sh installs it under
    # /opt/compendium/, and the hub unit points --curriculum at it.
    unit = HUB_UNIT.read_text(encoding="utf-8")
    execstart = re.search(r"^ExecStart=(.*)$", unit, re.MULTILINE).group(1)
    assert "--curriculum /opt/compendium/curriculum.yaml" in execstart, (
        "compendium-hub.service must point the hub at the installed curriculum"
    )

    provision = PROVISION_VM.read_text(encoding="utf-8")
    assert "curriculum.yaml" in provision, (
        "provision-vm.sh must copy curriculum.yaml into the guest payload"
    )

    installer = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    assert re.search(
        r"curriculum\.yaml.*APP_DIR|APP_DIR.*curriculum\.yaml", installer
    ), "install-in-guest.sh must install curriculum.yaml under /opt/compendium"


def test_appliance_hub_unit_enables_the_university_destination():
    # Pack-driven enablement (hub-chrome wave): the hub unit never carries
    # a hardcoded --university-url (a bare appliance would render a dead
    # card and /learn/ would 302 to nothing). The university installer
    # drops /etc/arca/university-enabled, an optional EnvironmentFile
    # whose ARCA_UNIVERSITY_ARGS expands at the end of ExecStart — with
    # the marker absent the expansion is empty and the destination is off
    # (no card/nav; /learn/ 404s, the pre-university behavior).
    unit = HUB_UNIT.read_text(encoding="utf-8")
    execstart = re.search(r"^ExecStart=(.*)$", unit, re.MULTILINE).group(1)
    assert "--university-url" not in execstart, (
        "compendium-hub.service must not hardcode the university flag"
    )
    assert "EnvironmentFile=-/etc/arca/university-enabled" in unit
    # Review Critical C1 (fix round 1): UNBRACED expansion — systemd
    # word-splits a standalone unbraced $VAR, so a bare appliance (marker
    # absent) gets ZERO extra argv entries and an installed pack gets TWO
    # (--university-url <url>). A braced ${VAR} yields exactly one argv
    # entry either way: an empty string (argparse exit 2, hub down) or one
    # space-containing token (argparse rejects it).
    assert "${ARCA_UNIVERSITY_ARGS}" not in execstart
    assert "$ARCA_UNIVERSITY_ARGS" in execstart, (
        "ExecStart must append the unbraced $ARCA_UNIVERSITY_ARGS so the "
        "marker can supply --university-url (default loopback upstream, :8082)"
    )


# --- Bare-appliance variant (sources-wave3 Task 9) ---------------------------

BARE_MARKER = "/etc/arca/bare"


def test_build_vm_bare_flag_records_the_image_shape():
    text = BUILD_VM.read_text(encoding="utf-8")

    # --bare is a first-class flag next to --stop, in usage and parsing.
    assert re.search(r"usage: \$0 \[.*--bare", text), (
        "build-vm.sh usage must document --bare"
    )
    assert re.search(r"--bare\)", text), "build-vm.sh must parse --bare"

    # The chosen shape is recorded under data/vm/ so provision-vm.sh (a
    # separate invocation) knows whether to ship content; a non-bare build
    # clears the marker, so the most recent build always wins.
    assert re.search(r':\s*>\s*"\$\{VM_DIR\}/bare"', text), (
        "build-vm.sh --bare must record the shape at ${VM_DIR}/bare"
    )
    assert re.search(r'rm -f "\$\{VM_DIR\}/bare"', text), (
        "a non-bare build must clear the bare marker"
    )


def test_provision_vm_bare_mode_comes_from_the_build_marker():
    text = PROVISION_VM.read_text(encoding="utf-8")

    # provision-vm.sh reads the shape build-vm.sh recorded next to the
    # other per-VM artifacts (ssh key, known_hosts, qcow2).
    assert '"${VM_DIR}/bare"' in text, (
        "provision-vm.sh must read the bare marker written by build-vm.sh"
    )

    # Bare mode relaxes the content preflight: a bare appliance is
    # provisioned with NO pipeline output on the host.
    preflight = text.split("preflight()", 1)[1].split("\n}", 1)[0]
    assert "BARE" in preflight, (
        "preflight must branch on the bare shape before requiring content"
    )
    guard_at = preflight.index("BARE")
    assert guard_at < preflight.index("formulary.db"), (
        "the bare guard must come before the formulary.db requirement"
    )


def test_provision_vm_bare_staging_tree_has_app_and_units_but_no_content():
    text = PROVISION_VM.read_text(encoding="utf-8")
    body = text.split("copy_payload()", 1)[1].split("\n}", 1)[0]

    assert "if ((BARE)); then" in body, "copy_payload must branch on the shape"
    head, rest = body.split("if ((BARE)); then", 1)
    bare_branch, rest = rest.split("else", 1)
    sourced_branch, tail = rest.split("\n    fi\n", 1)

    # The bare staging tree carries a marker for the guest installer
    # (which drops /etc/arca/bare) and NO content payload.
    assert "bare" in bare_branch
    assert "zims" not in bare_branch
    assert "formulary" not in bare_branch

    # The pre-sourced branch keeps today's behavior: formulary.db in the
    # unconditional scp, ZIMs through the size-gated copy.
    assert '"${CONTENT_DIR}/formulary.db"' in sourced_branch
    assert "zims" in sourced_branch

    # App + updater inputs + units are staged in BOTH shapes, so they live
    # outside the branch (head: the wheel; tail: the small-files scp).
    assert "compendium-*-py3-none-any.whl" in head
    for name in (
        "manifest.yaml",
        "licenses.yaml",
        "compendium-hub.service",
        "kiwix-serve.service",
        "arca-update.service",
        "arca-update.timer",
        "50-arca-update.rules",
        "install-in-guest.sh",
    ):
        assert name in tail, f"{name} must be staged for both shapes"


def test_provision_vm_bare_smoke_is_updater_sanity_not_content():
    text = PROVISION_VM.read_text(encoding="utf-8")

    # The smoke branch keys on the guest marker the installer dropped.
    verify = text.split("verify_services()", 1)[1].split("\n}", 1)[0]
    assert BARE_MARKER in verify, (
        "verify_services must branch on the guest's bare marker"
    )

    # Bare sanity: the updater CLI loads (the appliance's way to fill
    # itself) — not the content checks, which need baked content.
    bare_fn = text.split("verify_bare()", 1)[1].split("\n}", 1)[0]
    assert "compendium.updates" in bare_fn
    assert "check --help" in bare_fn
    assert "api/drugs" not in bare_fn


def test_install_in_guest_bare_drops_marker_skips_content_keeps_updater_inputs():
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")

    # The installer learns the shape from the payload marker
    # provision-vm.sh drops, and relaxes its content preflight for it.
    preflight = text.split("preflight()", 1)[1].split("\n}", 1)[0]
    assert "bare" in preflight, (
        "preflight must accept a bare payload with no formulary.db/ZIMs"
    )

    content = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert "BARE" in content, "install_content must branch on the shape"

    # Updater inputs (manifest + licenses) are installed in BOTH shapes:
    # they come before the branch.
    branch_at = content.index("if ((BARE))")
    assert content.index("manifest.yaml") < branch_at
    assert content.index("licenses.yaml") < branch_at

    # The bare branch drops the appliance marker, and the content path
    # clears it so re-provisioning with content converges the shape.
    assert BARE_MARKER in content
    assert re.search(r"rm -f /etc/arca/bare", content)

    # kiwix-serve refuses to start without a library.xml; the bare branch
    # must write an empty-but-valid catalog the updater later rebuilds.
    bare_branch = content.split("if ((BARE)); then", 1)[1]
    assert "library.xml" in bare_branch
    # ...but only when no catalog exists: a pre-sourced→bare re-provision
    # keeps its ZIMs, and overwriting the catalog would silently drop them
    # from the served library while verify_bare still passes.
    guard_at = bare_branch.index('[[ -f "${APP_DIR}/library.xml" ]]')
    write_at = (
        bare_branch.index('> "${APP_DIR}/library.xml"')
        if ('> "${APP_DIR}/library.xml"' in bare_branch)
        else bare_branch.index('>"${APP_DIR}/library.xml"')
    )
    assert guard_at < write_at, (
        "the empty-catalog write must be guarded by an existing-catalog check"
    )


def test_runbook_documents_the_two_distribution_shapes():
    text = RUNBOOK.read_text(encoding="utf-8")

    # The two shapes and how to build each.
    assert "--bare" in text
    assert BARE_MARKER in text

    # The operator update flow: the daily timer and the manual apply.
    assert "arca-update.timer" in text
    assert "compendium.updates apply" in text
    assert "compendium.updates check" in text

    # The rollback story and the dormant signature layer.
    assert "rollback" in text.lower()
    assert "updates.pubkey" in text

    # Ruling W3-R9: the bare/formulary limitation must be documented
    # accurately — apply installs ZIMs only, so the hub's drug pages and
    # the §3 content smoke need a pre-sourced image (or the future
    # own-lane update wave), not just "the first apply".
    assert "never arrives via apply" in text


def test_build_vm_preflight_checks_numfmt_and_validates_the_appliance():
    text = BUILD_VM.read_text(encoding="utf-8")

    # numfmt is used in create_overlay's size comparison; it must be in the
    # preflight tool list, not discovered missing mid-build.
    preflight = text.split("preflight()", 1)[1].split("\n}\n", 1)[0]
    assert "numfmt" in preflight

    # Preflight runs the pack validator against the repo's appliance.yaml +
    # packs/ and refuses to build on refusals (port conflicts, hardware
    # floor overruns, bare shape vs a content pack).
    assert "compendium.packs validate appliance.yaml packs/" in preflight
    assert "refusing to build" in preflight


def test_build_vm_overlay_size_parse_takes_first_virtual_size():
    text = BUILD_VM.read_text(encoding="utf-8")

    # qemu-img info --output=json can carry more than one "virtual-size"
    # value (nested image objects); taking them all makes the size
    # arithmetic fail. The parse must take the FIRST value only.
    overlay = text.split("create_overlay()", 1)[1].split("\n}\n", 1)[0]
    assert (
        "sed -n 's/.*\"virtual-size\": \\([0-9]\\+\\).*/\\1/p' | head -n1"
        in overlay
    ), "overlay size parse must take the first virtual-size value only"


def test_build_vm_warns_loudly_when_overlay_size_is_unparseable():
    text = BUILD_VM.read_text(encoding="utf-8")

    # An empty OR non-numeric qemu-img size parse must NOT silently reuse
    # the overlay: fail-open (refusing would break existing workflows) but
    # loud on stderr so an undersized disk is never reused quietly.
    overlay = text.split("create_overlay()", 1)[1].split("\n}\n", 1)[0]
    empty_branch = re.search(
        r'if \[\[ -z "\$\{current\}" \|\| ! "\$\{current\}" =~ \^\[0-9\]\+\$ \]\]; then(.*?)\n\s*elif ',
        overlay,
        re.DOTALL,
    )
    assert empty_branch, "no explicit empty/non-numeric-size branch in create_overlay()"
    assert "WARNING" in empty_branch.group(1)
    assert ">&2" in empty_branch.group(1)
    assert "reusing" in empty_branch.group(1), (
        "the warning must say the existing overlay is being reused as-is"
    )


def test_provision_vm_preflight_rejects_stale_dist_wheel():
    text = PROVISION_VM.read_text(encoding="utf-8")

    # dist/ accumulates builds; provisioning pushes the newest wheel by
    # mtime. If that wheel predates the newest file under src/, the guest
    # would install a build older than the current code (and reject new
    # payloads like `fema-is` deep into the provision). The preflight must
    # fail loudly, in the preflight style, before anything is pushed.
    preflight = text.split("preflight()", 1)[1].split("\n}\n", 1)[0]
    assert "stale dist wheel" in preflight
    assert "uv build" in preflight
    assert 'ls -t "${REPO_ROOT}"/dist/compendium-*-py3-none-any.whl | head -n1' in preflight, (
        "the freshness check must select the wheel the same way copy_payload does"
    )
    assert 'find "${REPO_ROOT}/src"' in preflight, (
        "the freshness check must compare the wheel against src/ mtimes"
    )


def test_smoke_test_skips_kolibri_checks_when_the_port_is_unreachable():
    text = SMOKE_TEST.read_text(encoding="utf-8")

    # A bare appliance enables the university pack flag but ships no
    # Kolibri — the kolibri block must skip-with-note on connection
    # refused, same posture as the borden/ocw guards, never fail.
    assert "unreachable" in text
    assert re.search(r"skip +kolibri checks", text)
    # The skip is gated on a reachability probe of the Kolibri port.
    university = text.split("University pack: Kolibri checks", 1)[1]
    probe_at = university.index('curl -s -o /dev/null --max-time 10 "${KOLIBRI_BASE}/"')
    strict_at = university.index("kolibri_page=")
    assert probe_at < strict_at, (
        "the reachability probe must guard the strict kolibri login check"
    )
