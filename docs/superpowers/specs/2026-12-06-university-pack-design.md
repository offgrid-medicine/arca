# University Pack (Kolibri LMS) — Design

Date: 2026-12-06
Status: implemented (2026-12-07; VM-validated — runbook §16, university pack Task 6)
Parent: `2026-12-06-arca-platform-design.md` (platform map, step 3)

## Intent and the why

The library teaches by reading; a university teaches by *training* —
sequenced lessons, practice, assessment, and a record of who has learned
what. ARCA's goal (train novices into competent health staff, offline, for
years) needs that second instrument. This wave adds Kolibri, an
offline-native LMS, as ARCA's first real pack — and because it is the
first, it also designs the pack manifest schema and `appliance.yaml`
shape that every later pack (EMR, ERP, scribe, comms) will reuse.

Scope decision (user, 2026-12-06): **import-only first.** This wave
packages Kolibri and pre-installs vetted existing channels. An
ARCA-authored channel (turning `curriculum.yaml`'s schools into
Kolibri courses with our own bilingual exercises and competency
check-offs) is the immediate follow-up wave, once the LMS integration is
proven.

## Goals

- Kolibri running on the appliance, fully offline, EN + ES, integrated
  into the hub as a first-class destination ("University").
- Pre-installed content: Khan Academy EN (reusing the wave-3 channel
  lane) and Khan Academy ES (new source, same lane, license-vetted),
  each imported through a **license filter** so Kolibri never receives
  non-redistributable nodes (the wave-3 W3-R4 lesson: all Khan exercises
  are College Board "Special Permissions" and must be dropped).
- Khan scope (user decision 2026-12-06): the core image ships the
  **curated topic subset** per language (what the wave-3 lane already
  selects, mirrored for ES). The **full channel — all topics, still
  license-filtered** — is an opt-in post-install download for larger
  deployments: delivered by the own-lane updates machinery (W3-R9
  follow-up) as a content package; until that lands, Kolibri's built-in
  online import is the documented WAN-available path. "Full" widens
  topics, never licenses: the filter is unconditional.
- Pack manifest schema v1 (`packs/<name>/pack.yaml`) + `appliance.yaml`
  enabled-packs list + validation, designed for the whole platform but
  exercised only by this pack.
- Accounts and progress gate LMS features only; the library stays open
  (platform-map decision, stands).
- VM preview runs the whole thing; smoke tests cover it.

## Non-goals (this wave)

- ARCA-authored channel / own exercises (follow-up wave).
- Identity federation — Kolibri's own accounts for now; the identity
  pack (step 4) federates later.
- Restyling Kolibri's internal UI (the hub side gets design tokens;
  Kolibri looks like Kolibri).
- Content beyond Khan EN/ES — additional Kolibri-library health channels
  may be proposed in the plan, but only if they pass the license gate.
