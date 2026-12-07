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
# --- End pins ---------------------------------------------------------------

PACK_USER="kolibri"
KOLIBRI_HOME="/var/lib/kolibri"
UNIVERSITY_DIR="/opt/compendium/university"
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
    write_enablement_marker
    install_units "${pack}"
    log "done — the first import runs in the background;"
    log "watch: journalctl -u arca-university-import.service -f"
}

main "$@"
