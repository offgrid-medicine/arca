"""Identity pack appliance integration (identity pack, Task 3).

Layer pinned here (grep-level, like tests/test_university.py):

- The Kanidm packaging spike outcome: manifest pin entry (community PPA
  debs, v1.12.2, amd64+arm64), MPL-2.0 allowlist entry.
- ``compendium.siteca``: the per-site CA + Kanidm leaf certificate
  (cryptography only) — CA is a real CA, leaf SAN carries the site domain,
  leaf chains to the CA, key files are 0o600, the CA fingerprint uses the
  colon-hex SHA-256 convention, re-runs never rotate the CA.
- The guest-side shell/systemd artifacts: server.toml.tmpl, the installer
  (preflight, in-guest sha256 verify, dark-pack skip per ruling IN-R2,
  cmp-idempotent marker + conditional hub restart, 0600-root credentials,
  never-echoed secrets, T7 live-verify markers), the kanidm unit (verbatim
  from the pinned deb), and the weekly backup unit/timer (offline
  ``kanidmd database backup``, trap-guaranteed daemon restart, rotation
  TODO recorded).
- The provision path: appliance.yaml site_domain reaches the guest as
  site.env via provision-vm.sh + the ``compendium.packs site-env``
  subcommand; install-in-guest.sh stays domain-agnostic.
"""

import re
import subprocess
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtensionOID

REPO_ROOT = Path(__file__).resolve().parent.parent
IDENTITY_IMAGE = REPO_ROOT / "image" / "identity"
KANIDM_SERVICE = IDENTITY_IMAGE / "kanidmd.service"
BACKUP_SERVICE = IDENTITY_IMAGE / "arca-kanidm-backup.service"
BACKUP_TIMER = IDENTITY_IMAGE / "arca-kanidm-backup.timer"
SERVER_TMPL = IDENTITY_IMAGE / "server.toml.tmpl"
INSTALL_SCRIPT = IDENTITY_IMAGE / "install-identity.sh"
PROVISION_VM = REPO_ROOT / "image" / "provision-vm.sh"
INSTALL_IN_GUEST = REPO_ROOT / "image" / "vm" / "install-in-guest.sh"

PINNED_SHA256 = {
    "kanidmd_1.12.2_amd64.deb": (
        "8aa0c46a405a0fd7f5999c340060784b211d97f09ebbdf069d426fa09ad26eef"
    ),
    "kanidm-cli_1.12.2_amd64.deb": (
        "f718dcc5c7b007986eefacbf266ea6eb28db06d41d98fbf87ce1c551109e3768"
    ),
    "kanidmd_1.12.2_arm64.deb": (
        "f63052ae2bd0f56d6435af650fee889b8b9a3cd14b4e1ae7391f4ff1a08c4dbe"
    ),
    "kanidm-cli_1.12.2_arm64.deb": (
        "fffb694d41cafc461fb79cc8a5b538ba6eeb3ba886d4a1e66bccd68afc93c30c"
    ),
}


