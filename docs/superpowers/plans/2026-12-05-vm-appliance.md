# x86 VM Appliance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Produce a bootable x86_64 ARCA appliance VM (the spec's hospital/mini-PC target), validated end-to-end in QEMU/KVM on the build machine — no Pi hardware, no host sudo.

**Architecture:** `image/build-vm.sh` boots a pinned, sha256-verified Debian 12 genericcloud qcow2 (overlay disk, cloud-init seed ISO via genisoimage) headless in QEMU/KVM with user-mode networking and port forwards. `image/provision-vm.sh` pushes the pilot bundle (formulary.db, ZIMs), the built wheel, pinned kiwix-tools x86_64, and the systemd units over SSH, installs everything, and starts the services. The existing `image/smoke-test.sh` (extended with port overrides) validates the running VM.

**Tech Stack:** QEMU/KVM (`qemu-system-x86_64`), genisoimage (cloud-init NoCloud seed), OpenSSH (key auth, no sshpass), Debian 12 genericcloud, existing `image/*.service` units, pytest layout tests.

**Spec:** `docs/superpowers/specs/2026-12-05-offline-medical-compendium-design.md` (hardware targets: "x86 mini-PC (hospital)")

## Global Constraints

- No host sudo anywhere: QEMU runs unprivileged; guest-side root only via the VM's own sudo.
- Pinned + sha256-verified downloads, same posture as `image/build-image.sh`.
- Hesperian stays excluded (placeholder) — nothing Hesperian enters the VM.
- `image/smoke-test.sh` keeps its current default behavior (hub :80, kiwix :8080) for real appliances; port overrides are additive.
- Python 3.12, uv, ruff (scoped to `src tests`), pytest, conventional commits.
- All VM artifacts live under `data/vm/` (gitignored).

## Review Focus

1. Downloads without integrity checks → both the Debian image and kiwix-tools tarball must be sha256-verified; pinned by layout test.
2. SSH provisioning racing cloud-init → provisioner must wait for cloud-init completion, not just port 22; a `cloud-init status --wait` gate over SSH.
3. Smoke-test port override breaking real-appliance usage → defaults unchanged; pinned by extending the existing smoke layout test.
4. Hub's kiwix links unresolvable from the operator's browser → VM provisioning sets `COMPENDIUM_HOST` explicitly (default `localhost`, since the operator browses from the host through forwarded ports).
5. VM left running / disk state leaking between runs → scripts are idempotent: rebuild destroys the old overlay; `image/stop-vm.sh` or a `--stop` flag cleanly shuts down.

---

### Task 1: VM build script + cloud-init seed

**Files:**
- Create: `image/build-vm.sh`, `image/vm/user-data.tmpl`, `image/vm/meta-data.tmpl`
- Modify: `image/smoke-test.sh` (add `HUB_PORT`/`KIWIX_PORT` env overrides, defaults 80/8080)
- Test: `tests/test_vm_layout.py`

