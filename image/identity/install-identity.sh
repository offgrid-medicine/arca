#!/usr/bin/env bash
# Guest-side installer for the identity pack. Run as root by the base
# guest installer's generic pack hook (image/vm/install-in-guest.sh) with
# the staged pack dir as argument:
#
#   <pack-dir>/kanidmd.service               (verbatim from the pinned deb)
#   <pack-dir>/arca-kanidm-backup.{service,timer}
#   <pack-dir>/kanidm-login-pty.py           (std-lib pty driver — the CLI
#                                            password prompt needs a TTY)
#   <pack-dir>/server.toml.tmpl             (rendered with the site domain)
#   <pack-dir>/payload/                     (the pinned debs, pushed by
#                                            provision from data/identity/)
#   <pack-dir>/../site.env                  (appliance.yaml site_domain +
#                                            passkeys, staged by
#                                            provision-vm.sh when declared)
#
# Idempotent: re-runs keep the installed payload, reuse the per-site CA
# (never rotated), skip an unchanged server.toml/marker (cmp), and only
# restart kanidm when its config/certs/package changed. Dark-pack posture
# (ruling IN-R2): with no site.env the installer logs and exits 0 —
# appliance.yaml has not enabled identity; an empty SITE_DOMAIN in a
# present site.env is a misconfiguration and refuses loudly.

set -euo pipefail

# --- Pinned versions (bump deliberately, then re-run the Task 3 checks) ---
# Kanidm 1.12.2 server + CLI debs from the community PPA
# (kanidm.github.io/kanidm_ppa, bookworm/stable; spike 2026-12-07). These
# MUST equal the sha256: pins on the manifest's 'identity-kanidm' source
# (verified at fetch time on the host); they are re-verified here, in the
# guest, before dpkg installs them — the pex discipline of
# install-university.sh: these binaries become the appliance's IdP.
KANIDM_VERSION="1.12.2"
KANIDMD_DEB_SHA256_AMD64="8aa0c46a405a0fd7f5999c340060784b211d97f09ebbdf069d426fa09ad26eef"
KANIDMD_DEB_SHA256_ARM64="f63052ae2bd0f56d6435af650fee889b8b9a3cd14b4e1ae7391f4ff1a08c4dbe"
KANIDM_CLI_DEB_SHA256_AMD64="f718dcc5c7b007986eefacbf266ea6eb28db06d41d98fbf87ce1c551109e3768"
KANIDM_CLI_DEB_SHA256_ARM64="fffb694d41cafc461fb79cc8a5b538ba6eeb3ba886d4a1e66bccd68afc93c30c"
# --- End pins ---------------------------------------------------------------

IDENTITY_DIR="/opt/compendium/identity"
KANIDM_CONFIG="/etc/kanidmd/server.toml"
SITE_CERT_DIR="/etc/arca/kanidm"
ADMIN_CRED="/etc/arca/kanidm-admin"
TOKEN_CRED="/etc/arca/kanidm-service-account"
# arca-people admin surface (bootstrap_people): the first admin person's
# credential and the OAuth2 client secret the unit reads as its
# EnvironmentFile. Both root-only, never echoed.
PEOPLE_ADMIN_CRED="/etc/arca/people-admin"
PEOPLE_OIDC_ENV="/etc/arca/people-oidc-env"
VENV_PYTHON="/opt/compendium/venv/bin/python"
# Set by install_debs/render_config/ensure_tls: 1 when kanidm must restart
# (package/config/cert changed); an unchanged re-run leaves the live IdP
# alone. First install also restarts — the unit starts via restart.
KANIDM_NEEDS_RESTART=0
# Set by write_enablement_marker: 1 when the marker content is new or
# changed (the hub must restart to pick it up), 0 on identical content.
HUB_MARKER_CHANGED=0

log() {
    echo "[install-identity] $*"
}

die() {
    echo "[install-identity] ERROR: $*" >&2
    exit 1
}

GUEST_ARCH=""

