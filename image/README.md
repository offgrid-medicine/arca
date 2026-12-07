# Compendium appliance image

This directory builds a flashable Raspberry Pi image that serves the offline
medical compendium on a local network — **no internet connection needed at
the clinic or site**. Once flashed and booted, any computer or phone on the
same network can open:

- `http://compendium.local/` — the compendium hub (formulary search, EN/ES);
  the offline Wikipedia medicine library is reached through it at
  `http://compendium.local/content/…`

No Pi hardware, or evaluating on a laptop / hospital mini-PC? The same
appliance also runs as an x86 VM — see "The appliance as an x86 VM" below.

## What runs on the appliance

| Service | Port | What it serves |
|---|---|---|
| `compendium-hub.service` | 80 | Hub web app (formulary search + the library at `/content/`) |
| `kiwix-serve.service` | 8080 (localhost only) | Wikipedia EN/ES medicine ZIMs, proxied by the hub |
| `kolibri.service` (university pack) | 8082 (LAN) | Khan Academy courses; the hub's University card (`/learn/`) redirects here |

Content lives under `/opt/compendium/`: `formulary.db`, `zims/`, and
`library.xml` (the kiwix catalog). Both services run as the unprivileged
`compendium` user; the hub binds port 80 via `CAP_NET_BIND_SERVICE`.

## Building the image (build machine only)

The build machine needs internet, ~10 GB free disk, and Linux with:

- `sudo`, `curl`, `xz`, `uv`
- `parted`, `e2fsprogs` (`e2fsck`/`resize2fs`) — the image is grown before
  content is installed; stock Pi OS Lite is too small for the payload
- `qemu-user-static` + `binfmt-support` (runs arm64 binaries during the build)
- `zimwriterfs` from https://download.openzim.org/release/zimwriterfs/

Then:

```sh
# <content-dir> is the content pipeline's output directory: it must
# contain formulary.db at the top level and the two Wikipedia medicine
# ZIMs under zims/ (see manifest.yaml and docs/pilot-runbook.md §1).
image/build-image.sh <content-dir> compendium.img
```

The script verifies every tool and download (the OS image against its
published checksum, the kiwix-tools tarball against a pinned sha256)
before touching the image, and refuses to ship content whose
redistribution license is still pending (see `manifest.yaml` /
`licenses.yaml`).

## Flashing the SD card

Use any of these, writing `compendium.img` to the SD card (16 GB+):

- **Raspberry Pi Imager**: choose "Use custom", pick `compendium.img`.
- **balenaEtcher**: select the image, select the card, Flash.
- **Command line**: `sudo dd if=compendium.img of=/dev/sdX bs=4M status=progress && sync`
  (triple-check `of=` — it overwrites the whole device.)

## First boot

1. Insert the SD card, connect **ethernet**, power on.
2. Wait 1–2 minutes for the first boot to finish.
3. From any computer on the same network, open `http://compendium.local/`.

If `compendium.local` does not resolve (some networks block mDNS), find the
Pi's IP address in your router's DHCP client list and use
`http://<that-ip>/` instead.

## Smoke test

From any computer on the network:

```sh
image/smoke-test.sh compendium.local      # or the appliance IP
```

It checks the hub home page, the drug search API (`paracetamol`), and one
real Wikipedia article **through the hub's `/content/` proxy** — including
that the injected hub top bar is present — and exits non-zero if anything
fails. Run it after first boot and after any reboot or network change.

## How the library is served

kiwix-serve binds **localhost only** on the appliance; the hub's `/content/`
reverse proxy is the only reading path, and it wraps every article in the
hub's top bar so readers always have a way back. Because all library links
are same-origin `/content/…` URLs, they work from any client that can reach
the hub — no per-site host override is needed (mDNS trouble only affects
reaching the hub itself; use the appliance's IP as above).

## The appliance as an x86 VM

For evaluation and hospital mini-PCs (clinics still get the Pi image
above), `build-vm.sh` builds and boots an x86_64 VM of the same
appliance on any Linux host with KVM — no sudo, no Pi hardware:

```sh
uv build                      # the wheel provision-vm.sh pushes
image/build-vm.sh             # build (idempotent) and boot
image/provision-vm.sh         # provision over ssh (content dir: data/)
```

Browse `http://localhost:8081/` (kiwix itself binds the guest's loopback —
debug it over ssh) and `http://localhost:8082/` for Kolibri (university
pack), verify with
`HUB_PORT=8081 image/smoke-test.sh 127.0.0.1`, and stop
with `image/build-vm.sh --stop`. The guest needs outbound internet only
during provisioning; the running appliance is fully offline, same as the
Pi. Full workflow, resource requirements, and the export-a-qcow2
hand-off: `docs/pilot-runbook.md` §8. When handing the qcow2 over, strip
your ssh key first — the guest's `arca` user (passwordless sudo) keeps
the build host's key in `/home/arca/.ssh/authorized_keys` (see §8).
