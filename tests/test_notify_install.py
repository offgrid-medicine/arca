"""Notify pack appliance integration (notify pack, Task 5).

Layer pinned here (grep/syntax level, like tests/test_identity_install.py
and tests/test_university.py):

- The guest-side shell/systemd artifacts in ``image/notify/``: the
  installer (apt opensmtpd, config + pipe + units, idempotent,
  cmp-conditional restarts, works WITHOUT the identity pack), the two
  systemd units (arca-notify on 8085, the arca-notify-smtp dispatcher),
  the OpenSMTPD config template (port 25 LAN listen matching Kolibri's
  0.0.0.0 bind, 587 localhost-only submission, arca_mda pipe action,
  relay commented out behind a deployer-gate comment), and the MDA pipe
  wrapper (drops privileges to the compendium user before touching the
  queue).
- The offline posture: opensmtpd comes from Debian 12 main via apt with
  the same network-at-provision discipline as the base installer, and the
  appliance image build must cache the deb before never-connected
  deployments (the note is pinned here so it cannot be dropped).
"""

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NOTIFY_IMAGE = REPO_ROOT / "image" / "notify"
INSTALL_SCRIPT = NOTIFY_IMAGE / "install-notify.sh"
NOTIFY_UNIT = NOTIFY_IMAGE / "arca-notify.service"
SMTP_UNIT = NOTIFY_IMAGE / "arca-notify-smtp.service"
SMTP_TMPL = NOTIFY_IMAGE / "smtpd.conf.tmpl"
MDA_WRAPPER = NOTIFY_IMAGE / "arca-notify-mda"
PACK_YAML = REPO_ROOT / "packs" / "notify" / "pack.yaml"


