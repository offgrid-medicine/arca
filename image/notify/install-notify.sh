#!/usr/bin/env bash
# Guest-side installer for the notify pack. Run as root by the base
# guest installer's generic pack hook (image/vm/install-in-guest.sh)
# with the staged pack dir as argument:
#
#   <pack-dir>/smtpd.conf.tmpl          (rendered to /etc/smtpd.conf (Debian smtpd reads only this path — T6 live finding: a copy under /etc/smtpd/ was silently ignored))
#   <pack-dir>/arca-notify.service      (the send() API on 8085)
#   <pack-dir>/arca-notify-smtp.service (the dispatch-queue consumer loop)
#   <pack-dir>/arca-notify-mda          (the OpenSMTPD pipe wrapper)
#   <pack-dir>/../site.env              (optional: appliance.yaml
#                                        site_domain staged by
#                                        provision-vm.sh when declared)
#
# Notify is NOT gated on the identity pack or a site domain (unlike
# identity's installer): free-form addressing and the MDA ingress work
# with identity absent, so this installer always fully installs. The
# WAN gate's local_domains are seeded with the site domain when one is
# declared (via the optional site.env staged by provision-vm.sh) — and
# deliberately NOT the appliance hostname or localhost, which resolve to
# the appliance itself and would self-deliver forever; see the rendered
# notify.toml for the deployer-facing warning. Anything else is
# external and rejected until the deployer enables relay.
#
# Idempotent: re-runs keep a deployer-edited notify.toml (cmp), refresh
# smtpd.conf only when it differs (cmp), and restart the services only
# when a unit/config actually changed.
#
# OFFLINE NOTE (standing obligation for the appliance image build):
# opensmtpd is a Debian 12 main package, installed with the same
# network-at-provision discipline as the base installer's
# install_packages. The appliance image build must cache the opensmtpd
# deb (payload + sha256 pin, the kanidm pattern in install-identity.sh)
# before a never-connected deployment ships, and this function must then
# switch to installing the cached artifact. Until that cache exists,
# apt at provision time is the honest posture.

set -euo pipefail

QUEUE_DIR="/var/lib/arca-notify"
NOTIFY_CONFIG="/etc/arca/notify.toml"
SMTPD_CONFIG="/etc/smtpd.conf"
MDA_PIPE="/usr/local/libexec/arca-notify-mda"

# Set when a unit/config file changed and the notify services must
# restart; an unchanged re-run leaves the live services alone.
NOTIFY_NEEDS_RESTART=0
# Set when smtpd.conf changed and OpenSMTPD must restart.
SMTPD_NEEDS_RESTART=0

log() {
    echo "[install-notify] $*"
}

die() {
    echo "[install-notify] ERROR: $*" >&2
    exit 1
}

preflight() {
    [[ "${EUID}" -eq 0 ]] || die "must run as root (install-in-guest.sh runs under sudo)"
    local pack="$1"
    local missing=0 f
    for f in smtpd.conf.tmpl arca-notify.service arca-notify-smtp.service \
        arca-notify-mda; do
        if [[ ! -f "${pack}/${f}" ]]; then
            echo "preflight: missing pack file: ${f}" >&2
            missing=1
        fi
    done
    ((missing == 0)) || exit 1
}

load_local_domains() {
    # Seed the WAN gate's "our own domains" with the site domain ONLY.
    # Deliberately NOT the appliance hostname or localhost: the appliance
    # hosts NO mailboxes, and a local_domains entry whose MX/A record
    # resolves to the appliance itself makes smtpd self-deliver into its
    # own port 25 and spin (no hop detection) — the rendered notify.toml
    # carries the same warning for deployers adding domains.
    LOCAL_DOMAINS=()
    local pack site_env site_domain=""
    pack="$1"
    site_env="$(dirname "${pack}")/site.env"
    if [[ -f "${site_env}" ]]; then
        # shellcheck disable=SC1090
        source "${site_env}"
        site_domain="${SITE_DOMAIN:-}"
        [[ -n "${site_domain}" ]] && LOCAL_DOMAINS=("${site_domain}")
        log "local domains: ${site_domain:-(none declared)}"
    else
        log "site.env absent — installing without local domains"
    fi
}

install_packages() {
    # opensmtpd: Debian 12 main. See the OFFLINE NOTE in the header — the
    # appliance image build must cache this deb before never-connected
    # deployments; until then this is the base installer's apt posture.
    log "installing apt packages (opensmtpd)"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends opensmtpd
}

ensure_queue_dir() {
    # One uid (compendium) writes the queue across all three paths: the
    # API, the dispatcher, and the MDA pipe (smtpd's `virtual
    # <arca_mda_users>` expansion drops the pipe to this user before
    # exec). Group write is headroom for an operator-side backup user,
    # not a second writer.
    install -d -m 0770 -o compendium -g compendium "${QUEUE_DIR}"
}

