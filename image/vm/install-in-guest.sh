#!/usr/bin/env bash
# Guest-side installer for the ARCA x86 VM appliance. Runs INSIDE the VM as
# root (image/provision-vm.sh invokes it via the arca user's passwordless
# sudo). Idempotent: safe to re-run to pick up a new wheel or content.
#
# Usage: install-in-guest.sh <payload-dir>
#   <payload-dir> contains everything provision-vm.sh copied over:
#     compendium-*-py3-none-any.whl            (uv build output)
#     formulary.db                             (pipeline db-build stage)
#     *.zim                                    (pipeline fetch-zim + zims stages:
#                                               wikipedia_*, openstax_*,
#                                               who_guidelines_*, publichealth_*)
#     kiwix-tools_linux-x86_64-3.8.2.tar.gz    (sha256-verified by build-vm.sh)
#     compendium-hub.service, kiwix-serve.service
#     arca-update.service, arca-update.timer   (daily content-update timer)
#     50-arca-update.rules                     (polkit: updater may restart kiwix-serve)
#     manifest.yaml, licenses.yaml             (updater inputs, gate-controlled)
#     bare                                     (optional marker: bare appliance —
#                                               no formulary.db/ZIMs in the payload;
#                                               the installer drops /etc/arca/bare
#                                               and the updater fills content later)
#
# Debian 12 ships Python 3.11 but the compendium wheel requires >=3.12, so
# the venv uses a uv-managed CPython 3.12 under /opt/compendium/python (uv
# verifies its own python downloads; the uv tarball itself is pinned below).
# The Pi systemd units are installed verbatim: the hub's kiwix links are
# same-origin /content/ URLs proxied to the localhost-bound kiwix-serve, so
# the VM needs no unit reconciliation at all.

set -euo pipefail

# --- Pinned versions (bump deliberately, then re-test the whole pipeline) ---
# kiwix-tools x86_64 tarball, copied in by provision-vm.sh. This MUST equal
# KIWIX_TOOLS_SHA256 in image/build-vm.sh (which verified the download on the
# host); it is re-verified here before anything is installed from it.
KIWIX_X86_SHA256="b0ae98dd344aa0469a15ab42feff6d5aafb79541a82fb4e2647c74b073123815"
# uv standalone binary (github.com/astral-sh/uv releases), used to install a
# managed CPython 3.12 and to create/populate the venv. To bump: take the
# newest tag from https://github.com/astral-sh/uv/releases and record
# `curl -fL <tarball-url> | sha256sum` below.
UV_VERSION="0.13.13"
UV_TARBALL="uv-x86_64-unknown-linux-gnu.tar.gz"
UV_URL="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/${UV_TARBALL}"
UV_SHA256="f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9"
# Managed CPython minor version for the venv (wheel requires-python >=3.12).
PYTHON_VERSION="3.12"
# --- End pins ---------------------------------------------------------------

APP_USER="compendium"
APP_DIR="/opt/compendium"
VENV_DIR="/opt/compendium/venv"
PYTHON_INSTALL_DIR="/opt/compendium/python"

WORK_DIR=""
# Bare appliance shape: set from the payload marker in preflight.
BARE=0

log() {
    echo "[install-in-guest] $*"
}

die() {
    echo "[install-in-guest] ERROR: $*" >&2
    exit 1
}

preflight() {
    [[ "${EUID}" -eq 0 ]] || die "must run as root (provision-vm.sh uses sudo)"
    local payload="$1"
    [[ -d "${payload}" ]] || die "payload dir not found: ${payload}"
    local missing=0 f
    for f in compendium-hub.service kiwix-serve.service \
        arca-update.service arca-update.timer 50-arca-update.rules \
        manifest.yaml licenses.yaml; do
        if [[ ! -f "${payload}/${f}" ]]; then
            echo "preflight: missing payload file: ${f}" >&2
            missing=1
        fi
    done
    compgen -G "${payload}/compendium-*-py3-none-any.whl" >/dev/null || {
        echo "preflight: missing payload file: compendium-*-py3-none-any.whl" >&2
        missing=1
    }
    # Bare payloads (provision-vm.sh in --bare mode) carry no content; the
    # appliance fills itself via the updater once online.
    if [[ -f "${payload}/bare" ]]; then
        BARE=1
        log "bare payload: content requirements waived"
    fi
    if ((BARE == 0)); then
        # Content may be in the payload (first run) or already installed by a
        # previous run (provision-vm.sh skips re-copying it).
        if [[ ! -f "${payload}/formulary.db" && ! -f "${APP_DIR}/formulary.db" ]]; then
            echo "preflight: no formulary.db in payload or ${APP_DIR}" >&2
            missing=1
        fi
        if ! compgen -G "${payload}/*.zim" >/dev/null &&
            ! compgen -G "${APP_DIR}/zims/*.zim" >/dev/null; then
            echo "preflight: no ZIMs in payload or ${APP_DIR}/zims" >&2
            missing=1
        fi
    fi
    compgen -G "${payload}/kiwix-tools_linux-x86_64-*.tar.gz" >/dev/null || {
        echo "preflight: missing payload file: kiwix-tools x86_64 tarball" >&2
        missing=1
    }
    ((missing == 0)) || exit 1
    WORK_DIR="$(mktemp -d)"
}

