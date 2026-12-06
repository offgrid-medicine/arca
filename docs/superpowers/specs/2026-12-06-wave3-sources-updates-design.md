# ARCA Wave 3 — Sources & Automatic Updates: Design

**Date:** 2026-12-06 · **Status:** awaiting user approval
**Parent spec:** `2026-12-06-arca-platform-design.md` (sequencing step 2)
**Evidence:** wave-2 tooling survey (`.superpowers/sdd/2026-12-05-sources-wave2/tooling-survey.md`); license vetting report 2026-12-06 (this doc quotes it; the full quotes land in `licenses.yaml` / `manifest.yaml` `license_note`s)

## Intent

Grow the library with the three vetted wave-3 sources and — the bigger
half — make every appliance able to **catch up whenever it sees the
internet**: poll for newer content, verify it, swap it in atomically, and
roll back on failure. An appliance that never connects keeps working
forever on its baked-in bundle; one that connects briefly (monthly
uplink, LAN sync from a hub node, sneakernet) stays current. This also
delivers the **bare appliance** distribution shape (ruling W2-R10c): the
same image without baked content, which the operator points at the
internet to fetch on demand.

## Goals

- StatPearls lane (E-utilities, verbatim chapters).
- Khan Academy lane (ricecooker fetch → extract → ZIM + media store).
- WikEM via the Kiwix-catalog ZIM (download lane) + consent-request
  email drafted for the runbook.
- `updates` machinery: OPDS-driven ZIM refresh, layered trust, atomic
  swap with rollback; operator CLI (`compendium update check|apply`).
- Bare-appliance documentation + a `--no-baked-content` image variant.
- All under the existing 64 GB core-bundle budget, enforced mechanically.

## Non-goals

- Kolibri / university pack (sequencing step 3; Khan content ships as
  ZIM+media now, the Kolibri channel path remains open later).
- Live-scraping WikEM with mwoffliner (blocked on written consent — see
  below; mwoffliner stays the recorded tool for that day).
- Running our own update server (the signing layer is *ready*, not
  deployed; upstream Kiwix/NIH servers are the wave-3 update sources).
- LAN content distribution between appliances (federation idea; later).

## Anti-goals

- Any content whose redistribution basis is ambiguous ships
  `placeholder: true`, per the binding license gate.
- No ND-licensed content is ever re-packaged, excerpted, or "cleaned up"
  — byte-verbatim or not at all.
- Updates must never brick a node: no partial swaps, ever.

## License vetting outcomes (2026-12-06, quotes in the vetting report)

| Source | License | Verdict | Binding constraints |
|---|---|---|---|
| StatPearls | CC BY-NC-ND 4.0 (book page NBK430685: "permits others to distribute the work, provided that the article is not altered or used commercially") | SHIPS | Verbatim text; attribute "StatPearls Publishing"; E-utilities ≤3 rps (tool+email params); `cc-by-nc-nd-4.0` key exists |
| WikEM | CC BY-SA 4.0 (copyright page) / 3.0 (ToU) — discrepancy recorded, stricter reading governs | SHIPS AS CATALOG ZIM ONLY | ToU bars automated bulk harvesting without written consent → no live scrape; catalog ZIM `wikem_en_all_maxi_2021-02.zim` is the compliant artifact; consent-request email drafted (OpenEM Foundation); trademark carve-out: never imply endorsement |
| Khan Academy | CC BY-NC-SA 4.0 per item (ToS §8.3.2, 2026-01-30) | SHIPS WITH FILTER | Partner/unflagged content excluded (ToS §8.3 default = no redistribution); mandatory notice "All Khan Academy content is available for free at www.khanacademy.org"; NC + SA; `cc-by-nc-sa-4.0` key exists |

All three license keys already exist in `licenses.yaml` — no new keys.

## Approaches considered

**Khan serving shape** (user picked A, 2026-12-06):
- **A. Extract now — ZIM + media (chosen).** ricecooker fetches the
  channel; we unpack CC-flagged videos into the media store and build a
  browsable ZIM of lesson text/exercises. Viewable on every appliance
  today; reuses wave-2 `media.py` + zimscraperlib.
- B. Stage the `.kolibri` channel zip, serve when the university pack
  ships. Less work; zero user value this wave.
- C. Pull Kolibri forward into wave 3. Collapses a milestone; too big.

**Update trust model** (user picked A, 2026-12-06):
- **A. Layered, own key optional (chosen).** Layer 1: upstream sha256
  (OPDS `meta4` checksums) over TLS + atomic swap/rollback. Layer 2:
  `minisign`-style signature on `bundle-manifest.json`, verified *if* the
  appliance has a pubkey configured — dormant until ARCA runs its own
  update server.
- B. Own signing key from day one. Strongest provenance; key-management
  ops before any server exists.
