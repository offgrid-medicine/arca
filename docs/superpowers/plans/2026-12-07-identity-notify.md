# Identity + Notify Packs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two system packs — `packs/identity/` (Kanidm IdP + the separate `arca-people` admin service) and `packs/notify/` (one `send()` API, durable SQLite dispatch queue, OpenSMTPD LAN ingress + MDA bridge) — plus `compendium.identity` (signed+encrypted person/group bundles with TOFU key ceremony) and the appliance.yaml `site_domain` + `guarantees` schema extensions.

**Architecture:** Kanidm is the single credential store (OIDC + read-only LDAPS); ARCA never stores passwords. The hub stays login-free; `arca-people` is its own OIDC-fronted FastAPI service on 8084 over a thin, interface-bound Kanidm client. Notify owns one queue; SMTP is one ingress (OpenSMTPD → `arca-notify-mda` pipe → queue); SMS/Meshtastic are inert consumers. Federation is sneakernet-only: sign-then-encrypt bundles of data (never credentials), per-person per-attribute LWW with an admin-confirmed diff — a pure core tested against a fake directory. Packs install via the generic pack hook (`install-university.sh` pattern).

**Tech Stack:** Python 3.12 (uv, pytest, FastAPI, `cryptography` already a dep), authlib 1.9.11 (NEW dep — vet evidence below; the wave's only one), Kanidm v1.12.x single binary (packaging per Task 3 spike), OpenSMTPD (Debian 12 main), bash + systemd.

**Spec:** `docs/superpowers/specs/2026-12-07-identity-notify-design.md` (AMENDED 2026-12-07 — all 8 builder-check amendments landed; this plan implements the amended spec, not the original).
**Research:** `docs/research/2026-12-07-identity-notify-vetting.md`

## Global Constraints

- **site_domain rule (verbatim spec):** `appliance.yaml` gains a REQUIRED `site_domain` — "a real domain the deploying organization owns or controls — a subdomain per site of the org's domain"; validation "refuses a domain the deployer doesn't control, in plain language — typing someone else's domain must fail at install, not at first login." A `.local` fallback "is documented as PASSKEY-LIMITED — password + TOTP only" and is accepted ONLY with `passkeys: false`. Required only when an enabled pack declares `requires_site_domain: true` (identity does — schema-driven, nothing pack-specific in base).
- **Ports (verbatim):** kanidm https **8443**, kanidm ldaps **3636**; **arca-people 8084** — "explicitly not 8083, which is Kolibri's ZIP_CONTENT_PORT"; **arca-notify 8085**; smtp 25, submission 587. Guard: nothing in these packs binds 8083.
- **Guarantees warn-not-refuse:** packs declare `guarantees: [encryption-at-rest, backup]`; `validate_appliance` WARNS in plain language, non-blocking, that declared guarantees are not enforced yet. Exit code stays driven by refusals (build-vm.sh preflight unchanged); the warning must appear whenever identity or notify is enabled.
- **Bundle data-only:** credentials never travel — attributes + group membership only; destination re-enrols each imported person.
- **WAN relay disabled by default:** OpenSMTPD relays externally only when the deployer enables it; while disabled the smtp consumer refuses external domains loudly.
- **The library stays open:** no login on any hub route, ever; the hub gains only an "Administration" link card, same pattern as the University card.
- Tests never touch the network (conftest kill-switch); live fetches only in designated spike/provision steps, sha256-pinned. `uv run pytest -q` + `uv run ruff check src tests` green at every commit; conventional commits.
- **No new Python dependencies EXCEPT authlib.** License vet (verified 2026-12-07 via `https://pypi.org/pypi/authlib/json`): authlib **1.9.11**, PyPI `license` verbatim: **`BSD-3-Clause`** (classifier "License :: OSI Approved :: BSD License") — permissive, no GPL. Hand-rolling authorization-code + PKCE is the riskiest code this wave could add; Authlib's client is spec-maintained and offline-testable. No other deps: PSL checks use a curated in-repo denylist, not a library.
- **Spike-first (both outcomes recorded, silent breakage never):** Task 3 Kanidm packaging spike; Task 6 Kolibri OIDC spike. Same rule as the `/learn/` spike: PASS → wire it in; FAIL → documented degradation.
- Kanidm recon (verified 2026-12-07): latest release **v1.12.2**, GitHub releases ship **zero binary assets** — the Task 3 spike checks the community PPA (kanidm.github.io packaging docs) and openSUSE OBS per-arch builds; the appliance has NO container runtime, so the official container is the fallback only if the spike justifies one (both outcomes recorded).

## Review Focus

1. **Bundle crypto fails closed** — tampered ciphertext/signature, wrong key, or unverified invite → plain-language refusal; no plaintext ever emitted. (Test: Task 2.)
2. **TOFU ceremony** — fingerprint mismatch refuses export; a never-verified invite cannot receive a bundle. (Test: Task 2.)
3. **arca-people never renders admin UI unauthenticated** — direct GETs without an OIDC session 302 to Kanidm, never 200 admin HTML. (Test: Task 4.)
4. **MDA never crashes the queue** — malformed mail (bad headers, empty body, oversize) → `rejected` row + log line; pipe exits 0; valid mail after malformed mail still enqueues. (Test: Task 5.)
5. **identity-absent notify** — identity-user `to` refused loudly (structured 422) when the identity pack is absent; free-form address always works. (Test: Task 5.)

---

### Task 1: packs.py schema extensions — site_domain, guarantees, warnings path

**Files:**
- Modify: `src/compendium/packs.py` — Create: `packs/identity/pack.yaml`, `packs/notify/pack.yaml` (appliance.yaml untouched here; its site_domain lands in Task 7)
- Test: `tests/test_packs.py` (extend)

**Interfaces:**
- `Appliance` gains `site_domain: str | None = None`, `passkeys: bool = True`; `Pack` gains `guarantees: list[str] = []` and `requires_site_domain: bool = False` (new optional keys, type-checked).
- New `ApplianceReport` dataclass: `refusals: list[str]`, `warnings: list[str]`. `validate_appliance(appliance, packs) -> ApplianceReport` — **signature change** (was `-> list[str]`): current refusal logic moves to `refusals` (exit-code callers use `report.refusals`); each enabled pack with `guarantees` yields one non-blocking plain-language warning, e.g. "pack 'identity' declares guarantee 'backup' but the appliance does not enforce it yet".
- `validate_site_domain(domain: str, passkeys: bool) -> ApplianceReport` — pure. Refusals: fewer than 2 labels; any label in the curated denylist (`co.uk`-style suffixes, `example.com/org/net`, `test`, `invalid`, `localhost`, `github.io`-class shared hosting — bounded and documented, NOT a full PSL); all-numeric/single-char TLD; chars outside `[a-z0-9.-]`. `.local` → refusal naming passkey incompatibility UNLESS `passkeys: false`, then acceptance + PASSKEY-LIMITED warning ("password + TOTP only; passkeys will fail in Chromium").
- `validate_appliance` calls `validate_site_domain` when an enabled pack has `requires_site_domain: true`; missing `site_domain` with such a pack → refusal naming the pack and the deployer-controlled-subdomain requirement.
- CLI prints `refusal:` and `warning:` lines; exit 1 only on refusals.
- `packs/identity/pack.yaml`: name identity, class system, v1, services [kanidm, arca-people], ports {kanidm-https: 8443, kanidm-ldaps: 3636, arca-people: 8084}, floor {ram_gb: 1, storage_gb: 2}, state [credentials, identity-config], depends [hub], requires_site_domain: true, guarantees [encryption-at-rest, backup], content {}.
- `packs/notify/pack.yaml`: name notify, class system, v1, services [arca-notify, arca-notify-mda, opensmtpd], ports {arca-notify: 8085, smtp: 25, submission: 587}, floor {ram_gb: 1, storage_gb: 5}, state [dispatch-queue], depends [hub], guarantees [encryption-at-rest, backup], content {}.

- [ ] **Step 1: Failing tests** — valid appliance+packs → empty refusals; guarantees → exact warning, exit 0; identity enabled without site_domain → refusal; denylist domain (`example.com`, `co.uk`) refused in plain language; valid subdomain accepted; `.local` refused with passkeys on, accepted + PASSKEY-LIMITED warning with `passkeys: false`; existing refusal tests updated to `ApplianceReport`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** packs.py + the two pack.yaml files (validation passes while identity is absent from appliance.yaml).
- [ ] **Step 4: Run full suite; ruff scoped.**
- [ ] **Step 5: Commit** — `feat: pack schema site_domain + guarantees with non-blocking warnings`

### Task 2: compendium.identity — sign-then-encrypt bundles, TOFU, pure diff/apply

**Files:**
- Create: `src/compendium/identity.py` + CLI entry `python -m compendium.identity` (module layout implementer's choice)
- Test: `tests/test_identity.py`

**Interfaces:**
- Crypto (`cryptography` only — the lib updates.py:97-99 already uses):
  - `generate_site_keys() -> SiteKeys` — one ed25519 signing + one X25519 encryption key per site (PEM helpers); `fingerprint(pubkey)` = SHA-256 of the DER, colon-grouped.
  - Bundle format `arca-identity-bundle@1`: canonical JSON (`sort_keys=True, separators=(",", ":")`) of `{format, exported_at, origin_site, persons: [{name, attrs, groups}], groups}` — **data only; export refuses any person whose attrs contain password/totp/passkey keys**.
  - `encrypt_bundle(payload_bytes, recipient_x25519_pubkey, signer_ed25519_key) -> Envelope` — sign canonical bytes FIRST, then AES-GCM (12-byte nonce; key = X25519 shared secret via HKDF-SHA256) over `signature || payload`. Envelope: `{format, recipient_fp, nonce, ciphertext}` (b64).
  - `decrypt_verify(envelope, recipient_x25519_key, trusted_signers: dict[fp, pubkey]) -> bytes` — wrong key, bad tag, untrusted signer, bad signature → `BundleError`, fails closed (Review Focus 1).
- TOFU invite: `create_invite(site_name, enc_pubkey) -> invite JSON` (pubkey + fingerprint); `verify_invite(invite, expected_fingerprint) -> VerifiedInvite` (mismatch → `InviteError`, Review Focus 2); verified invites persist to a JSON store; `encrypt_bundle` requires a verified invite — unverified refused.
- Directory boundary (the thin Kanidm client in Task 4 implements it; tests use a fake):
  - `DirectoryClient` Protocol: `list_persons() -> dict[str, PersonState]`, `apply_person(name, attrs, groups, create: bool)`.
  - `diff_bundle(bundle, current) -> list[PersonDiff]` — per person create/update/none; `PersonDiff` resolves attribute collisions by **per-attribute LWW: bundle `exported_at` vs record `updated_at`**, plus additive group merge (union; removals never applied).
  - `apply_bundle(client, diffs, confirm: Callable[[list[PersonDiff]], bool]) -> ApplyReport` — confirm runs first; abort on False.
- CLI: `keygen --dir`, `invite create|verify`, `export --signing-key --invite --out`, `diff --bundle --state-from <client-config|fixture>`, `import --bundle --yes` (prints the diff; confirms unless `--yes`). Offline; plain-language errors.

- [ ] **Step 1: Failing tests** — round-trip; tampered ciphertext/payload, wrong key, untrusted signer, bad signature → BundleError; export refuses credential-ish attrs; invite verify pass + fingerprint-mismatch refusal; unverified invite refused; diff create/update/none + per-attribute timestamp LWW (bundle wins one attr, directory keeps one) + additive group union; apply gated by confirm, abort untouched; CLI smoke via `main(argv)`.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: signed+encrypted identity bundles with TOFU invite ceremony`

### Task 3: Kanidm packaging spike + install

**Files:**
- Create: `packs/identity/install-identity.sh`, `kanidm.service`, `arca-kanidm-backup.{service,timer}` (placeholder: weekly `kanidmd database backup` to `/var/backups/kanidm/`; rotation TODO recorded), `server.toml.tmpl`
- Modify: `image/provision-vm.sh` (payload push per spike outcome; Kanidm artifact fetched at spike/build time into `data/identity/`), `manifest.yaml` (pin entry + sha256, `payload: tool`)
- Test: `tests/test_identity_install.py` (rendered-artifact assertions, shell-grep pattern per test_university.py)

**Interfaces:**
- SPIKE FIRST, bounded (half-day box): check the community PPA debs (amd64 + arm64) and openSUSE OBS per-arch builds for v1.12.x; the appliance has no container runtime, so the official container is acceptable ONLY if no servable binary/deb exists AND the report justifies the runtime cost — otherwise the binary requirement is documented. Record outcome + pinned URL + sha256 in report and manifest; BOTH paths written down.
- `install-identity.sh` (mirrors install-university.sh: preflight, idempotent, run by the generic `install_packs` hook): verifies the pinned artifact sha256 in-guest (pex discipline); renders `server.toml` from appliance.yaml `site_domain` (Kanidm domain = site_domain; https 8443; LDAPS 3636; TLS mandatory; `passkeys: false` reflected on PASSKEY-LIMITED sites); generates the **per-site CA** (self-signed root via `cryptography`) + Kanidm cert chained to it, CA cert + fingerprint in the ops payload for the QR ceremony; bootstraps service account + first admin via `kanidm` CLI, token to `/etc/arca/kanidm-service-account` `install -m 0600 -o root`, never echoed; writes marker `/etc/arca/identity-enabled` (`ARCA_IDENTITY_ARGS=--people-url http://127.0.0.1:8084`) with the cmp-idempotent + conditional hub-restart pattern; enables kanidm.service + backup timer.
- [ ] **Step 1: Spike + record** — artifact chosen, pinned, fetched through the cache into `data/identity/`; report written.
- [ ] **Step 2: Failing tests** — server.toml carries site_domain + ports; marker content + idempotency (cmp path, hub restart skipped when unchanged); credential file 0600 root, no token `echo` in rendered script/units; sha256 verify line present; backup timer enabled.
- [ ] **Step 3: Run, verify fail.**
- [ ] **Step 4: Implement** installer + units + manifest pin.
- [ ] **Step 5: Run full suite; commit** — `feat: kanidm packaging + appliance install (per-site CA, service account, marker)`

### Task 4: arca-people admin service (separate FastAPI app, 8084, OIDC via Kanidm)

**Files:**
- Create: `src/compendium/people/__init__.py`, `app.py`, `kanidm_client.py`, `oidc.py`, `templates/`, `__main__.py`; pyproject.toml (+authlib)
- Modify: `src/compendium/web/` (Administration card gated on the identity marker: new `people_url` create_app param + `ARCA_PEOPLE_URL` env + STRINGS entries, mirroring the university card); hub unit reads the new marker
- Test: `tests/test_people.py`, `tests/test_web.py` (extend)

**Interfaces:**
- **Dependency change (the wave's only one):** add `authlib>=1.9.11` to pyproject dependencies; Global Constraints carries the BSD-3-Clause vet line.
- `create_app(*, kanidm: DirectoryClient, oidc_config, channel_writer, templates_dir) -> FastAPI` — test-constructible with a fake `DirectoryClient` and stubbed OIDC.
- OIDC (authlib httpx-client, authorization-code + PKCE against Kanidm): signed httponly session cookie; `require_admin` dependency on every route — no session → **302 to Kanidm authorize, never rendered admin HTML** (Review Focus 3); tokens validated against Kanidm's JWKS (tests stub).
- Routes: person list/create/edit (display name + email + optional phone), group membership toggle, credential-reset link/QR, channel capture → `channel_writer(person_id, email, phone)` (notify's upsert; no-op with a plain note when notify absent).
- `kanidm_client.py` — thin `DirectoryClient` over the Kanidm HTTPS API using the root-only service-account token; everything testable lives in Task 2's pure core. `__main__.py`: `--port 8084 --host <lan>` (8083 guard test: default port constant asserted ≠ 8083, Kolibri's ZIP_CONTENT_PORT).
- Hub: bilingual "Administration" card linking `http://<host>:8084/`, rendered only when the identity marker is present (same conditional-card pattern as university; VM forwards 8084 like 8082).

- [ ] **Step 1: Failing tests** — unauthenticated GET on every admin route → 302 (API POSTs → 401 JSON), body never contains admin markup; fake-directory CRUD + group toggle + reset-QR; channel_writer called on save; OIDC callback success/failure with stubbed exchange; 8084/8083 guard; hub card renders with marker, absent without; bilingual strings.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** (+ `uv lock`).
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: arca-people admin service (OIDC via kanidm, 8084, separate from hub)`

### Task 5: arca-notify service + OpenSMTPD + MDA

**Files:**
- Create: `src/compendium/notify/__init__.py`, `app.py`, `queue.py`, `channels.py`, `consumers.py`, `mda.py`, `__main__.py`; `packs/notify/install-notify.sh`, `packs/notify/arca-notify.service`, `packs/notify/arca-notify-smtp.service`, `packs/notify/smtpd.conf.tmpl`
- Test: `tests/test_notify.py`, `tests/test_notify_install.py`

**Interfaces:**
- `queue.py`: SQLite at `/var/lib/arca-notify/queue.db` (WAL). Rows: id, to, message, urgency (`info|normal|urgent`), channel, status (`pending|inflight|dispatched|failed|rejected`), attempts, next_attempt, created_at. `enqueue(...)`; `claim_due(limit)` (atomic pending→inflight); `ack(id)` / `retry(id, backoff)` (base 60s, cap 1h, 8 attempts → failed); **startup sweep resets stale `inflight` → pending** (crash-during-dispatch). `channels.py`: channel-address table (person_id → email/phone/meshtastic), `upsert_channel(...)` (the writer Task 4 calls), `resolve(person_id)`.
- `app.py`: `POST /send {to, message, urgency}` on **8085**. `to`: (1) known person_id → resolve via channel table; **identity pack absent → 422 naming the missing pack** (Review Focus 5); identity present, person unknown → 422 naming the person. (2) free-form address → always accepted, channel inferred (email → smtp).
- `consumers.py`: smtp consumer relays via localhost:587; **WAN gate**: `wan_relay: false` default — while false, non-LAN recipient domains → `rejected` row + log; gsm-sms/meshtastic consumers inert (log + requeue-with-backoff; routing policy config present).
- `mda.py` (`arca-notify-mda`, an OpenSMTPD pipe): parse RFC822 from stdin (stdlib `email`), enqueue channel=smtp; **malformed input → `rejected` row + stderr log, exit 0 always** (Review Focus 4); 1 MB pipe cap enforced the same way.
- OpenSMTPD `smtpd.conf` (~15 lines, tmpl): listen 25 (LAN accept — trusted-LAN posture) + 587 (localhost submission); `action arca_mda pipe "/usr/local/libexec/arca-notify-mda"`; LAN + local matches → arca_mda; **relay commented out by default** — deployer-gated; on-disk queue.
- `install-notify.sh`: apt opensmtpd; installs config + pipe + units; identity-absent still fully installs (free-form + MDA work without identity).
- [ ] **Step 1: Failing tests** — enqueue/claim/ack/retry backoff exact; startup sweep; crash-mid-dispatch (kill between claim and ack → redispatched); `/send` free-form 200 + queued; identity-user `to`, identity absent → 422 (stubbed identity present → resolved); WAN relay disabled → external domain rejected, config-flipped → relay attempted; MDA valid → row, malformed/empty/oversize → rejected + log + exit 0, next valid mail still enqueues; smtpd.conf relay commented, 587 localhost-bound.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: arca-notify dispatch queue + OpenSMTPD MDA ingress`

### Task 6: Kolibri OIDC spike (kanidm ↔ kolibri-oidc-client-plugin)

**Files:** Modify `image/university/install-university.sh` + `packs/university/pack.yaml` note ONLY on PASS; `docs/pilot-runbook.md`; Test: rendered-config test on PASS; outcome recorded either way

SPIKE, on the preview VM after Tasks 3–4: install the official `kolibri-oidc-client-plugin` against Kanidm; validate (a) learner creation on first OIDC login, (b) progress continuity across login methods, (c) fully-offline behaviour.
- [ ] **Step 1: Run spike, record outcome.** PASS → wire the plugin + Kanidm client config into install-university.sh (rendered-config test; discovery/callback URLs pinned to site_domain), note in pack.yaml + runbook. FAIL → document Kolibri-local-account degradation in runbook + pack.yaml; federation retries when the plugin matures.
- [ ] **Step 2: Either way, commit** — `feat: kolibri OIDC federation (wired)` or `docs: kolibri OIDC spike failed — local-account degradation documented`

### Task 7: VM E2E + docs

**Files:** Modify `appliance.yaml` (add `site_domain`; `packs: [university, identity, notify]`), `image/smoke-test.sh` (guarded check blocks), `image/build-vm.sh`/`provision-vm.sh` (payload + 8084/8085/8443 forwards as needed), `docs/pilot-runbook.md`, spec Status
Designated live task.
- [ ] **Step 1: appliance.yaml** — valid preview `site_domain` passing Task 1 validation (`pilot.arca.internal` — multi-label, off the denylist, passkeys on); `python -m compendium.packs validate appliance.yaml packs` prints the deferred-guarantees **warnings**, exits 0.
- [ ] **Step 2: Gate** — `uv run pytest -q && uv run ruff check src tests`.
- [ ] **Step 3: VM E2E** — rebuild + provision + smoke: kanidm active (8443/3636); **people page OIDC round trip** (unauthenticated GET redirects, never renders admin HTML); create person + capture channels + reset QR; **send() → queue → OpenSMTPD → MDA → queue round trip** (MDA-enqueued LAN mail, consumer relays via 587 to a test mailbox); **bundle export → invite → fingerprint verify → import with admin-confirmed diff**; Kolibri OIDC outcome visible; library routes 200, no login; smoke additions green (skip-with-note when markers absent).
- [ ] **Step 4: Docs** — runbook: site_domain choice + CA trust ceremony (QR + fingerprint), people administration, bundle export/import ceremony, notify semantics + WAN relay gating, Kolibri OIDC outcome, "guarantees not yet enforced" warning beside the enable-identity instructions; spec Status → implemented.
- [ ] **Step 5: Commit** — `chore: identity+notify VM validation + docs`

## Assumptions

- `site_domain` is the exact per-site domain Kanidm binds (e.g. `merida.salud.example.org`); a site-code prefix, if wanted, is part of the value — the spec's `<site-code>.<site_domain>` formula resolves to the same thing.
- PSL enforcement is a curated denylist + structural checks (documented as bounded — no new dependency permitted); it lives in packs.py.
- Notify's channel table is SQLite in notify's state dir, written in-process via `compendium.notify.channels.upsert_channel`, not over HTTP.
- Kanidm floors stay provisional per the platform rule; the Task 7 VM run records observed RSS under OIDC load. Task 6 may need a plugin version pin; the spike records it.
