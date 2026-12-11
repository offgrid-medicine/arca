"""University pack appliance integration (university pack, Task 4).

Two layers are pinned here:

- ``compendium.university``: the pure import-plan build — every needed
  checksum from the pipeline's ``needed-<lang>.txt`` lists maps to its
  staged media file and its exact Kolibri storage relpath
  (``<c1>/<c2>/<checksum>.<ext>``); missing staged files are collected,
  never fatal.
- The guest-side shell/systemd artifacts (grep-level, like
  tests/test_vm_layout.py): the first-boot import script, the two units,
  the pack's guest installer, and the generic pack hooks in
  provision-vm.sh / install-in-guest.sh — including the binding Review
  Focus rules (3: idempotent re-run, 4: the admin password never reaches
  logs, 5: hardlink EXDEV falls back to a logged copy).
"""

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
UNIVERSITY_IMAGE = REPO_ROOT / "image" / "university"
INSTALL_IDENTITY_SCRIPT = REPO_ROOT / "image" / "identity" / "install-identity.sh"
KOLIBRI_SERVICE = UNIVERSITY_IMAGE / "kolibri.service"
IMPORT_SERVICE = UNIVERSITY_IMAGE / "arca-university-import.service"
IMPORT_SCRIPT = UNIVERSITY_IMAGE / "import-university.sh"
INSTALL_SCRIPT = UNIVERSITY_IMAGE / "install-university.sh"
PROVISION_VM = REPO_ROOT / "image" / "provision-vm.sh"
INSTALL_IN_GUEST = REPO_ROOT / "image" / "vm" / "install-in-guest.sh"

# 32-hex storage checksums with distinct first characters so the c1/c2
# mapping is observable.
CK_A = "ab" * 16
CK_B = "01" * 16
CK_C = "ff" * 16
CK_MISSING = "deadbeef" * 4


