# Identity + Notify Packs — Design

Date: 2026-12-07
Status: IMPLEMENTED 2026-12-11 (wave complete: tasks 1–7 of
`docs/superpowers/plans/2026-12-07-identity-notify.md`; live-verified
end to end on the qemu preview VM — see Task 7's report in
`.superpowers/sdd/2026-12-07-identity-notify/task-7-report.md`). Original
DRAFT/AMENDED 2026-12-07 history: builder-check found real defects —
site naming, bundle restore, replication, data guarantees, people-page
access, signing tooling, notify ingress; all eight amendments below are
controller-resolved, owner reviews at check-in.
Parent: `2026-12-06-arca-platform-design.md` (platform map, step 4)
Research: `docs/research/2026-12-07-identity-notify-vetting.md` (evidence base; its open questions are resolved or carried below)

## Intent and the why

The wraparound cycle — university trains, EMR/ERP deliver care, library and
research feed the loop — only turns if its systems know who people are and
can reach them. Today every pack that arrives brings its own account silo
and its own idea of "notify someone"; the EMR's appointment reminders — the
forcing use case — have nowhere to go. Identity and notify are the
connective tissue: one login for staff and learners across authenticated
packs, one `send()` for every pack that needs to reach a human. This wave
builds both as packs, not base services, so the base stays domain-agnostic
and the library stays untouched.

Scope decision carried from the platform map (binding): identity covers
system packs + LMS accounts only; **the library stays open, no login**.

## Goals

- Two packs in `packs/`, declared in the university-wave manifest schema:
  - `packs/identity/` — Kanidm: OIDC provider, read-only LDAPS gateway,
    self-service credential reset with QR enrolment, plus `arca-people`:
    a separate small FastAPI admin service over the Kanidm API (the hub
    stays login-free and only links to it).
  - `packs/notify/` — one ARCA-owned `send(to, message, urgency)` HTTP API
    with a durable local queue; OpenSMTPD as the LAN SMTP endpoint behind
    it.
- One login across authenticated packs: OIDC where upstreams support it
  (Kolibri now, OpenMRS at step 5), LDAP for the rest (GNU Health, ERPNext).
- Kolibri federation via its official OIDC plugin — **prototype-first**
  (research found config friction); the pack degrades to Kolibri-local
  accounts if the prototype fails validation, and says so plainly.
- Sneakernet federation: signed+encrypted **person/group-data bundles**
  (attributes + membership only — credentials never travel), applied
  per-person through the Kanidm admin API with an additive, per-attribute
  conflict policy; cross-site federation is sneakernet-only this wave
  (Kanidm's built-in replication is single-domain HA and cannot link
  distinct-site appliances).
- Every guarantee honest: identity is a system pack; enabling it
  reclassifies the appliance (see Data guarantees).

## Non-goals (this wave)

- Replacing Kolibri's (or any upstream's) account UI — federation, not
  re-skinning.
- SMS (GSM modem) and Meshtastic transports — interfaces defined now,
  transports land with later packs.
- Federation automation beyond the bundle format + a manual import runbook
  (no auto-sync, no selective-export tooling this wave).
- Account provisioning into local-only upstreams (OpenEMR, OpenBoxes) —
  documented limitation, not a sync tool.
- Full telephony / general email hosting (platform non-goal, stands).

## Anti-goals

- Any login requirement on the library (binding, recorded twice).
- A WAN or cloud dependency for login, reset, or notify.
- A second credential store in ARCA code — ARCA wraps Kanidm's API; it
  never stores passwords.
- Packs addressing transports directly ("just curl the modem") — packs call
  `send()`, period.

## Constraints

- Everything in the library spec and platform map binds. Upstream-auth
  evidence drives the IdP choice (owner direction 2026-12-07); the
  research's matrix is that evidence.
- Kanidm realities accepted as constraints: TLS mandatory; passkeys
  origin-bound to the site name (forces the naming decision below); LDAP is
  read-only LDAPS — sufficient, because every LDAP consumer we integrate
  (Tryton, Frappe) is bind+search.
- Debian 12 base; packaging per plan-time vetting (Kanidm official
  container vs community PPA — research Q3, decided with the
  university-wave criteria).
