#!/usr/bin/env bash
# Build a flashable Raspberry Pi appliance image for the offline medical
# compendium: kiwix-serve on :8080 (Wikipedia medicine ZIMs) and the
# compendium hub on :80, serving a LAN with zero internet access.
#
# Usage: build-image.sh [--bare] <content-dir> <out-img>
#        build-image.sh --bare <out-img>
#   <content-dir> is the content pipeline's output directory and must contain:
#     formulary.db       (pipeline db-build stage)
#     zims/*.zim         (pipeline fetch-zim + zims stages: Wikipedia medicine
#                         EN/ES plus the wave-1 OpenStax/WHO/public-health ZIMs)
#   A library.xml in the content dir is NOT used: the kiwix catalog is
#   rebuilt inside the image so its paths point at /opt/compendium/zims.
#
# --bare builds a BARE appliance instead: app + updater inputs (manifest,
# licenses, curriculum), an empty kiwix catalog, the update timer, and the
# /etc/arca/bare marker — no baked content. The appliance fills itself via
# `compendium.updates apply` (or the daily arca-update.timer) once online;
# no <content-dir> is taken or required.
#
# The script downloads Raspberry Pi OS Lite (arm64), grows the image (the
# content does not fit the stock rootfs), loop-mounts it, installs
# kiwix-serve (official arm64 release binary), this repo's wheel (into a venv
# inside the image, via qemu chroot), and the content, then enables the two
# service units plus the daily arca-update.timer. No pi-gen; direct image modification only.
#
# Runs on an x86_64 or arm64 Linux build host WITH internet; the finished
# appliance needs none.

set -euo pipefail

# --- Pinned versions (bump deliberately, then re-test the whole pipeline) ---
# Raspberry Pi OS Lite arm64 base image. To bump: browse
#   https://downloads.raspberrypi.com/raspios_lite_arm64/images/
# pick a newer dated directory, and copy its .img.xz name here. The matching
# .sha256 published next to it is downloaded and verified automatically.
RASPBIOS_IMAGE_DATE="2026-12-04"
RASPBIOS_IMG="2026-12-04-raspios-trixie-arm64-lite.img.xz"
RASPBIOS_URL="https://downloads.raspberrypi.com/raspios_lite_arm64/images/raspios_lite_arm64-${RASPBIOS_IMAGE_DATE}/${RASPBIOS_IMG}"
# kiwix-tools official release (kiwix-serve + kiwix-manage), arm64 glibc
# build. To bump: check https://download.kiwix.org/release/kiwix-tools/ for
# the newest kiwix-tools_linux-aarch64-<version>.tar.gz, and record its
# sha256 (`curl -fL <url> | sha256sum`) in KIWIX_TOOLS_SHA256 below.
KIWIX_TOOLS_VERSION="3.8.2"
KIWIX_TOOLS_TARBALL="kiwix-tools_linux-aarch64-${KIWIX_TOOLS_VERSION}.tar.gz"
KIWIX_TOOLS_URL="https://download.kiwix.org/release/kiwix-tools/${KIWIX_TOOLS_TARBALL}"
KIWIX_TOOLS_SHA256="a9898fc5363437327350db669bbc03dcc7ecfd498dae727d7184bebe77019514"
# --- End pins ---------------------------------------------------------------

# How much to grow the image file before mounting. Stock Pi OS Lite leaves
# only ~1.2-1.5 GB free in the rootfs; the wave-1 content payload (~3.4 GiB
# of ZIMs) plus the venv and apt packages needs ~4.5 GB more, and the wave-2
# content lanes grow the payload further — 40G leaves comfortable headroom
# for logs and future content.
IMAGE_GROW_SIZE="40G"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
WORK_DIR="${SCRIPT_DIR}/.build"

APP_DIR="/opt/compendium"
APP_USER="compendium"
APPLIANCE_HOSTNAME="compendium"

CONTENT_DIR=""
OUT_IMG=""
LOOP_DEV=""
ROOTFS_MNT=""
RESOLV_CONF_LINK=""
# Distribution shape: --bare builds an appliance with no baked content.
BARE=0

