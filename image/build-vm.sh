#!/usr/bin/env bash
# Build and boot an x86_64 VM of the offline medical compendium appliance:
# kiwix-serve on guest :8080 and the compendium hub on guest :80, without
# needing Raspberry Pi hardware. Everything runs unprivileged (no sudo) on a
# Linux host with KVM.
#
# Usage: build-vm.sh           build (idempotent) and boot the VM
#        build-vm.sh --bare    same, but as a BARE appliance: provisioning
#                              ships no content; the appliance fills itself
#                              via `compendium.updates apply` / the daily
#                              arca-update.timer once online
#        build-vm.sh --stop    shut the VM down and exit
#
# The script downloads the pinned Debian 12 genericcloud amd64 base image
# and the pinned kiwix-tools x86_64 release (both sha256-verified), creates
# a qcow2 overlay at data/vm/arca-vm.qcow2, generates an ed25519 ssh keypair
# at data/vm/ssh_key{,.pub}, renders a cloud-init seed ISO from
# image/vm/{user-data,meta-data}.tmpl, and boots headless with KVM:
#
#   2 vCPU, 4 GiB RAM, user-mode networking, localhost-only forwards:
#     127.0.0.1:2222 -> guest 22    (ssh: the printed ssh command)
#     127.0.0.1:8081 -> guest 80    (hub)
#     127.0.0.1:8082 -> guest 8082  (Kolibri university)
#
# kiwix-serve binds the GUEST's loopback (the hub's /content/ proxy is the
# only reading path), so there is no 8080 forward — a slirp forward targets
# the guest's external address, which refuses. To debug kiwix directly, ssh
# in and curl http://127.0.0.1:8080/ inside the guest. Kolibri instead
# binds the guest LAN (the Task 5 spike's port fallback), so its 8082
# forward works — the hub's University card 302s there.
#
# After boot + cloud-init, smoke-test from the host with:
#   HUB_PORT=8081 image/smoke-test.sh 127.0.0.1
#
# All artifacts live under data/vm/ (gitignored). To force a clean rebuild,
# stop the VM and delete data/vm/.

set -euo pipefail

# --- Pinned versions (bump deliberately, then re-test the whole pipeline) ---
# Debian 12 (bookworm) genericcloud amd64 qcow2. To bump: browse
#   https://cloud.debian.org/images/cloud/bookworm/latest/
# note the newest dated build directory, then update the build ID in both
# DEBIAN_IMAGE and DEBIAN_IMAGE_URL below. Take the file's entry from that
# directory's SHA512SUMS, verify a downloaded copy against it
# (`sha512sum -c`), and record the file's sha256 (`sha256sum`) in
# DEBIAN_IMAGE_SHA256. (Debian publishes only SHA512SUMS for cloud images; the
# sha256 pinned here was computed from the image after verifying its SHA512.)
# This pin: build 20261130-2678, sha512 2fc43c1c...938c9397 per SHA512SUMS.
DEBIAN_IMAGE="debian-12-genericcloud-amd64-20261130-2678.qcow2"
DEBIAN_IMAGE_URL="https://cloud.debian.org/images/cloud/bookworm/20261130-2678/debian-12-genericcloud-amd64-20261130-2678.qcow2"
DEBIAN_IMAGE_SHA256="7830dc4929f42b44d4add48fa23a326c25924669bd9628d42f903de45fbf2008"
# kiwix-tools official release (kiwix-serve + kiwix-manage), x86_64 glibc
# build, staged in data/vm/ for provisioning the guest. To bump: check
# https://download.kiwix.org/release/kiwix-tools/ for the newest
# kiwix-tools_linux-x86_64-<version>.tar.gz, and record its sha256
# (`curl -fL <url> | sha256sum`) in KIWIX_TOOLS_SHA256 below.
KIWIX_TOOLS_VERSION="3.8.2"
KIWIX_TOOLS_TARBALL="kiwix-tools_linux-x86_64-${KIWIX_TOOLS_VERSION}.tar.gz"
KIWIX_TOOLS_URL="https://download.kiwix.org/release/kiwix-tools/${KIWIX_TOOLS_TARBALL}"
KIWIX_TOOLS_SHA256="b0ae98dd344aa0469a15ab42feff6d5aafb79541a82fb4e2647c74b073123815"
# --- End pins ---------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TEMPLATE_DIR="${SCRIPT_DIR}/vm"

