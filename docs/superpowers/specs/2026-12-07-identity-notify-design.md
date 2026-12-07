# Identity + Notify Packs — Design

Date: 2026-12-07
Status: DRAFT (controller-drafted under the owner's 2026-12-07 autonomy mandate; pending owner review before planning)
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
    self-service credential reset with QR enrolment, and a thin ARCA
    "people" admin page over the Kanidm API.
  - `packs/notify/` — one ARCA-owned `send(to, message, urgency)` HTTP API
    with a durable local queue; OpenSMTPD as the LAN SMTP endpoint behind
    it.
- One login across authenticated packs: OIDC where upstreams support it
  (Kolibri now, OpenMRS at step 5), LDAP for the rest (GNU Health, ERPNext).
- Kolibri federation via its official OIDC plugin — **prototype-first**
  (research found config friction); the pack degrades to Kolibri-local
  accounts if the prototype fails validation, and says so plainly.
- Sneakernet federation: signed credential bundles built on Kanidm's JSON
  online backup, signed/versioned with the pipeline's existing ed25519
  tooling; live replication when links exist (Kanidm built-in — nothing to
  build).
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
services: [kanidm, arca-people]    # arca-people: the admin wrapper page
ports: {kanidm-https: 8443, kanidm-ldaps: 3636}
hardware_floor: {ram_gb: 1, storage_gb: 2}   # provisional; validate RSS under OIDC load (research Q5)
state: [credentials, identity-config]
depends: [hub]
content: {}             # required key per packs.py; identity carries no content payload
```

```yaml
# packs/notify/pack.yaml
name: notify
class: system             # dispatch queue is state (comms-pack precedent)
version: 1
services: [arca-notify, opensmtpd]
# 8084, not 8083: 8083 is Kolibri's ZIP_CONTENT_PORT (university-pack Task 5 spike finding)
ports: {arca-notify: 8084, smtp: 25, submission: 587}
hardware_floor: {ram_gb: 1, storage_gb: 5}   # spool headroom; provisional
state: [dispatch-queue]
depends: [hub]            # identity optional — see "to" semantics
content: {}               # required key per packs.py; notify carries no content payload
```

Both floors provisional per the platform rule (refuse-to-build validation,
plain language). Tier-2 placement stands from the platform map, with the
guarantee consequence resolved under Data guarantees.

### Identity: Kanidm

- Kanidm single binary: OIDC provider (ES256, PKCE enforced) + read-only
  LDAPS gateway (TLS-only). No plain LDAP, no directory writes.
- **People page**: thin bilingual ARCA UI over the Kanidm HTTPS API
  (OpenAPI-generated Python client): create person, group membership,
  issue credential-reset link/QR. No password ever touches ARCA storage.
  This is the scope item that keeps Kanidm ahead of Authelia+LLDAP; if it
  slips, the runner-up comparison reopens.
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

### Site naming & TLS (builder's call — resolves research Q1)

Passkey origin binding makes the site name a one-time, forever decision.

- Each site gets a hostname **`arca-<site-code>.local`** (e.g.
  `arca-merida.local`), chosen at install and recorded in
  `appliance.yaml`. `<site-code>` is short, lowercase, pronounceable over a
  radio.
- Each appliance generates a **per-site CA at install**; Kanidm TLS and all
  pack HTTPS chain to it. Clinic laptops/phones trust it by installing the
  CA cert once, delivered from the hub with a printed QR + SHA-256
  fingerprint in the ops doc for out-of-band verification (same trust
  posture as the appliance admin password).
- mDNS advertises the hostname on the LAN; IPs may change, the name may
  not.
- Rejected: one fixed name for all sites (`idm.arca.local`) — simpler
  certs, but passkeys and TLS would be valid across sites, blurring the
  credential boundary the federation model depends on; any future WAN link
  between sites needs distinct names anyway.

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

- Vehicle: Kanidm's online backup — a single versioned JSON file containing
  the credential store. ARCA tooling wraps it: **sign with the pipeline's
  existing ed25519 discipline, encrypt to the destination site's key, pin
  the Kanidm version** (restore must match server version; the importer
  refuses mismatches in plain language).
- v1 is whole-identity export. Selective export ("send clinic B these 12
  staff") via SCIM or the per-person API is a follow-up.
- **Passkeys do not transfer** (origin-bound). Bundles carry password/TOTP
  credential material and group membership; the destination re-enrols
  passkeys via reset-QR. The ops doc and people page state this plainly.
- **Conflict policy v1 (controller-drafted, open to owner revision):**
  bundles are additive; on collision, last-write-wins **per attribute** by
  bundle timestamp, and the import tool prints a per-person diff for admin
  confirmation before applying. Rationale: credential material (passwords,
  TOTP secrets, group membership) is exactly the data where a silent merge
  loses someone's access; whole-person last-write-wins would clobber a
  destination-side group change with a stale source record. Per-attribute +
  human confirmation keeps the tool dumb and the admin informed. Revisit
  with real multi-site usage.
- Live links: Kanidm's built-in replication covers LAN/WAN federation when
  links exist — nothing to build.

### Notify: one API, OpenSMTPD behind it

- **`arca-notify`**: tiny ARCA-owned service (Python, pipeline discipline).
  One endpoint: `POST /send {to, message, urgency}`, writing to a SQLite
  dispatch queue with durable retry/backoff and per-channel status. The
  queue is the architecture; SMTP is one ingress.
- **OpenSMTPD** (Debian 12 main, ~15-line config) listens on 25/587. Both
  EMR candidates are plain SMTP clients (Tryton `[email]` URI; OpenMRS
  `mail.smtp.*` — exact keys confirmed at EMR vetting, research Q8). Packs
  on the appliance submit via localhost; packs on sibling appliances via
  LAN. What LAN SMTP honestly delivers in v1: mail is accepted, durably
  queued, and never silently dropped — delivered to reachable recipients,
  store-and-forward for the rest until a link exists. True offline delivery
  to *patients* arrives with the SMS/Meshtastic transports; until then the
  ops doc says exactly that.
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
- **`to` semantics:** two forms. (1) An **identity user** — notify resolves
  the person's reachable channels from the identity directory (email first;
  phone/meshtastic fields reserved in the schema now). (2) A **free-form
  address** supplied by the calling pack — patients live in the EMR, not
  the IdP, so most reminder recipients are free-form. The address book is
  identity users + free-form addresses; notify never owns person records.

### Data guarantees (and the Tier-2 tension, resolved)

- Identity is a **system pack**: the credential store is irreplaceable, so
  the platform map's guarantees bind — LUKS with passphrase boot,
  encrypted-USB backup rotation, scheduled restore drills. Kanidm's
  scheduled JSON backups are this pack's payload in the USB rotation;
  restore drills cover identity restore explicitly. Notify's queue (small)
  joins the same backup set.
- **The tension, honestly:** the platform map places identity+notify on
  Tier 2, but system-pack guarantees were framed around Tier-3 data
  (EMR/ERP). Resolution: **guarantees follow the pack, not the tier.**
  Enabling `identity` makes the whole appliance a system-pack appliance —
  LUKS passphrase boot, USB rotation, drills. The ops doc states it
  plainly: *an appliance that knows who your people are must be treated
  like an appliance that holds records.* A site that cannot staff
  passphrase boot defers identity; the degradation path (Kolibri and EMR
  local accounts) exists and is documented, so this is a real choice, not
  a trap.

### Testing

- Unit: bundle sign/verify/refuse (wrong version, bad signature, tampered
  payload — ed25519 tooling), conflict-policy application (per-attribute
  LWW + diff output), notify queue semantics (enqueue, retry/backoff,
  crash-during-dispatch), `to` resolution (identity user vs free-form),
  pack-manifest validation for both packs.
- VM smoke: people page creates a user and emits a reset QR; OIDC login
  from a test client; LDAPS bind with an issued Unix password; `send()` →
  queue → SMTP delivery; Kolibri OIDC spike outcome recorded either way;
  library still open with no login.
- All offline; Kanidm, the Kolibri plugin, and OpenSMTPD artifacts are
  pinned/fetched in designated provisioning steps per the fetch rules.

## Decided by the user (standing, restated)

- Identity scope: system packs + LMS only; the library stays open
  (platform map, 2026-12-06).
- LUKS passphrase boot + encrypted USB rotation + restore drills for
  system packs (platform map, 2026-12-06).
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
- Kolibri OIDC spike gating the federation commitment.
- Notify classified a system pack (queue is state; comms precedent).

## Builder's calls (open to correction)

- Site naming/TLS scheme (`arca-<site-code>.local` + per-site CA at
  install) — the one genuinely hard-to-reverse call this wave; flagged for
  owner confirmation.
- Kanidm packaging (official container vs community PPA) by plan-time
  vetting; OpenSMTPD from Debian 12 main, no container.
- Hardware floors provisional pending RSS measurement under OIDC login
  load (research Q5).
- OpenSMTPD config minimal: LAN accept, local submit, on-disk queue. No
  webmail, no local mail hosting.
- People page lives in the hub UI as a pack-contributed route, bilingual,
  design tokens.
- Notify ingress: trusted-LAN, no per-pack SMTP credentials by default.

## Follow-ups (recorded, not this wave)

- Selective (per-person/group) bundle export via SCIM or the Kanidm API.
- SMS transport (GSM modem) and Meshtastic transport (with the comms
  pack); urgency-based routing activation.
- OpenMRS `oauth2login` rework tracking + Kanidm-specific testing
  (research Q10); GNU Health / ERPNext LDAP integration runbooks (steps
  5–6).
- OpenEMR / OpenBoxes username-alignment runbook (research Q9).
- Kanidm↔Kanidm live-replication configuration guide for linked sites.
- Learner-record backup riding the same USB rotation (university-pack
  follow-up, now unblocked).
