#!/usr/bin/env bash
# Provision the running ARCA x86 VM (built by image/build-vm.sh) into a
# working appliance: pushes the built compendium wheel, the pilot content
# (formulary.db + ZIMs), any content-pack payloads the pipeline emitted
# (data/<pack>/ + the pack's image-side files, e.g. the university pack),
# the sha256-verified kiwix-tools x86_64 tarball, and
# the systemd units over SSH, then runs image/vm/install-in-guest.sh in the
# guest via the arca user's passwordless sudo.
#
# Usage: provision-vm.sh [--content-dir DIR]   (default: data/)
#
# Bare appliances (built with `build-vm.sh --bare`, recorded at
# data/vm/bare) are provisioned with NO content: the content preflight and
# the content copy are skipped, the guest installer drops /etc/arca/bare,
# and the health check proves the update machinery instead of the content.
# The appliance then fills itself via `compendium.updates apply` (or the
# daily arca-update.timer) once it has internet.
#
# Prerequisites:
#   - the VM is booted (image/build-vm.sh)
#   - the wheel is built (uv build -> dist/compendium-*-py3-none-any.whl)
#   - pre-sourced only: the content pipeline has run (data/formulary.db,
#     data/zims/*.zim)
#
# The provisioner waits for ssh to come up (bounded retry), then gates on
# `cloud-init status --wait` before touching anything (Review Focus 2):
# cloud-init is what creates the arca user and finishes first-boot setup, so
# provisioning any earlier races it.
#
# After provisioning, on the host:
#   hub          http://127.0.0.1:8081   (browse here; kiwix content is
#                                         served through its /content/ proxy)
# kiwix-serve binds the guest's loopback; debug it over ssh
# (curl http://127.0.0.1:8080/ inside the guest).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

VM_DIR="${REPO_ROOT}/data/vm"
SSH_KEY="${VM_DIR}/ssh_key"
SSH_PORT=2222
SSH_TARGET="arca@127.0.0.1"
GUEST_STAGE="/home/arca/provision"

# Same tarball build-vm.sh downloaded and sha256-verified into data/vm/ —
# it is copied to the guest as-is, never re-downloaded there.
KIWIX_TOOLS_VERSION="3.8.2"
KIWIX_TOOLS_TARBALL="kiwix-tools_linux-x86_64-${KIWIX_TOOLS_VERSION}.tar.gz"

CONTENT_DIR="${REPO_ROOT}/data"

# Distribution shape: build-vm.sh records it at data/vm/bare (read in main).
BARE=0

SSH_OPTS=(
    -i "${SSH_KEY}"
    -p "${SSH_PORT}"
    -o BatchMode=yes
    -o StrictHostKeyChecking=accept-new
    -o "UserKnownHostsFile=${VM_DIR}/known_hosts"
    -o ConnectTimeout=5
)
SCP_OPTS=(
    -i "${SSH_KEY}"
    -P "${SSH_PORT}"
    -o BatchMode=yes
    -o StrictHostKeyChecking=accept-new
    -o "UserKnownHostsFile=${VM_DIR}/known_hosts"
)

log() {
    echo "[provision-vm] $*"
}

die() {
    echo "[provision-vm] ERROR: $*" >&2
    exit 1
}

preflight() {
    local missing=0 tool
    for tool in ssh scp curl sha256sum uv; do
        if ! command -v "${tool}" >/dev/null 2>&1; then
            echo "preflight: missing required tool: ${tool}" >&2
            missing=1
        fi
    done
    if [[ ! -f "${SSH_KEY}" ]]; then
        echo "preflight: no ssh key at ${SSH_KEY} — run image/build-vm.sh first" >&2
        missing=1
    fi
    if compgen -G "${REPO_ROOT}/dist/compendium-*-py3-none-any.whl" >/dev/null; then
        # Freshness: dist/ accumulates builds, so the newest wheel can still
        # predate the current src/ — and the guest would install a build
        # older than the code it must run (then reject new payloads deep
        # into the provision). Same newest-by-mtime selection as
        # copy_payload's `ls -t | head -n1`.
        local wheel
        wheel="$(ls -t "${REPO_ROOT}"/dist/compendium-*-py3-none-any.whl | head -n1)"
        if find "${REPO_ROOT}/src" -type f -newer "${wheel}" -print -quit | grep -q .; then
            echo "preflight: stale dist wheel: $(basename "${wheel}") is older than the newest src/ file — run: uv build" >&2
            missing=1
        fi
    else
        echo "preflight: no wheel in dist/ — run: uv build" >&2
        missing=1
    fi
    # Bare appliances ship no content: the pipeline output is only required
    # for the pre-sourced shape.
    if ((BARE == 0)); then
        if [[ ! -f "${CONTENT_DIR}/formulary.db" ]]; then
            echo "preflight: no ${CONTENT_DIR}/formulary.db — run the content pipeline" >&2
            missing=1
        fi
        if ! compgen -G "${CONTENT_DIR}/zims/*.zim" >/dev/null; then
            echo "preflight: no ZIMs in ${CONTENT_DIR}/zims/" >&2
            missing=1
        fi
    fi
    if [[ ! -f "${VM_DIR}/${KIWIX_TOOLS_TARBALL}" ]]; then
        echo "preflight: no ${KIWIX_TOOLS_TARBALL} in data/vm/ — run image/build-vm.sh first" >&2
        missing=1
    fi
    ((missing == 0)) || exit 1
}