**Interfaces:**
- Produces (used by Task 2):
  - `image/build-vm.sh [--stop]` — builds `data/vm/arca-vm.qcow2` (overlay on the pinned Debian base), generates `data/vm/ssh_key{,.pub}` (ed25519, no passphrase), renders the seed ISO from the templates, boots headless: 2 vCPU, 4 GiB RAM, KVM, user-net with hostfwd `127.0.0.1:2222→22`, `127.0.0.1:8080→8080`, `127.0.0.1:8081→80`; prints the SSH command; `--stop` shuts the VM down (monitor socket or pidfile) and exits
  - Pins at top of script: `DEBIAN_IMAGE_URL` (Debian 12 genericcloud amd64 qcow2), `DEBIAN_IMAGE_SHA256` (fetched from the release's SHA512SUMS/SHA256SUMS — verify actual value at build time and hardcode), plus the existing kiwix pin pattern
- Consumes: nothing from earlier tasks beyond `image/smoke-test.sh` conventions.

- [ ] **Step 1: Write failing layout tests** — script exists/executable/`bash -n` clean; pins present and 64-hex; both sha256 verifications present; hostfwd triple present; `--stop` path present; templates contain `{{SSH_PUBKEY}}` placeholder and a non-root `arca` user with passwordless sudo; smoke-test.sh honors `HUB_PORT`/`KIWIX_PORT` and still defaults to 80/8080.
- [ ] **Step 2: Run, verify fail** — `uv run pytest tests/test_vm_layout.py -v`
- [ ] **Step 3: Implement** `build-vm.sh` (`set -euo pipefail`, phase functions, preflight checks for qemu/genisoimage/ssh-keygen, idempotent rebuild) + templates + smoke-test port overrides.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: x86 VM build script with cloud-init seed"`

---

### Task 2: Provisioning + live VM validation

**Files:**
- Create: `image/provision-vm.sh`, `image/vm/install-in-guest.sh`
- Test: `tests/test_vm_layout.py` (extend)

**Interfaces:**
- Consumes: Task 1's VM (ssh on 127.0.0.1:2222, key `data/vm/ssh_key`); pilot bundle at `data/formulary.db` + `data/zims/`; `uv build` wheel from `dist/`.
- Produces:
  - `image/provision-vm.sh [--content-dir data/]` — waits for `cloud-init status --wait` over SSH (Review Focus 2), then: copies wheel + content + `install-in-guest.sh`; in guest: installs kiwix-tools x86_64 3.8.2 (pinned `KIWIX_X86_SHA256` fetched from the real tarball and hardcoded), `pip install` of the wheel into `/opt/compendium/venv`, content to `/opt/compendium/`, rebuilds `library.xml` with `kiwix-manage`, installs both systemd units with `Environment=COMPENDIUM_HOST=localhost` drop-in for the hub, enables + starts services
  - `image/vm/install-in-guest.sh` — the guest-side installer (idempotent, `set -euo pipefail`)
- After provisioning, kiwix-serve answers on `127.0.0.1:8080` and the hub on `127.0.0.1:8081` **on the host**.

- [ ] **Step 1: Write failing layout tests** — scripts exist/executable/syntax-clean; `cloud-init status --wait` gate present; kiwix x86_64 pin is 64-hex; install script creates `/opt/compendium` layout matching the units' paths (`/opt/compendium/formulary.db`, `/opt/compendium/zims/`, venv path matches the hub unit's ExecStart — read `image/compendium-hub.service` and reconcile; the Pi units may assume paths/python that differ on Debian — adapt via a drop-in or unit copy and say which).
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement both scripts**
- [ ] **Step 4: Run layout tests, verify pass**
- [ ] **Step 5: Live run** — `uv build`; `image/build-vm.sh`; `image/provision-vm.sh`; then `HUB_PORT=8081 KIWIX_PORT=8080 image/smoke-test.sh 127.0.0.1` — all five checks must pass against the VM. If the hub unit's ExecStart doesn't fit Debian's python layout, fix and re-provision until green. Record the smoke output verbatim.
- [ ] **Step 6: Commit** — `git commit -am "feat: VM provisioning with live smoke-validated appliance"`

---

### Task 3: Docs + operator workflow

**Files:**
- Modify: `docs/pilot-runbook.md` (new "Run the appliance as a VM" section), `image/README.md`
- Test: `tests/test_vm_layout.py` (extend if README claims commands)

**Interfaces:**
- Consumes: everything above.
- Produces: runbook section covering: build → provision → browse `http://localhost:8081` → smoke test → `--stop`; a "hand this to a clinic as a VM" note (export the qcow2 + a `run-vm.sh` one-liner); resource requirements (4 GiB RAM, ~10 GiB disk, KVM optional but recommended).

- [ ] **Step 1: Write failing test** — runbook mentions `build-vm.sh`, `provision-vm.sh`, port 8081, and `--stop`; README links the VM path.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Write the docs**
- [ ] **Step 4: Run, verify pass; full suite once**
- [ ] **Step 5: Commit** — `git commit -am "docs: VM appliance operator workflow"`

---

## Post-M2 (separate plans)

M3 expanded sources wave 1 (OpenStax, CDC, WHO guidelines, MSF, WikEM, OpenAnesthesia — license-gated); automatic opportunistic updates; interaction/dosing services; learning-path schools.
