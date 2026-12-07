# ARCA Platform — Mid-Term Design (packs architecture)

Date: 2026-12-06
Status: approved 2026-12-06
Supersedes: the "Future complementary projects" section of
`2026-12-05-offline-medical-compendium-design.md` (that spec remains the
authority for the library itself; this spec governs how ARCA grows beyond it).

## Intent and the why

**The wraparound model (user articulation, 2026-12-07):** the point of the
university-hospital-in-a-box is the resiliency of the wraparound cycle —
the system *produces the next generation of talent, heals the sick, and
researches emerging ailments; the cycle continues and the system is
self-improving.* Every pack serves one or more legs of that cycle:
university trains, EMR/ERP deliver care and logistics, the library and
(later) research/pathology coverage feed the loop back on itself. When a
design choice is ambiguous, prefer the option that strengthens the cycle
over the one that merely adds a feature.

ARCA today is an offline medical library appliance. The goal it was built
for — a complete medical system of any scale surviving extreme
circumstances for years — needs more than a library: training delivery,
patient records, logistics, documentation, and communications. This design
turns ARCA from a single-purpose appliance into a **platform**: one
appliance base on which capabilities are *enabled* as feature packs, all
maintained in one repo, sharing identity, notifications, backup, updates,
and interoperability so the whole is operable by the same small teams the
library already targets.

**Current state:** this is a refactor of a working appliance, not
greenfield. The base already exists and is merged: hub, image builder
(Pi + x86 VM), license-gated content pipeline, systemd services, smoke
tests (waves 1–2; wave 2 in flight at time of writing). Platform work
generalizes these bones into base + packs.

## Goals

- One appliance, many capabilities: an operator enables packs in
  `appliance.yaml`; the image builder composes a bootable system from the
  base + enabled packs.
- Two pack classes with different guarantees, enforced by the base:
  - **Content packs** (library, university content): rebuildable from the
    pipeline; losing the disk loses nothing irreplaceable.
  - **System packs** (EMR, ERP, scribe, comms): hold irreplaceable or
    sensitive data; they may not ship without backup hooks,
    upgrade-with-rollback, and encryption-at-rest.
- Packs declare a **hardware floor**; `appliance.yaml` validation refuses
  configurations the hardware cannot carry, in plain language.
- Cross-cutting services built once, consumed by every pack: identity,
  notify, backup, interop (FHIR), observability.
- Offline-first everywhere: every capability works with zero WAN; WAN and
  inter-site links are enhancements, never requirements.
- The license gate generalizes from content to pack dependencies: every
  upstream is vetted (license + maintenance) before adoption, with the
  findings recorded.
- **The base is domain-agnostic** (user direction 2026-12-06): nothing in
  the base services (hub, identity, notify, backup, updates, interop
  transport, license gate) assumes medicine — medical and public-health
  specifics live in packs. If the product later expands beyond clinics,
  hospitals, or medicine entirely (civil defense, disaster response,
  general public-sector resilience), that expansion is "the same base,
  different packs," not a fork. This is a boundary discipline, not a
  mandate to build speculative abstraction: we keep medical assumptions
  out of the base, and build nothing for hypothetical domains until one
  is actually scheduled.

## Non-goals (for this design's horizon)

- Full telephony (SIP PBX) and general email hosting — deferred; the
  notify service covers reminder/alert traffic first.
- A plugin *marketplace* or third-party pack SDK — packs are first-party,
  in-repo, reviewed like everything else.
- Replacing upstream systems (OpenMRS, Kolibri, …) with our own — packs
  package and integrate upstreams; they do not fork them (a pack that must
  fork graduates to its own repo, see Approaches).

## Anti-goals