guest_ssh() {
    # SC2029: client-side expansion is intended — callers pass fully-formed
    # remote command strings (no untrusted input reaches them).
    # shellcheck disable=SC2029
    ssh "${SSH_OPTS[@]}" "${SSH_TARGET}" "$@"
}

wait_for_ssh() {
    # Bounded retry while sshd comes up after boot (KVM boot + cloud-init's
    # first-boot work can take a minute or two).
    local max_attempts=90 attempt
    for attempt in $(seq 1 "${max_attempts}"); do
        if guest_ssh true 2>/dev/null; then
            log "ssh is up (attempt ${attempt}/${max_attempts})"
            return
        fi
        sleep 2
    done
    die "ssh never came up on 127.0.0.1:${SSH_PORT} after $((max_attempts * 2))s — is the VM running (image/build-vm.sh)?"
}

wait_for_cloud_init() {
    # Review Focus 2: do not provision until cloud-init has fully finished
    # (it creates the arca user, grows the rootfs, etc.). --wait blocks in
    # the guest; `timeout` bounds it from the host side.
    log "waiting for cloud-init to finish"
    local out
    if ! out="$(timeout 300 ssh "${SSH_OPTS[@]}" "${SSH_TARGET}" \
        cloud-init status --wait 2>&1)"; then
        die "cloud-init did not finish cleanly: ${out}"
    fi
    [[ "${out}" == *"status: done"* ]] ||
        die "unexpected cloud-init status: ${out}"
    log "cloud-init: status: done"
}

# Skip re-copying multi-GB files the guest already has from a previous
# provision run (same byte size = same pipeline output for our purposes).
remote_size() {
    guest_ssh "stat -c %s '$1' 2>/dev/null || echo 0"
}

# Directory analogue of remote_size for size-gating pack media trees
# (empty output when the directory does not exist).
remote_file_sizes() {
    # The regular files' sizes, one per line (summed on the host — no
    # remote awk quoting to get wrong). NOT `du`: directory apparent
    # sizes depend on creation history (deleting entries does not shrink
    # a dir's size on ext4), so du totals drift between the host tree and
    # its pushed copy and the size-gate misfires (T6 live finding: every
    # re-provision re-pushed 9 GiB of media).
    guest_ssh "find '$1' -type f -printf '%s\\n' 2>/dev/null"
}

# A payload file counts as present if it is still staged OR a previous run
# already installed it under /opt/compendium (the installer moves content
# out of the staging dir, so the staged copy is gone after a successful run).
copy_if_changed() {
    local src="$1" installed="$2"
    local base size
    base="$(basename "${src}")"
    size="$(stat -c %s "${src}")"
    if [[ "$(remote_size "${GUEST_STAGE}/${base}")" == "${size}" ]] ||
        [[ "$(remote_size "${installed}")" == "${size}" ]]; then
        log "  = ${base} (already in guest, ${size} bytes)"
        return
    fi
    log "  > ${base} (${size} bytes)"
    scp "${SCP_OPTS[@]}" "${src}" "${SSH_TARGET}:${GUEST_STAGE}/${base}"
}

# Appliance-level site config (identity pack, Task 3): when appliance.yaml
# declares a site_domain, stage it for the guest's pack installers as
# site.env (compendium.packs site-env renders validated KEY=VALUE lines;
# validated domains are [a-z0-9.-], safe to source). No site_domain -> no
# site.env -> the identity installer skips (ruling IN-R2: packs land dark
# until appliance.yaml enables them); a present-but-empty domain in a
# site.env is a misconfiguration the installer refuses loudly.
push_site_config() {
    local site_env
    site_env="$(cd "${REPO_ROOT}" && uv run python -m compendium.packs site-env \
        appliance.yaml packs/)" || die "compendium.packs site-env failed"
    if [[ -n "${site_env}" ]]; then
        log "  > site.env ($(printf '%s\n' "${site_env}" | head -n 1))"
        local tmp
        tmp="$(mktemp)"
        printf '%s\n' "${site_env}" > "${tmp}"
        scp "${SCP_OPTS[@]}" "${tmp}" "${SSH_TARGET}:${GUEST_STAGE}/site.env"
        rm -f "${tmp}"
    else
        guest_ssh "rm -f '${GUEST_STAGE}/site.env'"
    fi
}