log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    cat >&2 <<EOF
usage: $0 [--bare] <content-dir> <out-img>
       $0 --bare <out-img>
  <content-dir>  pipeline output dir: formulary.db + zims/*.zim
  <out-img>      path for the finished flashable image
  --bare         no baked content; the appliance fills itself via the
                 update timer once online (takes no <content-dir>)
EOF
    exit 2
}

# Best-effort teardown, used by unmount_image() and the EXIT trap so a
# failure halfway through never leaves loop devices or bind mounts behind.
do_unmount() {
    if [[ -n "${ROOTFS_MNT}" ]]; then
        local bind
        for bind in run sys proc dev/pts dev; do
            sudo umount -l "${ROOTFS_MNT}/${bind}" 2>/dev/null || true
        done
        sudo umount -l "${ROOTFS_MNT}" 2>/dev/null || true
        ROOTFS_MNT=""
    fi
    if [[ -n "${LOOP_DEV}" ]]; then
        sudo losetup -d "${LOOP_DEV}" 2>/dev/null || true
        LOOP_DEV=""
    fi
}

cleanup() {
    local rc=$?
    do_unmount
    exit "${rc}"
}
trap cleanup EXIT

preflight() {
    if ((BARE)); then
        [[ $# -eq 1 ]] || usage
        OUT_IMG="$1"
    else
        [[ $# -eq 2 ]] || usage
        CONTENT_DIR="$(cd "$1" 2>/dev/null && pwd)" || die "content dir not found: $1"
        OUT_IMG="$2"
    fi

    local cmd
    for cmd in curl xz sudo uv qemu-aarch64-static truncate parted e2fsck resize2fs; do
        command -v "${cmd}" >/dev/null 2>&1 || die \
            "required tool '${cmd}' not found on PATH.
  On Debian/Ubuntu: sudo apt install curl xz-utils parted e2fsprogs qemu-user-static binfmt-support
  (truncate is in coreutils, installed by default)
  uv: https://docs.astral.sh/uv/getting-started/installation/"
    done

    # The pilot ZIMs are pre-built, but the content pipeline (Task 7) and the
    # image pipeline are operated together; refuse to build without the ZIM
    # toolchain present so a half-provisioned build host fails loudly here.
    zimwriterfs --version >/dev/null 2>&1 || die \
        "zimwriterfs not found or not runnable.
  Install it from the openZIM releases:
    https://download.openzim.org/release/zimwriterfs/"

    # sudo must work non-interactively from here on (loop mounts, chroot).
    sudo -v || die "sudo credentials required; this script loop-mounts images"

    # kiwix-serve is an arm64 binary and cannot run --version on an x86_64
    # build host; instead prove the pinned release is downloadable now.
    curl -fsSLI --max-time 30 -o /dev/null "${KIWIX_TOOLS_URL}" || die \
        "pinned kiwix-tools release not downloadable: ${KIWIX_TOOLS_URL}
  Check the version pin at the top of this script."

    # The chroot runs arm64 binaries on the build host via binfmt_misc.
    [[ -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]] || die \
        "qemu-aarch64 binfmt handler not registered; the arm64 chroot cannot run.
  On Debian/Ubuntu: sudo apt install qemu-user-static binfmt-support
  (or: sudo systemctl restart systemd-binfmt)"

    # The content dir is the pipeline's output directory (runbook §1):
    # formulary.db at the top level, ZIMs under zims/. Bare appliances
    # take no content dir, so these checks apply to the pre-sourced
    # shape only.
    if ((BARE == 0)); then
        [[ -f "${CONTENT_DIR}/formulary.db" ]] || die \
            "content dir is missing formulary.db (build it with the content pipeline)"
        compgen -G "${CONTENT_DIR}/zims/wikipedia_en_medicine_*.zim" >/dev/null || die \
            "content dir is missing zims/wikipedia_en_medicine_*.zim (run the pipeline first)"
        compgen -G "${CONTENT_DIR}/zims/wikipedia_es_medicine_*.zim" >/dev/null || die \
            "content dir is missing zims/wikipedia_es_medicine_*.zim (run the pipeline first)"

        # License gate: Hesperian content is excluded from the pilot bundle
        # (redistribution permission pending); refuse to ship it by accident.
        local zim
        for zim in "${CONTENT_DIR}"/zims/*.zim; do
            [[ -e "${zim}" ]] || continue
            [[ "${zim,,}" != *hesperian* ]] || die \
                "refusing to ship Hesperian content (${zim##*/}): redistribution license pending"
        done
    fi

    log "preflight ok"
}