load_site_config() {
    # Ruling IN-R2: packs land dark until appliance.yaml enables them.
    # provision-vm.sh stages site.env only when a site_domain is declared;
    # no site.env means identity is not enabled on this appliance.
    local pack="$1"
    SITE_ENV="$(dirname "${pack}")/site.env"
    if [[ ! -f "${SITE_ENV}" ]]; then
        log "site.env absent — appliance.yaml declares no site_domain;"
        log "identity pack not enabled, skipping (ruling IN-R2)"
        exit 0
    fi
    # shellcheck disable=SC1090
    source "${SITE_ENV}"
    [[ -n "${SITE_DOMAIN:-}" ]] ||
        die "site.env present but SITE_DOMAIN empty — refusing to install kanidm without a site domain"
    log "site domain: ${SITE_DOMAIN} (passkeys: ${PASSKEYS:-true})"
}

preflight() {
    [[ "${EUID}" -eq 0 ]] || die "must run as root (install-in-guest.sh runs under sudo)"
    local pack="$1"
    local missing=0 f
    for f in kanidmd.service arca-kanidm-backup.service arca-kanidm-backup.timer \
        kanidm-login-pty.py server.toml.tmpl; do
        if [[ ! -f "${pack}/${f}" ]]; then
            echo "preflight: missing pack file: ${f}" >&2
            missing=1
        fi
    done
    # The pinned debs may be in the payload (first run) or already
    # installed by a previous run (provision-vm.sh skips re-pushing them).
    local deb
    for deb in kanidmd kanidm-cli; do
        if [[ ! -f "${pack}/payload/${deb}_${KANIDM_VERSION}_${GUEST_ARCH}.deb" &&
            ! -f "${IDENTITY_DIR}/${deb}_${KANIDM_VERSION}_${GUEST_ARCH}.deb" ]]; then
            echo "preflight: no ${deb}_${KANIDM_VERSION}_${GUEST_ARCH}.deb in payload or /opt/compendium/identity" >&2
            missing=1
        fi
    done
    ((missing == 0)) || exit 1
}