- A pack that silently requires internet at the point of use.
- Stateful packs shipping without their data guarantees ("we'll add
  backups later" is a failure mode this design exists to prevent).
- Security theater: controls that make unattended appliances unusable
  without meaningfully protecting data (see the encryption decision).
- Microservice sprawl: every always-on service must justify its RAM/CPU
  against the hardware floor of the smallest tier that enables it.

## Constraints

- Everything in the library spec still binds: EN/ES, cheap hardware,
  offline operation, license gate, disclaimers/governance posture, and
  **open access to the library** (no login for content — the recorded
  decision stands).
- One repo (`offgrid-medicine/arca`) until a pack graduates.
- Same toolchain and process: uv/Python pipeline, SDD workflow, license
  vetting with evidence, conventional commits.

## Approaches considered

1. **A — strict monorepo packs.** Everything in-repo forever. Simplest
   governance; a heavy pack (EMR) may eventually strain it.
2. **B — sibling project family.** `arca-library`, `arca-emr`, … on a
   shared base. Clean per-project focus; duplicated infra and painful
   cross-cutting work at one-team scale.
3. **A+C (chosen by the user): monorepo packs with a graduation hatch.**
   Packs live in `packs/<name>/` with a manifest (class, services,
   dependencies, hardware floor, content sources). A pack graduates to its
   own repo only when it grows its own contributor community or must track
   an upstream fork closely; the base consumes graduated packs as pinned
   artifacts, same as upstream software.

## Architecture

```
┌────────────────────────── appliance (Pi / mini-PC / server) ─────────────────────────┐
│ BASE (always on)          CROSS-CUTTING SERVICES           PACKS                      │
│ ├─ hub (routing, cards)   ├─ identity (lean IdP; system    ├─ library     [content] ✓ │
│ ├─ kiwix-serve            │   packs + LMS only — library   ├─ university  [content]   │
│ ├─ appliance.yaml         │   stays open)                  ├─ emr         [system]    │
│ ├─ update / rollback      ├─ notify (one API; LAN SMTP     ├─ erp         [system]    │
│ │  (signed, atomic)       │   first; SMS modem,            ├─ scribe     [system]    │
│ ├─ observability          │   Meshtastic transports later) └─ comms       [system]    │
│ └─ license gate           ├─ backup (encrypted USB                                  │
│                           │   rotation + restore drills)                             │
│                           └─ interop (FHIR R4 facade +                              │
│                             signed bundle store-and-forward)                        │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

### Pack catalog (mid-term)

| Pack | Class | What it is | Candidate upstreams (to be vetted per the tooling-survey rule) |
|---|---|---|---|
| library | content | waves 1–3; open access, no login | kiwix, own pipeline |
| university | content | library + offline LMS: courses, enrollment, progress, assessment. Learner accounts exist (progress needs them) but gate only LMS features, never library content | Kolibri-first (offline-native, Pi-class, ricecooker channels); Moodle/MoodleBox alternative |
| emr | system | patient records, scheduling, orders; plugs into interop + notify | OpenMRS vs GNU Health — own brainstorm + vetting |
| erp | system | sourcing/distribution/production logistics for medicines and supplies | OpenBoxes (purpose-built for low-resource health supply chains); ERPNext as heavy alternative |
| scribe | system | privacy-first offline transcription/dictation | whisper.cpp / faster-whisper, local-only |
| comms | system | Meshtastic/LoRa gateways, store-and-forward messaging (message queues are state → system-pack guarantees), SDR | Meshtastic; SDR receive first — **transmit is a deployer licensing responsibility**, documented |

### Identity

- Per-site IdP on every appliance; lean and resilient is the selection
  criterion (candidates: Kanidm, Authelia, LLDAP; Keycloak ruled out as too
  heavy for the floor). Final choice by vetting when the pack is scheduled.
- **Scope (user decision 2026-12-06): system packs + LMS accounts only.**
  The library stays open, no login — the recorded library-spec decision
  stands and the Tier-1 floor is unchanged.
- One login across authenticated packs (OIDC where upstreams support it,
  LDAP fallback). Federation between sites is optional-connectivity, like
  updates: works over LAN/WAN when links exist; signed credential bundles
  move by sneakernet otherwise.

### Notify

- One local API (`send(to, message, urgency)`); packs never address a
  transport. **LAN SMTP ships first**; GSM-modem SMS and Meshtastic
  transports arrive incrementally (Meshtastic with the comms pack);
  SIP/telephony later. EMR appointment reminders are the forcing use case.

### Interop (FHIR)

- Every appliance exposes a FHIR R4 facade (IPS profile as the canonical
  patient-transfer document, US Core where relevant).
- **ARCA↔ARCA**: signed FHIR bundles, store-and-forward over LAN, WAN,
  USB, or the comms pack — no live connectivity assumed.
- **ARCA↔major EMRs (Epic, Oracle Health/Cerner)**: ARCA ships the client
  side (FHIR R4, SMART-style OAuth, request-for-records flows). Access to
  those systems is gated by institutional agreements and app registration
  — a deployer responsibility, documented plainly (the same posture as the
  license gate). Emergency frameworks (e.g. TEFCA in the US) documented as
  the relevant paths.
- **Timing (builder's call):** interop is built as the first component of
  the EMR pack (step 5), since the EMR is its first consumer; the
  Epic/Oracle client connectors are implemented but exercised only when a
  deployment has WAN + agreements.
- **EMR selection criterion (user decision 2026-12-06):** the EMR we
  choose must already provide native FHIR support — the interop layer
  augments and transports; it does not bolt FHIR onto an EMR that lacks
  it. This weighs on the OpenMRS-vs-GNU-Health vetting.

### Data guarantees for system packs (user decisions 2026-12-06)

- **Encryption at rest — theft model, passphrase boot.** LUKS full-disk
  encryption on system-pack appliances; a human types the passphrase after
  power events (ops doc covers the procedure). Defends a stolen device;
  no TPM requirement (weak Pi support); not opt-in — system packs ship
  encrypted, period.
- **Backups — encrypted USB rotation + restore drills.** Staff-run
  rotation of encrypted USB media with documented, scheduled restore
  drills ("backups exist" ≠ "backups restore"). A paired second appliance
  with LAN replication is the documented gold tier, not the default.

### Hardware tiers (provisional floors — validate on real hardware)

- Tier 1 (Pi 5, 8 GB RAM, 64 GB storage): base + library (+ university
  content serving).
- Tier 2 (mini-PC, 16 GB RAM, 512 GB): + university LMS, identity, notify,
  comms.
- Tier 3 (server, 32 GB+ RAM, 1 TB+): + EMR, ERP, scribe (model-size-
  dependent).
- Pack manifests declare floors; validation is plain-language and
  refuse-to-build, not degrade-silently. Numbers are provisional until
  hardware validation (same posture as the library spec).

### Sequencing (accepted by the user 2026-12-06)

1. Wave 2 (in flight): training content + schools.
2. Wave 3: WikEM (mwoffliner), StatPearls (E-utilities), Khan via
   ricecooker; automatic updates machinery (OPDS-driven, signed, atomic).
3. University pack (Kolibri) — first real pack; designs the pack manifest
   schema and `appliance.yaml` shape.
4. Identity + notify.
5. EMR pack (own brainstorm: OpenMRS vs GNU Health) — interop/FHIR facade
   built as its first component.
6. ERP pack (OpenBoxes vetting).
7. Scribe pack.
8. Comms pack.
Each numbered item gets its own brainstorm → spec → plan → SDD cycle; this
document is the map, not the plan.

## Decided by the user

- Structure: monorepo packs with graduation hatch (A+C).
- FHIR interop in scope, including major-EMR client support.
- The sequencing above.
- Identity scope: system packs + LMS only; library stays open.
- Encryption: theft model — LUKS, passphrase at boot, not optional for
  system packs.
- Backups: encrypted USB rotation + documented restore drills; paired
  appliance as gold tier.
- EMR selection requires native FHIR support.
- The base stays domain-agnostic (expansion beyond medicine = same base,
  different packs).
- **The 64 GB budget bounds the never-connected core image only**
  (2026-12-06): the pre-installed bundle must carry the top-priority
  content for an appliance that never sees a network. When connectivity
  exists, larger or lower-priority content packs (e.g. the full Khan
  channel, additional libraries) are chosen and fetched on demand after
  install. Content selection is therefore two classes: *first-install*
  (fits the core budget, survives zero connectivity forever) and
  *on-demand* (delivered post-install over any link, including
  sneakernet). The own-lane updates machinery (W3-R9) is the delivery
  path for on-demand content packs. **Which content from which source
  lands in which class is an explicit per-source curation decision**,
  made when the source enters the manifest and revisited as the bundle
  evolves: the criteria are clinical/operational criticality (would a
  never-connected site fail without it?), byte cost against the core
  budget, language coverage, and update cadence. The assignment is
  recorded per source in the manifest (a `distribution: core |
  on-demand` field when the own-lane updates machinery lands; until
  then, core is the default and the decision lives in each source's
  manifest comments and `license_note` discipline).

## Builder's calls (open to correction)

- Interop ships as the EMR pack's first component; Epic/Oracle connectors
  implemented but exercised only where WAN + agreements exist.
- Hardware floor numbers are provisional pending hardware validation.
- comms classified as a system pack (message queues are state); notify
  ships LAN-SMTP-first with incremental transports.
- Pack manifest schema and `appliance.yaml` shape — designed when the
  university pack (first real pack) is built.
- Kolibri-first for the LMS; ricecooker for Khan content (per the wave-2
  tooling survey).
- IdP shortlist (Kanidm/Authelia/LLDAP) pending vetting.
- IPS as the canonical transfer document; signed-bundle store-and-forward
  as the ARCA↔ARCA substrate.
- GPL note (from wave 2): the pipeline links zimscraperlib (GPL-3.0); when
  the repo opens up, the pipeline is GPL-3.0-or-later. Pack-level license
  vetting inherits this habit.

## Open questions (deployer-facing, documented not solved)

- Telephony/email beyond notify (deferred by the user).
- SDR transmit licensing per jurisdiction.
- Data-sharing agreements for major-EMR access.
- Governance/clinical review board — still the library spec's posture:
  structure for it, don't pretend it exists.
