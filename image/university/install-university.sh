#!/usr/bin/env bash
# Guest-side installer for the university pack. Run as root by the base
# guest installer's generic pack hook (image/vm/install-in-guest.sh) with
# the staged pack dir as argument:
#
#   <pack-dir>/kolibri.service, arca-university-import.service
#   <pack-dir>/import-university.sh    (first-boot import, run by the oneshot)
#   <pack-dir>/payload/                (pipeline data/university/: filtered
#                                       channel dbs, needed lists, the pinned
#                                       pex, import-manifest.tsv,
#                                       media-sources.txt)
#   <pack-dir>/media/<tree>/           (the khan lanes' staged media trees)
#
# Idempotent: re-runs keep already-installed payload/media (provision-vm.sh
# size-gates the GiB media re-push, so a staged tree is always a fresh one)
# and rewrite identical unit/marker content.

set -euo pipefail

# --- Pinned versions (bump deliberately, then re-test the whole pipeline) ---
# Kolibri 0.19.5 pex, pushed by provision-vm.sh from the pipeline's
# data/university/. This MUST equal the sha256: pin on the manifest's
# 'university-kolibri' source (verified at fetch time on the host); it
# is re-verified here, in the guest, before anything installs from it —
# the pex runs at every boot via arca-university-import.service, the
# same discipline as KIWIX_X86_SHA256 in image/vm/install-in-guest.sh.
KOLIBRI_PEX_SHA256="96b23180f33efeda60053960e31b254acf4fe90c4275ab944b18167fe3568d46"
# The Kolibri OIDC plugin stack (Task 6 spike, PASS): the official
# kolibri-oidc-client-plugin wheel plus mozilla-django-oidc (pinned by
# the plugin) and josepy. Django/requests/cryptography/six are already
# vendored inside the Kolibri wheel — these three are the whole delta.
# MUST equal the sha256: pins on the manifest's university-kolibri-oidc*
# sources; re-verified in the guest before extraction.
OIDC_PLUGIN_SHA256="7c89953ca80a32e93063ed1879cb9b07e8b0d727dc893b36e6c801096dd56f46"
OIDC_MOZILLA_SHA256="a5130790bc71096b864d67486bbdabbbd4efc9bf1a755fb50d1f51891c11f423"
OIDC_JOSEPY_SHA256="63a17ed5df81b360518d49c3b99f1e86897b318a41ae13333a145e400b5f0e57"
# --- End pins ---------------------------------------------------------------

PACK_USER="kolibri"
KOLIBRI_HOME="/var/lib/kolibri"
UNIVERSITY_DIR="/opt/compendium/university"
# The OIDC plugin stack extracts here; kolibri.service puts this dir on
# PYTHONPATH with PEX_INHERIT_PATH=prefer so the pex runtime sees it
# (the pinned pex ships no pip; wheels are std-lib zipfile-extracted).
OIDC_PLUGIN_DIR="${UNIVERSITY_DIR}/kolibri-plugins"
# Kanidm-side paths the OIDC wiring borrows from the identity pack (its
# hook runs first: identity < notify < university, glob order).
KANIDM_SITE_CERT_DIR="/etc/arca/kanidm"
KANIDM_ADMIN_CRED="/etc/arca/kanidm-admin"
IDENTITY_LOGIN_HELPER="/opt/compendium/identity/kanidm-login-pty.py"
VENV_PYTHON="/opt/compendium/venv/bin/python"
# Client id kanidm knows the appliance's Kolibri by; the plugin reads
# CLIENT_ID/CLIENT_SECRET from the environment (no options.ini keys).
OIDC_CLIENT_ID="kolibri"
OIDC_SECRET_ENV="/etc/arca/kolibri-oidc-env"
# Set by write_enablement_marker: 1 when the marker content is new or
# changed (the hub must restart to pick it up), 0 when a re-run rewrote
# identical content (the restart is skipped — don't bounce a live hub).
HUB_MARKER_CHANGED=0

log() {
    echo "[install-university] $*"
}

die() {
    echo "[install-university] ERROR: $*" >&2
    exit 1
}