- SDD process; tests never touch the network.

## Approaches considered

1. **Kanidm (chosen; research-driven, pending owner review).** The only
   candidate that is a real OIDC IdP *and* an LDAP source *and* a single
   self-contained artifact with scheduled, versioned JSON backup. The
   upstream matrix sharpened the why: the platforms ARCA integrates need
   exactly OIDC + read-only-LDAPS — Kanidm's precise shape. Costs: CLI-first
   admin (answered by the people page), mandatory TLS + origin binding
   (answered by site naming), no official Debian package (plan-time
   vetting).
2. **Authelia + LLDAP (runner-up, documented).** Ships a non-CLI admin UI
   on day one at ~35 MB combined, but costs two services in lockstep, a
   second backup story (SQLite + the key_seed restore gotcha), and GPL-3.0
   in the stack — and its extra capabilities (read/write LDAP, forward-auth
   proxying) serve **no upstream we integrate**. Revisit only if the people
   page is cut from scope (the research's stated flip condition).
3. **No identity yet (per-pack accounts forever).** Rejected: every new
   system pack multiplies credential silos and reset runbooks, and the
   wraparound cycle's shared workforce — staff who are also learners — is
   exactly the case per-pack accounts fail.

## Design

### Pack layout

```yaml
# packs/identity/pack.yaml (shape; values provisional)
name: identity
class: system             # credentials are irreplaceable — see Data guarantees
version: 1
services: [kanidm, arca-people]    # arca-people: the separate admin service
# 8084, not 8083: 8083 is Kolibri's ZIP_CONTENT_PORT (university-pack Task 5 spike finding)
ports: {kanidm-https: 8443, kanidm-ldaps: 3636, arca-people: 8084}
hardware_floor: {ram_gb: 1, storage_gb: 2}   # provisional; validate RSS under OIDC load (research Q5)
state: [credentials, identity-config]
depends: [hub]
guarantees: [encryption-at-rest, backup]   # declared, not yet enforced — validate_appliance WARNS (see Data guarantees)
content: {}             # required key per packs.py; identity carries no content payload
```

```yaml
# packs/notify/pack.yaml
name: notify
class: system             # dispatch queue is state (comms-pack precedent)
version: 1
services: [arca-notify, arca-notify-mda, opensmtpd]
# arca-notify moved off 8084 — that port now belongs to arca-people (identity); 8083 is Kolibri's ZIP_CONTENT_PORT
ports: {arca-notify: 8085, smtp: 25, submission: 587}
hardware_floor: {ram_gb: 1, storage_gb: 5}   # spool headroom; provisional
state: [dispatch-queue]
depends: [hub]            # identity optional — see "to" semantics
guarantees: [encryption-at-rest, backup]   # declared, not yet enforced — validate_appliance WARNS (see Data guarantees)
content: {}               # required key per packs.py; notify carries no content payload
```

Both floors provisional per the platform rule (refuse-to-build validation,
plain language). Tier-2 placement stands from the platform map, with the
guarantee consequence resolved under Data guarantees.

### Identity: Kanidm

- Kanidm single binary: OIDC provider (ES256, PKCE enforced) + read-only
  LDAPS gateway (TLS-only). No plain LDAP, no directory writes.
- **People page (`arca-people`, amended — separate admin service):** the
  hub stays login-free (anti-goal, untouchable), so `arca-people` is its
  own tiny FastAPI service on **port 8084** — explicitly not 8083, which
  is Kolibri's ZIP_CONTENT_PORT. It is OIDC-fronted via Kanidm (an admin
  session is required), talks to Kanidm with a **service account** whose
  credential lives in a root-only env file issued at install, and exposes:
  create/update person, capture contact channels, group membership, issue
  credential-reset link/QR. Bilingual ARCA UI, design tokens. No password
  ever touches ARCA storage. The hub gains nothing auth-wise; when
  identity is enabled the hub shows an "Administration" link to the people
  service — the same card pattern as the University card. This is the
  scope item that keeps Kanidm ahead of Authelia+LLDAP; if it slips, the
  runner-up comparison reopens.
