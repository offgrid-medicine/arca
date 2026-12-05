#!/usr/bin/env bash
# Build a flashable Raspberry Pi appliance image for the offline medical
# compendium: kiwix-serve on :8080 (Wikipedia medicine ZIMs) and the
# compendium hub on :80, serving a LAN with zero internet access.
#
# Usage: build-image.sh <content-dir> <out-img>
#   <content-dir> must contain:
#     formulary.db                        (Task 5)
#     wikipedia_en_medicine_*.zim         (Task 2)
#     wikipedia_es_medicine_*.zim         (Task 2)
#
# The script downloads Raspberry Pi OS Lite (arm64), loop-mounts it, installs
# kiwix-serve (official arm64 release binary), this repo's wheel (into a venv
# inside the image, via qemu chroot), and the content, then enables the two
# systemd units. No pi-gen; direct image modification only.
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
# the newest kiwix-tools_linux-aarch64-<version>.tar.gz.
KIWIX_TOOLS_VERSION="3.8.2"
KIWIX_TOOLS_TARBALL="kiwix-tools_linux-aarch64-${KIWIX_TOOLS_VERSION}.tar.gz"
KIWIX_TOOLS_URL="https://download.kiwix.org/release/kiwix-tools/${KIWIX_TOOLS_TARBALL}"
# --- End pins ---------------------------------------------------------------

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

log() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    cat >&2 <<EOF
usage: $0 <content-dir> <out-img>
  <content-dir>  directory with formulary.db and the Wikipedia medicine ZIMs
  <out-img>      path for the finished flashable image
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
    [[ $# -eq 2 ]] || usage
    CONTENT_DIR="$(cd "$1" 2>/dev/null && pwd)" || die "content dir not found: $1"
    OUT_IMG="$2"

    local cmd
    for cmd in curl xz sudo uv qemu-aarch64-static; do
        command -v "${cmd}" >/dev/null 2>&1 || die \
            "required tool '${cmd}' not found on PATH.
  On Debian/Ubuntu: sudo apt install curl xz-utils qemu-user-static binfmt-support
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

    [[ -f "${CONTENT_DIR}/formulary.db" ]] || die \
        "content dir is missing formulary.db (build it with the Task 5 pipeline)"
    compgen -G "${CONTENT_DIR}/wikipedia_en_medicine_*.zim" >/dev/null || die \
        "content dir is missing wikipedia_en_medicine_*.zim"
    compgen -G "${CONTENT_DIR}/wikipedia_es_medicine_*.zim" >/dev/null || die \
        "content dir is missing wikipedia_es_medicine_*.zim"

    # License gate: Hesperian content is excluded from the pilot bundle
    # (redistribution permission pending); refuse to ship it by accident.
    local zim
    for zim in "${CONTENT_DIR}"/*.zim; do
        [[ -e "${zim}" ]] || continue
        [[ "${zim,,}" != *hesperian* ]] || die \
            "refusing to ship Hesperian content (${zim##*/}): redistribution license pending"
    done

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
    curl -fL --retry 3 -C - -o "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" "${KIWIX_TOOLS_URL}"
    tar -tzf "${WORK_DIR}/${KIWIX_TOOLS_TARBALL}" | grep -q 'kiwix-serve' || die \
        "${KIWIX_TOOLS_TARBALL} does not contain kiwix-serve"

    log "building compendium wheel"
    (cd "${REPO_ROOT}" && uv build --wheel --out-dir "${WORK_DIR}/dist")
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

    log "installing python3-venv and avahi-daemon in the image"
    in_chroot apt-get update -qq
    in_chroot apt-get install -y -qq python3-venv avahi-daemon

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
}

install_content() {
    log "installing content into ${APP_DIR}"
    sudo mkdir -p "${ROOTFS_MNT}${APP_DIR}/zims"
    sudo install -m 0644 "${CONTENT_DIR}/formulary.db" \
        "${ROOTFS_MNT}${APP_DIR}/formulary.db"

    local zim
    for zim in "${CONTENT_DIR}"/wikipedia_en_medicine_*.zim \
               "${CONTENT_DIR}"/wikipedia_es_medicine_*.zim; do
        log "  + ${zim##*/}"
        sudo install -m 0644 "${zim}" "${ROOTFS_MNT}${APP_DIR}/zims/"
    done

    log "building kiwix library catalog"
    sudo rm -f "${ROOTFS_MNT}${APP_DIR}/library.xml"
    for zim in "${ROOTFS_MNT}${APP_DIR}"/zims/*.zim; do
        in_chroot /usr/local/bin/kiwix-manage "${APP_DIR}/library.xml" \
            add "${APP_DIR}/zims/$(basename "${zim}")"
    done

    sudo chown -R "${APP_USER}:${APP_USER}" "${ROOTFS_MNT}${APP_DIR}"
}

install_units() {
    log "installing systemd units"
    sudo install -m 0644 "${SCRIPT_DIR}/kiwix-serve.service" \
        "${SCRIPT_DIR}/compendium-hub.service" \
        "${ROOTFS_MNT}/etc/systemd/system/"
    # Enable without dbus: link into multi-user.target.wants.
    local wants="${ROOTFS_MNT}/etc/systemd/system/multi-user.target.wants"
    sudo mkdir -p "${wants}"
    sudo ln -sf /etc/systemd/system/kiwix-serve.service "${wants}/kiwix-serve.service"
    sudo ln -sf /etc/systemd/system/compendium-hub.service "${wants}/compendium-hub.service"
}

unmount_image() {
    log "unmounting"
    local bind
    for bind in run sys proc dev/pts dev; do
        sudo umount "${ROOTFS_MNT}/${bind}"
    done
    sudo rm -f "${ROOTFS_MNT}/usr/bin/qemu-aarch64-static"
    sync
    sudo umount "${ROOTFS_MNT}"
    sudo losetup -d "${LOOP_DEV}"
    ROOTFS_MNT=""
    LOOP_DEV=""
}

main() {
    preflight "$@"
    download_base_image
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