def bash_syntax_ok(path: Path) -> None:
    result = subprocess.run(
        ["bash", "-n", str(path)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {path.name} failed: {result.stderr}"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --- Spike record: manifest pin + license allowlist ---------------------------


def test_identity_kanidm_tool_entry_present_with_evidence():
    from compendium.manifest import load_licenses, load_manifest

    licenses = load_licenses(REPO_ROOT / "licenses.yaml")
    assert licenses["mpl-2.0"]["redistribution"] is True

    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    tool = by_name["identity-kanidm"]
    assert tool.payload == "tool"
    assert tool.fetch_method == "http"
    assert tool.license == "mpl-2.0"
    assert tool.update_policy == "pinned"
    assert tool.placeholder is False
    # Both target arches, server + CLI, served from the community PPA.
    assert len(tool.urls) == 4
    for url in tool.urls:
        assert url.startswith("https://kanidm.github.io/kanidm_ppa/"), url
        assert "1.12.2" in url
        assert "#" in url, "each URL carries its staged-name fragment"
    assert "amd64" in tool.urls[0] and "arm64" in tool.urls[2]
    # The sha256 pins the spike recorded from the live fetch.
    assert tool.sha256 == PINNED_SHA256
    note = tool.license_note or ""
    assert "MPL-2.0" in note
    assert "2026-12-07" in note
    assert "community PPA" in note


def test_data_identity_carries_the_pinned_debs():
    # The spike fetched the artifacts through the designated live fetch;
    # they live in the gitignored data/ dir like the Kolibri pex.
    identity_dir = REPO_ROOT / "data" / "identity"
    for name, digest in PINNED_SHA256.items():
        artifact = identity_dir / name
        assert artifact.is_file(), f"spike artifact missing: {artifact}"
        import hashlib

        assert hashlib.sha256(artifact.read_bytes()).hexdigest() == digest, name


# --- compendium.siteca ---------------------------------------------------------


@pytest.fixture
def issued(tmp_path):
    from compendium import siteca

    out_dir = tmp_path / "certs"
    fp = siteca.issue(domain="pilot.arca.internal", out_dir=out_dir)
    return out_dir, fp


def _load_pem_cert(path: Path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def test_siteca_ca_is_a_real_ca_and_self_signed(issued):
    out_dir, _ = issued
    ca = _load_pem_cert(out_dir / "ca.pem")
    basic = ca.extensions.get_extension_for_oid(ExtensionOID.BASIC_CONSTRAINTS)
    assert basic.value.ca is True
    assert ca.issuer == ca.subject
    # ECDSA P-256, signed by its own key.
    assert isinstance(ca.public_key(), ec.EllipticCurvePublicKey)
    ca.public_key().verify(
        ca.signature, ca.tbs_certificate_bytes, ec.ECDSA(ca.signature_hash_algorithm)
    )


def test_siteca_leaf_carries_the_domain_and_chains_to_the_ca(issued):
    out_dir, _ = issued
    ca = _load_pem_cert(out_dir / "ca.pem")
    leaf = _load_pem_cert(out_dir / "chain.pem")
    san = leaf.extensions.get_extension_for_oid(
        ExtensionOID.SUBJECT_ALTERNATIVE_NAME
    )
    assert san.value.get_values_for_type(x509.DNSName) == ["pilot.arca.internal"]
    assert leaf.issuer == ca.subject
    ca.public_key().verify(
        leaf.signature,
        leaf.tbs_certificate_bytes,
        ec.ECDSA(leaf.signature_hash_algorithm),
    )
    # chain.pem is leaf + CA so kanidm serves the full chain.
    chain_certs = x509.load_pem_x509_certificates((out_dir / "chain.pem").read_bytes())
    assert len(chain_certs) == 2
    assert chain_certs[1].subject == ca.subject


def test_siteca_key_files_are_owner_only(issued):
    out_dir, _ = issued
    for name in ("ca-key.pem", "key.pem"):
        mode = (out_dir / name).stat().st_mode & 0o777
        assert mode == 0o600, f"{name} must be 0o600, got {oct(mode)}"


def test_siteca_fingerprint_is_colon_hex_sha256_of_der(issued):
    _, fp = issued
    assert re.fullmatch(r"([0-9a-f]{2}:){31}[0-9a-f]{2}", fp), fp
    out_dir, _ = issued
    der = (out_dir / "ca.pem").read_bytes()
    ca = x509.load_pem_x509_certificate(der)
    digest = hashes.Hash(hashes.SHA256())
    digest.update(ca.public_bytes(serialization.Encoding.DER))
    hexed = digest.finalize().hex()
    expected = ":".join(hexed[i : i + 2] for i in range(0, 64, 2))
    assert fp == expected


def test_siteca_rerun_keeps_the_same_ca(tmp_path):
    from compendium import siteca

    out_dir = tmp_path / "certs"
    first = siteca.issue(domain="pilot.arca.internal", out_dir=out_dir)
    ca_before = (out_dir / "ca.pem").read_bytes()
    second = siteca.issue(domain="pilot.arca.internal", out_dir=out_dir)
    # Idempotent re-run: the CA (and its fingerprint) never rotates —
    # enrolled sites trust it out of band.
    assert (out_dir / "ca.pem").read_bytes() == ca_before
    assert first == second


def test_siteca_partial_ca_state_refuses(tmp_path):
    from compendium import siteca

    out_dir = tmp_path / "certs"
    siteca.issue(domain="pilot.arca.internal", out_dir=out_dir)
    (out_dir / "ca.pem").unlink()
    with pytest.raises(siteca.SiteCAError, match="partial"):
        siteca.issue(domain="pilot.arca.internal", out_dir=out_dir)


def test_siteca_cli_issue_round_trip(tmp_path, capsys):
    from compendium import siteca

    out_dir = tmp_path / "certs"
    rc = siteca.main(
        ["issue", "--domain", "pilot.arca.internal", "--dir", str(out_dir)]
    )
    assert rc == 0
    assert re.fullmatch(r"([0-9a-f]{2}:){31}[0-9a-f]{2}", capsys.readouterr().out.strip())
    assert (out_dir / "ca.pem").is_file()


# --- server.toml.tmpl -----------------------------------------------------------


def test_server_toml_template_carries_domain_ports_and_tls():
    tmpl = read(SERVER_TMPL)
    # Kanidm 1.12.2 config schema (verified against the deb's example).
    assert 'version = "2"' in tmpl
    assert 'domain = "@SITE_DOMAIN@"' in tmpl
    assert 'origin = "https://@SITE_DOMAIN@:8443"' in tmpl
    assert 'bindaddress = "[::]:8443"' in tmpl  # pack.yaml: kanidm-https 8443
    assert 'ldapbindaddress = "0.0.0.0:3636"' in tmpl  # kanidm-ldaps 3636
    assert 'tls_chain = "/etc/kanidmd/chain.pem"' in tmpl
    assert 'tls_key = "/etc/kanidmd/key.pem"' in tmpl
    assert "db_path" in tmpl
    # TLS is mandatory: no plaintext listener knob may appear.
    assert "http.bind" not in tmpl
    # passkeys:false (PASSKEY-LIMITED) has no server-side switch in 1.12.2
    # (spike-verified) — the template must say so honestly rather than
    # carrying a made-up key kanidmd would reject.
    assert "passkeys" in tmpl
    assert "PASSKEY-LIMITED" in tmpl


# --- install-identity.sh ---------------------------------------------------------


def test_install_identity_script_syntax_and_preflight():
    assert INSTALL_SCRIPT.is_file(), "missing image/identity/install-identity.sh"
    bash_syntax_ok(INSTALL_SCRIPT)
    text = read(INSTALL_SCRIPT)
    assert "set -euo pipefail" in text

    # Preflight requires the pack files it installs.
    preflight = text.split("preflight()", 1)[1].split("\n}", 1)[0]
    for f in (
        "kanidmd.service",
        "arca-kanidm-backup.service",
        "arca-kanidm-backup.timer",
        "kanidm-login-pty.py",
        "server.toml.tmpl",
    ):
        assert f in preflight
    # And the pinned debs: staged in the payload or already installed.
    assert "payload" in preflight and "/opt/compendium/identity" in preflight


def test_install_identity_verifies_deb_digests_against_manifest():
    # Pex discipline: the guest re-verifies the pushed debs against the
    # same digests the manifest pins (host-side fetch verification).
    text = read(INSTALL_SCRIPT)
    for name, digest in PINNED_SHA256.items():
        arch = "AMD64" if "amd64" in name else "ARM64"
        pkg = "KANIDMD" if name.startswith("kanidmd") else "KANIDM_CLI"
        match = re.search(
            rf"^{pkg}_DEB_SHA256_{arch}=\"({digest})\"", text, re.MULTILINE
        )
        assert match, f"install-identity.sh must pin {pkg} {arch} = manifest digest"
    assert "sha256sum -c" in text
    # The install arch is the guest's arch, not the host's.
    assert "dpkg --print-architecture" in text


def test_install_identity_skips_dark_and_refuses_empty_domain():
    # Ruling IN-R2: packs land dark until appliance.yaml enables them.
    # provision writes site.env only when site_domain is declared; the
    # installer skips (exit 0) when it is absent and refuses an empty one.
    text = read(INSTALL_SCRIPT)
    assert "site.env" in text
    assert "skipping" in text
    assert "IN-R2" in text
    skip_branch = text.split('if [[ ! -f "${SITE_ENV}" ]]', 1)[1].split("fi", 1)[0]
    assert "exit 0" in skip_branch
    assert 'die "site.env' in text or "SITE_DOMAIN empty" in text


def test_install_identity_renders_server_toml_from_site_domain():
    text = read(INSTALL_SCRIPT)
    assert "server.toml.tmpl" in text
    assert "@SITE_DOMAIN@" in text
    assert "/etc/kanidmd/server.toml" in text
    # In-guest hostname-verified access: site_domain must resolve on the
    # guest itself, not only on LAN clients via deployer DNS.
    hosts_fn = text.split("ensure_hosts_entry()", 1)[1].split("\n}", 1)[0]
    assert "/etc/hosts" in hosts_fn
    assert "127.0.0.1" in hosts_fn


def test_install_identity_uses_siteca_for_the_per_site_ca():
    text = read(INSTALL_SCRIPT)
    assert "compendium.siteca" in text
    assert "issue" in text
    assert "--domain" in text
    # The CA + fingerprint land in the ops payload for the verification
    # ceremony; the CA private key never leaves /etc/arca/kanidm (0o600).
    assert "/etc/arca/kanidm" in text
    assert "ca.pem" in text
    assert "ca.fingerprint" in text
    venv_python = "/opt/compendium/venv/bin/python"
    assert venv_python in text


def test_install_identity_bootstrap_is_the_spike_verified_cli():
    # Subcommand shapes verified against the pinned 1.12.2 binaries during
    # the spike; the recover-account/login/api-token paths were pinned live
    # in Task 6 (first live run).
    text = read(INSTALL_SCRIPT)
    # T6 live pin: 1.12.2 recover-account is ONLINE (admin socket) — the
    # installer must not stop the daemon first.
    assert "systemctl stop kanidmd.service" not in text.split("bootstrap()")[1].split("service-account")[0]
    # T6 live pin: the password is parsed out of the `new_password: "..."`
    # log line, not a bare-token grep.
    assert 'new_password: "([^"]+)"' in text
    # T6 live pin: piped-stdin password delivery fails against the live
    # server (TTY prompt); the bootstrap must use the pack's pty driver.
    assert "kanidm-login-pty.py" in text
    # T6 live pin: service accounts belong to the idm_admin role — admin
    # gets 403 AccessDenied on service-account create (the recovered
    # credential is idm_admin's, and the CLI logs in as idm_admin).
    assert "recover-account idm_admin" in text
    assert "-D idm_admin" in text
    assert not re.search(r"-D admin(?![_a-z])", text)
    assert "service-account create" in text and "svc_arca_people" in text
    # T6 live pin: the CLI exits 0 on "No matching entries" AND on failed
    # mutations — existence checks and token extraction assert on output.
    assert "No matching entries" in text
    # T6 live pin: the token is a dotted JWT; a segment-only regex once
    # stored a truncated token (every API call 401'd).
    assert r"[A-Za-z0-9_-]+\.[A-Za-z0-9._-]+" in text
    assert "service-account api-token generate" in text
    assert "-w svc_arca_people" in text or "svc_arca_people arca-people" in text


def test_install_identity_credentials_are_root_only_and_never_echoed():
    # The admin password and the service-account token are written to
    # root-only credential files and never echoed/logged/printed.
    text = read(INSTALL_SCRIPT)
    assert 'ADMIN_CRED="/etc/arca/kanidm-admin"' in text
    assert 'TOKEN_CRED="/etc/arca/kanidm-service-account"' in text
    for var in ("${token}", "${pw}", "${password}"):
        for line in text.splitlines():
            if var in line:
                stripped = line.strip()
                assert stripped.startswith(("printf", "[[ -n", "install ", "local ")), (
                    line
                )
    assert re.search(
        r'install -m 0600 -o root -g root /dev/null "\$\{ADMIN_CRED\}"', text
    )
    assert re.search(
        r'install -m 0600 -o root -g root /dev/null "\$\{TOKEN_CRED\}"', text
    )
    # The credential directory is created before the files (T6 finding).
    assert "install -d" in text
    # Neither unit may mention the token or password.
    for unit in (KANIDM_SERVICE, BACKUP_SERVICE, BACKUP_TIMER):
        unit_text = read(unit).lower()
        assert "token" not in unit_text
        assert "password" not in unit_text


def test_install_identity_writes_hub_enablement_marker():
    # Same contract as the university marker: the hub unit reads
    # /etc/arca/identity-enabled as an optional EnvironmentFile; content is
    # cmp-idempotent and the hub restart is conditional on change.
    text = read(INSTALL_SCRIPT)
    assert "/etc/arca/identity-enabled" in text
    assert "ARCA_IDENTITY_ARGS=--people-url http://127.0.0.1:8084" in text

    main_body = text.split("main() {", 1)[1]
    assert main_body.index("write_enablement_marker") < main_body.index("install_units")
    install_units_fn = text.split("install_units()", 1)[1].split("\n}", 1)[0]
    assert "systemctl restart compendium-hub.service" in install_units_fn
    marker_fn = text.split("write_enablement_marker()", 1)[1].split("\n}", 1)[0]
    assert "cmp " in marker_fn and "mktemp" in marker_fn
    assert "hub restart skipped (marker unchanged)" in marker_fn


def test_install_identity_enables_kanidm_and_backup_timer():
    text = read(INSTALL_SCRIPT)
    assert "daemon-reload" in text
    assert re.search(
        r"systemctl enable[^\n]*kanidmd\.service[^\n]*arca-kanidm-backup\.timer",
        text,
    )
    # The hub restart is conditional; kanidm restarts only when its
    # config/certs changed (re-provision must not bounce a live IdP).
    assert "KANIDM_NEEDS_RESTART" in text or "restart_units" in text


# --- systemd units -----------------------------------------------------------------


def test_kanidmd_service_is_the_pinned_debs_unit():
    unit = read(KANIDM_SERVICE)
    assert KANIDM_SERVICE.is_file(), "missing image/identity/kanidmd.service"
    # The pinned deb ships a hardened unit; the appliance runs that unit
    # verbatim (provenance header in the file), installed under the SAME
    # name so it overrides the deb's — one unit name from deb install
    # onward, not hand-rolled on a second name.
    assert "kanidmd 1.12.2 deb" in unit
    assert "overrides the deb's unit" in unit
    assert "ExecStart=/usr/bin/kanidmd server" in unit
    assert "DynamicUser=yes" in unit
    assert "Group=kanidmd" in unit
    assert "StateDirectory=kanidmd" in unit
    assert "NoNewPrivileges=true" in unit
    assert "WantedBy=multi-user.target" in unit


def test_backup_unit_runs_offline_backup_with_guaranteed_restart():
    unit = read(BACKUP_SERVICE)
    assert BACKUP_SERVICE.is_file(), "missing arca-kanidm-backup.service"
    assert "Type=oneshot" in unit
    # kanidmd database backup is OFFLINE (spike-verified): the unit stops
    # the daemon first and the trap restarts it even when the backup
    # fails — a failed backup must never leave the site without its IdP.
    assert "systemctl stop kanidmd.service" in unit
    assert "database backup /var/backups/kanidm" in unit
    assert 'trap "systemctl start kanidmd.service" EXIT' in unit
    # Rotation is an honest placeholder, recorded where the operator looks.
    assert "TODO" in unit and "rotation" in unit.lower()


def test_backup_timer_is_weekly_and_persistent():
    unit = read(BACKUP_TIMER)
    assert BACKUP_TIMER.is_file(), "missing arca-kanidm-backup.timer"
    assert "OnCalendar=weekly" in unit
    # Offline appliances must catch up a missed weekly run on boot.
    assert "Persistent=true" in unit
    assert "arca-kanidm-backup.service" in unit
    assert "WantedBy=timers.target" in unit


# --- provision path: site_domain reaches the guest ---------------------------------


def test_provision_vm_pushes_site_env_when_domain_declared():
    text = read(PROVISION_VM)
    bash_syntax_ok(PROVISION_VM)
    hook = text.split("push_site_config()", 1)[1].split("\n}", 1)[0]
    assert "compendium.packs site-env" in hook
    assert "site.env" in hook
    assert "appliance.yaml" in hook
    # Only when a domain is declared: no site.env -> the identity
    # installer skips (dark pack, ruling IN-R2).
    assert "rm -f" in hook
    body = text.split("copy_payload()", 1)[1].split("\n}", 1)[0]
    assert "push_site_config" in body


def test_install_in_guest_hook_stays_domain_agnostic_for_identity():
    text = read(INSTALL_IN_GUEST)
    bash_syntax_ok(INSTALL_IN_GUEST)
    assert re.search(r"^install_packs\(\)", text, re.MULTILINE)
    assert "identity" not in text.lower()
    assert "kanidm" not in text.lower()


# --- packs site-env subcommand -------------------------------------------------------


def test_packs_site_env_prints_shell_safe_lines(tmp_path, capsys):
    from compendium import packs

    appliance = tmp_path / "appliance.yaml"
    appliance.write_text(
        "packs: [identity]\n"
        "ram_gb: 4\nstorage_gb: 40\nshape: full\n"
        "site_domain: pilot.arca.internal\npasskeys: false\n"
    )
    (tmp_path / "packs").mkdir()
    rc = packs.main(["site-env", str(appliance), str(tmp_path / "packs")])
    assert rc == 0
    assert capsys.readouterr().out.splitlines() == [
        "SITE_DOMAIN=pilot.arca.internal",
        "PASSKEYS=false",
    ]


def test_packs_site_env_silent_without_domain(tmp_path, capsys):
    from compendium import packs

    appliance = tmp_path / "appliance.yaml"
    appliance.write_text(
        "packs: [university]\nram_gb: 4\nstorage_gb: 40\nshape: full\n"
    )
    (tmp_path / "packs").mkdir()
    rc = packs.main(["site-env", str(appliance), str(tmp_path / "packs")])
    assert rc == 0
    assert capsys.readouterr().out == ""


def test_packs_site_env_refuses_unvalidated_domain(tmp_path, capsys):
    # The staged site.env is SOURCED AS ROOT in the guest: site-env must
    # run the same validator as `validate` and refuse (exit 1, no output
    # lines) anything that would be shell metacharacters or junk.
    from compendium import packs

    appliance = tmp_path / "appliance.yaml"
    appliance.write_text(
        "packs: [identity]\n"
        "ram_gb: 4\nstorage_gb: 40\nshape: full\n"
        "site_domain: x;id\n"
    )
    (tmp_path / "packs").mkdir()
    rc = packs.main(["site-env", str(appliance), str(tmp_path / "packs")])
    assert rc == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "refusal:" in captured.err


# --- Fix round 1: shell-execution + unit-name consistency ----------------------


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_verify_debs_executes_lookup_for_both_debs(arch):
    # Review Critical 1 (bash uppercasing kept the hyphen in KANIDM-CLI,
    # matching no deb_digest case arm) was invisible to grep-level tests.
    # Execute the real verify_debs lookup in a bash subshell for both
    # arches, capturing the sha256sum -c check lines, and assert each
    # digest+path pair matches the manifest pin.
    script = read(INSTALL_SCRIPT)
    body = script.replace('main "$@"', ":")
    harness = (
        body
        + f"""
log() {{ :; }}
die() {{ echo "DIE: $*" >&2; exit 1; }}
CAPTURED="$(mktemp)"
sha256sum() {{ cat >> "${{CAPTURED}}"; }}
GUEST_ARCH="{arch}"
verify_debs
cat "${{CAPTURED}}"
"""
    )
    result = subprocess.run(
        ["bash", "-c", harness], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    expected = {
        (
            f"{PINNED_SHA256[f'kanidmd_1.12.2_{arch}.deb']}  "
            f"/opt/compendium/identity/kanidmd_1.12.2_{arch}.deb"
        ),
        (
            f"{PINNED_SHA256[f'kanidm-cli_1.12.2_{arch}.deb']}  "
            f"/opt/compendium/identity/kanidm-cli_1.12.2_{arch}.deb"
        ),
    }
    assert set(result.stdout.splitlines()) == expected, result.stdout


def test_backup_unit_targets_the_same_unit_as_the_daemon():
    # Review Critical 3: the trap must restart the SAME unit the backup
    # stopped, and that unit must be the live daemon the pack ships.
    backup = read(BACKUP_SERVICE)
    stop = re.search(r"systemctl stop (\S+)", backup).group(1)
    start = re.search(r'trap "systemctl start (\S+)" EXIT', backup).group(1)
    assert stop == start == KANIDM_SERVICE.name, (
        f"backup unit stop/start ({stop}/{start}) must equal the daemon "
        f"unit ({KANIDM_SERVICE.name})"
    )
    text = read(INSTALL_SCRIPT)
    assert "systemctl enable kanidmd.service" in text
    assert "systemctl restart kanidmd.service" in text


# --- kanidm-login-pty.py unit tests (review finding) ----------------------
#
# The pty driver ships as a guest-side script (a hyphenated filename, not
# an importable package), so the tests load it by file location. std-lib
# only, offline: importing the module has no side effects (the driver
# runs only under the __main__ guard).


def _load_pty_helper():
    import importlib.util

    path = IDENTITY_IMAGE / "kanidm-login-pty.py"
    spec = importlib.util.spec_from_file_location("kanidm_login_pty", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def pty_helper():
    return _load_pty_helper()


def test_pty_helper_read_password_accepts_the_installer_format(tmp_path, pty_helper):
    # The installer's credential file is a single "password: <value>" line.
    cred = tmp_path / "cred"
    cred.write_text("password: sekret123\n")
    assert pty_helper.read_password(str(cred)) == "sekret123"


def test_pty_helper_read_password_accepts_a_bare_line(tmp_path, pty_helper):
    cred = tmp_path / "cred"
    cred.write_text("sekret123\n")
    assert pty_helper.read_password(str(cred)) == "sekret123"


def test_pty_helper_prompt_ends_matches_both_draw_shapes(pty_helper):
    # dialoguer's first draw ends with ":"; the echo-off redraw ends with
    # the "[hidden]" tag. Both mean a password prompt is on screen.
    assert pty_helper.prompt_ends("Enter password: ")
    assert pty_helper.prompt_ends("Enter password:")
    assert pty_helper.prompt_ends("Enter password: [hidden]")
    assert pty_helper.prompt_ends("\r\nEnter password: [hidden]")


def test_pty_helper_prompt_ends_strips_cursor_escape_sequences(pty_helper):
    # The prompt library wraps redraws in cursor-show/hide escapes; the
    # escapes trail the prompt text without a newline.
    assert pty_helper.prompt_ends("Enter password: \x1b[?25l")
    assert pty_helper.prompt_ends("Enter password: \x1b[?25h")
    assert pty_helper.prompt_ends("Enter password: [hidden]\x1b[?25h")


def test_pty_helper_prompt_ends_rejects_completed_output(pty_helper):
    # Anything after the prompt line (results, newlines of output) must
    # NOT read as a prompt — the driver answers the first draw only once
    # output has gone quiet.
    assert not pty_helper.prompt_ends("GOT:OK")
    assert not pty_helper.prompt_ends("Enter password: \r\nGOT:OK")
    assert not pty_helper.prompt_ends("")
    assert not pty_helper.prompt_ends("Login Success for admin@example.com")


# --- Task 7: the arca-people admin surface (unit + bootstrap) -------------

PEOPLE_SERVICE_TMPL = IDENTITY_IMAGE / "arca-people.service.tmpl"


def test_arca_people_unit_is_the_people_service_on_8084():
    # The people unit renders from a template (the installer substitutes
    # @SITE_DOMAIN@ into both the kanidm URL and the OIDC redirect) and
    # pins the pack port: 8084, never 8083 (Kolibri's ZIP_CONTENT_PORT).
    unit = read(PEOPLE_SERVICE_TMPL)
    assert "--site-domain @SITE_DOMAIN@" in unit
    assert "8084" in unit
    # Never Kolibri's ZIP_CONTENT_PORT on the actual command line (the
    # comment above may name it; the ExecStart must not).
    assert "8083" not in next(
        line for line in unit.splitlines() if line.startswith("ExecStart=")
    )
    # The OIDC secret arrives as a REQUIRED EnvironmentFile: a missing
    # file must fail loudly at unit start, not half-boot.
    assert "EnvironmentFile=/etc/arca/people-oidc-env" in unit
    assert "EnvironmentFile=-/etc/arca/people-oidc-env" not in unit
    # Ordered after kanidm; bounded root (the service reads root-only
    # credential files by design).
    assert "After=network.target kanidmd.service" in unit
    assert "NoNewPrivileges=true" in unit


def test_install_identity_bootstraps_the_people_admin_surface():
    # Task 7 live-verified CLI shapes (kanidm 1.12.2 on the preview VM):
    # the first admin person, the admins group + membership, and the
    # arca-people OAuth2 client. All existence checks assert on output
    # ("No matching entries"), never on rc (the T6 pin).
    text = read(INSTALL_SCRIPT)
    assert 'PEOPLE_ADMIN_CRED="/etc/arca/people-admin"' in text
    assert 'PEOPLE_OIDC_ENV="/etc/arca/people-oidc-env"' in text
    # The whoami freshness check must not mistake the expired-session
    # PANIC for a live session: rc 0 AND the name is required (the panic
    # text contains "idm_admin" — Task 7 live pin).
    assert 'whoami 2>&1)" && rc=0 || rc=$?' in text
    assert 'grep -q "idm_admin@"' in text
    # First admin person; recover-account is the CLI's only non-interactive
    # password setter (person credential update is a menu TUI) and is an
    # ONLINE op for any account (the T6 idm_admin pin generalizes — the
    # same `new_password:` parser is reused). Person/service-account
    # existence probes print "No matching entries"; the group probe
    # prints "No matching group '<name>'" (both pinned live in T7).
    assert "person create arca_admin" in text
    assert "recover-account arca_admin" in text
    assert "username: arca_admin" in text
    # The admins group require_admin gates on; membership is conditional
    # on list-members because add-members on an existing member is an
    # ERROR in 1.12.2 (Task 7 live pin).
    assert "group create admins" in text
    assert "group list-members admins" in text
    assert "group add-members admins arca_admin" in text
    assert 'grep -qE "No matching (entries|group)"' in text
    # The service account's v1 API grants (T7 LIVE VERIFY: a bare service
    # account sees nothing — /v1/person -> [], /v1/group/x -> null).
    assert "idm_people_admins" in text
    assert "idm_group_admins" in text
    assert 'group add-members "${grp}"' in text
    assert "svc_arca_people granted" in text
    # The arca-people OAuth2 client: origin + redirect on the pack port,
    # the service's own scope (openid profile), no consent prompt on the
    # LAN appliance, short usernames so preferred_username == the kanidm
    # name (the claim require_admin's person_in_group looks up).
    assert 'system oauth2 create arca-people' in text
    assert '"http://${SITE_DOMAIN}:8084"' in text
    assert '"http://${SITE_DOMAIN}:8084/auth/callback"' in text
    assert (
        "system oauth2 update-scope-map arca-people idm_all_persons openid profile"
        in text
    )
    assert "system oauth2 disable-consent-prompt arca-people" in text
    assert "system oauth2 prefer-short-username arca-people" in text
    # Posture deltas vs the kolibri client, pinned as ABSENCE: arca-people
    # DOES PKCE (authlib) and accepts kanidm's default ES256 — this script
    # must never carry the kolibri client's pkce/legacy-crypto relaxations.
    assert "warning-insecure-client-disable-pkce" not in text
    assert "warning-enable-legacy-crypto" not in text
    # The client secret lands in the root-only env file the unit reads;
    # cmp-idempotent like the other rendered files.
    assert "ARCA_PEOPLE_OIDC_SECRET=" in text
    assert re.search(
        r'install -m 0600 -o root -g root "\$\{tmp\}" "\$\{PEOPLE_OIDC_ENV\}"',
        text,
    )
    assert 'cmp -s "${tmp}" "${PEOPLE_OIDC_ENV}"' in text


def test_install_identity_installs_and_enables_the_people_unit():
    text = read(INSTALL_SCRIPT)
    # bootstrap_people runs before install_units (the unit start needs the
    # secret env file); both are in main's flow.
    main_body = text.split("main() {", 1)[1]
    assert main_body.index("bootstrap_people") < main_body.index("install_units")
    assert "arca-people.service.tmpl" in text
    # Rendered (template -> /etc/systemd/system), enabled, and restarted
    # only when the rendered content changed — an unchanged re-run starts
    # the service but never bounces it.
    install_units_fn = text.split("install_units()", 1)[1].split("\n}\n", 1)[0]
    assert "arca-people.service" in install_units_fn
    assert "PEOPLE_UNIT_CHANGED" in install_units_fn
    assert "systemctl enable" in install_units_fn
    assert re.search(
        r"systemctl enable[^\n]*arca-kanidm-backup\.timer", install_units_fn
    )
