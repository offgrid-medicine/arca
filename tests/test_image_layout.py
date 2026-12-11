"""Layout tests for the appliance image assets (Task 8).

These tests do not build an image (no sudo/loop mounts in CI); they verify
that the build script, systemd units, smoke test, and README agree with each
other and with the on-appliance layout:

    /opt/compendium/formulary.db
    /opt/compendium/zims/*.zim
    /opt/compendium/library.xml
    /opt/compendium/venv/bin/python -m compendium.web

kiwix-serve listens on 8080 (localhost only — the hub's /content/ proxy
is the only reading path), the hub on 80.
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
UPDATE_SERVICE = IMAGE_DIR / "systemd" / "arca-update.service"
UPDATE_TIMER = IMAGE_DIR / "systemd" / "arca-update.timer"
POLKIT_RULE = IMAGE_DIR / "polkit" / "50-arca-update.rules"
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
        "grow_image",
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


def test_build_script_grows_the_image_before_mounting():
    # Stock Pi OS Lite leaves ~1.2-1.5 GB free in the rootfs; the content
    # payload (~2.2 GiB of ZIMs + venv + apt packages) cannot fit. The
    # image file, root partition, and filesystem are grown before mount.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")

    assert re.search(r'^IMAGE_GROW_SIZE="40G"', text, re.MULTILINE), (
        "image growth must be 40G — headroom for the wave-2 content payload"
    )
    assert "truncate -s" in text
    assert re.search(r"parted .*resizepart 2", text), (
        "partition 2 must be grown non-interactively with parted"
    )
    assert "e2fsck" in text and "resize2fs" in text

    # The growth tools are declared as preflight dependencies.
    preflight = text.split("preflight()", 1)[1]
    for tool in ("parted", "e2fsck", "resize2fs"):
        assert tool in preflight, f"preflight does not check for {tool}"

    # Growth happens after download/decompress, before mounting.
    def def_pos(func):
        return re.search(rf"^{func}\(\)", text, re.MULTILINE).start()

    assert (
        def_pos("download_base_image") < def_pos("grow_image") < def_pos("mount_image")
    )


def test_build_script_pins_and_verifies_kiwix_tools_sha256():
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert re.search(r'^KIWIX_TOOLS_SHA256="[0-9a-f]{64}"', text, re.MULTILINE), (
        "kiwix-tools tarball must have a pinned sha256 next to its version"
    )
    # Verified like the OS image: one sha256sum -c for the base image,
    # one for the kiwix-tools tarball.
    assert text.count("sha256sum -c") >= 2
    assert "KIWIX_TOOLS_SHA256" in text.split("download_base_image()", 1)[1]


def test_build_script_expects_the_pipeline_content_layout():
    # The content pipeline writes ZIMs to <content-dir>/zims/ and the db
    # to <content-dir>/formulary.db; build-image.sh must consume exactly
    # that layout (the runbook says `image/build-image.sh data/ ...`).
    text = BUILD_SCRIPT.read_text(encoding="utf-8")

    # Preflight requires the two Wikipedia ZIMs as the minimum payload;
    # everything else in zims/ is optional wave content.
    preflight = text.split("preflight()", 1)[1].split("download_base_image()", 1)[0]
    assert "zims/wikipedia_en_medicine_*.zim" in preflight
    assert "zims/wikipedia_es_medicine_*.zim" in preflight
    assert not re.search(r"\$\{CONTENT_DIR\}/wikipedia_", text), (
        "flat content-dir ZIM paths are the old, wrong layout"
    )
    assert re.search(r'"\$\{CONTENT_DIR\}/formulary\.db"', text)
    # The Hesperian license gate scans the zims/ subdirectory too.
    assert re.search(r'"\$\{CONTENT_DIR\}"/zims/\*\.zim', text)


def test_install_content_copies_every_zim_not_just_wikipedia():
    # Wave 1: the bundle ships OpenStax, WHO, and public-health ZIMs beside
    # Wikipedia. install_content must copy every zims/*.zim — the same glob
    # preflight and the Hesperian gate already use — or Pi images silently
    # drop the wave-1 content the VM path already ships.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert '"${CONTENT_DIR}"/zims/*.zim' in body, (
        "install_content must copy the whole zims/*.zim glob"
    )
    assert "wikipedia" not in body, (
        "install_content must not filter ZIMs by name; preflight already "
        "guarantees the Wikipedia pair exists"
    )


def test_build_script_replaces_resolv_conf_symlink_safely():
    # The in-image /etc/resolv.conf is a symlink to an absolute /run path;
    # writing through it would modify the BUILD HOST. It must be removed
    # first and the symlink restored before unmount.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert 'rm -f "${ROOTFS_MNT}/etc/resolv.conf"' in text
    assert "RESOLV_CONF_LINK" in text
    unmount = text.split("unmount_image()", 1)[1]
    assert "ln -s" in unmount and "resolv.conf" in unmount


def test_units_reference_existing_scripts_and_paths():
    for path in (HUB_UNIT, KIWIX_UNIT, BUILD_SCRIPT, SMOKE_TEST):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"
    bash_syntax_ok(SMOKE_TEST)

    kiwix = KIWIX_UNIT.read_text(encoding="utf-8")
    kiwix_exec = unit_exec_start(kiwix)
    assert "/usr/local/bin/kiwix-serve" in kiwix_exec
    assert "--port 8080" in kiwix_exec
    assert f"--library {APP_DIR}/library.xml" in kiwix_exec
    # kiwix-serve binds localhost: the hub's /content/ proxy is the only
    # reading path (8080 stays on loopback for on-appliance debugging).
    assert "--address 127.0.0.1" in kiwix_exec

    hub = HUB_UNIT.read_text(encoding="utf-8")
    hub_exec = unit_exec_start(hub)
    assert hub_exec.startswith(VENV_PYTHON)
    assert f"--db {APP_DIR}/formulary.db" in hub_exec
    assert "--port 80" in hub_exec

    # The kiwix base URL is now the server-side proxy target: loopback,
    # never a LAN-resolvable name. Client-facing links are same-origin
    # /content/ URLs, so the COMPENDIUM_HOST override mechanism is gone.
    assert "--kiwix-base-url http://127.0.0.1:8080" in hub_exec
    assert "COMPENDIUM_HOST" not in hub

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


def test_hub_unit_university_enablement_follows_the_pack_marker():
    # Pack-driven enablement (hub-chrome wave): a BARE appliance is a
    # supported shape, so the base unit must NOT hardcode --university-url
    # (it would render a dead card and /learn/ would 302 to nothing).
    # Instead the unit reads an OPTIONAL EnvironmentFile the university
    # installer drops (/etc/arca/university-enabled); the file's
    # ARCA_UNIVERSITY_ARGS lands at the end of ExecStart. Marker absent ->
    # the expansion is empty -> no card/nav and /learn/ 404s (the web side
    # already handles university_url=None; tests/test_web.py pins it).
    hub = HUB_UNIT.read_text(encoding="utf-8")
    hub_exec = unit_exec_start(hub)
    assert "--university-url" not in hub_exec, (
        "the base hub unit must not hardcode --university-url; enablement "
        "follows the marker the university installer writes"
    )
    assert "EnvironmentFile=-/etc/arca/university-enabled" in hub, (
        "the hub unit must read the optional university enablement marker"
    )
    # Review Critical C1 (fix round 1): the expansion must be UNBRACED.
    # systemd word-splits a standalone unbraced $VAR (0 args when the
    # marker is absent, 2 args when present); a braced ${VAR} would pass
    # exactly ONE argument — an empty string (argparse exit 2, the hub
    # never starts on bare appliances) or one space-containing token.
    assert "${ARCA_UNIVERSITY_ARGS}" not in hub_exec
    assert "$ARCA_UNIVERSITY_ARGS" in hub_exec
    assert re.search(r"#.*\$ARCA_UNIVERSITY_ARGS.*word.?split", hub, re.IGNORECASE), (
        "a comment must document why the expansion is unbraced, so a "
        "braced 'tidy-up' fails this test"
    )


def test_hub_unit_identity_enablement_follows_the_pack_marker():
    # Same pack-driven enablement as the university marker (identity-notify
    # wave): the identity installer drops /etc/arca/identity-enabled carrying
    # ARCA_IDENTITY_ARGS=--people-url http://127.0.0.1:8084, and the hub
    # unit appends the UNBRACED expansion to ExecStart. Marker absent ->
    # the expansion is empty -> no Administration card/nav and /admin/ 404s
    # (the web side handles people_url=None; tests/test_web.py pins it).
    hub = HUB_UNIT.read_text(encoding="utf-8")
    hub_exec = unit_exec_start(hub)
    assert "--people-url" not in hub_exec, (
        "the base hub unit must not hardcode --people-url; enablement "
        "follows the marker the identity installer writes"
    )
    assert "EnvironmentFile=-/etc/arca/identity-enabled" in hub, (
        "the hub unit must read the optional identity enablement marker"
    )
    assert "${ARCA_IDENTITY_ARGS}" not in hub_exec
    assert "$ARCA_IDENTITY_ARGS" in hub_exec
    assert re.search(r"#.*\$ARCA_IDENTITY_ARGS.*word.?split", hub, re.IGNORECASE), (
        "a comment must document why the expansion is unbraced, so a "
        "braced 'tidy-up' fails this test"
    )


# --- Update timer (sources-wave3 Task 8) ------------------------------------


def test_update_service_runs_the_updater_unprivileged():
    assert UPDATE_SERVICE.is_file(), f"missing {UPDATE_SERVICE.relative_to(REPO_ROOT)}"
    service = UPDATE_SERVICE.read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    # Oneshot start timeout defaults to ~90s; a multi-GB ZIM download +
    # sha256 pass routinely exceeds that and systemd would SIGTERM
    # mid-apply, so the unit must disable the start timeout entirely.
    assert "TimeoutStartSec=0" in service
    exec_start = unit_exec_start(service)
    # Same interpreter/venv as the hub unit, running Task 7's updater.
    assert exec_start.startswith(VENV_PYTHON)
    assert "-m compendium.updates apply --if-online" in exec_start

    # The updater's inputs are the appliance paths, not the dev-tree
    # argparse defaults (manifest.yaml / data/zims are repo-relative).
    assert f"--manifest {APP_DIR}/manifest.yaml" in exec_start
    assert f"--licenses {APP_DIR}/licenses.yaml" in exec_start
    assert f"--zims-dir {APP_DIR}/zims" in exec_start
    assert f"--state {APP_DIR}/updates-state.json" in exec_start
    # The appliance disk is 40 GB; the 64 GB pipeline default would
    # overfill it (OS + headroom), so the unit pins a 36 GiB budget.
    assert "--budget-gb 36" in exec_start

    # Same unprivileged user as the hub unit; multi-GB downloads and
    # sha256 passes must never starve the hub or kiwix-serve.
    assert "User=compendium" in service
    assert "Nice=19" in service
    assert "IOSchedulingClass=idle" in service


def test_update_timer_is_daily_randomized_and_persistent():
    assert UPDATE_TIMER.is_file(), f"missing {UPDATE_TIMER.relative_to(REPO_ROOT)}"
    timer = UPDATE_TIMER.read_text(encoding="utf-8")

    assert "OnCalendar=daily" in timer
    assert "RandomizedDelaySec=2h" in timer
    # Persistent: an appliance that was off at the scheduled time catches
    # up on the next boot.
    assert "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer


def test_build_script_probes_the_updater_after_the_wheel_install():
    # The Pi image path has no post-install updater sanity check (the VM
    # path has verify_bare): a wheel missing compendium.updates must fail
    # the image build loudly, inside the chroot, right after pip install.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_packages()", 1)[1].split("\n}", 1)[0]
    assert "compendium.updates check --help" in body
    assert "in_chroot" in body.split("compendium.updates check --help")[0]


def test_build_script_installs_and_enables_the_update_timer():
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_units()", 1)[1].split("\n}", 1)[0]

    assert "arca-update.service" in body
    assert "arca-update.timer" in body
    # Enabled the same way as the existing units (no dbus in the chroot):
    # a symlink into the timer target's .wants directory.
    assert "timers.target.wants" in body

    # The updater runs unprivileged; its post-swap smoke check restarts
    # kiwix-serve via systemctl, which needs the scoped polkit rule and
    # the polkit daemon in the image.
    assert "50-arca-update.rules" in body
    assert "polkit-1/rules.d" in body
    packages = text.split("install_packages()", 1)[1].split("\n}", 1)[0]
    assert "polkitd" in packages, (
        "install_packages must install polkitd so the update service's "
        "kiwix-serve restart can be authorized"
    )


def test_build_script_ships_the_updater_manifest_and_licenses():
    # `compendium.updates apply --manifest /opt/compendium/manifest.yaml`
    # fails without the license-gated manifest + licenses map on the
    # appliance; the image must carry them next to formulary.db.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert re.search(
        r'install -m 0644 "\$\{REPO_ROOT\}/manifest\.yaml"\s*\\\s*'
        r'"\$\{ROOTFS_MNT\}\$\{APP_DIR\}/manifest\.yaml"',
        body,
    ), "install_content must install manifest.yaml into the image"
    assert re.search(
        r'install -m 0644 "\$\{REPO_ROOT\}/licenses\.yaml"\s*\\\s*'
        r'"\$\{ROOTFS_MNT\}\$\{APP_DIR\}/licenses\.yaml"',
        body,
    ), "install_content must install licenses.yaml into the image"


def test_smoke_test_script_is_executable_and_checks_all_services():
    assert os.access(SMOKE_TEST, os.X_OK), "smoke-test.sh is not executable"
    text = SMOKE_TEST.read_text(encoding="utf-8")

    # Hub on port 80: home page and the drug search API.
    assert re.search(r"http://\$\{?HOST\}?/", text)
    assert "/api/drugs?q=paracetamol" in text
    # kiwix-serve is localhost-bound, so the Wikipedia article is checked
    # THROUGH the hub's /content/ proxy — and the response must carry the
    # injected top bar, proving the proxy wrapped it.
    assert "/content/wikipedia_en_medicine_maxi_2026-10/" in text
    assert "arca-topbar" in text
    # No check may hit kiwix directly: it is unreachable off-loopback.
    assert ":8080" not in text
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
        # kiwix-serve binds localhost; the hub's /content/ proxy is the
        # only reading path (no client-side host override exists anymore).
        "/content/",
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


def test_build_script_installs_the_schools_curriculum():
    # The Pi image must ship curriculum.yaml next to formulary.db so the
    # hub's schools layer works on the appliance (same gap as the VM path,
    # found by wave-2 Task 8 live validation). Pin the install line itself
    # (as the VM-side layout test does), not just the filename — a comment
    # must not satisfy this assertion.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert re.search(
        r'install -m 0644 "\$\{REPO_ROOT\}/curriculum\.yaml"\s*\\\s*'
        r'"\$\{ROOTFS_MNT\}\$\{APP_DIR\}/curriculum\.yaml"',
        body,
    ), "install_content must install curriculum.yaml into the image"


def test_install_content_ships_the_zims_json_catalog():
    # The zims.json catalog (hub titles + language markers) is the hub's
    # metadata source of truth; the VM path installs it next to the ZIMs,
    # and the Pi image must do the same or the metadata seam is dead on
    # the primary artifact. Pin the install line, not just the filename.
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    body = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert re.search(
        r'install -m 0644 "\$\{CONTENT_DIR\}/zims/zims\.json"\s*\\\s*'
        r'"\$\{ROOTFS_MNT\}\$\{APP_DIR\}/zims/zims\.json"',
        body,
    ), "install_content must install zims.json next to the ZIMs"


# --- Bare-appliance variant (sources-wave3 Task 9) ---------------------------


def test_build_script_bare_flag_skips_the_content_bake():
    text = BUILD_SCRIPT.read_text(encoding="utf-8")

    # --bare is documented in usage and parsed off the argument list.
    assert "--bare" in text
    assert re.search(r'"\$\{1:-\}" == "--bare"', text), (
        "build-image.sh must parse a leading --bare flag"
    )

    # Preflight branches on the shape: bare builds take no content dir.
    preflight = text.split("preflight()", 1)[1].split("download_base_image()", 1)[0]
    assert "BARE" in preflight, (
        "preflight must skip the content-dir requirements in bare mode"
    )

    # install_content gates the content bake on the shape.
    body = text.split("install_content()", 1)[1].split("\n}", 1)[0]
    assert "BARE" in body

    # The bare bake: app inputs + empty catalog + marker, NO content.
    bare_fn = text.split("install_content_bare()", 1)[1].split("\n}", 1)[0]
    assert "manifest.yaml" in bare_fn
    assert "licenses.yaml" in bare_fn
    assert "curriculum.yaml" in bare_fn
    assert "library.xml" in bare_fn, (
        "the bare image needs an empty-but-valid kiwix catalog to boot"
    )
    assert "/etc/arca/bare" in bare_fn
    assert "zims/*.zim" not in bare_fn
    assert "formulary" not in bare_fn