VM_DIR="${REPO_ROOT}/data/vm"
BASE_IMAGE="${VM_DIR}/${DEBIAN_IMAGE}"
KIWIX_TOOLS_TARBALL_PATH="${VM_DIR}/${KIWIX_TOOLS_TARBALL}"
VM_DISK="${VM_DIR}/arca-vm.qcow2"
SSH_KEY="${VM_DIR}/ssh_key"
SEED_DIR="${VM_DIR}/seed"
SEED_ISO="${VM_DIR}/seed.iso"
PIDFILE="${VM_DIR}/arca-vm.pid"
MONITOR_SOCK="${VM_DIR}/arca-vm.monitor"

# Distribution shape (pre-sourced vs bare), recorded at ${VM_DIR}/bare for
# provision-vm.sh — see record_shape().
BARE=0

# Room for the content payload (ZIMs + the university pack's media trees)
# plus packages and logs; cloud-init's growpart expands the guest rootfs
# to fill it on first boot. 60G: the university payload (Khan EN+ES media
# + Kolibri storage hardlinks) left the 40G overlay without headroom.
# qcow2 is sparse, so the host only pays for bytes actually written.
VM_DISK_SIZE="60G"

preflight() {
    local missing=0
    for tool in qemu-system-x86_64 qemu-img genisoimage ssh-keygen curl sha256sum sed numfmt uv; do
        if ! command -v "${tool}" >/dev/null 2>&1; then
            echo "preflight: missing required tool: ${tool}" >&2
            missing=1
        fi
    done
    if [[ ! -r /dev/kvm ]]; then
        echo "preflight: /dev/kvm is not readable — KVM is required" >&2
        echo "  (add your user to the kvm group; no sudo fallback is provided)" >&2
        missing=1
    fi
    if ((missing > 0)); then
        exit 1
    fi
    # Refuse to build an appliance whose pack declarations do not validate
    # (unknown pack, port conflict, hardware floor overrun, bare shape vs a
    # content pack) — the same validator the tests run, against the repo's
    # appliance.yaml + packs/.
    if ! (cd "${REPO_ROOT}" && uv run python -m compendium.packs validate appliance.yaml packs/); then
        echo "preflight: appliance.yaml / packs validation failed — refusing to build" >&2
        exit 1
    fi
    mkdir -p "${VM_DIR}" "${SEED_DIR}"
}

download_base_image() {
    if [[ ! -f "${BASE_IMAGE}" ]]; then
        echo "downloading Debian base image: ${DEBIAN_IMAGE_URL}"
        curl -fL --retry 3 -o "${BASE_IMAGE}.part" "${DEBIAN_IMAGE_URL}"
        mv "${BASE_IMAGE}.part" "${BASE_IMAGE}"
    fi
    echo "${DEBIAN_IMAGE_SHA256}  ${BASE_IMAGE}" | sha256sum -c -

    if [[ ! -f "${KIWIX_TOOLS_TARBALL_PATH}" ]]; then
        echo "downloading kiwix-tools: ${KIWIX_TOOLS_URL}"
        curl -fL --retry 3 -o "${KIWIX_TOOLS_TARBALL_PATH}.part" "${KIWIX_TOOLS_URL}"
        mv "${KIWIX_TOOLS_TARBALL_PATH}.part" "${KIWIX_TOOLS_TARBALL_PATH}"
    fi
    echo "${KIWIX_TOOLS_SHA256}  ${KIWIX_TOOLS_TARBALL_PATH}" | sha256sum -c -
}

generate_ssh_key() {
    if [[ -f "${SSH_KEY}" && -f "${SSH_KEY}.pub" ]]; then
        echo "reusing existing ssh key: ${SSH_KEY}"
        return
    fi
    ssh-keygen -t ed25519 -N "" -C "arca-vm" -f "${SSH_KEY}" -q
    echo "generated ssh key: ${SSH_KEY}"
}