install_payload() {
    local pack="$1"
    log "installing identity payload into ${IDENTITY_DIR}"
    mkdir -p "${IDENTITY_DIR}"
    if [[ -d "${pack}/payload" ]]; then
        # move (not copy): the payload and /opt/compendium share the
        # rootfs. Both arches are staged (the pipeline does not know the
        # guest arch); the unused pair stays parked here, uninstalled.
        local item base
        for item in "${pack}/payload"/*; do
            [[ -e "${item}" ]] || continue
            base="$(basename "${item}")"
            rm -rf "${IDENTITY_DIR:?}/${base}"
            mv "${item}" "${IDENTITY_DIR}/${base}"
        done
    else
        log "  = payload (already installed)"
    fi
}

deb_digest() {
    # Pin for $1 (KANIDMD | KANIDM_CLI) on the guest arch; explicit case
    # (not ${!var}) so every pin has a greppable, shellcheck-visible use.
    case "$1/${GUEST_ARCH}" in
    KANIDMD/amd64) printf '%s' "${KANIDMD_DEB_SHA256_AMD64}" ;;
    KANIDMD/arm64) printf '%s' "${KANIDMD_DEB_SHA256_ARM64}" ;;
    KANIDM_CLI/amd64) printf '%s' "${KANIDM_CLI_DEB_SHA256_AMD64}" ;;
    KANIDM_CLI/arm64) printf '%s' "${KANIDM_CLI_DEB_SHA256_ARM64}" ;;
    *) die "no sha256 pin for $1 on ${GUEST_ARCH}" ;;
    esac
}

verify_debs() {
    # The guest re-verifies the pushed debs against the same sha256 pins
    # as the manifest before dpkg installs them (pex discipline). Runs
    # after install_payload so it covers both the freshly-moved payload
    # and the already-installed copy a re-run keeps.
    log "verifying Kanidm deb sha256 (${GUEST_ARCH})"
    local deb
    for deb in kanidmd kanidm-cli; do
        # tr: bash uppercasing keeps the hyphen (KANIDM-CLI) which matches
        # no case arm — normalize it to the pin constant's underscore.
        echo "$(deb_digest "$(printf '%s' "${deb}" | tr '[:lower:]-' '[:upper:]_')")  ${IDENTITY_DIR}/${deb}_${KANIDM_VERSION}_${GUEST_ARCH}.deb" |
            sha256sum -c -
    done
}

install_debs() {
    log "installing the pinned Kanidm debs (${GUEST_ARCH})"
    local before after
    before="$(dpkg-query -W -f='${Version}' kanidmd 2>/dev/null || true)"
    # apt-get (not dpkg -i) so the deb's Depends (tpm-udev) resolves from
    # the guest's mirrors — the same network-at-provision posture as the
    # base installer's install_packages.
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y -qq --no-install-recommends \
        "${IDENTITY_DIR}/kanidmd_${KANIDM_VERSION}_${GUEST_ARCH}.deb" \
        "${IDENTITY_DIR}/kanidm-cli_${KANIDM_VERSION}_${GUEST_ARCH}.deb"
    after="$(dpkg-query -W -f='${Version}' kanidmd 2>/dev/null || true)"
    if [[ "${before}" != "${after}" ]]; then
        KANIDM_NEEDS_RESTART=1
    fi
}

render_config() {
    # Kanidm's domain = the appliance site_domain (packs are dark without
    # it); changing it later breaks enrolled credentials, which is why the
    # installer refuses to run without one. TLS is mandatory — there is no
    # plaintext knob to leave behind.
    local pack="$1"
    log "rendering ${KANIDM_CONFIG} for ${SITE_DOMAIN}"
    local tmp
    tmp="$(mktemp)"
    sed -e "s|@SITE_DOMAIN@|${SITE_DOMAIN}|g" "${pack}/server.toml.tmpl" > "${tmp}"
    if [[ -f "${KANIDM_CONFIG}" ]] && cmp -s "${tmp}" "${KANIDM_CONFIG}"; then
        rm -f "${tmp}"
        log "config unchanged"
    else
        install -m 0640 -o root -g kanidmd "${tmp}" "${KANIDM_CONFIG}"
        rm -f "${tmp}"
        KANIDM_NEEDS_RESTART=1
    fi
}

ensure_hosts_entry() {
    # In-guest consumers (the bootstrap below, arca-people in Task 4)
    # reach kanidm as https://SITE_DOMAIN:8443 with hostname verification
    # against the per-site CA; LAN clients resolve the same name via
    # deployer DNS. Map the domain to loopback inside the guest so both
    # paths verify against the one certificate.
    if grep -qE "^127\.0\.0\.1[[:space:]]+${SITE_DOMAIN}([[:space:]]|$)" /etc/hosts; then
        return 0
    fi
    log "adding 127.0.0.1 ${SITE_DOMAIN} to /etc/hosts"
    printf '127.0.0.1 %s\n' "${SITE_DOMAIN}" >> /etc/hosts
}

ensure_tls() {
    # Per-site CA + kanidm certificate (compendium.siteca, cryptography
    # only). The CA is issued ONCE per site and never rotated by a re-run;
    # its cert + fingerprint are the ops payload for the out-of-band
    # verification ceremony. The CA private key stays in ${SITE_CERT_DIR},
    # 0o600. chain.pem/key.pem are refreshed into /etc/kanidmd only when
    # they differ, so an unchanged re-run does not bounce the IdP.
    log "ensuring the per-site CA + kanidm certificate"
    install -d -m 0755 /etc/arca
    install -d -m 0755 "${SITE_CERT_DIR}"
    local fp tmp
    fp="$("${VENV_PYTHON}" -m compendium.siteca issue \
        --domain "${SITE_DOMAIN}" --dir "${SITE_CERT_DIR}")" ||
        die "siteca failed — refusing to start kanidm without TLS"
    tmp="$(mktemp)"
    printf '%s\n' "${fp}" > "${tmp}"
    install -m 0644 "${tmp}" "${SITE_CERT_DIR}/ca.fingerprint"
    rm -f "${tmp}"
    if [[ ! -f /etc/kanidmd/chain.pem ]] ||
        ! cmp -s "${SITE_CERT_DIR}/chain.pem" /etc/kanidmd/chain.pem ||
        ! cmp -s "${SITE_CERT_DIR}/key.pem" /etc/kanidmd/key.pem; then
        install -m 0644 -o root -g kanidmd "${SITE_CERT_DIR}/chain.pem" /etc/kanidmd/chain.pem
        install -m 0640 -o root -g kanidmd "${SITE_CERT_DIR}/key.pem" /etc/kanidmd/key.pem
        KANIDM_NEEDS_RESTART=1
    fi
    log "site CA fingerprint: ${fp}"
    log "ops payload for the verification ceremony: ${SITE_CERT_DIR}/ca.pem + ca.fingerprint"
}

wait_for_kanidmd() {
    # Bounded wait for the IdP to come up, checked through the verified
    # TLS path (site_domain via /etc/hosts, against the site CA) — a green
    # loop here proves the whole TLS story, not just a bound port.
    for _ in $(seq 1 30); do
        if curl -fsS --max-time 5 --cacert "${SITE_CERT_DIR}/ca.pem" \
            "https://${SITE_DOMAIN}:8443/" >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    die "kanidm did not answer on https://${SITE_DOMAIN}:8443 after 60s — check: journalctl -u kanidmd.service"
}

bootstrap() {
    # First-admin recovery + the arca-people service account. Every
    # subcommand shape was verified against the pinned 1.12.2 binaries in
    # the Task 3 spike; the recover-account/login/api-token paths were
    # pinned live in Task 6 (the first live run — see the T6 pins below).
    local pack="$1"
    install -d -m 0755 /etc/arca
    systemctl start kanidmd.service
    wait_for_kanidmd
    if [[ ! -f "${ADMIN_CRED}" ]]; then
        log "recovering the built-in kanidm idm_admin credential"
        # T6 LIVE VERIFY: kanidmd recover-account in 1.12.2 is an ONLINE
        # operation — it talks to the running daemon over the admin socket
        # (/var/run/kanidmd/sock); stopping the server first fails with
        # "Unable to connect to socket path". The server stays up.
        #
        # The recovered account is idm_admin, NOT admin: in 1.12.2 the
        # service-account namespace belongs to the idm_admin role —
        # `service-account create` as admin fails 403 AccessDenied (pinned
        # live in Task 6; the Task 3 spike used admin on the wrong
        # assumption that admin was a superset).
        local out pw
        out="$(kanidmd recover-account idm_admin 2>/dev/null)" || {
            die "kanidmd recover-account failed"
        }
        # T6 LIVE VERIFY: the password is emitted as the log line
        #   new_password: "<token>"
        # Pin this extraction against the live daemon; the `|| true` keeps
        # pipefail from aborting before the friendly empty-check below.
        pw="$(printf '%s\n' "${out}" | sed -nE 's/.*new_password: "([^"]+)".*/\1/p' | tail -n 1 || true)"
        [[ -n "${pw}" && "${pw}" != *' '* ]] ||
            die "could not extract the idm_admin password from recover-account output (new_password line not found)"
        install -m 0600 -o root -g root /dev/null "${ADMIN_CRED}"
        printf 'password: %s\n' "${pw}" >> "${ADMIN_CRED}"
        log "idm_admin credential written to ${ADMIN_CRED} (0600 root, never echoed)"
    fi
    if [[ -f "${TOKEN_CRED}" ]]; then
        log "service account already bootstrapped"
        return 0
    fi
    log "creating the arca-people service account"
    local -a KANIDM_CLI=(
        kanidm -H "https://${SITE_DOMAIN}:8443"
        -C "${SITE_CERT_DIR}/ca.pem" -D idm_admin
    )
    # T6 LIVE VERIFY: the CLI reads the password from a TTY prompt and
    # FAILS on piped stdin ("Failed to create password prompt — not a
    # terminal"; the Task 3 probe of the bare binary misled). The pack's
    # std-lib pty driver answers the prompt; `util-linux script` was tried
    # first and hangs — the pty driver is the live-verified way.
    "${VENV_PYTHON}" "${pack}/kanidm-login-pty.py" "${ADMIN_CRED}" \
        -- "${KANIDM_CLI[@]}" login ||
        die "kanidm idm_admin login failed"
    # T6 LIVE VERIFY: the kanidm CLI exits 0 even when a lookup finds
    # nothing ("No matching entries" on stdout, rc 0) and even when a
    # mutating call fails (404/403 on stderr, rc 0) — every step below
    # asserts on OUTPUT, not on the exit code.
    local get_out create_out token_out token
    get_out="$("${KANIDM_CLI[@]}" service-account get svc_arca_people 2>&1)"
    if printf '%s\n' "${get_out}" | grep -q "No matching entries"; then
        create_out="$("${KANIDM_CLI[@]}" service-account create \
            svc_arca_people "ARCA people service" idm_admin 2>&1)" ||
            die "service-account create failed"
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "service-account create failed: ${create_out}"
        fi
        log "service account svc_arca_people created"
    elif printf '%s\n' "${get_out}" | grep -qE "ERROR"; then
        die "service-account get failed: ${get_out}"
    fi
    token_out="$("${KANIDM_CLI[@]}" service-account api-token generate \
        -w svc_arca_people arca-people 2>&1)" || true
    if printf '%s\n' "${token_out}" | grep -qE "ERROR"; then
        die "api-token generate failed: ${token_out}"
    fi
    # T6 LIVE VERIFY: pin the token extraction against the live CLI — the
    # non-compact token is a JWT (three base64url segments joined by ".";
    # ~336 chars), printed on its own line after a short "Success:" note.
    # A bare [A-Za-z0-9_-] run grabs only ONE segment (that truncated
    # token once reached the credential file and every API call 401'd) —
    # match the dotted JWT shape instead. An empty extraction must refuse.
    token="$(printf '%s\n' "${token_out}" | grep -oE '[A-Za-z0-9_-]+\.[A-Za-z0-9._-]+' | tail -n 1 || true)"
    [[ -n "${token}" ]] ||
        die "api-token generate produced no token (pin the parser against the live CLI)"
    install -m 0600 -o root -g root /dev/null "${TOKEN_CRED}"
    printf '%s\n' "${token}" >> "${TOKEN_CRED}"
    log "service-account token written to ${TOKEN_CRED} (0600 root, never echoed)"
}