- **Credential model (controller-drafted default):** passkey is the primary
  credential — Kanidm's strength, and QR enrolment works fully offline.
  Because Kanidm LDAP binds require a separate per-person Unix/LDAP
  password (passkey-only users cannot bind), a **LDAP-bindable credential
  is issued on demand**: when a person first needs a LDAP-only pack (GNU
  Health, ERPNext), the people page issues it and shows it once. Not
  default-on: most users never need it, and every standing password is
  attack surface on an unattended appliance.
- Self-service reset rides Kanidm's built-in reset links/QR, surfaced
  through the people page.

### Site naming & TLS (amended — resolves research Q1)

Passkey origin binding makes the site name a one-time, forever decision.
The original `.local` scheme was **broken by evidence** (builder-check):
Chromium validates WebAuthn RP IDs against the Public Suffix List, and
`.local` is not a PSL entry — passkey registration fails with
`SecurityError` in Chrome/Edge/Brave/Android. Kanidm additionally warns
that a domain rename breaks every enrolled passkey. The scheme below
replaces it.

- `appliance.yaml` gains a REQUIRED **`site_domain`**: a real domain the
  deploying organization owns or controls — a subdomain per site of the
  org's domain (e.g. `merida.salud.example.org`); the org's domain itself
  must not be a PSL entry. Kanidm's domain = `<site-code>.<site_domain>`.
  Validation **refuses a domain the deployer doesn't control**, in plain
  language — typing someone else's domain must fail at install, not at
  first login. RP-ID checks are local: no WAN connectivity is needed at
  the point of use.
- **Why not an ARCA-registered global domain** (controller call): domain
  registration is an outward, paid, org-identity action the owner has not
  authorized. Deployer-owned domains keep custody with the deploying
  organization.
- A `.local` fallback remains possible for sites with no domain, but is
  documented as **PASSKEY-LIMITED** — password + TOTP only — and is not
  the recommended path.
- Each appliance generates a **per-site CA at install**; Kanidm TLS and
  all pack HTTPS chain to it. Clinic laptops/phones trust it by
  installing the CA cert once, delivered from the hub with a printed QR +
  SHA-256 fingerprint in the ops doc for out-of-band verification (same
  trust posture as the appliance admin password).
- mDNS still advertises a LAN alias; IPs may change, the domain may not.
- Rejected: one fixed name for all sites (`idm.arca.example.org` style
  shared across sites) — simpler certs, but passkeys and TLS would be
  valid across sites, blurring the credential boundary the federation
  model depends on; any future WAN link between sites needs distinct
  names anyway.

### Upstream auth matrix — consequences

| Upstream | Federation path | This wave |
|---|---|---|
| Kolibri | OIDC via official plugin | **In scope, prototype-first** (below) |
| OpenMRS | OIDC via `oauth2login` module | Deferred to EMR pack (step 5); public walkthroughs are Keycloak-only — test against Kanidm then (research Q10) |
| GNU Health | **LDAP only** — `trytond_ldap_authentication`; RFC-2255 URI with SSL → Kanidm LDAPS compatible | Integration runbook at step 5; the read-only LDAPS gateway is already the right shape |
| ERPNext | LDAP (Frappe core, bind+search) or OIDC social login | Step 6; read-only LDAPS sufficient |
| OpenEMR | **Local accounts only** — no federation surface | Documented limitation; username-alignment runbook when the pack lands (research Q9) |
| OpenBoxes | **Local accounts only** (OSS build has zero LDAP/OAuth deps) | Same |

The matrix is the owner-directed evidence behind Kanidm: the integrated
platforms need exactly OIDC + read-only-LDAPS. The local-only rows are a
provisioning-alignment problem, documented here and deliberately not solved
this wave.

### Kolibri federation — prototype-first