create_overlay() {
    if [[ -f "${VM_DISK}" ]]; then
        # An existing overlay from a smaller VM_DISK_SIZE is grown in
        # place (non-destructive: qcow2 sparse grow; growpart+resize2fs
        # expand the guest rootfs on the next boot). For a clean rebuild
        # (fresh first-boot import), stop the VM and delete data/vm/.
        local current
        # --output=json can carry more than one "virtual-size" (nested image
        # objects): take the FIRST value only, or the size arithmetic below
        # errors out and the overlay is silently reused as-is.
        current="$(qemu-img info --output=json "${VM_DISK}" | sed -n 's/.*"virtual-size": \([0-9]\+\).*/\1/p' | head -n1)"
        if [[ -z "${current}" || ! "${current}" =~ ^[0-9]+$ ]]; then
            # Fail open (refusing would break existing workflows) but LOUD:
            # an undersized overlay reused silently would bite at import.
            echo "WARNING: could not determine the existing overlay's virtual size — reusing ${VM_DISK} as-is; it may be smaller than ${VM_DISK_SIZE}. Delete data/vm/ for a clean rebuild if unsure." >&2
        elif ((current < $(numfmt --from=iec "${VM_DISK_SIZE}"))); then
            qemu-img resize "${VM_DISK}" "${VM_DISK_SIZE}" >/dev/null
            echo "grew existing VM disk: ${VM_DISK} -> ${VM_DISK_SIZE} (guest rootfs grows on next boot)"
        else
            echo "reusing existing VM disk: ${VM_DISK} (delete it for a clean rebuild)"
        fi
        return
    fi
    qemu-img create -f qcow2 -b "${BASE_IMAGE}" -F qcow2 "${VM_DISK}" >/dev/null
    qemu-img resize "${VM_DISK}" "${VM_DISK_SIZE}" >/dev/null
    # A fresh overlay generates fresh guest host keys on first boot; drop the
    # per-VM known_hosts (used by provision-vm.sh) so the next provision
    # re-learns them instead of failing host-key verification.
    rm -f "${VM_DIR}/known_hosts"
    echo "created VM disk: ${VM_DISK} (${VM_DISK_SIZE} overlay on ${DEBIAN_IMAGE})"
}

render_seed() {
    local pubkey
    pubkey="$(cat "${SSH_KEY}.pub")"
    sed -e "s|{{SSH_PUBKEY}}|${pubkey}|g" \
        "${TEMPLATE_DIR}/user-data.tmpl" >"${SEED_DIR}/user-data"
    sed -e "s|{{SSH_PUBKEY}}|${pubkey}|g" \
        "${TEMPLATE_DIR}/meta-data.tmpl" >"${SEED_DIR}/meta-data"
    genisoimage -output "${SEED_ISO}" -volid cidata -joliet -rock \
        "${SEED_DIR}/user-data" "${SEED_DIR}/meta-data" >/dev/null 2>&1
    echo "rendered cloud-init seed: ${SEED_ISO}"
}

record_shape() {
    # The bare/pre-sourced choice is a property of the image being built,
    # but provisioning is a separate script invocation — record the shape
    # next to the other per-VM artifacts so provision-vm.sh ships (or skips)
    # content accordingly. A non-bare build clears the marker: the most
    # recent build-vm.sh run always wins.
    if ((BARE)); then
        : >"${VM_DIR}/bare"
        echo "bare appliance: provisioning will ship no content (updater fills it)"
    else
        rm -f "${VM_DIR}/bare"
    fi
}