download_base_image() {
    mkdir -p "${WORK_DIR}"
    local img_xz="${WORK_DIR}/${RASPBIOS_IMG}"

    if [[ ! -f "${img_xz}" ]]; then
        log "downloading ${RASPBIOS_URL}"
        curl -fL --retry 3 -C - -o "${img_xz}" "${RASPBIOS_URL}"
    else
        log "reusing cached ${img_xz}"
    fi

    log "verifying sha256 against the published checksum"
    curl -fsSL "${RASPBIOS_URL}.sha256" \
        | { read -r expected _; echo "${expected}  ${img_xz}"; } \
        | (cd "${WORK_DIR}" && sha256sum -c -) \
        || die "base image checksum mismatch; delete ${img_xz} and retry"

    log "decompressing base image"
    xz -dk -T0 "${img_xz}"

    log "downloading kiwix-tools ${KIWIX_TOOLS_VERSION}"
    if [[ ! -f "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" ]]; then
        curl -fL --retry 3 -C - -o "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" "${KIWIX_TOOLS_URL}"
    else
        log "reusing cached ${WORK_DIR}/${KIWIX_TOOLS_TARBALL}"
    fi

    log "verifying kiwix-tools sha256 against the pinned checksum"
    echo "${KIWIX_TOOLS_SHA256}  ${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" \
        | sha256sum -c - \
        || die "kiwix-tools checksum mismatch; delete ${WORK_DIR}/${KIWIX_TOOLS_TARBALL} and retry"

    tar -tzf "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" | grep -q 'kiwix-serve' || die \
        "${KIWIX_TOOLS_TARBALL} does not contain kiwix-serve"

    log "building compendium wheel"
    (cd "${REPO_ROOT}" && uv build --wheel --out-dir "${WORK_DIR}/dist")
}

# Stock Pi OS Lite leaves ~1.2-1.5 GB free in the rootfs — far too small
# for the content payload. Grow the image file, then partition 2; the
# filesystem itself is resized on the loop device in mount_image().
grow_image() {
    local img="${WORK_DIR}/${RASPBIOS_IMG%.xz}"
    [[ -f "${img}" ]] || die "decompressed image missing: ${img}"

    log "growing image file by ${IMAGE_GROW_SIZE}"
    truncate -s "+${IMAGE_GROW_SIZE}" "${img}"

    # parted's resizepart keeps the partition start and works fully
    # non-interactively with -s (fdisk would need scripted input).
    log "growing root partition (2) to fill the image"
    sudo parted -s "${img}" resizepart 2 100%
}

mount_image() {
    local img="${WORK_DIR}/${RASPBIOS_IMG%.xz}"
    [[ -f "${img}" ]] || die "decompressed image missing: ${img}"

    log "loop-mounting ${img##*/}"
    LOOP_DEV="$(sudo losetup --find --show --partscan "${img}")"
    local rootfs="${LOOP_DEV}p2"
    # Wait for the partition node to appear.
    local tries=0
    until [[ -b "${rootfs}" ]]; do
        tries=$((tries + 1))
        [[ ${tries} -lt 20 ]] || die "partition ${rootfs} never appeared"
        sleep 0.5
    done

    ROOTFS_MNT="${WORK_DIR}/mnt"
    mkdir -p "${ROOTFS_MNT}"

    # Grow the root filesystem into the space grow_image() added to
    # partition 2, before anything is installed onto it.
    log "resizing the root filesystem to fill partition 2"
    local fsck_rc=0
    sudo e2fsck -f -y "${rootfs}" || fsck_rc=$?
    # e2fsck exit codes 0 (clean) and 1 (errors corrected) are success.
    (( fsck_rc <= 1 )) || die "e2fsck failed on ${rootfs} (exit ${fsck_rc})"
    sudo resize2fs "${rootfs}"

    sudo mount "${rootfs}" "${ROOTFS_MNT}"
}