- Kolibri peer-to-peer sync and "import from internet" automation
  (Kolibri's built-in online import works when WAN exists; we document
  it, we don't build on it).

## Anti-goals

- Any internet requirement at the point of use.
- A reachable first-run setup wizard or default credentials on a
  shipped appliance.
- Bundle growth past the 64 GB budget.
- The library acquiring a login wall by accident.

## Constraints

- Everything in the library spec and platform map binds: EN/ES, cheap
  hardware, offline-first, license gate with evidence quotes, SDD
  process, tests never touch the network, ruff scoped to `src tests`.
- Bundle currently 32.11 GiB of 64 GB; media staging 12 GiB. The ES
  channel gets its own byte cap (mirroring `KHAN_BUDGET_BYTES`) and the
  plan must show the arithmetic.
- Learner records are state on a content-class pack. The platform map
  classifies university as content (rebuildable; user-approved). This
  wave inherits that: content is rebuildable, learner progress is
  *accepted as unprotected* until the backup service (step 4 era) gives
  it encrypted-USB coverage. The pack manifest must still *declare* its
  state (`learner-records`) so the backup service can find it later, and
  the ops doc must say plainly that progress is not yet backed up.

## Approaches considered

1. **Kolibri, import-only (chosen).** Offline-native by design, MIT
   license, Pi-class hardware, official Debian packaging, channel format
   we already parse (wave-3 Khan lane reads Studio channel sqlite and
   stages storage in Kolibri's exact checksum layout). Smallest risky
   surface; authoring deferred.
2. **Kolibri + authored channel now.** Rejected for this wave by the
   user: authoring bilingual exercises is content work that deserves its
   own cycle; bundling it hides integration risk.
3. **Moodle / MoodleBox.** Ruled out by the platform map's Kolibri-first
   decision; heavier (PHP + DB stack), weaker offline story on Pi.

Packaging sub-choice (official .deb vs .pex vs pip) is deliberately left
to plan-time vetting per the tooling-survey rule. Criteria: official
upstream artifact, pinned version + sha256, installable with zero
network at boot, clean systemd story on Debian 12, sane upgrade path.

## Design

### Pack schema v1 and appliance.yaml

`packs/university/pack.yaml` (schema is the deliverable; fields kept
minimal and honest):

```yaml
name: university
class: content            # content | system (platform map)
version: 1
services: [kolibri]       # systemd units this pack owns
ports: {kolibri: 8082}    # LAN bind (guest); hub /learn/ 302s to it
hardware_floor:           # provisional until hardware validation
  ram_gb: 2
  storage_gb: 20
state: [learner-records]  # declared for the future backup service
content:
  channels:
    - id: c9d7f950ab6b5a1199e3d6c10d7f0103   # Khan EN (wave-3 pin)
      lang: en
      topics: [biology, arithmetic, pre-algebra, algebra-1]  # curated core
    - id: <Khan ES channel id — pinned at plan time>
      lang: es
      topics: [<ES topic ids mapped at plan time>]
depends: [hub, kiwix-serve]
```

Floor semantics (builder-check resolution): the numeric fields are
authoritative; `appliance.yaml` declares its target hardware numerically
(`ram_gb`, `storage_gb`) and validation refuses when any enabled pack's
floor exceeds the target. Tier labels from the platform map are
documentation, not comparison keys. The university floor (2 GB / 20 GB,
provisional) is set so the 4 GiB / 40 GB preview VM is a legitimate
target; Kolibri is modest (it runs on Pi 3-class hardware upstream).

**Bare shape (builder-check resolution):** the first-boot import assumes
content is on disk, so `university` requires the pre-sourced image
shape; validation refuses `bare + university` with a plain-language
message until own-lane content updates (W3-R9) can deliver channels.

`appliance.yaml` gains `packs: [university]`. Validation is
plain-language refuse-to-build: unknown pack, floor above the declared
target hardware, duplicate ports. The library stays effectively base
this wave (no `packs/library/` refactor) — noted as a later cleanup so
this wave doesn't churn the working library.

### Content pipeline: filtered channel emitter

New pipeline stage (reusing `khan.py`'s `load_channel` +
`filter_redistributable`): emit a **filtered channel sqlite** —
byte-identical schema, non-redistributable nodes and their files
removed — plus the already-staged storage tree. Kolibri imports the
filtered db (`kolibri manage importcontent` from a local path), so the
compliance filter stays *before* Kolibri, exactly as W3-R4 demands.
ES lane mirrors EN with its own channel id, pin, and byte cap; both get
`licenses.yaml` entries with evidence quotes.

Media path (builder-check resolution — the doc's original "same
filesystem" premise was wrong): the staged media tree lives on the build
host today. Provisioning pushes it into the guest alongside the ZIMs,
and the in-guest installer **hardlinks** it into Kolibri's
content-storage layout, so the bytes exist once in the guest. The 64 GB
budget counts that one physical copy. The staged tree remains **shared
infrastructure**: the hub's deferred media-serving route (Khan/OCW
videos in the ZIM lane) still points at the same copy.

### Appliance integration

- Kolibri installed from the pinned upstream artifact at provisioning;
  content import runs as a **first-boot oneshot** systemd unit (marked
  done on success; ops doc notes the one-time delay). Rationale:
  Kolibri import needs its runtime environment, which only exists
  in-guest.
- A facility + superuser are provisioned non-interactively; the admin
  password is generated at provision, written root-only to
  `/etc/arca/university-admin`, and the ops doc tells the operator to
  change it. No wizard, no defaults.
- Learner self-signup enabled per Kolibri facility settings (trainers
  can also create accounts); documented in the ops doc.

### Hub integration

- "University" card on the hub home + nav entry, bilingual, matching the
  design-token system.
- Kolibri served behind the hub at `/learn/` if the plan-time spike
  confirms Kolibri tolerates a subpath reverse proxy; otherwise Kolibri
  listens on guest :8082 (LAN-reachable) and the hub card links there.
  The spike decides; both outcomes are acceptable, silent breakage is
  not.
- Hub search does **not** index Kolibri content this wave (Khan pages
  are already searchable via the wave-3 ZIM lane).

### Updates

App updates ride the pinned package at image rebuild (same posture as
kiwix-tools). Channel content updates fold into the deferred own-lane
updates work (W3-R9). Kolibri's built-in online import is documented as
the WAN-available escape hatch.

### Testing

- Unit: pack-manifest schema validation (good/bad manifests, floor
  refusal messages), filtered-channel emitter (filtered db contains
  only CC BY-NC-SA nodes; exercises absent; referential integrity),
  hub proxy route behavior.
- VM smoke additions: Kolibri responds, login page renders, imported
  Khan channel visible, hub card links correctly, library still open
  with no login.
- All offline; live Studio fetches only in designated fetch steps with
  caches, per the repeat-scraping rule.

## Decided by the user

- Import-only scope; authored channel is the follow-up wave
  (2026-12-06).
- Kolibri-first LMS; university is a content-class pack; LMS accounts
  gate only LMS features (platform map, 2026-12-06).
- Khan scope: curated topic subset in the core image; full
  (license-filtered) channel as opt-in post-install download
  (2026-12-06).

## Builder's calls (open to correction)

- Packaging mechanism (deb vs pex) chosen by plan-time vetting against
  the criteria above.
- `/learn/` subpath vs dedicated port — decided by spike.
- First-boot oneshot import; in-guest hardlink media dedupe; generated
  admin password in root-only file.
- Floor semantics: numeric fields authoritative, tier labels
  documentation; university floor 2 GB / 20 GB provisional.
- `bare + university` refused by validation until W3-R9 own-lane
  updates.
- ES channel byte cap sized at plan time to keep the bundle ≤ 64 GB.
- Library-to-pack refactor deferred; `packs/` starts with university.

## Follow-ups (recorded, not this wave)

- ARCA-authored bilingual channel from `curriculum.yaml` (next wave).
- Identity federation for Kolibri accounts (step 4).
- Learner-record backup via the backup service (step 4 era).
- Additional vetted health channels; Kolibri search federation into hub
  `/search`; own-lane channel updates (W3-R9).