install_packages() {
    # polkitd: arca-update.service runs unprivileged, and its post-swap
    # smoke check restarts kiwix-serve via systemctl — authorized by the
    # scoped polkit rule installed alongside the units.
    log "installing apt packages (curl, ca-certificates, polkitd)"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq curl ca-certificates polkitd
}

install_kiwix() {
    local payload="$1"
    local tarball
    tarball="$(compgen -G "${payload}/kiwix-tools_linux-x86_64-*.tar.gz" | head -n1)"

    log "verifying kiwix-tools tarball sha256"
    echo "${KIWIX_X86_SHA256}  ${tarball}" | sha256sum -c -

    log "installing kiwix-serve + kiwix-manage to /usr/local/bin"
    tar -xzf "${tarball}" -C "${WORK_DIR}"
    local kiwix_dir
    kiwix_dir="${WORK_DIR}/$(basename "${tarball}" .tar.gz)"
    install -m 0755 "${kiwix_dir}/kiwix-serve" /usr/local/bin/kiwix-serve
    install -m 0755 "${kiwix_dir}/kiwix-manage" /usr/local/bin/kiwix-manage

    /usr/local/bin/kiwix-serve --version >/dev/null ||
        die "kiwix-serve --version failed; the installed binary does not run"
}

install_uv() {
    # uv --version prints e.g. "uv 0.13.13 (0f1b2107a 2025-11-01)" — prefix match
    if command -v uv >/dev/null 2>&1 &&
        [[ "$(uv --version)" == "uv ${UV_VERSION}"* ]]; then
        log "uv ${UV_VERSION} already installed"
        return
    fi
    log "installing uv ${UV_VERSION}"
    curl -fL --retry 3 -o "${WORK_DIR}/${UV_TARBALL}" "${UV_URL}"
    echo "${UV_SHA256}  ${WORK_DIR}/${UV_TARBALL}" | sha256sum -c -
    tar -xzf "${WORK_DIR}/${UV_TARBALL}" -C "${WORK_DIR}"
    install -m 0755 "${WORK_DIR}/uv-x86_64-unknown-linux-gnu/uv" /usr/local/bin/uv
}

install_python() {
    # Managed CPython lives under /opt/compendium/python so the `compendium`
    # service user can read it (uv's default would be root's home).
    export UV_PYTHON_INSTALL_DIR="${PYTHON_INSTALL_DIR}"
    log "installing managed CPython ${PYTHON_VERSION} into ${PYTHON_INSTALL_DIR}"
    uv python install "${PYTHON_VERSION}"
}

create_user() {
    if getent passwd "${APP_USER}" >/dev/null; then
        log "user ${APP_USER} already exists"
        return
    fi
    log "creating service user ${APP_USER}"
    useradd --system --home-dir "${APP_DIR}" --shell /usr/sbin/nologin "${APP_USER}"
}

install_app() {
    local payload="$1"
    log "installing compendium wheel into ${VENV_DIR}"
    mkdir -p "${APP_DIR}"
    export UV_PYTHON_INSTALL_DIR="${PYTHON_INSTALL_DIR}"
    if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
        uv venv "${VENV_DIR}" --python "${PYTHON_VERSION}" \
            --python-preference only-managed
    fi
    local wheels=("${payload}"/compendium-*-py3-none-any.whl)
    uv pip install --python "${VENV_DIR}/bin/python" \
        --reinstall-package compendium "${wheels[@]}"
}