render_notify_config() {
    # The pack config the dispatcher reads: the WAN gate (off by
    # default) and the appliance's own domains. Written ONCE: a
    # deployer who flips wan_relay or edits domains owns the file
    # afterward — a re-provision must not silently reset the gate.
    if [[ -f "${NOTIFY_CONFIG}" ]]; then
        log "  = ${NOTIFY_CONFIG} (existing config kept — deployer-owned)"
        return
    fi
    log "writing ${NOTIFY_CONFIG}"
    local tmp quoted=""
    tmp="$(mktemp)"
    for domain in "${LOCAL_DOMAINS[@]}"; do
        quoted+="\"${domain}\", "
    done
    quoted="${quoted%, }"
    cat > "${tmp}" <<EOF
# arca-notify pack config. wan_relay gates delivery to external domains:
# false (the default) turns non-local recipient domains into rejected
# queue rows — an appliance relaying to arbitrary external addresses is
# an open-relay risk. Enable only together with the relay action in
# /etc/smtpd.conf (both are deployer-gated, both must agree), and
# prefer an authenticated smarthost over a bare relay.
wan_relay = false

# The appliance's own domains — the only destinations deliverable while
# the WAN gate is off, seeded with the site domain (when declared).
# ADD YOUR LAN MAIL DOMAINS HERE — but ONLY domains served by OTHER
# hosts on the LAN. This appliance hosts NO mailboxes: a listed domain
# whose MX/A record resolves to the appliance itself (its hostname,
# localhost, or a site_domain that points at it) makes the MTA
# self-deliver into its own port 25 and spin forever. If your site
# domain resolves to the appliance on your LAN, REMOVE it from this
# list — its mail is then external (rejected while wan_relay is off,
# relayed once you enable the gate). Anything not listed is external
# and rejected while wan_relay is off.
local_domains = [${quoted}]

# Inert-transport backoff (gsm-sms / meshtastic: interfaces now,
# hardware later) and the routing policy those transports will honor.
inert_requeue_seconds = 300
EOF
    install -m 0644 "${tmp}" "${NOTIFY_CONFIG}"
    rm -f "${tmp}"
    NOTIFY_NEEDS_RESTART=1
}

install_mda_pipe() {
    log "installing the MDA pipe ${MDA_PIPE}"
    # T6 live finding: /usr/local/libexec does not exist on a minimal
    # Debian 12 rootfs — create it before installing into it.
    install -d -m 0755 "$(dirname "${MDA_PIPE}")"
    # cmp-conditional: the pipe runs per message, so a changed wrapper
    # needs no daemon restart — it takes effect on the next message.
    if [[ -f "${MDA_PIPE}" ]] && cmp -s "$1/arca-notify-mda" "${MDA_PIPE}"; then
        log "  = MDA pipe unchanged"
    else
        install -m 0755 "$1/arca-notify-mda" "${MDA_PIPE}"
    fi
}

render_smtpd_conf() {
    # The LAN ingress config. cmp-conditional restart: an unchanged
    # re-run never bounces the MTA.
    local pack="$1"
    log "rendering ${SMTPD_CONFIG}"
    # The MDA pipe's recipient expansion table: the aliases-format `@`
    # catch-all maps EVERY LAN recipient to the compendium service user
    # (see the pins in smtpd.conf.tmpl — without it OpenSMTPD validates
    # recipients against getpwnam and 550s every EMR address). Owned by
    # root, world-readable: it names no user account secrets.
    local mda_users=/etc/arca/mda-users.txt
    local tmp_users
    tmp_users="$(mktemp)"
    printf '@\tcompendium\n' > "${tmp_users}"
    if [[ -f "${mda_users}" ]] && cmp -s "${tmp_users}" "${mda_users}"; then
        rm -f "${tmp_users}"
        log "  = ${mda_users} unchanged"
    else
        install -m 0644 "${tmp_users}" "${mda_users}"
        rm -f "${tmp_users}"
        SMTPD_NEEDS_RESTART=1
    fi
    local tmp
    tmp="$(mktemp)"
    cat "${pack}/smtpd.conf.tmpl" > "${tmp}"
    if [[ -f "${SMTPD_CONFIG}" ]] && cmp -s "${tmp}" "${SMTPD_CONFIG}"; then
        rm -f "${tmp}"
        log "  = smtpd.conf unchanged"
    else
        install -m 0644 "${tmp}" "${SMTPD_CONFIG}"
        rm -f "${tmp}"
        SMTPD_NEEDS_RESTART=1
    fi
}

install_units() {
    local pack="$1"
    log "installing notify units"
    local unit
    for unit in arca-notify.service arca-notify-smtp.service; do
        if [[ -f "/etc/systemd/system/${unit}" ]] &&
            cmp -s "${pack}/${unit}" "/etc/systemd/system/${unit}"; then
            log "  = ${unit} unchanged"
        else
            install -m 0644 "${pack}/${unit}" /etc/systemd/system/
            NOTIFY_NEEDS_RESTART=1
        fi
    done
    systemctl daemon-reload
    systemctl enable arca-notify.service arca-notify-smtp.service
    if [[ "${NOTIFY_NEEDS_RESTART}" -eq 1 ]]; then
        log "restarting notify services (config/units changed)"
        systemctl restart arca-notify.service arca-notify-smtp.service
    else
        # unchanged re-run: start only what is not running, never bounce
        systemctl start arca-notify.service arca-notify-smtp.service
    fi
    if [[ "${SMTPD_NEEDS_RESTART}" -eq 1 ]]; then
        log "restarting opensmtpd (smtpd.conf changed)"
        systemctl restart opensmtpd.service
    else
        systemctl start opensmtpd.service
    fi
}

main() {
    local pack="${1:?usage: install-notify.sh <pack-dir>}"
    preflight "${pack}"
    load_local_domains "${pack}"
    install_packages
    ensure_queue_dir
    render_notify_config
    install_mda_pipe "${pack}"
    render_smtpd_conf "${pack}"
    install_units "${pack}"
    log "done — send() API on :8085, smtp ingress on :25 (LAN) / :587 (localhost);"
    log "watch: journalctl -u arca-notify.service -u arca-notify-smtp.service -u opensmtpd.service -f"
}

main "$@"