preflight() {
    [[ "${EUID}" -eq 0 ]] || die "must run as root (install-in-guest.sh runs under sudo)"
    local pack="$1"
    local missing=0 f
    for f in kolibri.service arca-university-import.service import-university.sh; do
        if [[ ! -f "${pack}/${f}" ]]; then
            echo "preflight: missing pack file: ${f}" >&2
            missing=1
        fi
    done
    # Content may be in the payload (first run) or already installed by a
    # previous run (provision-vm.sh skips re-pushing it).
    if [[ ! -f "${pack}/payload/kolibri-0.19.5.pex" &&
        ! -f "${UNIVERSITY_DIR}/kolibri-0.19.5.pex" ]]; then
        echo "preflight: no kolibri-0.19.5.pex in payload or ${UNIVERSITY_DIR}" >&2
        missing=1
    fi
    if ! compgen -G "${pack}/payload/channels/*.sqlite3" >/dev/null &&
        ! compgen -G "${UNIVERSITY_DIR}/channels/*.sqlite3" >/dev/null; then
        echo "preflight: no channel databases in payload or ${UNIVERSITY_DIR}/channels" >&2
        missing=1
    fi
    ((missing == 0)) || exit 1
}

create_user() {
    if getent passwd "${PACK_USER}" >/dev/null; then
        log "user ${PACK_USER} already exists"
    else
        log "creating service user ${PACK_USER}"
        useradd --system --home-dir "${KOLIBRI_HOME}" --shell /usr/sbin/nologin "${PACK_USER}"
    fi
    mkdir -p "${KOLIBRI_HOME}"
    chown "${PACK_USER}:${PACK_USER}" "${KOLIBRI_HOME}"
}