install_content() {
    local payload="$1"
    log "installing content into ${APP_DIR}"
    mkdir -p "${APP_DIR}/zims"
    # The schools curriculum (hub --curriculum): tiny, always refreshed.
    if [[ -f "${payload}/curriculum.yaml" ]]; then
        mv -f "${payload}/curriculum.yaml" "${APP_DIR}/curriculum.yaml"
    else
        log "  = curriculum.yaml (already installed)"
    fi
    # The updater's inputs (license-gated manifest + licenses map): tiny,
    # always refreshed so a re-provision converges them like the curriculum.
    # Installed in BOTH shapes — a bare appliance is useless without them.
    local input
    for input in manifest.yaml licenses.yaml; do
        if [[ -f "${payload}/${input}" ]]; then
            mv -f "${payload}/${input}" "${APP_DIR}/${input}"
        else
            log "  = ${input} (already installed)"
        fi
    done
    if ((BARE)); then
        # Bare appliance: no baked content; `compendium.updates apply` (or
        # the daily timer) fills ${APP_DIR}/zims once the appliance is
        # online. kiwix-serve refuses to start without a library.xml, so
        # write an empty-but-valid catalog for it to serve until then; the
        # updater regenerates the catalog as updates land. Only when none
        # exists: a pre-sourced→bare re-provision keeps its ZIMs, and
        # overwriting the catalog would silently drop them from the served
        # library (same don't-destroy-content-on-flag-flip rule as the
        # content path keeping installed ZIMs). The marker file is how
        # provision-vm.sh's health check and the operator docs recognize
        # this shape.
        if [[ -f "${APP_DIR}/library.xml" ]]; then
            log "  = library.xml (existing catalog kept)"
        else
            log "  + empty kiwix catalog (no baked content)"
            cat >"${APP_DIR}/library.xml" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<library version="1.0"/>
EOF
        fi
        install -m 0644 -D /dev/null /etc/arca/bare
        chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
        return
    fi
    # Content is being installed: clear any stale bare marker so a guest
    # first provisioned bare and later re-provisioned with content
    # converges to the pre-sourced shape.
    rm -f /etc/arca/bare
    # move (not copy): the payload and /opt/compendium share the rootfs, and
    # the ZIMs are several GiB — duplicating them would strain the 40G
    # disk. Content already installed by a previous run (not re-copied by
    # provision-vm.sh) is kept as-is.
    if [[ -f "${payload}/formulary.db" ]]; then
        mv -f "${payload}/formulary.db" "${APP_DIR}/formulary.db"
    else
        log "  = formulary.db (already installed)"
    fi
    local zim
    for zim in "${payload}"/*.zim; do
        # unmatched glob = no ZIMs in payload (already installed): skip
        [[ -e "${zim}" ]] || continue
        log "  + $(basename "${zim}")"
        mv -f "${zim}" "${APP_DIR}/zims/"
    done
    # The zims.json catalog drives the hub's titles/language markers; it
    # lives next to the ZIMs (the hub's --zims-dir).
    if [[ -f "${payload}/zims.json" ]]; then
        mv -f "${payload}/zims.json" "${APP_DIR}/zims/zims.json"
    fi
    # Converge on the provisioned content set: a ZIM dropped from the
    # bundle must not linger in the guest (it would be re-added to
    # library.xml on every rebuild).
    if [[ -f "${payload}/zims.expected" ]]; then
        local installed
        for installed in "${APP_DIR}"/zims/*.zim; do
            [[ -e "${installed}" ]] || continue
            if ! grep -qxF "$(basename "${installed}")" "${payload}/zims.expected"; then
                log "  - removing stale $(basename "${installed}")"
                rm -f "${installed}"
            fi
        done
    fi
    if ! compgen -G "${APP_DIR}/zims/*.zim" >/dev/null; then
        die "no ZIMs in ${APP_DIR}/zims after content install"
    fi

    log "building kiwix library catalog"
    rm -f "${APP_DIR}/library.xml"
    for zim in "${APP_DIR}"/zims/*.zim; do
        /usr/local/bin/kiwix-manage "${APP_DIR}/library.xml" add "${zim}"
    done

    chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
}

install_units() {
    local payload="$1"
    log "installing systemd units (Pi units verbatim)"
    install -m 0644 "${payload}/kiwix-serve.service" \
        "${payload}/compendium-hub.service" \
        "${payload}/arca-update.service" \
        "${payload}/arca-update.timer" /etc/systemd/system/

    # The updater runs unprivileged; its post-swap smoke check restarts
    # kiwix-serve via systemctl, authorized by this scoped polkit rule
    # (polkitd is installed in install_packages; it watches rules.d, so
    # no restart is needed).
    install -m 0644 -D "${payload}/50-arca-update.rules" \
        /etc/polkit-1/rules.d/50-arca-update.rules

    # Re-provisioning must converge units installed by earlier runs: drop
    # the pre-proxy COMPENDIUM_HOST drop-in if a previous provision left
    # one behind (the hub's kiwix links are same-origin /content/ now, so
    # the override is dead configuration).
    rm -f /etc/systemd/system/compendium-hub.service.d/compendium-host.conf
    rmdir /etc/systemd/system/compendium-hub.service.d 2>/dev/null || true

    systemctl daemon-reload
    systemctl enable kiwix-serve.service compendium-hub.service arca-update.timer
    # restart (not just start) so re-provisioning picks up the new install;
    # restarting the timer re-arms it without rebooting a long-running guest
    systemctl restart kiwix-serve.service compendium-hub.service arca-update.timer
}

install_packs() {
    local payload="$1"
    # Generic content-pack hook: provision-vm.sh stages each pack the
    # pipeline emitted under <payload>/<pack>/ together with the pack's
    # own guest installer; the base installer just runs it and stays
    # pack-agnostic.
    local hook
    for hook in "${payload}"/*/install-*.sh; do
        [[ -e "${hook}" ]] || continue
        log "running pack installer: $(basename "${hook}")"
        bash "${hook}" "$(dirname "${hook}")"
    done
}

cleanup() {
    local payload="$1"
    # Content was moved out; what remains is the wheel, the kiwix tarball,
    # and the units/rule — safe to drop.
    rm -rf "${payload}" "${WORK_DIR}"
}

main() {
    local payload="${1:?usage: install-in-guest.sh <payload-dir>}"
    preflight "${payload}"
    install_packages
    install_kiwix "${payload}"
    install_uv
    install_python
    create_user
    install_app "${payload}"
    install_content "${payload}"
    install_units "${payload}"
    install_packs "${payload}"
    cleanup "${payload}"
    log "done"
}

main "$@"