def bash_syntax_ok(path: Path) -> None:
    result = subprocess.run(
        ["bash", "-n", str(path)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {path.name} failed: {result.stderr}"


@pytest.fixture
def staged_university(tmp_path):
    """A university dir + the two khan media trees, partially staged."""
    from compendium.khan import _topic_slug

    university_dir = tmp_path / "university"
    university_dir.mkdir()
    (university_dir / "needed-en.txt").write_text(f"{CK_A}\n{CK_B}\n{CK_MISSING}\n")
    (university_dir / "needed-es.txt").write_text(f"{CK_C}\n")

    en_media = tmp_path / "media" / "khan"
    en_slug = en_media / _topic_slug("Science & Engineering/Biology")
    en_slug.mkdir(parents=True)
    (en_slug / f"{CK_A}.mp4").write_bytes(b"en video bytes")
    (en_slug / f"{CK_B}.vtt").write_bytes(b"en subtitle bytes")

    es_media = tmp_path / "media" / "khan-es"
    es_slug = es_media / _topic_slug("Ciencia/Lecciones de biología")
    es_slug.mkdir(parents=True)
    (es_slug / f"{CK_C}.mp4").write_bytes(b"es video bytes")

    return university_dir, {"en": en_media, "es": es_media}


# --- build_import_plan -------------------------------------------------------


def test_build_import_plan_maps_checksums_to_storage_paths(staged_university):
    from compendium.university import build_import_plan

    university_dir, media_dirs = staged_university
    plan = build_import_plan(university_dir, media_dirs)

    by_checksum = {entry.checksum: entry for entry in plan.entries}
    assert set(by_checksum) == {CK_A, CK_B, CK_C}

    # c1/c2 mapping exact: Kolibri storage layout is the first two checksum
    # characters as nested directories.
    entry_a = by_checksum[CK_A]
    assert entry_a.storage_relpath == f"a/b/{CK_A}.mp4"
    entry_b = by_checksum[CK_B]
    assert entry_b.storage_relpath == f"0/1/{CK_B}.vtt"
    entry_c = by_checksum[CK_C]
    assert entry_c.storage_relpath == f"f/f/{CK_C}.mp4"

    # Guest relpaths point into the pushed media trees; sources are the
    # staged host files.
    assert entry_a.guest_relpath == f"media/khan/science-engineering-biology/{CK_A}.mp4"
    assert entry_a.source == media_dirs["en"] / "science-engineering-biology" / (
        f"{CK_A}.mp4"
    )
    assert entry_c.guest_relpath.startswith("media/khan-es/")


def test_build_import_plan_collects_missing_not_fatal(staged_university, caplog):
    # Missing staged files (budget cutoffs, stale-checksum 404s) are
    # logged and collected — the import proceeds without them (same
    # posture as the khan lane's 404 skips).
    from compendium.university import build_import_plan

    university_dir, media_dirs = staged_university
    with caplog.at_level("WARNING"):
        plan = build_import_plan(university_dir, media_dirs)
    assert plan.missing == [CK_MISSING]
    assert CK_MISSING not in {entry.checksum for entry in plan.entries}
    assert any(CK_MISSING in record.message for record in caplog.records)


def test_build_import_plan_missing_needed_list_fails(tmp_path):
    from compendium.university import UniversityError, build_import_plan

    (tmp_path / "university").mkdir()
    with pytest.raises(UniversityError, match="needed-en"):
        build_import_plan(tmp_path / "university", {"en": tmp_path / "media"})


def test_build_import_plan_rejects_malformed_checksum(staged_university):
    # The needed lists flow into guest filesystem paths; a malformed line
    # must never become a storage path.
    from compendium.university import UniversityError, build_import_plan

    university_dir, media_dirs = staged_university
    (university_dir / "needed-en.txt").write_text("../escape\n")
    with pytest.raises(UniversityError, match="escape"):
        build_import_plan(university_dir, media_dirs)


def test_write_import_script_renders_the_guest_manifest(staged_university, tmp_path):
    from compendium.university import build_import_plan, write_import_script

    university_dir, media_dirs = staged_university
    plan = build_import_plan(university_dir, media_dirs)
    dest = write_import_script(plan, tmp_path / "import-manifest.tsv")

    lines = dest.read_text().splitlines()
    comments = [line for line in lines if line.startswith("#")]
    data = [line for line in lines if not line.startswith("#")]
    assert comments, "the manifest should carry a comment header"
    # One tab-separated line per staged file, sorted; missing files absent.
    assert len(data) == 3
    assert data == sorted(data)
    for line in data:
        guest_relpath, storage_relpath = line.split("\t")
        assert guest_relpath.startswith("media/")
        checksum = Path(guest_relpath).name.split(".")[0]
        assert storage_relpath == f"{checksum[0]}/{checksum[1]}/{Path(guest_relpath).name}"
    assert not any(CK_MISSING in line for line in data)


# --- import-university.sh (guest first-boot import) ---------------------------


def test_import_script_syntax_and_strict_mode():
    assert IMPORT_SCRIPT.is_file(), "missing image/university/import-university.sh"
    bash_syntax_ok(IMPORT_SCRIPT)
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    assert "set -euo pipefail" in text
    # Runs as root from the oneshot; all kolibri commands drop to the
    # service user so KOLIBRI_HOME stays kolibri-owned.
    assert 'runuser -u "${KOLIBRI_USER}"' in text
    assert 'KOLIBRI_HOME="/var/lib/kolibri"' in text
    # The pex extracts under the invoking user's HOME — it must be the
    # service user's home, never /root.
    assert 'HOME="${KOLIBRI_HOME}"' in text


def test_import_script_password_never_reaches_logs():
    # Review Focus 4 (binding): the generated admin password is written to
    # a root-only 0600 credential file and is NEVER echoed, logged, or
    # printed to the unit's StandardOutput.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    assert "openssl rand -base64 24" in text
    assert re.search(
        r'install -m 0600 -o root -g root /dev/null "\$\{ADMIN_CRED\}"', text
    ), "the credential file must be installed 0600 root:root"
    assert 'ADMIN_CRED="/etc/arca/university-admin"' in text
    # The only lines that may carry the password variable are the
    # credential-file printf block, the environment hand-off to the
    # provisioning command, and the non-empty check on a reused stored
    # credential — never an echo/log.
    for line in text.splitlines():
        if "${password}" in line:
            stripped = line.strip()
            assert stripped.startswith(("printf", "ARCA_ADMIN_PASSWORD=", "[[ -n")), (
                line
            )
    assert '} >> "${ADMIN_CRED}"' in text, (
        "the password printf block must append into the credential file"
    )
    # Neither unit may mention the password at all.
    for unit in (KOLIBRI_SERVICE, IMPORT_SERVICE):
        assert "password" not in unit.read_text(encoding="utf-8").lower()


def test_import_script_idempotency_guard():
    # Review Focus 3 (binding): marker + channels verified present is a
    # no-op; a missing marker (partial failure) re-runs the whole import.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    assert 'MARKER="${KOLIBRI_HOME}/.arca-import-done"' in text

    guard = re.search(
        r'if \[\[ -f "\$\{MARKER\}" \]\] && channels_present; then\n'
        r"[^\n]*\n"
        r"\s*exit 0\n"
        r"\s*fi",
        text,
    )
    assert guard, "the re-run guard must check the marker AND the channels"


def test_import_script_kolibri_invocations_see_the_oidc_plugins():
    # T6 live finding: kolibri's plugin registry purges an enabled plugin
    # it cannot import, and the pex hides PYTHONPATH dirs without
    # PEX_INHERIT_PATH=prefer. The import's every boot-time kolibri
    # invocation (channels_present) must carry the plugin env when the
    # stack is installed, or federation silently dies on restart.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    fn = text.split("kolibri_cmd()", 1)[1].split("\n}", 1)[0]
    assert "PEX_INHERIT_PATH=prefer" in fn
    assert "PYTHONPATH=" in fn
    assert "kolibri-plugins" in fn
    # Content-only appliances (no plugin dir) stay untouched.
    assert 'if [[ -d "${UNIVERSITY_DIR}/kolibri-plugins" ]]' in fn

    # channels_present is a cheap kolibri command over the channel dbs.
    present_fn = text.split("channels_present()", 1)[1].split("\n}", 1)[0]
    assert "manage shell" in present_fn
    assert "ChannelMetadata" in present_fn

    # The marker is written only after the full import succeeded.
    main_fn = text.split("main()", 1)[1]
    marker_write = main_fn.index('/dev/null "${MARKER}"')
    assert main_fn.index("import_channels") < marker_write
    assert main_fn.index("provision_facility") < marker_write


def test_import_script_hardlink_fallback_is_logged():
    # Review Focus 5 (binding): ln failing across filesystems (EXDEV)
    # falls back to a copy, logged — never a failed import.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    stage_fn = text.split("stage_media()", 1)[1].split("\n}", 1)[0]
    assert re.search(r'\bln "\$\{UNIVERSITY_DIR\}/\$\{src\}" "\$\{target\}"', stage_fn)
    fallback_at = stage_fn.index("cp --reflink=auto")
    assert "log " in stage_fn[:fallback_at], "the copy fallback must be logged"


def test_import_script_import_invocations_are_the_live_verified_ones():
    # T6 live verification against the 0.19.5 pex: the old best-guess
    # `importcontent <id> --local --drive` does not exist (argparse
    # rejects it — importcontent has network/disk subcommands). The
    # verified flow is importchannel disk (registers ChannelMetadata +
    # nodes, copying the db from the drive layout) followed by
    # importcontent disk (annotates availability from the staged
    # storage; pre-staged files are size-matched and never copied).
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    assert "manage importcontent" in text
    assert "--local" not in text

    import_fn = text.split("import_channels()", 1)[1].split("\n}", 1)[0]
    channel_line = next(
        line
        for line in import_fn.splitlines()
        if "manage importchannel disk" in line
    )
    assert '"${channel_id}" "${DRIVE_DIR}"' in channel_line
    content_line = next(
        line for line in import_fn.splitlines() if "manage importcontent disk" in line
    )
    assert '"${channel_id}" "${KOLIBRI_HOME}"' in content_line
    # importchannel must precede importcontent (importcontent refuses a
    # channel id with no ChannelMetadata row).
    assert import_fn.index("manage importchannel") < import_fn.index(
        "manage importcontent"
    )
    assert "PINNED" in text and "verified live" in text

    # The channel-db link must live in the DRIVE layout, never at the
    # import destination: importchannel COPIES the db into KOLIBRI_HOME,
    # and a FileCopy onto the same inode would truncate it.
    link_fn = text.split("link_channel_dbs()", 1)[1].split("\n}", 1)[0]
    assert '${DRIVE_DIR}/content/databases/' in link_fn
    assert '${KOLIBRI_HOME}/content/databases' not in link_fn


def test_import_script_enables_learner_self_signup():
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    assert "learner_can_sign_up" in text
    assert 'ADMIN_USER="arca_admin"' in text


def test_import_script_provisioning_is_the_live_verified_flow():
    # T6 live verification: the original all-in-one shell snippet used
    # FacilityDataset.get_or_create(facility=...) — FacilityDataset has
    # no `facility` field in 0.19.5 (the FK lives on Facility.dataset) —
    # and never marked the DEVICE provisioned, so Kolibri would have
    # kept serving its first-run setup wizard. The verified flow:
    #   1. `provisiondevice --noinput` creates the facility (nonformal
    #      preset + explicit learner_can_sign_up facility_settings) and
    #      provisions the device;
    #   2. a shell snippet creates the superuser via the ORM's
    #      create_superuser, password from the ENVIRONMENT.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")
    body = text.split("provision_facility()", 1)[1].split("\n}", 1)[0]
    assert "manage provisiondevice --noinput" in body
    assert "--preset nonformal" in body
    assert '"learner_can_sign_up": true' in body
    assert "create_superuser" in body
    # Review Focus 4: provisiondevice only accepts the password via
    # argv — that option must never be used.
    assert "--superuserpassword" not in text
    # provisiondevice precedes the superuser snippet (the snippet gets
    # the facility by name).
    assert body.index("manage provisiondevice") < body.index(
        "FacilityUser.objects.create_superuser"
    )


def test_import_script_reprovisions_admin_after_partial_failure():
    # Fix round 1, Critical 1: the provisioning gate is the admin USER's
    # existence in Kolibri's db, never the credential file's — a run that
    # died between writing the credential and creating the user must
    # re-provision (or the appliance ships a green marker with no
    # facility/admin/self-signup at all), REUSING the stored password so
    # the operator-facing credential never silently rotates.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")

    present_fn = text.split("admin_user_present()", 1)[1].split("\n}", 1)[0]
    assert "manage shell" in present_fn
    assert "FacilityUser" in present_fn

    body = text.split("provision_facility()", 1)[1].split("\n}", 1)[0]
    guard = body.index("if admin_user_present; then")
    file_check = body.index('if [[ -f "${ADMIN_CRED}" ]]')
    reuse = body.index("sed -n 's/^password: //p'")
    generate = body.index("openssl rand -base64 24")
    # Gate on the user first; reuse the stored password when the file
    # exists; generate (and write the file) only when it does not.
    assert guard < file_check < reuse < generate
    assert body.index("install -m 0600") > generate
    # T6 live finding: /etc/arca may not exist on a pre-sourced
    # appliance — the credential write must create the directory first.
    assert body.index("install -d") < body.index("install -m 0600")


def test_import_script_ownership_correct_by_construction():
    # Fix round 1, Critical 2: every root-side path the service user
    # needs — the media storage under KOLIBRI_HOME and the drive-layout
    # channel-db links — exists before the recursive chown, and the
    # first kolibri write (import_channels) runs after it, so the
    # service user can create SQLite journal files no matter where a
    # previous run stopped.
    text = IMPORT_SCRIPT.read_text(encoding="utf-8")

    link_fn = text.split("link_channel_dbs()", 1)[1].split("\n}", 1)[0]
    assert "content/databases" in link_fn
    assert "mkdir -p" in link_fn
    # Minor 1: the drive-db copy fallback is logged like the media one.
    fallback_at = link_fn.index("cp --reflink=auto")
    assert "log " in link_fn[:fallback_at]

    main_fn = text.split("main()", 1)[1]
    order = [
        main_fn.index("stage_media"),
        main_fn.index("link_channel_dbs"),
        main_fn.index('chown -R "${KOLIBRI_USER}:${KOLIBRI_USER}" "${KOLIBRI_HOME}"'),
        main_fn.index("import_channels"),
        main_fn.index("provision_facility"),
    ]
    assert order == sorted(order), (
        "main must prepare all root-side paths, chown, then run kolibri"
    )


# --- systemd units -------------------------------------------------------------


def test_kolibri_service_unit():
    assert KOLIBRI_SERVICE.is_file(), "missing image/university/kolibri.service"
    unit = KOLIBRI_SERVICE.read_text(encoding="utf-8")
    assert "User=kolibri" in unit
    assert "Group=kolibri" in unit
    assert "Environment=KOLIBRI_HOME=/var/lib/kolibri" in unit
    # UP-R1 resolved by the Task 5 spike (the spec's port fallback): the
    # /learn/ subpath proxy was rejected — Kolibri serves zip lesson
    # content from a separate alternate-origin port that a single-origin
    # proxy cannot capture — so Kolibri binds the guest LAN. The bind
    # address stays ONE obvious line.
    # T6 live verification: `kolibri start` has no --host flag in 0.19.5;
    # the bind is the LISTEN_ADDRESS option (env override), and
    # --foreground is required (start daemonizes by default, defeating
    # Type=simple).
    binds = re.findall(
        r"^Environment=KOLIBRI_LISTEN_ADDRESS=(\S+)$", unit, re.MULTILINE
    )
    assert binds == ["0.0.0.0"], "the bind address must be one obvious line"
    exec_start = re.search(r"^ExecStart=(.*)$", unit, re.MULTILINE).group(1)
    assert "/opt/compendium/university/kolibri-0.19.5.pex" in exec_start
    assert "--host" not in exec_start
    assert "--foreground" in exec_start
    assert "--port 8082" in exec_start  # packs/university/pack.yaml
    assert "Restart=on-failure" in unit
    assert "NoNewPrivileges=true" in unit
    assert "WantedBy=multi-user.target" in unit


def test_import_oneshot_unit():
    assert IMPORT_SERVICE.is_file(), (
        "missing image/university/arca-university-import.service"
    )
    unit = IMPORT_SERVICE.read_text(encoding="utf-8")
    assert "Type=oneshot" in unit
    assert "ExecStart=/opt/compendium/university/import-university.sh" in unit
    # Runs as root (it hardlinks into KOLIBRI_HOME and writes /etc/arca).
    assert not re.search(r"^User=", unit, re.MULTILINE)
    assert "WantedBy=multi-user.target" in unit
    # kolibri.service must REQUIRE a successful import: a failed import
    # must never expose Kolibri's first-run setup wizard (the first LAN
    # comer would claim superuser). The designed failure posture is
    # kolibri down + the hub's university link erroring, library open.
    kolibri_unit = KOLIBRI_SERVICE.read_text(encoding="utf-8")
    assert re.search(
        r"^Requires=arca-university-import\.service$", kolibri_unit, re.MULTILINE
    )
    assert re.search(
        r"^After=.*arca-university-import\.service", kolibri_unit, re.MULTILINE
    )
    assert "Wants=arca-university-import.service" not in kolibri_unit


# --- pack guest installer + generic base hooks ---------------------------------


def test_install_university_script():
    assert INSTALL_SCRIPT.is_file(), "missing image/university/install-university.sh"
    assert "set -euo pipefail" in INSTALL_SCRIPT.read_text(encoding="utf-8")
    bash_syntax_ok(INSTALL_SCRIPT)
    text = INSTALL_SCRIPT.read_text(encoding="utf-8")

    # Dedicated service user, created idempotently like the base installer.
    assert re.search(r"getent passwd", text)
    assert 'PACK_USER="kolibri"' in text
    assert re.search(r"useradd --system", text)
    assert "/var/lib/kolibri" in text

    # Payload lands under /opt/compendium/university; media trees move
    # (never copy) — they are GiB on a 60G disk.
    assert "/opt/compendium/university" in text
    assert "mv " in text

    # Units installed + enabled; the import oneshot is kicked without
    # blocking the provision run.
    assert "/etc/systemd/system" in text
    assert "daemon-reload" in text
    assert re.search(
        r"systemctl enable[^\n]*kolibri\.service[^\n]*arca-university-import\.service",
        text,
    )
    assert "--no-block" in text


def test_install_university_writes_hub_enablement_marker():
    # Pack-driven enablement (hub-chrome wave): the hub unit reads
    # /etc/arca/university-enabled as an optional EnvironmentFile and
    # appends its ARCA_UNIVERSITY_ARGS to ExecStart. The installer drops
    # the marker as part of its payload install — re-provisioned/rebuilt
    # appliances land it through the normal installer path, so a plain
    # content-rewriting write is idempotent. The installer must also
    # restart the hub: install-in-guest.sh restarts the hub BEFORE the
    # pack hook runs, so without a restart here a live appliance would
    # keep the destination off until the next hub restart.
    text = INSTALL_SCRIPT.read_text(encoding="utf-8")

    assert "/etc/arca/university-enabled" in text
    assert "ARCA_UNIVERSITY_ARGS=--university-url http://127.0.0.1:8082" in text, (
        "the marker must carry --university-url for the Kolibri loopback "
        "(:8082, pack.yaml's port)"
    )

    # Marker lands before the units step, and the hub is restarted there
    # — but ONLY when the marker content changed (review Important I2):
    # a re-run of this installer on a live appliance must not bounce the
    # hub if the marker is already identical.
    main_body = text.split("main() {", 1)[1]
    assert main_body.index("write_enablement_marker") < main_body.index(
        "install_units"
    )
    install_units_fn = text.split("install_units()", 1)[1].split("\n}", 1)[0]
    assert "systemctl restart compendium-hub.service" in install_units_fn, (
        "re-running the installer on a live appliance must flip the card "
        "on without a manual hub restart"
    )
    marker_fn = text.split("write_enablement_marker()", 1)[1].split("\n}", 1)[0]
    assert "cmp " in marker_fn and "mktemp" in marker_fn, (
        "the marker must be written to a temp and cmp'd against the "
        "existing file so an unchanged marker skips the hub restart"
    )
    assert "hub restart skipped (marker unchanged)" in marker_fn


def test_install_university_verifies_pex_digest():
    # Review Important (Task 4 -> T6): the pex executes at every boot, so
    # the guest re-verifies it against a shipped digest before anything
    # installs from it — the same discipline as the kiwix-tools tarball
    # (KIWIX_X86_SHA256 in install-in-guest.sh).
    text = INSTALL_SCRIPT.read_text(encoding="utf-8")
    bash_syntax_ok(INSTALL_SCRIPT)

    match = re.search(r'^KOLIBRI_PEX_SHA256="([0-9a-f]{64})"', text, re.MULTILINE)
    assert match, "install-university.sh must pin KOLIBRI_PEX_SHA256 (64 hex)"
    assert "sha256sum -c" in text

    # The guest pin must equal the manifest's sha256: pin on the
    # university-kolibri source (the host-side fetch verification).
    manifest = (REPO_ROOT / "manifest.yaml").read_text(encoding="utf-8")
    block = manifest.split("- name: university-kolibri", 1)[1]
    manifest_pin = re.search(
        r"kolibri-0\.19\.5\.pex:\s*([0-9a-f]{64})", block
    )
    assert manifest_pin, (
        "manifest.yaml's university-kolibri source must carry the "
        "sha256: pin for kolibri-0.19.5.pex"
    )
    assert match.group(1) == manifest_pin.group(1), (
        "guest pex pin must equal the manifest's university-kolibri sha256 pin"
    )

    # Verification runs after the payload lands and before the units are
    # installed/started (the pex must never run unverified).
    main_body = text.split("main() {", 1)[1]
    order = [
        main_body.index("install_payload"),
        main_body.index("verify_pex"),
        main_body.index("install_units"),
    ]
    assert order == sorted(order), (
        "main() must run install_payload -> verify_pex -> install_units"
    )


def test_install_university_oidc_wiring_is_the_spike_outcome():
    # Task 6 spike (PASS, wired): the official kolibri-oidc-client-plugin
    # stack + the ARCA claim shim, all pinned and rendered from
    # SITE_DOMAIN. These assertions pin the live-verified shapes.
    text = INSTALL_SCRIPT.read_text(encoding="utf-8")
    bash_syntax_ok(INSTALL_SCRIPT)

    # Wheel pins, equal to the manifest's university-kolibri-oidc* pins.
    manifest = (REPO_ROOT / "manifest.yaml").read_text(encoding="utf-8")
    for const, wheel, source in (
        ("OIDC_PLUGIN_SHA256", "kolibri_oidc_client_plugin", "university-kolibri-oidc"),
        ("OIDC_MOZILLA_SHA256", "mozilla_django_oidc", "university-kolibri-oidc-mozilla"),
        ("OIDC_JOSEPY_SHA256", "josepy", "university-kolibri-oidc-josepy"),
    ):
        pin = re.search(rf'^{const}="([0-9a-f]{{64}})"', text, re.MULTILINE)
        assert pin, f"install-university.sh must pin {const}"
        block = manifest.split(f"- name: {source}", 1)[1]
        manifest_pin = re.search(rf"{wheel}[^\n]*:\s*([0-9a-f]{{64}})", block)
        assert manifest_pin and pin.group(1) == manifest_pin.group(1), (
            f"guest {const} must equal the manifest's {source} sha256 pin"
        )

    # No pip: std-lib zipfile extraction into the plugin dir, and the
    # shim ships image-side next to the installer.
    assert "python3 -m zipfile -e" in text
    shim = UNIVERSITY_IMAGE / "arca_oidc_shim"
    assert (shim / "kolibri_plugin.py").is_file()
    shim_src = (shim / "auth.py").read_text(encoding="utf-8")
    # The spike's root cause, pinned: kanidm sends preferred_username,
    # the official backend reads nickname/username only — the shim
    # subclasses it and falls back.
    assert "preferred_username" in shim_src
    assert "OIDCKolibriAuthenticationBackend" in shim_src

    # options.ini renders every endpoint from SITE_DOMAIN (kanidm's
    # endpoints are not the plugin's assumed PROVIDER_URL relatives).
    fn = text.split("render_options_ini()", 1)[1].split("\n}", 1)[0]
    assert fn.count("@SITE_DOMAIN@") >= 6
    assert "cmp -s" in fn, "options.ini must be cmp-conditional (idempotent)"
    assert "/ui/oauth2" in fn and "/oauth2/token" in fn
    assert "public_key.jwk" in fn

    # The kanidm client is created at install, idempotently, with the
    # spike-pinned posture. The CLI exits 0 on failure — every call
    # asserts on output.
    assert "configure_kanidm_client" in text
    assert "No matching entries" in text
    assert "kanidm_assert_ok" in text
    for sub in (
        "system oauth2 create",
        "system oauth2 add-redirect-url",
        "update-scope-map",
        "warning-insecure-client-disable-pkce",
        "warning-enable-legacy-crypto",
        "disable-consent-prompt",
        "prefer-short-username",
        "show-basic-secret",
    ):
        assert sub in text, f"spike-pinned kanidm config step missing: {sub}"
    # Secret lands in the kolibri.service EnvironmentFile, 0640 kolibri-readable.
    assert 'install -m 0640 -o root -g "${PACK_USER}"' in text
    assert "CLIENT_SECRET=" in text

    # Dark/content-only posture: no site.env or no OIDC payload -> skip.
    cfg = text.split("configure_oidc()", 1)[1].split("\n}", 1)[0]
    assert "site.env" in cfg and "return 0" in cfg
    assert "${UNIVERSITY_DIR}/oidc" in cfg
    # The wiring runs before the units step so the restart starts it federated.
    main_body = text.split("main() {", 1)[1]
    assert main_body.index("configure_oidc") < main_body.index("install_units")

    # The idm_admin session is renewed through the identity pack's pty
    # helper (the CLI password prompt needs a TTY).
    assert "IDENTITY_LOGIN_HELPER" in text
    assert "kanidm-login-pty.py" in text


def test_kolibri_service_unit_carries_oidc_environment():
    unit = KOLIBRI_SERVICE.read_text(encoding="utf-8")
    assert "Environment=PYTHONPATH=/opt/compendium/university/kolibri-plugins" in unit
    assert "Environment=PEX_INHERIT_PATH=prefer" in unit
    assert "Environment=CLIENT_ID=kolibri" in unit
    # Optional secret file: present only when identity is enabled.
    assert "EnvironmentFile=-/etc/arca/kolibri-oidc-env" in unit
    # The spike-pinned service shape is unchanged.
    assert "--port 8082" in unit
    assert "--foreground" in unit


def test_install_identity_installs_the_login_helper_for_other_packs():
    # The university OIDC wiring drives `kanidm` as idm_admin through
    # the identity pack's pty login helper — it must be installed to a
    # permanent path (the staging dir is transient).
    text = INSTALL_IDENTITY_SCRIPT.read_text(encoding="utf-8")
    assert 'install -m 0755 "${pack}/kanidm-login-pty.py"' in text
    assert "IDENTITY_DIR}/kanidm-login-pty.py" in text
    assert "cmp -s" in text


def test_provision_vm_pushes_pack_payloads_via_generic_hook():
    text = PROVISION_VM.read_text(encoding="utf-8")
    bash_syntax_ok(PROVISION_VM)

    # Generic convention: a pack ships when the repo carries
    # image/<pack>/install-<pack>.sh — content packs (a university payload
    # from the pipeline) AND system packs alike (notify has no data/<pack>/
    # at all; the loop keys off the image-side installer, T6 live finding:
    # keying off data/ dirs silently skipped notify). Nothing
    # university-specific in the base provisioner.
    assert re.search(r"^push_pack_payloads\(\)", text, re.MULTILINE)
    assert "install-*.sh" in text
    hook = text.split("push_pack_payloads()", 1)[1].split("\n}", 1)[0]
    # The pipeline payload (data/<pack>/) pushes only when present.
    assert 'if [[ -d "${payload_dir}" ]]' in hook
    # image/vm/install-in-guest.sh is the base installer, not a pack —
    # data/vm/ is the VM disk image and must never be tar-pushed (T6
    # live finding: it filled the guest rootfs).
    assert '[[ "${pack}" == "vm" ]] && continue' in hook
    # The image-side staging is recursive (review finding): pack dirs are
    # no longer flat (the university pack carries arca_oidc_shim/), and a
    # non-recursive scp glob aborts a fresh provision. The staged copy is
    # rebuilt from scratch so removed pack files never linger.
    assert re.search(
        r'scp -r "\$\{SCP_OPTS\[@\]\}" "\$\{SCRIPT_DIR\}/\$\{pack\}"', text
    ), "pack image-side staging must scp -r the pack dir"
    assert "rm -rf" in hook
    # Media trees are named by the pack's own media-sources.txt and are
    # size-gated like the ZIMs (a re-provision must not re-push GiB). The
    # gate compares REGULAR-FILE bytes only: directory apparent sizes
    # drift with creation history, du -sb misfired (T6 live finding).
    assert "media-sources.txt" in text
    size_fn = text.split("remote_file_sizes()", 1)[1].split("\n}", 1)[0]
    assert "find" in size_fn and "-printf" in size_fn
    assert not re.search(r"du -", size_fn)
    hook = text.split("push_pack_payloads()", 1)[1].split("\n}", 1)[0]
    assert 'size="$(find' in hook and "du " not in hook.split("remote_file_sizes()")[0].rsplit("size=", 1)[-1]
    # Sizes stream back and are summed on the host (remote awk quoting
    # through ssh failed open once — T6 live finding).
    assert 'awk "{s+=\\$1}' not in size_fn
    # T6 live-run finding: the list must be mapfile'd into an array —
    # a `while read < file` loop shares stdin with the guest_ssh calls
    # inside it, and the first ssh swallows every remaining line (only
    # the first media tree was pushed).
    hook = text.split("push_pack_payloads()", 1)[1].split("\n}", 1)[0]
    assert "mapfile" in hook
    assert 'done <"${payload_dir}/media-sources.txt"' not in hook

    # The hook runs in the pre-sourced branch only (bare appliances carry
    # no content).
    body = text.split("copy_payload()", 1)[1].split("\n}", 1)[0]
    sourced_branch = body.split("else", 1)[1]
    assert "push_pack_payloads" in sourced_branch


def test_install_in_guest_hook_stays_domain_agnostic():
    text = INSTALL_IN_GUEST.read_text(encoding="utf-8")
    bash_syntax_ok(INSTALL_IN_GUEST)
    # The generic hook runs each staged pack's own installer...
    assert re.search(r"^install_packs\(\)", text, re.MULTILINE)
    assert "install-" in text
    # ...and the base installer learns NOTHING about any specific pack.
    assert "university" not in text.lower()
    assert "kolibri" not in text.lower()


def test_oidc_shim_declares_no_frontend_bundle_hook():
    # T7 LIVE VERIFY: the shim's WebpackBundleHook for a login button
    # 500'd Kolibri's whole auth page (the official wheel ships no built
    # frontend for the bundle id, and the auth render reads the missing
    # build stats file: WebpackError/FileNotFoundError on *_stats.json).
    # The SSO entry stays the documented /oidcauthenticate/ link; the
    # shim must not register any webpack/user-auth hook.
    plugin = (UNIVERSITY_IMAGE / "arca_oidc_shim" / "kolibri_plugin.py").read_text(encoding="utf-8")
    # code lines only — the file's history comment may name what was
    # removed; the assertions are about what the plugin REGISTERS.
    code = "\n".join(
        ln for ln in plugin.splitlines() if not ln.lstrip().startswith("#")
    )
    assert "WebpackBundleHook" not in code
    assert "UserAuthSyncHook" not in code
    assert "openid_login_item" not in code
    # the logout redirect hook (IdP logout on Kolibri logout) stays
    assert "LogoutRedirectHook" in plugin
    assert "EnableOIDCClient" in plugin