The official `kolibri-oidc-client-plugin` is the only Kolibri federation
path and is early-stage (documented config friction). The plan's first
implementation task is therefore a **spike**: stand the plugin against
Kanidm on the preview VM and validate learner-account creation,
progress-record continuity across login methods, and fully-offline
behaviour. Pass → Kolibri ships OIDC-fronted. Fail → Kolibri keeps local
accounts, the manifest and ops doc say so, and federation retries when the
plugin matures. Either outcome is acceptable; silent breakage is not (the
university wave's `/learn/` spike rule, same posture).

### Sneakernet federation: signed credential bundles

- **Vehicle (amended):** the bundle is a signed+encrypted JSON archive of
  **person/group data only** — attributes and group membership. The
  original whole-DB design was **broken by evidence** (builder-check):
  Kanidm `database restore` replaces the entire database, server stopped,
  version-pinned to the exact server build — fundamentally incompatible
  with the additive per-attribute policy below. It is dropped.
- **Credentials never travel.** No password-hash or TOTP import exists in
  Kanidm — deliberate upstream design, and consistent with the additive
  model. The destination re-enrols each imported person after import via
  the people page: passkey, reset-QR, or password. The ops doc and people
  page state this plainly.
- **Import path:** the importer applies the bundle per-person through the
  Kanidm HTTPS admin API: create-or-update persons, set attributes, merge
  group membership. This makes the existing conflict policy implementable
  (whole-DB restore never could).
- **Conflict policy v1 (controller-drafted, open to owner revision):**
  bundles are additive; on collision, last-write-wins **per attribute** by
  bundle timestamp, and the import tool prints a per-person diff for admin
  confirmation before applying. Rationale unchanged: per-attribute +
  human confirmation keeps the tool dumb and the admin informed. Revisit
  with real multi-site usage.
- Selective export ("send clinic B these 12 staff") is a follow-up.

### Bundle signing & encryption (`compendium.identity`, new module)

The pipeline's ed25519 tooling is verify-only, so this wave adds a small
greenfield module, scoped:

- **Format:** sign-then-encrypt — ed25519 signature over the canonical
  JSON, then AES-GCM to the destination's public key. Uses the same
  `cryptography` library `updates.py` already imports for signature
  verification — no new dependency.
- **CLI:** `bundle export` / `bundle sign` / `bundle import`, mirroring
  pipeline discipline (offline, plain-language errors).
- **Keys:** per-site keypairs generated at install.
- **First-exchange bootstrap (TOFU):** the operator at the destination
  generates an **invite file** — the destination's public key + site
  identity — and transports it to the source by sneakernet or QR. The
  source verifies it out-of-band by fingerprint (same trust posture as
  the admin password and the per-site CA). Only then can the source
  encrypt a bundle to that destination. The ops doc documents the
  ceremony step by step.
- **No live inter-site replication.** Kanidm's built-in replication is
  single-domain HA — one domain, at most two same-version nodes
  (builder-check). It can never link distinct-site appliances, so it is
  not a federation path; it remains a same-site HA feature we may adopt
  later, and the ops doc stops promising otherwise.

### Notify: one API, one queue, OpenSMTPD behind it

- **`arca-notify`**: tiny ARCA-owned service (Python, pipeline discipline).
  One endpoint: `POST /send {to, message, urgency}`, writing to a SQLite
  dispatch queue with durable retry/backoff and per-channel status. The
  queue is the architecture; SMTP is one ingress.
- **MDA bridge (amended):** OpenSMTPD pipes accepted LAN mail to
  `arca-notify-mda`, a small pipe script that parses the message and
  enqueues it into the same SQLite dispatch queue with channel `smtp`.
  The `smtp` consumer relays out via localhost submission, back into
  OpenSMTPD. EMR-originated mail is therefore first-class: every
  appointment reminder is a queue row with urgency and status, not an
  opaque SMTP hop.
- **OpenSMTPD** (Debian 12 main, ~15-line config) listens on 25/587. Both
  EMR candidates are plain SMTP clients (Tryton `[email]` URI; OpenMRS
  `mail.smtp.*` — exact keys confirmed at EMR vetting, research Q8). Packs
  on the appliance submit via localhost; packs on sibling appliances via
  LAN.
- **"Reachable" semantics (amended):** LAN-deliverable now. WAN/external
  delivery is store-and-forward until a relay link exists; **WAN relay is
  deployer-gated and disabled by default**, and the ops doc says in plain
  language why — an appliance that relays to arbitrary external addresses
  is an open-relay risk, and the default posture must not create one.
  True offline patient reach arrives with the SMS/Meshtastic transports.
- **Ingress posture (builder's call — research Q7):** trusted-LAN —
  OpenSMTPD accepts from the site LAN without per-host credentials,
  matching the appliance's open-LAN posture. Per-pack SMTP credentials are
  the documented hardening step for deployments that want them.
- **Transports as queue consumers (interfaces now, transports later):**
  each transport is a small consumer reading channel-tagged queue rows:
  `smtp` (now), `gsm-sms` (later, with hardware), `meshtastic` (later, with
  the comms pack). Urgency (`info | normal | urgent`) is a queue field;
  routing policy (urgent → SMS once it exists) is defined in notify config
  now and inert until transports land.
- **Channels (amended):** notify keeps its **own channel-address table**
  (person_id → email/phone/meshtastic), written by the people-page action.
  No Kanidm schema extension — the stock Kanidm person has no phone field,
  and notify owning its channel table keeps address data where the queue
  reads it. The people-page form captures **display name + email +
  optional phone**.
- **`to` semantics (amended):** two forms. (1) An **identity user** —
  notify resolves the person's channels from its own channel table
  (populated by the people page); **this form is refused loudly — a
  structured error — when the identity pack is absent.** (2) A
  **free-form address** supplied by the calling pack — patients live in
  the EMR, not the IdP, so most reminder recipients are free-form — which
  always works, identity present or not. The address book is identity
  users + free-form addresses; notify never owns person records.

### Data guarantees (amended — deferred, documented honestly)

- Identity is a **system pack**: the credential store is irreplaceable, and
  the platform map's guarantees still bind as the target — LUKS with
  passphrase boot, encrypted-USB backup rotation, scheduled restore
  drills. **But the base does not have them** (builder-check: LUKS,
  encrypted-USB backup, and drills exist nowhere in the appliance today).
  This wave ships identity+notify **without** them.
- **The honest posture:** system packs declare
  `guarantees: [encryption-at-rest, backup]` in `pack.yaml`, and
  `validate_appliance` **WARNS in plain language, non-blocking**, that the
  declared guarantees are not enforced yet — no pretending, no fake
  enforcement. The ops doc repeats the warning next to the enable
  identity instructions. The anti-goal is honored by honesty in docs.
- **Follow-up wave:** a "data-guarantees" wave builds the actual
  machinery (LUKS passphrase boot, USB rotation, drills); until it lands,
  the declaration-plus-warning above is the whole mechanism. Kanidm's
  scheduled JSON backups still exist and are still the identity payload
  once rotation arrives; notify's queue joins the same set then.
- **The Tier-2 tension stands, restated:** guarantees follow the pack, not
  the tier — enabling `identity` makes the appliance a system-pack
  appliance in intent, and the deferred wave closes the gap between intent
  and enforcement. A site that cannot eventually staff passphrase boot
  defers identity; the degradation path (Kolibri and EMR local accounts)
  exists and is documented, so this is a real choice, not a trap.

### Testing

- Unit: bundle sign-then-encrypt/decrypt (ed25519 signature over canonical
  JSON, AES-GCM to destination pubkey; wrong key, tampered payload, bad
  signature all refused), **API-import conflict tests** (per-attribute
  LWW by bundle timestamp, additive merge of group membership, per-person
  diff printed before apply), **TOFU key-ceremony test** (invite file →
  fingerprint verification → encrypt to verified key; unverified invite
  refused), **site_domain validation tests** (PSL-entry refusal,
  foreign-domain refusal, valid subdomain accepted, `.local` fallback
  flagged PASSKEY-LIMITED), **MDA enqueue tests** (`arca-notify-mda` pipe
  input → parsed → queue row with channel `smtp`, urgency, status),
  notify queue semantics (enqueue, retry/backoff, crash-during-dispatch,
  WAN relay refused while disabled), `to` resolution (identity user vs
  free-form; **identity `to` refused loudly when the identity pack is
  absent**), **8084 port guard** (arca-people binds 8084, nothing else
  does; 8083 never used — Kolibri ZIP_CONTENT_PORT), `validate_appliance`
  warning path for unenforced `guarantees`, pack-manifest validation for
  both packs.
- VM smoke: people page creates a user, captures channels, and emits a
  reset QR; OIDC login from a test client through arca-people; LDAPS bind
  with an issued Unix password; `send()` → queue → MDA enqueue → SMTP
  delivery on the LAN; bundle export on site A → invite → import on site B
  with admin-confirmed diff, then destination-side credential enrolment;
  Kolibri OIDC spike outcome recorded either way; library still open with
  no login.
- All offline; Kanidm, the Kolibri plugin, and OpenSMTPD artifacts are
  pinned/fetched in designated provisioning steps per the fetch rules.

## Decided by the user (standing, restated)

- Identity scope: system packs + LMS only; the library stays open
  (platform map, 2026-12-06).
- LUKS passphrase boot + encrypted USB rotation + restore drills for
  system packs (platform map, 2026-12-06) — **standing direction, but the
  machinery does not exist in the base yet; enforcement is deferred to the
  data-guarantees wave and declared honestly until then (see Data
  guarantees).**
- IdP selection driven by the upstream auth matrix, not feature lists
  (owner direction, 2026-12-07).

## Controller-drafted calls (pending owner review)

- Kanidm primary / Authelia+LLDAP runner-up (research §2, matrix-confirmed
  §6).
- Two packs rather than one combined pack — separate failure domains,
  floors, and backup cadences; notify is useful to packs before identity is
  adopted.
- LDAP-bindable credential issued on demand, not default-on.
- Bundle conflict policy: additive, per-attribute last-write-wins with an
  admin-confirmed diff.
- Bundle = signed+encrypted person/group-data only; per-person Kanidm
  admin-API import; credentials never travel.
- Bundle format + tooling: new `compendium.identity` module, sign-then-
  encrypt (ed25519 over canonical JSON, then AES-GCM) on the existing
  `cryptography` dependency; TOFU invite-file ceremony for first exchange.
- Notify ingress: OpenSMTPD → `arca-notify-mda` pipe → SQLite queue
  (channel `smtp`); WAN relay deployer-gated, disabled by default.
- Notify channels: own channel-address table written by the people page;
  identity `to` refused loudly when the identity pack is absent.
- `arca-people` as a separate OIDC-fronted admin service on 8084 with a
  Kanidm service account (see Builder's calls).
- Kolibri OIDC spike gating the federation commitment.
- Notify classified a system pack (queue is state; comms precedent).

## Builder's calls (open to correction)

- Site naming/TLS scheme (`site_domain` required in `appliance.yaml`;
  Kanidm domain `<site-code>.<site_domain>`; per-site CA at install;
  `.local` PASSKEY-LIMITED fallback) — controller-drafted after the
  builder-check broke the `.local` premise; the one genuinely
  hard-to-reverse call this wave; flagged for owner confirmation.
- Kanidm packaging (official container vs community PPA) by plan-time
  vetting; OpenSMTPD from Debian 12 main, no container.
- Hardware floors provisional pending RSS measurement under OIDC login
  load (research Q5).
- OpenSMTPD config minimal: LAN accept, local submit, on-disk queue. No
  webmail, no local mail hosting.
- People page = separate `arca-people` FastAPI service on 8084
  (OIDC-fronted via Kanidm, Kanidm service account), NOT a hub route —
  the hub stays login-free; it gains only an "Administration" link card
  when identity is enabled. Bilingual, design tokens.
- Notify ingress: trusted-LAN, no per-pack SMTP credentials by default.

## Implemented — what the live run settled (Task 7, 2026-12-11)

The 2026-12-11 VM validation passed end to end (kanidm ↔ arca-people
OIDC round trip; send() → queue → OpenSMTPD → real delivery; bundle
export → TOFU invite → admin-confirmed diff → import; Kolibri OIDC
spot-checks). Beyond the acceptance criteria, the live run settled a
batch of things no probe could, all pinned in code comments and tests:

- **Kanidm 1.12.2 endpoint layout**: the browser authorize endpoint is
  IdP-wide `/ui/oauth2` (per-client `/oauth2/openid/<client>/authorize`
  404s); the token endpoint is IdP-wide `/oauth2/token`; the JWKS path
  is singular `public_key.jwk`; id_tokens carry the **per-client issuer**
  `<kanidm>/oauth2/openid/<client_id>` (the IdP-wide base is refused).
- **arca-people's OIDC HTTPS calls must pin the per-site CA** — kanidm's
  chain is unknown to the system trust store (the exchange otherwise
  dies with CERTIFICATE_VERIFY_FAILED). Contrast: the Kolibri plugin
  ships `OIDC_VERIFY_SSL = False` (T6 follow-up stands).
- **Service-account grants**: a bare service account sees nothing over
  the v1 API; arca-people's needs `idm_people_admins` + `idm_group_admins`
  (installer grants both). Group records list members as **SPNs** —
  membership checks must match the bare name or `name@` prefix.
- **v1 write shapes**: `_update_intent` is a **GET** with `?ttl=`
  (`{"token", "expiry_time"}`; POST is 405); membership add/remove is
  POST/DELETE `/v1/group/<g>/_attr/member` with a **raw JSON array**
  body (an object 422s; person-in-path DELETE 404s).
- **First admin**: the installer's `arca_admin` person (credential at
  `/etc/arca/people-admin`, 0600 root); the CLI's only non-interactive
  password setter is the ONLINE `kanidmd recover-account` (same
  `new_password:` parser as idm_admin). `group get` prints "No matching
  group" (not "No matching entries"), and an expired `whoami` **panics**
  (rc 101) with the account name in the panic text — freshness checks
  must require rc 0 AND the name.
- **OpenSMTPD 6.8 (Debian 12)**: an `mda` action delivers **locally** —
  recipients are validated against getpwnam (arbitrary EMR addresses
  550) and the pipe runs **as the recipient**; the shipped fix is a
  `virtual <table>` aliases catch-all (`@ → compendium`) so smtpd drops
  privileges itself (the old wrapper's `runuser` does not exist on
  Debian 12). The MDA match is scoped by the port-25 listener plus the
  `from local` loop-breaker — the original `match tag LAN` formulation
  proved unreliable across source classes on the preview VM (tagged
  sessions silently relayed instead of queued). OpenSMTPD resolves via
  **DNS only** — `/etc/hosts` is not consulted for MX/A (LAN mail
  domains need real DNS); the dispatcher's envelope sender is **null**
  (`MAIL FROM:<>`) so failed deliveries cannot bounce into a self-loop.
- **Kolibri**: the shim's `WebpackBundleHook` for a login-button bundle
  500'd the whole auth page (no built frontend ships for the bundle id;
  the auth render reads the missing build stats) — removed; the SSO
  entry stays the documented `/oidcauthenticate/` operator link.
- **Kanidm floors observed**: ~141 MB RSS (159 MB high-water) under
  1,100 OIDC/API hits with zero growth — comfortably inside the pack's
  provisional `ram_gb: 1` floor.

## Follow-ups (recorded, not this wave)

- **Data-guarantees wave (first follow-up):** LUKS passphrase boot,
  encrypted-USB backup rotation, scheduled restore drills, plus making
  `validate_appliance` enforce the `guarantees` declaration this wave only
  warns about.
- Domain-registration decision (ARCA-registered global domain) — parked
  with the owner; deployer-owned domains stand until the owner authorizes
  the outward, paid registration.
- Kanidm built-in replication as **same-site HA** (two same-version nodes,
  one domain) — deferred, not a federation path; no live inter-site
  replication is promised anywhere until something else builds it.
- Selective (per-person/group) bundle export via SCIM or the Kanidm API.
- SMS transport (GSM modem) and Meshtastic transport (with the comms
  pack); urgency-based routing activation.
- OpenMRS `oauth2login` rework tracking + Kanidm-specific testing
  (research Q10); GNU Health / ERPNext LDAP integration runbooks (steps
  5–6).
- OpenEMR / OpenBoxes username-alignment runbook (research Q9).
- Kanidm↔Kanidm **same-site HA** replication configuration (two
  same-version nodes, one domain) — deferred; explicitly not a
  cross-site federation path (see Bundle signing & encryption).
- Learner-record backup riding the same USB rotation (university-pack
  follow-up, now unblocked).