# Run a command inside the arm64 rootfs via qemu binfmt.
in_chroot() {
    sudo chroot "${ROOTFS_MNT}" "$@"
}

install_packages() {
    log "preparing qemu chroot"
    sudo cp "$(command -v qemu-aarch64-static)" "${ROOTFS_MNT}/usr/bin/"
    local bind
    for bind in dev dev/pts proc sys run; do
        sudo mount --bind "/${bind}" "${ROOTFS_MNT}/${bind}"
    done
    # DNS inside the chroot: a localhost stub resolver is useless there.
    # The in-image /etc/resolv.conf is a symlink to an ABSOLUTE /run path
    # on current Pi OS — writing through it would land in the BUILD HOST's
    # /run — so it is replaced with a regular file here and the symlink is
    # restored in unmount_image().
    if [[ -L "${ROOTFS_MNT}/etc/resolv.conf" ]]; then
        RESOLV_CONF_LINK="$(readlink "${ROOTFS_MNT}/etc/resolv.conf")"
        sudo rm -f "${ROOTFS_MNT}/etc/resolv.conf"
    fi
    if grep -qE '^nameserver 127\.' /etc/resolv.conf; then
        printf 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n' \
            | sudo tee "${ROOTFS_MNT}/etc/resolv.conf" >/dev/null
    else
        sudo cp -L /etc/resolv.conf "${ROOTFS_MNT}/etc/resolv.conf"
    fi

    log "setting appliance hostname to '${APPLIANCE_HOSTNAME}'"
    echo "${APPLIANCE_HOSTNAME}" | sudo tee "${ROOTFS_MNT}/etc/hostname" >/dev/null
    if sudo grep -q raspberrypi "${ROOTFS_MNT}/etc/hosts"; then
        sudo sed -i "s/raspberrypi/${APPLIANCE_HOSTNAME}/g" "${ROOTFS_MNT}/etc/hosts"
    else
        echo "127.0.1.1 ${APPLIANCE_HOSTNAME}" \
            | sudo tee -a "${ROOTFS_MNT}/etc/hosts" >/dev/null
    fi

    log "installing kiwix-serve ${KIWIX_TOOLS_VERSION} (arm64)"
    tar -xzf "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" -C "${WORK_DIR}"
    local kiwix_dir="${WORK_DIR}/${KIWIX_TOOLS_TARBALL%.tar.gz}"
    sudo install -m 0755 "${kiwix_dir}/kiwix-serve" \
        "${ROOTFS_MNT}/usr/local/bin/kiwix-serve"
    sudo install -m 0755 "${kiwix_dir}/kiwix-manage" \
        "${ROOTFS_MNT}/usr/local/bin/kiwix-manage"

    # Self-verification: the arm64 binary cannot run on the build host, but
    # it must run inside the image's qemu chroot.
    log "verifying kiwix-serve runs in the image"
    in_chroot /usr/local/bin/kiwix-serve --version || die \
        "kiwix-serve --version failed inside the arm64 chroot; the installed binary does not run"

    log "installing python3-venv, avahi-daemon and polkitd in the image"
    in_chroot apt-get update -qq
    in_chroot apt-get install -y -qq python3-venv avahi-daemon polkitd

    log "creating service user '${APP_USER}'"
    in_chroot useradd --system --home-dir "${APP_DIR}" --shell /usr/sbin/nologin "${APP_USER}"

    log "installing compendium wheel into ${APP_DIR}/venv"
    sudo mkdir -p "${ROOTFS_MNT}${APP_DIR}"
    sudo cp "${WORK_DIR}"/dist/compendium-*-py3-none-any.whl "${ROOTFS_MNT}${APP_DIR}/"
    in_chroot python3 -m venv "${APP_DIR}/venv"
    local wheel
    wheel="$(basename "${WORK_DIR}"/dist/compendium-*-py3-none-any.whl)"
    in_chroot "${APP_DIR}/venv/bin/pip" install --no-cache-dir "${APP_DIR}/${wheel}"
    sudo rm "${ROOTFS_MNT}${APP_DIR}/${wheel}"

    # Post-install sanity, mirroring the VM path's verify_bare probe: a
    # wheel missing the updater would leave the appliance with no way to
    # fill itself — fail the image build loudly instead.
    in_chroot "${APP_DIR}/venv/bin/python" -m compendium.updates check --help \
        >/dev/null || die \
        "the installed wheel has no working compendium.updates CLI in the image"
}

