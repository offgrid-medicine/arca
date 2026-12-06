# Compendium appliance image

This directory builds a flashable Raspberry Pi image that serves the offline
medical compendium on a local network — **no internet connection needed at
the clinic or site**. Once flashed and booted, any computer or phone on the
same network can open:

- `http://compendium.local/` — the compendium hub (formulary search, EN/ES)
- `http://compendium.local:8080/` — the offline Wikipedia medicine library

No Pi hardware, or evaluating on a laptop / hospital mini-PC? The same
appliance also runs as an x86 VM — see "The appliance as an x86 VM" below.

## What runs on the appliance

| Service | Port | What it serves |
|---|---|---|
| `compendium-hub.service` | 80 | Hub web app (formulary search + links into the library) |
| `kiwix-serve.service` | 8080 | Wikipedia EN/ES medicine ZIMs via kiwix-serve |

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

It checks the hub home page, the drug search API (`paracetamol`), the kiwix
home page, the kiwix viewer page (the target of the hub's encyclopedia
links), and one real Wikipedia article, and exits non-zero if anything
fails. Run it after first boot and after any reboot or network change.

## If the encyclopedia links don't work from client machines

The hub builds library links from `COMPENDIUM_HOST` (default
`compendium.local`). If your network doesn't resolve `.local` names, point
it at the appliance's IP — no shell access needed:

1. Power off the Pi and put the SD card in any computer.
2. On the card's **boot partition** (the FAT volume, labelled `bootfs`),
   create a file named `compendium-host.conf` containing one line:

   ```
   COMPENDIUM_HOST=192.168.1.50
   ```

3. Put the card back and boot. The hub reads the file at startup
   (`EnvironmentFile=-/boot/firmware/compendium-host.conf` in
   `compendium-hub.service`) and the override wins over the built-in
   default. Delete the file to return to `compendium.local`.

Use a DHCP reservation or static IP so the address doesn't change.

## The appliance as an x86 VM

For evaluation and hospital mini-PCs (clinics still get the Pi image
above), `build-vm.sh` builds and boots an x86_64 VM of the same
appliance on any Linux host with KVM — no sudo, no Pi hardware:

```sh
uv build                      # the wheel provision-vm.sh pushes
image/build-vm.sh             # build (idempotent) and boot
image/provision-vm.sh         # provision over ssh (content dir: data/)
```

Browse `http://localhost:8081/` (kiwix direct on `:8080`), verify with
`HUB_PORT=8081 KIWIX_PORT=8080 image/smoke-test.sh 127.0.0.1`, and stop
with `image/build-vm.sh --stop`. The guest needs outbound internet only
during provisioning; the running appliance is fully offline, same as the
Pi. Full workflow, resource requirements, and the export-a-qcow2
hand-off: `docs/pilot-runbook.md` §8. When handing the qcow2 over, strip
your ssh key first — the guest's `arca` user (passwordless sudo) keeps
the build host's key in `/home/arca/.ssh/authorized_keys` (see §8).