boot_vm() {
    if [[ -f "${PIDFILE}" ]] && kill -0 "$(cat "${PIDFILE}")" 2>/dev/null; then
        echo "VM already running (pid $(cat "${PIDFILE}"))"
    else
        rm -f "${PIDFILE}" "${MONITOR_SOCK}"
        qemu-system-x86_64 \
            -enable-kvm -cpu host \
            -smp 2 -m 4096 \
            -display none -daemonize \
            -pidfile "${PIDFILE}" \
            -monitor unix:"${MONITOR_SOCK}",server,nowait \
            -drive file="${VM_DISK}",if=virtio,format=qcow2 \
            -drive file="${SEED_ISO}",format=raw,if=virtio \
            -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:8081-:80,hostfwd=tcp:127.0.0.1:8082-:8082,hostfwd=tcp:127.0.0.1:8084-:8084,hostfwd=tcp:127.0.0.1:8085-:8085,hostfwd=tcp:127.0.0.1:8443-:8443,hostfwd=tcp:127.0.0.1:3636-:3636,hostfwd=tcp:127.0.0.1:8025-:25 \
            -device virtio-net-pci,netdev=net0
        echo "VM booted (pid $(cat "${PIDFILE}"))"
    fi
    echo
    echo "ssh into the appliance (after cloud-init finishes, ~1 min):"
    echo "  ssh -i ${SSH_KEY} -p 2222 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=${VM_DIR}/known_hosts arca@127.0.0.1"
    echo "smoke-test the appliance from this host:"
    echo "  HUB_PORT=8081 ${SCRIPT_DIR}/smoke-test.sh 127.0.0.1"
    echo "identity pack forwards (Task 7): kanidm https on 127.0.0.1:8443"
    echo "  (curl --resolve ${SITE_DOMAIN:-<site-domain>}:8443:127.0.0.1 --cacert <ca.pem>),"
    echo "  ldaps on 127.0.0.1:3636, arca-people on 127.0.0.1:8084, arca-notify on"
    echo "  127.0.0.1:8085, and guest SMTP (LAN ingress) on 127.0.0.1:8025"
    if ((BARE)); then
        echo
        echo "bare appliance: provision with ${SCRIPT_DIR}/provision-vm.sh (no content"
        echo "dir needed), then let the daily arca-update.timer fill it — or fill it"
        echo "now over ssh: sudo systemctl start arca-update.service"
    fi
}

stop_vm() {
    if [[ ! -f "${PIDFILE}" ]]; then
        echo "no pidfile at ${PIDFILE} — VM is not running"
        return
    fi
    local pid
    pid="$(cat "${PIDFILE}")"
    if ! kill -0 "${pid}" 2>/dev/null; then
        echo "stale pidfile (pid ${pid} is gone); removing it"
        rm -f "${PIDFILE}"
        return
    fi
    # Pid-reuse guard: never signal the pidfile's pid blindly — only if it
    # really is a qemu process (a recycled pid could belong to anything).
    if ! grep -qa qemu "/proc/${pid}/cmdline" 2>/dev/null; then
        echo "WARNING: pid ${pid} is not qemu (stale or reused pidfile); removing pidfile without killing" >&2
        rm -f "${PIDFILE}"
        return
    fi
    # Graceful ACPI shutdown via the qemu monitor socket when possible,
    # then fall back to SIGTERM on the pidfile's pid.
    if [[ -S "${MONITOR_SOCK}" ]] && command -v socat >/dev/null 2>&1; then
        echo "requesting ACPI shutdown via monitor socket"
        echo system_powerdown | socat - "UNIX-CONNECT:${MONITOR_SOCK}" >/dev/null
        for _ in $(seq 1 30); do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 1
        done
    fi
    if kill -0 "${pid}" 2>/dev/null; then
        echo "sending SIGTERM to qemu (pid ${pid})"
        kill "${pid}"
        for _ in $(seq 1 10); do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 1
        done
    fi
    if kill -0 "${pid}" 2>/dev/null; then
        echo "qemu (pid ${pid}) survived SIGTERM; sending SIGKILL"
        kill -KILL "${pid}"
        for _ in $(seq 1 10); do
            kill -0 "${pid}" 2>/dev/null || break
            sleep 1
        done
    fi
    # Only report success once the process is confirmed gone — never claim
    # "VM stopped" while qemu is still running.
    if kill -0 "${pid}" 2>/dev/null; then
        echo "ERROR: qemu (pid ${pid}) survived SIGKILL; pidfile kept at ${PIDFILE}" >&2
        exit 1
    fi
    rm -f "${PIDFILE}"
    echo "VM stopped"
}

case "${1:-}" in
    --stop)
        stop_vm
        exit 0
        ;;
    --bare)
        BARE=1
        ;;
    "")
        ;;
    *)
        echo "usage: $0 [--stop | --bare]" >&2
        exit 2
        ;;
esac

preflight
record_shape
download_base_image
generate_ssh_key
create_overlay
render_seed
boot_vm