def bash_syntax_ok(path: Path) -> None:
    result = subprocess.run(
        ["bash", "-n", str(path)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, f"bash -n {path.name} failed: {result.stderr}"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --- Files exist + shell syntax ----------------------------------------------


def test_notify_image_files_present():
    for path in (INSTALL_SCRIPT, NOTIFY_UNIT, SMTP_UNIT, SMTP_TMPL,
                 MDA_WRAPPER):
        assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}"


def test_install_script_and_wrapper_are_valid_bash():
    bash_syntax_ok(INSTALL_SCRIPT)
    bash_syntax_ok(MDA_WRAPPER)


# --- install-notify.sh --------------------------------------------------------


def test_installer_preflights_its_pack_files():
    script = read(INSTALL_SCRIPT)
    for name in ("smtpd.conf.tmpl", "arca-notify.service",
                 "arca-notify-smtp.service", "arca-notify-mda"):
        assert name in script, f"installer never installs {name}"


def test_installer_uses_apt_for_opensmtpd_with_offline_note():
    script = read(INSTALL_SCRIPT)
    assert re.search(r"apt-get install .*opensmtpd", script), (
        "installer must apt-install opensmtpd (Debian 12 main)"
    )
    # The offline posture is a standing obligation: never-connected
    # appliance builds must not need the network for this package.
    assert "image build" in script and "cache" in script, (
        "installer must record that the appliance image build caches the "
        "opensmtpd deb for offline deployments"
    )


def test_installer_does_not_require_identity():
    """Notify works without identity (free-form + MDA are the whole point
    of the marker-free install): no identity marker is consulted, and
    unlike identity's installer there is no early exit for a missing
    site config — notify always fully installs."""
    script = read(INSTALL_SCRIPT)
    assert "identity-enabled" not in script
    assert not re.search(r"^\s*exit 0\s*$", script, re.MULTILINE), (
        "notify must never exit early: it installs fully with or without "
        "identity / a site domain"
    )


def test_installer_is_idempotent_with_cmp_conditional_restarts():
    script = read(INSTALL_SCRIPT)
    assert "cmp -s" in script, "unchanged configs must be detected with cmp"
    assert "systemctl restart" in script
    assert "systemctl enable" in script
    assert "daemon-reload" in script


def test_installer_creates_the_queue_dir_owned_by_the_service_user():
    script = read(INSTALL_SCRIPT)
    assert "/var/lib/arca-notify" in script
    assert "compendium" in script


def test_installer_creates_the_mda_parent_dir():
    # T6 live finding: /usr/local/libexec does not exist on a minimal
    # Debian 12 rootfs — the installer must create it before installing
    # the pipe into it.
    script = read(INSTALL_SCRIPT)
    fn = script.split("install_mda_pipe()", 1)[1].split("\n}", 1)[0]
    assert 'install -d -m 0755 "$(dirname "${MDA_PIPE}")"' in fn


def test_installer_renders_notify_config_with_local_domains():
    script = read(INSTALL_SCRIPT)
    assert "notify.toml" in script
    assert "local_domains" in script
    assert "wan_relay" in script


def test_installer_seeds_local_domains_with_the_site_domain_only():
    """Important B: local_domains is seeded with the site domain ONLY —
    the appliance hostname/localhost are deliberately excluded (they
    resolve to the appliance itself and the MTA would self-deliver into
    its own port 25 forever). The rendered config warns deployers to
    add ONLY domains served by other LAN hosts, and to remove the site
    domain itself if it resolves to the appliance on their LAN."""
    script = read(INSTALL_SCRIPT)
    assert "SITE_DOMAIN" in script
    assert "hostname -s" not in script
    assert '"localhost"' not in script
    assert '"local"' not in script
    assert "hosts NO mailboxes" in script
    assert "ONLY domains served by OTHER" in script
    assert "REMOVE it from this" in script


# --- systemd units ------------------------------------------------------------


def test_arca_notify_unit_binds_8085_never_8083():
    """Global Constraints: arca-notify is 8085; 8083 is Kolibri's
    ZIP_CONTENT_PORT — the unit binds 8085 and documents the constraint
    where the operator can see it."""
    unit = read(NOTIFY_UNIT)
    assert "compendium.notify" in unit
    assert re.search(r"--port 8085|8085", unit)
    assert "ZIP_CONTENT_PORT" in unit
    assert "User=compendium" in unit


def test_smtp_dispatcher_unit_runs_the_dispatch_loop():
    unit = read(SMTP_UNIT)
    assert "--dispatch" in unit
    assert "User=compendium" in unit


# --- smtpd.conf.tmpl -----------------------------------------------------------


def test_smtpd_conf_installs_to_the_path_debian_smtpd_reads():
    # T6 live finding: Debian's smtpd reads ONLY /etc/smtpd.conf — the
    # pack first rendered to /etc/smtpd/smtpd.conf, which the daemon
    # silently ignored (loopback-only listeners, no 587, MDA pipe never
    # fired).
    script = read(INSTALL_SCRIPT)
    assert 'SMTPD_CONFIG="/etc/smtpd.conf"' in script
    assert 'install -d -m 0755 /etc/smtpd' not in script


def test_smtpd_conf_listens_25_lan_and_587_localhost_only():
    conf = read(SMTP_TMPL)
    assert re.search(r"listen on .* port 25", conf)
    assert re.search(r"listen on (127\.0\.0\.1|localhost) port 587", conf)
    # submission is localhost-bound: LAN clients must never reach 587
    lan_587 = re.search(r"listen on (0\.0\.0\.0|\*) port 587", conf)
    assert not lan_587, "587 must stay localhost-only"


def test_smtpd_conf_pipes_to_the_mda():
    conf = read(SMTP_TMPL)
    assert 'mda "/usr/local/libexec/arca-notify-mda"' in conf
    assert "arca_mda" in conf


def test_smtpd_conf_relay_is_commented_out_with_deployer_gate():
    conf = read(SMTP_TMPL)
    relay_directives = [ln for ln in conf.splitlines()
                        if re.match(r'^\s*#?\s*(action|match)\b', ln)
                        and re.search(r'\baction\s+"relay"', ln)]
    assert relay_directives, "expected a relay match the deployer can enable"
    for line in relay_directives:
        assert line.lstrip().startswith("#"), (
            f"relay must be commented out by default (deployer-gated): {line}"
        )
    assert re.search(r"[Dd]EPLOYER [Gg]ATE", conf)


def test_smtpd_conf_dispatch_path_consistency():
    """Ruling IN-R4 (Task 7 live-verified amendment): the pipe match is
    scoped to port-25 LAN ingress by LISTENER plus the `from local`
    loop-breaker — the original `match tag LAN` formulation proved
    unreliable across source classes on the preview VM (a tagged session
    from the slirp gateway source was not steered to the pipe, silently
    relaying LAN mail instead of queueing it). 587 has a REAL delivery
    action; the relay block sits above the local delivery match (first
    match wins) and is reachable once uncommented."""
    conf = read(SMTP_TMPL)
    # (a) the port-25 listener is LAN-facing; the pipe match covers
    #     everything that is NOT the appliance itself
    assert re.search(r"listen on 0\.0\.0\.0 port 25\b", conf)
    assert re.search(
        r'^match from any for any action "arca_mda"', conf, re.MULTILINE
    )
    # the MDA action expands EVERY recipient to the compendium user via
    # the aliases catch-all (T7 live verify: a plain mda validates the
    # recipient against getpwnam and 550s arbitrary EMR addresses)
    assert "table arca_mda_users file:/etc/arca/mda-users.txt" in conf
    assert (
        'action "arca_mda" mda "/usr/local/libexec/arca-notify-mda" '
        "virtual <arca_mda_users>" in conf
    )
    # loop breaker: self-deliveries (local domains resolving to the
    # appliance, e.g. user@localhost) deliver instead of re-entering the
    # MDA, and the rule sits above the pipe match (first match wins)
    local_idx = next(i for i, ln in enumerate(conf.splitlines())
                     if re.match(r"^match from local\b", ln)
                     and 'action "deliver"' in ln)
    pipe_idx = next(i for i, ln in enumerate(conf.splitlines())
                    if re.match(r'^match from any for any action "arca_mda"',
                                ln))
    assert local_idx < pipe_idx
    # (b) 587 traffic gets a real delivery action — spelled `relay` in
    # OpenSMTPD 6.8: `smtp` is not a valid action method and `pipe` was
    # renamed `mda` (T6 live finding: the 6.8 parser rejected both, and
    # no test had ever fed the rendered config to a real smtpd).
    assert re.search(r'action "deliver" relay', conf)
    assert 'mda "/usr/local/libexec/arca-notify-mda"' in conf
    deliver_matches = [ln for ln in conf.splitlines()
                       if re.match(r"^match\b", ln)
                       and 'action "deliver"' in ln]
    assert deliver_matches, "587 submissions need a delivery match"
    # (c) ordering, first match wins: the relay block sits ABOVE the
    #     `from local` deliver rule (all 587 traffic is `from local`, so
    #     a relay below it would be shadowed for every dispatcher
    #     submission); the loop-breaker sits ABOVE the pipe match
    #     (self-deliveries arrive back on the port-25 listener, so a
    #     later pipe match would re-enqueue them forever); the
    #     catch-all is last. The suggested relay match is `from local`
    #     scoped so enabled relaying can never bypass the queue for LAN
    #     ingress. Both relay lines stay commented until enabled.
    lines = conf.splitlines()
    relay_matches = [i for i, ln in enumerate(lines)
                     if re.match(r"^\s*#", ln)
                     and re.match(r"^\s*#\s*match\b", ln)
                     and 'action "relay"' in ln]
    assert relay_matches
    relay_line = lines[relay_matches[0]]
    assert relay_line.lstrip().startswith("#")
    assert re.match(r"^#\s*match from local\b", relay_line), (
        "the relay match must be `from local` scoped: LAN ingress must "
        "never bypass the queue + WAN gate"
    )
    local_idx = next(i for i, ln in enumerate(lines)
                     if re.match(r"^match from local\b", ln)
                     and 'action "deliver"' in ln)
    pipe_idx = next(i for i, ln in enumerate(lines)
                    if re.match(r'^match from any for any action "arca_mda"',
                                ln))
    deliver_idx = next(i for i, ln in enumerate(lines)
                       if re.match(r"^match from any for any action "
                                   r'"deliver"', ln))
    assert relay_matches[0] < local_idx < pipe_idx < deliver_idx


def test_smtpd_conf_documents_the_trusted_lan_posture():
    conf = read(SMTP_TMPL)
    assert "LAN" in conf
    assert "0.0.0.0" in conf  # matches Kolibri's LISTEN_ADDRESS bind


def test_smtpd_conf_is_about_15_lines_of_config():
    conf_lines = [ln for ln in read(SMTP_TMPL).splitlines()
                  if ln.strip() and not ln.strip().startswith("#")]
    assert len(conf_lines) <= 18, (
        f"smtpd.conf should stay tiny (~15 lines), has {len(conf_lines)}"
    )


# --- MDA wrapper ----------------------------------------------------------------


def test_mda_wrapper_runs_the_pipe_without_dropping_privileges():
    # T7 LIVE VERIFY: smtpd drops to the delivery user itself (the
    # arca_mda action's `virtual <arca_mda_users>` expansion resolves
    # every recipient to compendium), so the wrapper must NOT shell out
    # to a privilege dropper — the original `runuser -u compendium`
    # wrapper died on Debian 12, whose util-linux ships no runuser
    # (`exec: runuser: not found`), and the pipe never ran.
    wrapper = read(MDA_WRAPPER)
    exec_lines = [ln.strip() for ln in wrapper.splitlines()
                  if ln.strip().startswith("exec ")]
    assert exec_lines
    for ln in exec_lines:
        assert "runuser" not in ln, ln
    assert "compendium.notify.mda" in wrapper
    assert "exec /opt/compendium/venv/bin/python -m compendium.notify.mda" \
        in wrapper


# --- pack.yaml ports stay consistent --------------------------------------------


def test_pack_yaml_ports_unchanged():
    yaml_text = read(PACK_YAML)
    assert "arca-notify: 8085" in yaml_text
    assert "smtp: 25" in yaml_text
    assert "submission: 587" in yaml_text
    assert "8083" not in yaml_text


def test_install_notify_writes_the_mda_userbase_table():
    # T7 LIVE VERIFY: the pipe's `virtual <arca_mda_users>` expansion
    # needs /etc/arca/mda-users.txt (the aliases `@` catch-all mapping
    # every recipient to compendium); the installer generates it
    # cmp-idempotently beside smtpd.conf.
    text = read(INSTALL_SCRIPT)
    assert "mda-users.txt" in text
    assert "printf '@\\tcompendium\\n'" in text
    assert 'cmp -s "${tmp_users}" "${mda_users}"' in text