# Generic content-pack hook (university pack, Task 4): a pack ships when
# the pipeline emitted data/<pack>/ AND the repo carries the pack's
# guest-side installer image/<pack>/install-<pack>.sh. Everything
# pack-specific — units, import scripts, which media trees — lives in the
# pack's own files (image/<pack>/, data/<pack>/); this function only moves
# bytes and knows nothing about any particular pack.
push_pack_payloads() {
    # Iterate the IMAGE-side installers: a pack ships when the repo carries
    # image/<pack>/install-<pack>.sh — content packs (a university payload
    # from the pipeline) AND system packs alike (notify has no data/<pack>/
    # at all; keying off data/ dirs silently skipped it, T6 live finding).
    # The pipeline payload (data/<pack>/) is pushed when present.
    local payload_dir pack hook rel name size
    for hook in "${SCRIPT_DIR}"/*/install-*.sh; do
        [[ -e "${hook}" ]] || continue
        pack="$(basename "$(dirname "${hook}")")"
        # image/vm/install-in-guest.sh is the BASE guest installer, not a
        # pack — and data/vm/ holds the VM disk image (T6 live finding:
        # treating it as a pack started pushing a 60G qcow2 into the
        # guest, filling the rootfs).
        [[ "${pack}" == "vm" ]] && continue
        payload_dir="${CONTENT_DIR}/${pack}/"
        log "staging pack payload '${pack}' in guest"
        # The pack's image-side files (guest installer, units, scripts,
        # and subdirs — e.g. the university pack's arca_oidc_shim
        # package) are small: always refresh so edits take effect. The
        # staged copy is rebuilt from scratch each provision: a plain
        # non-recursive glob aborts on subdirectories (review finding),
        # and stale files from a shrunk pack must not linger either.
        guest_ssh "rm -rf '${GUEST_STAGE}/${pack}'"
        scp -r "${SCP_OPTS[@]}" "${SCRIPT_DIR}/${pack}" \
            "${SSH_TARGET}:${GUEST_STAGE}/"
        guest_ssh "mkdir -p '${GUEST_STAGE}/${pack}/payload' '${GUEST_STAGE}/${pack}/media'"
        if [[ -d "${payload_dir}" ]]; then
            # The pipeline payload (filtered channel dbs, manifests, the
            # pinned runtime) is a few hundred MB over localhost: always
            # refresh, like formulary.db, so a rebuilt payload never goes
            # stale in the guest.
            tar -C "${payload_dir}" -cf - . |
                guest_ssh "tar -C '${GUEST_STAGE}/${pack}/payload' -xf -"
        fi
        # Media trees are GiB: size-gated like the ZIMs — a tree the guest
        # already holds (same byte count, staged or installed) is skipped.
        if [[ -f "${payload_dir}/media-sources.txt" ]]; then
            # mapfile into an array, NOT `while read < file`: every
            # guest_ssh call in the loop body reads stdin, and with the
            # list file redirected as the loop's stdin the first ssh
            # swallows all remaining lines (T6 live-run finding: only
            # the first media tree was ever pushed).
            local rels=()
            mapfile -t rels <"${payload_dir}/media-sources.txt"
            local rel
            for rel in "${rels[@]}"; do
                [[ -n "${rel}" ]] || continue
                name="$(basename "${rel}")"
                if [[ ! -d "${CONTENT_DIR}/${rel}" ]]; then
                    log "  ! ${rel}/ listed in media-sources.txt but missing on the host — skipped"
                    continue
                fi
                size="$(find "${CONTENT_DIR}/${rel}" -type f -printf '%s\n' | awk '{s+=$1} END{print s}')"
                if [[ "$(remote_file_sizes "/opt/compendium/${pack}/media/${name}" | awk '{s+=$1} END{print s}')" == "${size}" ]] ||
                    [[ "$(remote_file_sizes "${GUEST_STAGE}/${pack}/media/${name}" | awk '{s+=$1} END{print s}')" == "${size}" ]]; then
                    log "  = media/${name} (already in guest, ${size} bytes)"
                    continue
                fi
                log "  > media/${name} (${size} bytes)"
                guest_ssh "mkdir -p '${GUEST_STAGE}/${pack}/media/${name}'"
                tar -C "${CONTENT_DIR}/${rel}" -cf - . |
                    guest_ssh "tar -C '${GUEST_STAGE}/${pack}/media/${name}' -xf -"
            done
        fi
    done
}

copy_payload() {
    log "staging payload in guest at ${GUEST_STAGE}"
    guest_ssh "mkdir -p '${GUEST_STAGE}'"

    # The wheel is tiny and a rebuild can keep the same size: always refresh.
    # The kiwix tarball (21 MB) also always copies — cheap over localhost.
    # The guest re-verifies the tarball's sha256 before installing.
    # dist/ accumulates builds across runs: pick the NEWEST wheel by mtime
    # (ls -t) so a stale build is never pushed to the guest.
    local wheel
    wheel="$(ls -t "${REPO_ROOT}"/dist/compendium-*-py3-none-any.whl | head -n1)"
    log "  > $(basename "${wheel}") + ${KIWIX_TOOLS_TARBALL} + curriculum.yaml"
    scp "${SCP_OPTS[@]}" "${wheel}" "${VM_DIR}/${KIWIX_TOOLS_TARBALL}" \
        "${REPO_ROOT}/curriculum.yaml" \
        "${SSH_TARGET}:${GUEST_STAGE}/"

    if ((BARE)); then
        # Payload marker: the guest installer drops /etc/arca/bare and skips
        # its content steps. No content payload crosses in this shape.
        log "  > bare (payload marker: no content in this shape)"
        guest_ssh "touch '${GUEST_STAGE}/bare'"
    else
        guest_ssh "rm -f '${GUEST_STAGE}/bare'"
        # formulary.db (~11 MB) always copies — never size-gated: a pipeline
        # re-run can change the sqlite without changing its byte size, and a
        # skipped copy would serve stale dosing data.
        log "  > formulary.db"
        scp "${SCP_OPTS[@]}" "${CONTENT_DIR}/formulary.db" \
            "${SSH_TARGET}:${GUEST_STAGE}/"

        local zim
        for zim in "${CONTENT_DIR}"/zims/*.zim; do
            copy_if_changed "${zim}" "/opt/compendium/zims/$(basename "${zim}")"
        done
        # The zims.json catalog (hub titles + language markers) is tiny: always
        # refresh so hub metadata tracks the content set.
        if [[ -f "${CONTENT_DIR}/zims/zims.json" ]]; then
            scp "${SCP_OPTS[@]}" "${CONTENT_DIR}/zims/zims.json" \
                "${SSH_TARGET}:${GUEST_STAGE}/"
        fi
        # Expected-ZIM list: the guest installer deletes anything in
        # /opt/compendium/zims that is NOT on this list, so re-provisioning
        # converges the appliance to exactly this content set instead of
        # serving ZIMs dropped from the bundle forever.
        local expected_list
        expected_list="$(mktemp)"
        (cd "${CONTENT_DIR}/zims" && printf '%s\n' ./*.zim | sed 's|^\./||') \
            >"${expected_list}"
        scp "${SCP_OPTS[@]}" "${expected_list}" \
            "${SSH_TARGET}:${GUEST_STAGE}/zims.expected"
        rm -f "${expected_list}"
        # Content packs (university pack, Task 4): push each pack payload
        # the pipeline emitted; the guest installer's generic hook runs
        # the pack's own installer. Site config (identity pack, Task 3)
        # rides along when appliance.yaml declares a site_domain.
        push_pack_payloads
        push_site_config
    fi
    # Small files: always refresh so edits to units/installer and the
    # updater's license-gated inputs (manifest + licenses map) take effect.
    scp "${SCP_OPTS[@]}" \
        "${SCRIPT_DIR}/vm/install-in-guest.sh" \
        "${SCRIPT_DIR}/compendium-hub.service" \
        "${SCRIPT_DIR}/kiwix-serve.service" \
        "${SCRIPT_DIR}/systemd/arca-update.service" \
        "${SCRIPT_DIR}/systemd/arca-update.timer" \
        "${SCRIPT_DIR}/polkit/50-arca-update.rules" \
        "${REPO_ROOT}/manifest.yaml" \
        "${REPO_ROOT}/licenses.yaml" \
        "${SSH_TARGET}:${GUEST_STAGE}/"
}

run_installer() {
    log "running guest installer (root via arca's passwordless sudo)"
    guest_ssh "sudo bash '${GUEST_STAGE}/install-in-guest.sh' '${GUEST_STAGE}'"
}

seed_update_state() {
    # Bare appliances ship no content: their managed set starts empty and
    # the updater grows it as updates land.
    if ((BARE)); then
        return
    fi
    # Content-quality Task 6: seed the updater state's managed set — the
    # ZIMs this bundle shipped are owned by the bundle/updater, so when a
    # source later leaves the manifest, `compendium.updates apply`
    # garbage-collects its ZIM (Review Focus 4: files never seeded are
    # never touched). The guest's own updater derives which installed
    # ZIMs the manifest ships (payload-zim sources only), so the seed rule
    # can never drift from the GC rule; runs as the compendium user so the
    # state file stays writable by the unprivileged update timer.
    log "seeding updater managed set from the installed ZIMs"
    guest_ssh "sudo -u compendium /opt/compendium/venv/bin/python -m compendium.updates seed-managed --manifest /opt/compendium/manifest.yaml --licenses /opt/compendium/licenses.yaml --zims-dir /opt/compendium/zims --state /opt/compendium/updates-state.json"
}

verify_services() {
    # The guest installer marks bare appliances; the health check branches
    # on that marker — content smoke is meaningless with no baked content.
    if guest_ssh "test -f /etc/arca/bare" 2>/dev/null; then
        verify_bare
        return
    fi
    # The installer restarts the units; give them a bounded window to bind,
    # then prove the hub answers through the localhost forward AND that the
    # /content/ proxy chain (hub -> loopback kiwix) serves a real article.
    local max_attempts=30 attempt
    for attempt in $(seq 1 "${max_attempts}"); do
        if curl -fsS -o /dev/null --max-time 5 "http://127.0.0.1:8081/" 2>/dev/null &&
            curl -fsS -o /dev/null --max-time 10 \
                "http://127.0.0.1:8081/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol" \
                2>/dev/null; then
            log "hub (8081) answers on 127.0.0.1 and serves kiwix via /content/"
            return
        fi
        sleep 2
    done
    die "hub did not answer on 127.0.0.1:8081 (or the /content/ proxy failed) — check: ssh -i ${SSH_KEY} -p ${SSH_PORT} ${SSH_TARGET} 'systemctl status kiwix-serve compendium-hub'"
}

verify_bare() {
    # Bare sanity instead of content smoke: kiwix-serve answers with its
    # (empty) catalog on the guest's loopback, the hub unit is up, and the
    # updater CLI — the appliance's way to fill itself — loads. The hub's
    # pages need formulary.db, so they are NOT curled here; they come alive
    # with the first `compendium.updates apply`.
    local max_attempts=30 attempt
    for attempt in $(seq 1 "${max_attempts}"); do
        if guest_ssh "curl -fsS -o /dev/null --max-time 5 http://127.0.0.1:8080/" 2>/dev/null; then
            break
        fi
        sleep 2
    done
    guest_ssh "curl -fsS -o /dev/null --max-time 5 http://127.0.0.1:8080/" ||
        die "kiwix-serve did not answer on the guest's loopback (8080) — check: ssh -i ${SSH_KEY} -p ${SSH_PORT} ${SSH_TARGET} 'systemctl status kiwix-serve'"
    guest_ssh "systemctl is-active --quiet kiwix-serve compendium-hub" ||
        die "kiwix-serve/compendium-hub not active in the guest"
    guest_ssh "/opt/compendium/venv/bin/python -m compendium.updates check --help" \
        >/dev/null ||
        die "the updater CLI does not run in the guest"
    log "bare appliance: kiwix-serve answers, hub unit active, updater CLI loads"
}

main() {
    while (($# > 0)); do
        case "$1" in
            --content-dir)
                CONTENT_DIR="$(cd "${2:?--content-dir needs a directory}" && pwd)"
                shift 2
                ;;
            *)
                echo "usage: $0 [--content-dir DIR]" >&2
                exit 2
                ;;
        esac
    done

    # build-vm.sh records the distribution shape at data/vm/bare.
    if [[ -f "${VM_DIR}/bare" ]]; then
        BARE=1
        log "bare appliance (build-vm.sh --bare): no content will be shipped"
    fi

    preflight
    wait_for_ssh
    wait_for_cloud_init
    copy_payload
    run_installer
    seed_update_state
    verify_services

    if ((BARE)); then
        log "done — fill the appliance: ssh in and 'sudo systemctl start arca-update.service'"
        log "(or let the daily arca-update.timer do it once the appliance is online)"
    else
        log "done — full check: HUB_PORT=8081 ${SCRIPT_DIR}/smoke-test.sh 127.0.0.1"
        log "browse the appliance: http://127.0.0.1:8081"
    fi
}

main "$@"