bootstrap_people() {
    # The arca-people admin surface (deferred from Tasks 3/4 to this live
    # task): the 'admins' group the service's require_admin gates on, a
    # first admin person inside it, the 'arca-people' OAuth2 client the
    # service's OIDC flow runs against, and the client secret in a
    # root-only env file the unit reads. Idempotent end to end: re-runs
    # assert on OUTPUT (the 1.12.2 CLI exits 0 even on failure — T6 pin)
    # and cmp-skip files whose content is unchanged.
    local pack="$1"
    log "bootstrapping the arca-people admin surface"
    local -a KANIDM_CLI=(
        kanidm -H "https://${SITE_DOMAIN}:8443"
        -C "${SITE_CERT_DIR}/ca.pem" -D idm_admin
    )
    # The bootstrap() session above only exists on the first install; the
    # cached session is also short-lived. Renew through the pty driver
    # only when whoami no longer authenticates (university pack pattern).
    # T7 LIVE VERIFY: on an EXPIRED session whoami PANICS (rc 101, "not a
    # terminal" — it tries to re-prompt without a TTY) and the panic text
    # CONTAINS "idm_admin" — a substring check alone mistakes the panic
    # for a live session. rc 0 AND the name is the only sound shape.
    local who rc
    who="$("${KANIDM_CLI[@]}" self whoami 2>&1)" && rc=0 || rc=$?
    if [[ "${rc}" -ne 0 ]] ||
        ! printf '%s\n' "${who}" | grep -q "idm_admin@"; then
        "${VENV_PYTHON}" "${pack}/kanidm-login-pty.py" "${ADMIN_CRED}" \
            -- "${KANIDM_CLI[@]}" login ||
            die "kanidm idm_admin login failed"
    fi

    # First admin person. T7 LIVE VERIFY: kanidmd recover-account is an
    # ONLINE op for any account (the T6 pin was idm_admin) and prints the
    # new password as `new_password: "<pw>"` — it is the CLI's only
    # non-interactive password setter (`person credential update` is a
    # menu-driven TUI the pty helper cannot drive reliably).
    local get_out create_out
    get_out="$("${KANIDM_CLI[@]}" person get arca_admin 2>&1)"
    if printf '%s\n' "${get_out}" | grep -q "No matching entries"; then
        create_out="$("${KANIDM_CLI[@]}" person create arca_admin \
            "ARCA Administrator" 2>&1)" || true
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "person create arca_admin failed: ${create_out}"
        fi
        log "person arca_admin created"
    elif printf '%s\n' "${get_out}" | grep -qE "ERROR"; then
        die "person get arca_admin failed: ${get_out}"
    fi
    if [[ ! -f "${PEOPLE_ADMIN_CRED}" ]]; then
        local out pw
        out="$(kanidmd recover-account arca_admin 2>/dev/null)" ||
            die "kanidmd recover-account arca_admin failed"
        # Same T6-pinned extraction as idm_admin: the `new_password:` log
        # line, refused when absent or whitespace-bearing.
        pw="$(printf '%s\n' "${out}" | sed -nE 's/.*new_password: "([^"]+)".*/\1/p' | tail -n 1 || true)"
        [[ -n "${pw}" && "${pw}" != *' '* ]] ||
            die "could not extract the arca_admin password from recover-account output"
        install -m 0600 -o root -g root /dev/null "${PEOPLE_ADMIN_CRED}"
        printf 'username: arca_admin\npassword: %s\n' "${pw}" >> "${PEOPLE_ADMIN_CRED}"
        log "arca_admin credential written to ${PEOPLE_ADMIN_CRED} (0600 root, never echoed)"
    fi

    # The admins group + membership. T7 LIVE VERIFY: `group get` on a
    # missing group prints "No matching group '<name>'" — NOT the "No
    # matching entries" string the person/service-account probes use;
    # match both shapes. `group add-members` on an existing member is an
    # ERROR in 1.12.2, so membership is conditional on list-members, not
    # blindly re-added.
    get_out="$("${KANIDM_CLI[@]}" group get admins 2>&1)"
    if printf '%s\n' "${get_out}" | grep -qE "No matching (entries|group)"; then
        create_out="$("${KANIDM_CLI[@]}" group create admins 2>&1)" || true
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "group create admins failed: ${create_out}"
        fi
        log "group admins created"
    elif printf '%s\n' "${get_out}" | grep -qE "ERROR"; then
        die "group get admins failed: ${get_out}"
    fi
    get_out="$("${KANIDM_CLI[@]}" group list-members admins 2>&1)" || true
    if ! printf '%s\n' "${get_out}" | grep -q "arca_admin"; then
        create_out="$("${KANIDM_CLI[@]}" group add-members admins arca_admin 2>&1)" || true
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "group add-members admins arca_admin failed: ${create_out}"
        fi
        log "arca_admin added to the admins group"
    fi

    # The service account's API grants. T7 LIVE VERIFY: a bare service
    # account sees NOTHING over the v1 API (/v1/person -> [], /v1/group/x
    # -> null) — arca-people's directory client needs idm_people_admins
    # (person CRUD + attribute reads) and idm_group_admins (group reads +
    # membership toggles). Idempotent: membership is conditional on
    # list-members (re-adding an existing member is an ERROR in 1.12.2).
    local grp
    for grp in idm_people_admins idm_group_admins; do
        get_out="$("${KANIDM_CLI[@]}" group list-members "${grp}" 2>&1)" || true
        if ! printf '%s\n' "${get_out}" | grep -q "svc_arca_people"; then
            create_out="$("${KANIDM_CLI[@]}" group add-members "${grp}" \
                svc_arca_people 2>&1)" || true
            if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
                die "group add-members ${grp} svc_arca_people failed: ${create_out}"
            fi
            log "svc_arca_people granted ${grp}"
        fi
    done

    # The arca-people OAuth2 client. Posture differs from the kolibri
    # client on purpose: arca-people DOES PKCE (authlib) so PKCE stays
    # REQUIRED, and kanidm's default ES256 is in the service's
    # JWT_ALGORITHMS so legacy crypto stays off. Scope map is the
    # service's own default: openid profile (people attributes come from
    # the directory API, not claims).
    log "ensuring the kanidm OAuth2 client 'arca-people'"
    local secret_out
    get_out="$("${KANIDM_CLI[@]}" system oauth2 get arca-people 2>&1)"
    if printf '%s\n' "${get_out}" | grep -q "No matching entries"; then
        create_out="$("${KANIDM_CLI[@]}" system oauth2 create arca-people \
            "ARCA People" "http://${SITE_DOMAIN}:8084" 2>&1)" || true
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "oauth2 create arca-people failed: ${create_out}"
        fi
        create_out="$("${KANIDM_CLI[@]}" system oauth2 add-redirect-url \
            arca-people "http://${SITE_DOMAIN}:8084/auth/callback" 2>&1)" || true
        if printf '%s\n' "${create_out}" | grep -qE "ERROR"; then
            die "oauth2 add-redirect-url failed: ${create_out}"
        fi
        log "oauth2 client arca-people created"
    elif printf '%s\n' "${get_out}" | grep -qE "ERROR"; then
        die "oauth2 get arca-people failed: ${get_out}"
    fi
    local subcmd out
    for subcmd in \
        "system oauth2 update-scope-map arca-people idm_all_persons openid profile" \
        "system oauth2 disable-consent-prompt arca-people" \
        "system oauth2 prefer-short-username arca-people"; do
        out="$("${KANIDM_CLI[@]}" ${subcmd} 2>&1)" || true
        if printf '%s\n' "${out}" | grep -qE "ERROR"; then
            die "${subcmd} failed: ${out}"
        fi
    done
    # Client secret -> the unit's EnvironmentFile (0600 root; the service
    # reads ARCA_PEOPLE_OIDC_SECRET from the environment). T6-pinned
    # extraction shape (the university client uses the same).
    secret_out="$("${KANIDM_CLI[@]}" system oauth2 show-basic-secret \
        arca-people 2>&1)" || true
    if printf '%s\n' "${secret_out}" | grep -qE "ERROR"; then
        die "show-basic-secret failed: ${secret_out}"
    fi
    local secret tmp
    secret="$(printf '%s\n' "${secret_out}" | grep -oE '[A-Za-z0-9_-]{20,}' | tail -n 1 || true)"
    [[ -n "${secret}" ]] || die "could not extract the arca-people client secret"
    tmp="$(mktemp)"
    printf 'ARCA_PEOPLE_OIDC_SECRET=%s\n' "${secret}" > "${tmp}"
    if [[ -f "${PEOPLE_OIDC_ENV}" ]] && cmp -s "${tmp}" "${PEOPLE_OIDC_ENV}"; then
        rm -f "${tmp}"
        log "  = ${PEOPLE_OIDC_ENV} unchanged"
    else
        install -m 0600 -o root -g root "${tmp}" "${PEOPLE_OIDC_ENV}"
        rm -f "${tmp}"
        log "client secret written to ${PEOPLE_OIDC_ENV} (0600 root, never echoed)"
    fi
}

write_enablement_marker() {
    # Pack-driven hub enablement: compendium-hub.service reads this file
    # as an optional EnvironmentFile and appends the unbraced
    # $ARCA_IDENTITY_ARGS to its ExecStart (Task 4 wires the hub side).
    # The port is the pack's own (packs/identity/pack.yaml, arca-people
    # on 8084). Idempotent: identical content is detected with cmp and
    # left in place, with HUB_MARKER_CHANGED=0 so the hub restart in
    # install_units is skipped.
    log "writing hub enablement marker /etc/arca/identity-enabled"
    install -d -m 0755 /etc/arca
    local tmp
    tmp="$(mktemp)"
    printf '%s\n' \
        'ARCA_IDENTITY_ARGS=--people-url http://127.0.0.1:8084' \
        > "${tmp}"
    if [[ -f /etc/arca/identity-enabled ]] &&
        cmp -s "${tmp}" /etc/arca/identity-enabled; then
        rm -f "${tmp}"
        HUB_MARKER_CHANGED=0
        log "hub restart skipped (marker unchanged)"
        return 0
    fi
    install -m 0644 "${tmp}" /etc/arca/identity-enabled
    rm -f "${tmp}"
    HUB_MARKER_CHANGED=1
}

install_units() {
    local pack="$1"
    log "installing identity units"
    install -m 0644 "${pack}/kanidmd.service" \
        "${pack}/arca-kanidm-backup.service" \
        "${pack}/arca-kanidm-backup.timer" /etc/systemd/system/
    # arca-people (Task 7 wiring): rendered from the template — @SITE_DOMAIN@
    # feeds both the kanidm URL and the OIDC redirect — then cmp-idempotent
    # like render_config: an unchanged unit is left in place (and the
    # running service alone), a changed one restarts.
    local tmp
    tmp="$(mktemp)"
    sed -e "s|@SITE_DOMAIN@|${SITE_DOMAIN}|g" \
        "${pack}/arca-people.service.tmpl" > "${tmp}"
    PEOPLE_UNIT_CHANGED=0
    if [[ -f /etc/systemd/system/arca-people.service ]] &&
        ! cmp -s "${tmp}" /etc/systemd/system/arca-people.service; then
        PEOPLE_UNIT_CHANGED=1
    fi
    install -m 0644 "${tmp}" /etc/systemd/system/arca-people.service
    rm -f "${tmp}"
    systemctl daemon-reload
    systemctl enable kanidmd.service arca-kanidm-backup.timer \
        arca-people.service
    if [[ "${KANIDM_NEEDS_RESTART}" -eq 1 ]]; then
        log "restarting kanidm (package/config/certs changed)"
        systemctl restart kanidmd.service
    else
        # unchanged re-run: start only if not running — never bounce a
        # live IdP (restart re-arms the weekly backup timer regardless).
        systemctl start kanidmd.service
        systemctl restart arca-kanidm-backup.timer
    fi
    if [[ "${PEOPLE_UNIT_CHANGED}" -eq 1 ]]; then
        systemctl restart arca-people.service
    else
        systemctl start arca-people.service
    fi
    # The hub reads the enablement marker at service start, and the base
    # installer restarts the hub BEFORE the pack hook runs — restart it
    # here when the marker is new/changed. An unchanged marker skips the
    # restart and leaves the running hub alone.
    if [[ "${HUB_MARKER_CHANGED}" -eq 1 ]]; then
        systemctl restart compendium-hub.service
    fi
}

main() {
    local pack="${1:?usage: install-identity.sh <pack-dir>}"
    GUEST_ARCH="$(dpkg --print-architecture)"
    case "${GUEST_ARCH}" in
    amd64 | arm64) ;;
    *) die "unsupported guest architecture: ${GUEST_ARCH} (pinned debs cover amd64 + arm64)" ;;
    esac
    load_site_config "${pack}"
    preflight "${pack}"
    install_payload "${pack}"
    # The pty login helper also lands permanently: the university pack's
    # OIDC wiring (install-university.sh) drives `kanidm` as idm_admin
    # through it. cmp-conditional: identical content is left in place.
    if [[ -f "${IDENTITY_DIR}/kanidm-login-pty.py" ]] &&
        cmp -s "${pack}/kanidm-login-pty.py" "${IDENTITY_DIR}/kanidm-login-pty.py"; then
        log "  = kanidm-login-pty.py unchanged"
    else
        install -m 0755 "${pack}/kanidm-login-pty.py" \
            "${IDENTITY_DIR}/kanidm-login-pty.py"
        log "  + kanidm-login-pty.py (the kanidm-login-pty.py helper other pack installers use)"
    fi
    verify_debs
    install_debs
    render_config "${pack}"
    ensure_hosts_entry
    ensure_tls
    bootstrap "${pack}"
    bootstrap_people "${pack}"
    write_enablement_marker
    install_units "${pack}"
    log "done — kanidm on https://${SITE_DOMAIN}:8443 (LDAPS :3636);"
    log "arca-people on http://${SITE_DOMAIN}:8084 (first admin: arca_admin,"
    log "credential ${PEOPLE_ADMIN_CRED} — 0600 root, never echoed);"
    log "ops payload: ${SITE_CERT_DIR}/ca.pem + ca.fingerprint;"
    log "watch: journalctl -u kanidmd.service -f"
}

main "$@"