install_content() {
    if ((BARE)); then
        install_content_bare
        return
    fi
    log "installing content into ${APP_DIR}"
    sudo mkdir -p "${ROOTFS_MNT}${APP_DIR}/zims"
    sudo install -m 0644 "${CONTENT_DIR}/formulary.db" \
        "${ROOTFS_MNT}${APP_DIR}/formulary.db"
    # The schools curriculum (hub --curriculum) is a repo file, not
    # pipeline output: ship the repo's copy alongside formulary.db.
    sudo install -m 0644 "${REPO_ROOT}/curriculum.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/curriculum.yaml"

    # The updater's inputs (arca-update.timer): the license-gated source
    # manifest and licenses map, read by `compendium.updates apply`.
    sudo install -m 0644 "${REPO_ROOT}/manifest.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/manifest.yaml"
    sudo install -m 0644 "${REPO_ROOT}/licenses.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/licenses.yaml"

    # The pipeline writes ZIMs to <content-dir>/zims/ (runbook §1). Copy
    # every ZIM there — Wikipedia, OpenStax, WHO, public health — the same
    # glob preflight and the Hesperian gate already scan.
    local zim
    for zim in "${CONTENT_DIR}"/zims/*.zim; do
        log "  + ${zim##*/}"
        sudo install -m 0644 "${zim}" "${ROOTFS_MNT}${APP_DIR}/zims/"
    done

    # The zims.json catalog (hub titles + language markers) ships next to
    # the ZIMs — the hub's --zims-dir picks it up, same seam as the VM
    # path. Written only by full pipeline runs, hence the guard.
    if [[ -f "${CONTENT_DIR}/zims/zims.json" ]]; then
        sudo install -m 0644 "${CONTENT_DIR}/zims/zims.json" \
            "${ROOTFS_MNT}${APP_DIR}/zims/zims.json"
    fi

    # library.xml is built here, not copied from the content dir: its
    # entries must point at /opt/compendium/zims inside the image.
    log "building kiwix library catalog"
    sudo rm -f "${ROOTFS_MNT}${APP_DIR}/library.xml"
    for zim in "${ROOTFS_MNT}${APP_DIR}"/zims/*.zim; do
        in_chroot /usr/local/bin/kiwix-manage "${APP_DIR}/library.xml" \
            add "${APP_DIR}/zims/$(basename "${zim}")"
    done

    sudo chown -R "${APP_USER}:${APP_USER}" "${ROOTFS_MNT}${APP_DIR}"
}

# Bare appliance: everything the app and the update machinery need, no
# baked content. `compendium.updates apply` (or the daily arca-update.timer)
# fills ${APP_DIR}/zims once the appliance is online.
install_content_bare() {
    log "installing app inputs only into ${APP_DIR} (bare appliance)"
    sudo mkdir -p "${ROOTFS_MNT}${APP_DIR}/zims"
    # Same app inputs the pre-sourced image ships beside the content: the
    # schools curriculum and the updater's license-gated manifest + map.
    sudo install -m 0644 "${REPO_ROOT}/curriculum.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/curriculum.yaml"
    sudo install -m 0644 "${REPO_ROOT}/manifest.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/manifest.yaml"
    sudo install -m 0644 "${REPO_ROOT}/licenses.yaml" \
        "${ROOTFS_MNT}${APP_DIR}/licenses.yaml"

    # kiwix-serve refuses to start without a library.xml: ship an
    # empty-but-valid catalog; the updater regenerates it as updates land.
    printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
        '<library version="1.0"/>' \
        | sudo tee "${ROOTFS_MNT}${APP_DIR}/library.xml" >/dev/null

    # The marker the appliance and the operator docs branch on.
    sudo install -m 0644 -D /dev/null "${ROOTFS_MNT}/etc/arca/bare"

    sudo chown -R "${APP_USER}:${APP_USER}" "${ROOTFS_MNT}${APP_DIR}"
}

install_units() {
    log "installing systemd units"
    sudo install -m 0644 "${SCRIPT_DIR}/kiwix-serve.service" \
        "${SCRIPT_DIR}/compendium-hub.service" \
        "${SCRIPT_DIR}/systemd/arca-update.service" \
        "${SCRIPT_DIR}/systemd/arca-update.timer" \
        "${ROOTFS_MNT}/etc/systemd/system/"
    # The updater runs unprivileged; its post-swap smoke check restarts
    # kiwix-serve via systemctl, authorized by this scoped polkit rule
    # (polkitd itself is installed in install_packages).
    sudo install -m 0644 -D "${SCRIPT_DIR}/polkit/50-arca-update.rules" \
        "${ROOTFS_MNT}/etc/polkit-1/rules.d/50-arca-update.rules"
    # Enable without dbus: link into the targets' .wants.
    local wants="${ROOTFS_MNT}/etc/systemd/system/multi-user.target.wants"
    sudo mkdir -p "${wants}"
    sudo ln -sf /etc/systemd/system/kiwix-serve.service "${wants}/kiwix-serve.service"
    sudo ln -sf /etc/systemd/system/compendium-hub.service "${wants}/compendium-hub.service"
    local timers="${ROOTFS_MNT}/etc/systemd/system/timers.target.wants"
    sudo mkdir -p "${timers}"
    sudo ln -sf /etc/systemd/system/arca-update.timer "${timers}/arca-update.timer"
}

unmount_image() {
    log "unmounting"
    local bind
    for bind in run sys proc dev/pts dev; do
        sudo umount "${ROOTFS_MNT}/${bind}"
    done
    sudo rm -f "${ROOTFS_MNT}/usr/bin/qemu-aarch64-static"
    # Put back the resolv.conf symlink replaced for the chroot, so the
    # appliance boots with its stock resolver setup.
    if [[ -n "${RESOLV_CONF_LINK}" ]]; then
        sudo rm -f "${ROOTFS_MNT}/etc/resolv.conf"
        sudo ln -s "${RESOLV_CONF_LINK}" "${ROOTFS_MNT}/etc/resolv.conf"
        RESOLV_CONF_LINK=""
    fi
    sync
    sudo umount "${ROOTFS_MNT}"
    sudo losetup -d "${LOOP_DEV}"
    ROOTFS_MNT=""
    LOOP_DEV=""
}

main() {
    if [[ "${1:-}" == "--bare" ]]; then
        BARE=1
        shift
    fi
    preflight "$@"
    download_base_image
    grow_image
    mount_image
    install_packages
    install_content
    install_units
    unmount_image

    local img="${WORK_DIR}/${RASPBIOS_IMG%.xz}"
    log "writing ${OUT_IMG}"
    mv "${img}" "${OUT_IMG}"
    log "done: ${OUT_IMG}"
    log "flash it (e.g. Raspberry Pi Imager or: sudo dd if=${OUT_IMG} of=/dev/sdX bs=4M status=progress)"
    log "then boot the Pi and run: ${SCRIPT_DIR}/smoke-test.sh ${APPLIANCE_HOSTNAME}.local"
}

main "$@"