install_payload() {
    local pack="$1"
    log "installing university payload into ${UNIVERSITY_DIR}"
    mkdir -p "${UNIVERSITY_DIR}/media"
    if [[ -d "${pack}/payload" ]]; then
        # move (not copy): the payload and /opt/compendium share the
        # rootfs, and the channel dbs + pex are a few hundred MB.
        local item base
        for item in "${pack}/payload"/*; do
            [[ -e "${item}" ]] || continue
            base="$(basename "${item}")"
            rm -rf "${UNIVERSITY_DIR:?}/${base}"
            mv "${item}" "${UNIVERSITY_DIR}/${base}"
        done
    else
        log "  = payload (already installed)"
    fi
    # Media trees (GiB) move the same way; a tree absent from the payload
    # was installed by a previous run and is kept as-is.
    local tree name
    for tree in "${pack}/media"/*; do
        [[ -d "${tree}" ]] || continue
        name="$(basename "${tree}")"
        log "  + media/${name}"
        rm -rf "${UNIVERSITY_DIR:?}/media/${name}"
        mv "${tree}" "${UNIVERSITY_DIR}/media/${name}"
    done
    # The first-boot import hardlinks media into KOLIBRI_HOME; the
    # service user must own (and read) both sides.
    chown -R "${PACK_USER}:${PACK_USER}" "${UNIVERSITY_DIR}"
}

verify_pex() {
    # The pex executes on every boot (arca-university-import.service);
    # verify it against the shipped digest before it is ever run — the
    # same discipline as the kiwix-tools tarball in install-in-guest.sh.
    # Runs after install_payload so it covers both the freshly-moved
    # payload and the already-installed copy a re-run keeps.
    log "verifying Kolibri pex sha256"
    echo "${KOLIBRI_PEX_SHA256}  ${UNIVERSITY_DIR}/kolibri-0.19.5.pex" | sha256sum -c -
}

verify_oidc_wheels() {
    # Pex discipline for the plugin stack: the guest re-verifies the
    # pushed wheels against the same digests the manifest pins.
    log "verifying OIDC wheel sha256"
    echo "${OIDC_PLUGIN_SHA256}  ${UNIVERSITY_DIR}/oidc/kolibri_oidc_client_plugin-0.3.2-py2.py3-none-any.whl" | sha256sum -c -
    echo "${OIDC_MOZILLA_SHA256}  ${UNIVERSITY_DIR}/oidc/mozilla_django_oidc-1.2.4-py2.py3-none-any.whl" | sha256sum -c -
    echo "${OIDC_JOSEPY_SHA256}  ${UNIVERSITY_DIR}/oidc/josepy-2.3.0-py3-none-any.whl" | sha256sum -c -
}

install_oidc_plugins() {
    # Extract the pinned wheels (pure-python zips) into the plugin dir
    # and add the ARCA claim shim. No pip in the appliance: std-lib
    # zipfile does the extraction, into a fresh dir each run so removed
    # wheels never linger.
    log "installing the OIDC plugin stack into ${OIDC_PLUGIN_DIR}"
    local wheel
    rm -rf "${OIDC_PLUGIN_DIR}"
    mkdir -p "${OIDC_PLUGIN_DIR}"
    for wheel in "${UNIVERSITY_DIR}"/oidc/*.whl; do
        python3 -m zipfile -e "${wheel}" "${OIDC_PLUGIN_DIR}/"
    done
    cp -r "$1/arca_oidc_shim" "${OIDC_PLUGIN_DIR}/arca_oidc_shim"
    chown -R "${PACK_USER}:${PACK_USER}" "${OIDC_PLUGIN_DIR}"
}

render_options_ini() {
    # $KOLIBRI_HOME/options.ini [OIDCClient]: the plugin's endpoint
    # overrides, all derived from SITE_DOMAIN (brief: discovery/callback
    # URLs pinned to site_domain). Kanidm's endpoints are NOT the
    # PROVIDER_URL-relative defaults the plugin assumes, so every
    # endpoint is pinned explicitly (values verified live in the Task 6
    # spike against kanidm 1.12.2). cmp-conditional: an unchanged re-run
    # does not touch the file.
    log "rendering ${KOLIBRI_HOME}/options.ini"
    local tmp
    tmp="$(mktemp)"
    sed -e "s|@SITE_DOMAIN@|${SITE_DOMAIN}|g" <<'EOF' > "${tmp}"
[OIDCClient]
PROVIDER_URL = https://@SITE_DOMAIN@:8443/oauth2/openid/kolibri
CLIENT_URL = http://@SITE_DOMAIN@:8082
AUTHORIZATION_ENDPOINT = https://@SITE_DOMAIN@:8443/ui/oauth2
TOKEN_ENDPOINT = https://@SITE_DOMAIN@:8443/oauth2/token
USERINFO_ENDPOINT = https://@SITE_DOMAIN@:8443/oauth2/openid/kolibri/userinfo
JWKS_URI = https://@SITE_DOMAIN@:8443/oauth2/openid/kolibri/public_key.jwk
EOF
    if [[ -f "${KOLIBRI_HOME}/options.ini" ]] &&
        cmp -s "${tmp}" "${KOLIBRI_HOME}/options.ini"; then
        rm -f "${tmp}"
        log "  = options.ini unchanged"
    else
        install -m 0644 -o "${PACK_USER}" -g "${PACK_USER}" \
            "${tmp}" "${KOLIBRI_HOME}/options.ini"
        rm -f "${tmp}"
    fi
}

kanidm_cli() {
    kanidm -H "https://${SITE_DOMAIN}:8443" \
        -C "${KANIDM_SITE_CERT_DIR}/ca.pem" -D idm_admin "$@"
}

ensure_idm_admin_session() {
    # The kanidm CLI exits 0 even on failure (T6 live pin) — every call
    # below asserts on output, not rc. Sessions are short-lived: renew
    # through the identity pack's pty login helper only when the cached
    # session no longer authenticates.
    if kanidm_cli self whoami >/dev/null 2>&1; then
        return 0
    fi
    [[ -f "${IDENTITY_LOGIN_HELPER}" ]] ||
        die "identity login helper missing: ${IDENTITY_LOGIN_HELPER} (identity pack not installed?)"
    [[ -f "${KANIDM_ADMIN_CRED}" ]] ||
        die "idm_admin credential missing: ${KANIDM_ADMIN_CRED} (identity pack not bootstrapped?)"
    "${VENV_PYTHON}" "${IDENTITY_LOGIN_HELPER}" "${KANIDM_ADMIN_CRED}" \
        -- kanidm -H "https://${SITE_DOMAIN}:8443" \
        -C "${KANIDM_SITE_CERT_DIR}/ca.pem" -D idm_admin login >/dev/null 2>&1 ||
        die "kanidm idm_admin login failed"
}

kanidm_assert_ok() {
    # rc-0-on-error CLI (T6 live pin): refuse when the captured output
    # carries an ERROR line. Usage: out=$(kanidm_cli ... 2>&1) || true;
    # kanidm_assert_ok "$out" "what was attempted"
    if printf '%s\n' "$1" | grep -qE "ERROR"; then
        die "$2 failed: $1"
    fi
}

configure_kanidm_client() {
    # The 'kolibri' OAuth2 client + the exact per-client posture pinned
    # live in the Task 6 spike (kanidm 1.12.2):
    #   strict redirect URIs are the 1.12.2 default, so the exact
    #   callback URL is registered;
    #   PKCE is disabled because mozilla-django-oidc 1.2.4 cannot do
    #   PKCE (kanidm otherwise requires it);
    #   legacy (RS256) crypto because the plugin hardcodes RS256 while
    #   kanidm signs ES256 by default;
    #   scope map idm_all_persons -> openid profile email; no consent
    #   prompt on the LAN appliance; short usernames keep the
    #   preferred_username claim equal to the kanidm name.
    log "ensuring the kanidm OAuth2 client '${OIDC_CLIENT_ID}'"
    ensure_idm_admin_session
    local get_out create_out secret_out
    get_out="$(kanidm_cli system oauth2 get "${OIDC_CLIENT_ID}" 2>&1)"
    if printf '%s\n' "${get_out}" | grep -q "No matching entries"; then
        create_out="$(kanidm_cli system oauth2 create "${OIDC_CLIENT_ID}" \
            "ARCA Kolibri" "http://${SITE_DOMAIN}:8082" 2>&1)" || true
        kanidm_assert_ok "${create_out}" "oauth2 create"
        create_out="$(kanidm_cli system oauth2 add-redirect-url \
            "${OIDC_CLIENT_ID}" "http://${SITE_DOMAIN}:8082/oidccallback/" 2>&1)" || true
        kanidm_assert_ok "${create_out}" "oauth2 add-redirect-url"
        log "oauth2 client created"
    else
        kanidm_assert_ok "${get_out}" "oauth2 get"
    fi
    local subcmd out
    for subcmd in \
        "system oauth2 update-scope-map ${OIDC_CLIENT_ID} idm_all_persons openid profile email" \
        "system oauth2 warning-insecure-client-disable-pkce ${OIDC_CLIENT_ID}" \
        "system oauth2 warning-enable-legacy-crypto ${OIDC_CLIENT_ID}" \
        "system oauth2 disable-consent-prompt ${OIDC_CLIENT_ID}" \
        "system oauth2 prefer-short-username ${OIDC_CLIENT_ID}"; do
        out="$(kanidm_cli ${subcmd} 2>&1)" || true
        kanidm_assert_ok "${out}" "${subcmd}"
    done
    # Client secret -> the kolibri.service EnvironmentFile (0640
    # root:kolibri; the plugin reads CLIENT_ID/CLIENT_SECRET from the
    # environment).
    secret_out="$(kanidm_cli system oauth2 show-basic-secret "${OIDC_CLIENT_ID}" 2>&1)" || true
    kanidm_assert_ok "${secret_out}" "show-basic-secret"
    local secret tmp
    secret="$(printf '%s\n' "${secret_out}" | grep -oE '[A-Za-z0-9_-]{20,}' | tail -n 1 || true)"
    [[ -n "${secret}" ]] || die "could not extract the OAuth2 client secret"
    tmp="$(mktemp)"
    printf 'CLIENT_SECRET=%s\n' "${secret}" > "${tmp}"
    if [[ -f "${OIDC_SECRET_ENV}" ]] && cmp -s "${tmp}" "${OIDC_SECRET_ENV}"; then
        rm -f "${tmp}"
        log "  = ${OIDC_SECRET_ENV} unchanged"
    else
        install -m 0640 -o root -g "${PACK_USER}" "${tmp}" "${OIDC_SECRET_ENV}"
        rm -f "${tmp}"
        log "client secret written to ${OIDC_SECRET_ENV} (0640 root:${PACK_USER})"
    fi
}

enable_oidc_plugin() {
    # Register the shim plugin with Kolibri (idempotent). Runs as the
    # service user so plugins.json stays kolibri-owned. T6 live finding:
    # an enable whose write races a concurrent kolibri shutdown can be
    # clobbered silently — verify the write landed and retry once, loud
    # failure otherwise (silent OIDC loss is the spike's never-again).
    local attempt
    for attempt in 1 2; do
        runuser -u "${PACK_USER}" -- env \
            HOME="${KOLIBRI_HOME}" KOLIBRI_HOME="${KOLIBRI_HOME}" \
            PEX_INHERIT_PATH=prefer "PYTHONPATH=${OIDC_PLUGIN_DIR}" \
            python3 "${UNIVERSITY_DIR}/kolibri-0.19.5.pex" \
            plugin enable arca_oidc_shim >/dev/null 2>&1 ||
            die "kolibri plugin enable arca_oidc_shim failed"
        if grep -q '"arca_oidc_shim"' "${KOLIBRI_HOME}/plugins.json" 2>/dev/null ||
            grep -q 'arca_oidc_shim' "${KOLIBRI_HOME}/plugins.json" 2>/dev/null; then
            log "  + kolibri plugin arca_oidc_shim enabled"
            return 0
        fi
        log "  ! plugins.json lacks arca_oidc_shim after enable (attempt ${attempt}) — retrying"
        sleep 2
    done
    die "arca_oidc_shim did not stay enabled in ${KOLIBRI_HOME}/plugins.json"
}

configure_oidc() {
    # Task 6 spike outcome (PASS, wired): when the appliance declares a
    # site domain (identity pack enabled) and the OIDC wheel payload was
    # staged, Kolibri federates logins with kanidm through the official
    # kolibri-oidc-client-plugin + the ARCA claim shim. Without site.env
    # or without the payload this is a no-op: content-only appliances
    # keep the plain local-account Kolibri.
    local pack="$1"
    local site_env="$(dirname "${pack}")/site.env"
    if [[ ! -f "${site_env}" ]]; then
        log "site.env absent — identity not enabled; OIDC wiring skipped"
        return 0
    fi
    # shellcheck disable=SC1090
    source "${site_env}"
    [[ -n "${SITE_DOMAIN:-}" ]] ||
        die "site.env present but SITE_DOMAIN empty — refusing to wire OIDC without a site domain"
    if [[ ! -d "${UNIVERSITY_DIR}/oidc" ]]; then
        log "no OIDC wheel payload installed — skipping (content-only build)"
        return 0
    fi
    log "site domain: ${SITE_DOMAIN} — wiring Kolibri OIDC against kanidm"
    verify_oidc_wheels
    install_oidc_plugins "$1"
    render_options_ini
    configure_kanidm_client
    enable_oidc_plugin
    log "OIDC wired: learners log in at http://${SITE_DOMAIN}:8082/oidcauthenticate/"
}

write_enablement_marker() {
    # Pack-driven hub enablement: compendium-hub.service reads this file as
    # an optional EnvironmentFile and appends the unbraced $ARCA_UNIVERSITY_ARGS
    # to its ExecStart. A bare appliance has no marker -> no University card/nav,
    # /learn/ 404s. The port is the pack's own (packs/university/pack.yaml,
    # echoed in kolibri.service's --port 8082). Idempotent: identical content
    # is detected with cmp and left in place, with HUB_MARKER_CHANGED=0 so
    # the hub restart in install_units is skipped.
    log "writing hub enablement marker /etc/arca/university-enabled"
    install -d -m 0755 /etc/arca
    local tmp
    tmp="$(mktemp)"
    printf '%s\n' \
        'ARCA_UNIVERSITY_ARGS=--university-url http://127.0.0.1:8082' \
        > "${tmp}"
    if [[ -f /etc/arca/university-enabled ]] &&
        cmp -s "${tmp}" /etc/arca/university-enabled; then
        rm -f "${tmp}"
        HUB_MARKER_CHANGED=0
        log "hub restart skipped (marker unchanged)"
        return 0
    fi
    install -m 0644 "${tmp}" /etc/arca/university-enabled
    rm -f "${tmp}"
    HUB_MARKER_CHANGED=1
}

install_units() {
    local pack="$1"
    log "installing university units"
    install -m 0644 "${pack}/kolibri.service" \
        "${pack}/arca-university-import.service" /etc/systemd/system/
    install -m 0755 "${pack}/import-university.sh" \
        "${UNIVERSITY_DIR}/import-university.sh"
    systemctl daemon-reload
    systemctl enable kolibri.service arca-university-import.service
    # --no-block: the first import (GiB of hardlinks + two channel
    # imports) runs in the background; kolibri.service orders After it.
    # Watch: journalctl -u arca-university-import.service -f
    systemctl restart --no-block arca-university-import.service kolibri.service
    # The hub reads the enablement marker at service start, and the base
    # installer restarts the hub BEFORE the pack hook runs — restart it
    # here when the marker is new/changed so the University card/nav come
    # up with the pack. An unchanged marker (idempotent re-run) skips the
    # restart and leaves the running hub alone.
    if [[ "${HUB_MARKER_CHANGED}" -eq 1 ]]; then
        systemctl restart compendium-hub.service
    fi
}

main() {
    local pack="${1:?usage: install-university.sh <pack-dir>}"
    preflight "${pack}"
    create_user
    install_payload "${pack}"
    verify_pex
    # OIDC wiring (no-op without site.env / the OIDC payload) must run
    # before the unit install: it renders options.ini and registers the
    # plugin so the kolibri.service restart below starts federated.
    configure_oidc "${pack}"
    write_enablement_marker
    install_units "${pack}"
    log "done — the first import runs in the background;"
    log "watch: journalctl -u arca-university-import.service -f"
}

main "$@"