- C. Upstream TLS/checksums only. No story for self-hosted updates later.

**WikEM path** (forced by the vetting; builder's call, user may override):
- **A. Catalog ZIM + consent email (chosen).** The 2021 Kiwix ZIM is
  legal to redistribute today; written consent unlocks a fresh mwoffliner
  scrape later. Same playbook as Hesperian/MSF (runbook §5).
- B. Scrape anyway. Violates the ToU and our gate. Rejected.
- C. Skip WikEM entirely. Loses the best EM quick-reference for no
  reason — the catalog ZIM is compliant.

## Design

### StatPearls lane (`statpearls.py`)

- Enumerate chapters via NCBI E-utilities (`esearch`/`efetch`, `books`
  db, StatPearls book id NBK430685), fetch chapter HTML at ≤3 rps with
  `tool=arca&email=` params; httpx + tenacity, honoring the pipeline
  cache so re-runs never re-fetch.
- ND-verbatim rule: chapter body text is embedded **unaltered** into a
  minimal offline HTML shell (navigation chrome + attribution footer
  only; a hash-guard test asserts the body bytes match the fetched
  source after whitespace normalization of the wrapper, not the body).
- ZIMs via zimscraperlib: `statpearls_en_all_<date>.zim`, one ZIM (not
  per-chapter), full-text index on.
- Size estimate: ~9k chapters, mostly text → order 1–2 GB. Budget line:
  ≤3 GB.

### Khan lane (`khan.py`)

**Amended 2026-12-06 (ruling W3-R4, live-verified spike):** the official
channel is consumed **directly from Kolibri Studio** (anonymous
endpoints: channel sqlite at `/content/databases/<channel_id>.sqlite3`,
media at `/content/storage/<c1>/<c2>/<checksum>.<ext>`); ricecooker is a
publishing tool and is fallback-only. Two scope corrections from the
live channel (v5, 2026-01-23): all exercises are College Board "Special
Permissions" — **not** CC BY-NC-SA — so the license gate excludes every
exercise; and the "Health & Medicine" topic no longer exists (medical
content lives under Science & Engineering → Biology). The Khan ZIM is
therefore a **video catalog**: one page per CC BY-NC-SA video node with
its description + subtitle transcript (.vtt) rendered as text, and the
video itself staged in the media store.

- Manifest-listed subject areas only (ruling-pattern from W2-R7),
  priority order: Biology (Human biology subtree first), Arithmetic,
  Pre-algebra, Algebra 1 — the exact list lives in `manifest.yaml`,
  throttled by the 8 GiB cap.
- Filter at ingest: drop any item whose license field is not CC
  BY-NC-SA (partner content fails this check automatically).
- Extract: videos → `data/media/khan/<topic>/…` (existing media store,
  store-now-serve-later rules from W2-R11); per-video catalog pages
  (description + transcript text) →
  offline HTML → `khan_academy_en_all_<date>.zim` with the mandatory
  attribution notice on every page footer.
- **Exercises do not ship** (ruling W3-R4): every exercise in the
  official channel is College Board "Special Permissions" content, not
  CC BY-NC-SA — the license gate excludes them. Revisit only if Khan
  relicenses or grants written permission.
- **Videos are stored-but-unserved this wave** (user decision
  2026-12-06, same posture as the OCW lectures): lesson pages render
  video references as static placeholders ("video stored on this
  appliance"), never as dead links or external URLs. A media-serving
  hub route is a later, separately-designed lane.
- Interactive exercises arrive with the LMS (university pack), and only
  if their licensing is resolved by then — see the exclusion above.
- Budget line: ≤8 GB (video-dominated; subject list is the throttle).

### WikEM (manifest-only)

- One catalog-ZIM manifest entry — **amended 2026-12-06 (ruling W3-R5,
  user decision):** Kiwix has removed WikEM from its catalog (the
  2021-02 URL 404s; OPDS returns no wikem entry), so the artifact is
  `wikem_en_all_maxi_2020-06.zim` fetched via archive.org (allowed
  transport for open content; live-verified 62,896,704 bytes, IA sha1
  32c4be46b898…), sha256-pinned like the other catalog ZIMs after first
  fetch; **title carries "2020 edition"** so staleness is visible
  everywhere the source appears; `license_note` records the CC BY-SA
  grant, the 3.0/4.0 discrepancy, the ToU bulk-access clause, the
  catalog removal, and why the IA-mirrored Kiwix-built ZIM is the
  compliant artifact.
- Runbook gains §5c: consent-request email to the OpenEM Foundation
  (user sends; same as Hesperian §5a / MSF §5b).

### Updates machinery (`updates.py` + `compendium update`)

- **Where updates build (user decision, restated from the original
  bare-appliance directive "just the application which performs the
  scrape"):** the pipeline runs **on the appliance itself**. Wave-2
  lanes are all-Python (zimscraperlib in-process, no external
  toolchain), so the app image already carries everything the lanes
  need; on-Pi builds are slow but updates are opportunistic overnight
  jobs. Pre-sourced images skip that work entirely.
- **Update policy per source (builder's call):** new optional manifest
  key `update_policy: track|pinned` (default `track` for Kiwix-catalog
  ZIMs, `pinned` for everything else). **WikEM ships `pinned`** until
  the OpenEM consent resolves — the updater never replaces a
  human-vetted license artifact without an explicit policy saying it
  may. `pinned` sources are invisible to `update check|apply`.
- **State model (builder's call):** the on-appliance `manifest.yaml`
  stays immutable and gate-controlled. The update layer keeps its own
  `data/updates-state.json` (installed filename, sha256, catalog date,
  source name) and regenerates `zims.json` from state + manifest;
  nothing rewrites gate-controlled files on-device. The build-host
  pin-verification path is untouched.
- **Update discovery (amended 2026-12-06, ruling W3-R6 — live spike):**
  for every `update_policy: track` Kiwix-catalog source, resolve the
  newest dated file by reading the **directory listing** at
  `download.kiwix.org/zim/<collection>/` (derived from the source's own
  URL, redirects followed) and fetching the candidate's **`.meta4`
  metalink** for its sha256 + size. The OPDS catalog's search matches
  title tokens only (filename-stem queries return zero entries —
  verified live), so OPDS is not the refresh mechanism; it remains a
  future discovery surface for NEW collections.
- **`compendium update check`:** prints available vs installed
  (dated-filename comparison), no writes. **`compendium update apply`:**
  download to `*.part` → verify sha256 from the entry's `meta4`/link
  checksum → fsync → atomic rename → regenerate `zims.json` → keep the
  previous file until the new one verifies end-to-end (kiwix-serve
  restart smoke check), then delete. Any failure: previous file untouched,
  non-zero exit, plain-language log.
- **Own-lane content** (MedlinePlus XML, CDC HTML, formulary, StatPearls,
  Khan) — **deferred to the next wave (ruling W3-R9, 2026-12-06):** the
  plan never carried this bullet into a task; implementing on-appliance
  pipeline stages properly (paths, hub-db bootstrap, hours-long fetches)
  is its own chunk. This wave: `update apply` refreshes catalog ZIMs
  only; own-lane content ships baked in pre-sourced images; bare
  appliances get the full ZIM library but no formulary/hub-db until the
  follow-up. When implemented: re-run the pipeline's own stage functions
  on-device, never a second code path.
- **Layer-2 readiness:** `updates.py` verifies a minisign signature on a
  fetched `bundle-manifest.json` *if* `updates.pubkey` exists beside the
  config; absent key = layer 1 only. Documented, tested, dormant.
- **Scheduling:** systemd timer unit shipped in `image/` (daily,
  randomized delay, `--if-online` guard that exits quietly when offline);
  VM/Pi provisioning installs it. Manual `compendium update` always
  works.
- Kill-switch tests: the update-discovery client is tested against
  recorded fixtures
  (conftest socket kill stays absolute — W2-R10).

### Bare appliance

- `build-vm.sh --bare` (and the Pi image equivalent): skips the content
  bake; image carries the app, `manifest.yaml`, and the update machinery;
  first-boot doc tells the operator to run `compendium update apply`.
- Runbook documents both shapes and when to choose which.

## Budget

| Addition | Cap |
|---|---|
| StatPearls ZIM | ≤3 GB |
| Khan (ZIM + media) | ≤8 GB |
| WikEM catalog ZIM | ~0.1 GB |
| **Wave-3 total** | **≤11 GB → bundle ≤ ~39 GiB of 64 GB** |

## Constraints (carried, binding)

- License gate + per-source `license_note` evidence (quote, URL, date).
- ND content byte-verbatim. Offline rule: no external hyperlinks in
  generated HTML (Khan attribution line is text, not a link).
- No network in tests (socket kill-switch); live fetches only in
  designated plan steps; pipeline cache prevents re-downloads.
- Tooling-survey rule: verdicts recorded above (ricecooker USE, OPDS
  hand-roll NONE-justified, mwoffliner REFERENCE-deferred, E-utilities
  hand-roll NONE-justified).
- ruff scoped to `src tests`; conventional commits; uv.

## Left to the builder

- Exact Khan subject-area list within the budget cap (propose in the
  plan; user sees it in the PR).
- StatPearls chapter-enumeration details (E-utilities query shape).
- ZIM naming/date-stamping convention consistent with wave-2.
- Whether the systemd timer lands in this wave's image build or as a
  follow-up commit on the same branch.
