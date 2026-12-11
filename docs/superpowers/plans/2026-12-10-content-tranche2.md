# Content Expansion Tranche 2 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Each task runs with a FRESH implementer + reviewer pair (SDD standing rule); the ledger lives at `.superpowers/sdd/2026-12-10-content-tranche2/progress.md`.

**Goal:** Close tranche-1's shipped-and-deferred gaps: the WHO/PAHO iris batch completion (IPC-outbreak toolkit, PAHO ES admin curation, WASH FIT 2e, Hospital Safety Index, quality-immunization guide, Laboratory Biosafety Manual 4e), the FEMA per-file completion (IS-800.d / IS-3 / IS-360 / PDS), the L0 civil-defense layer (Ready.gov/listo.gov), the owner-gated NIH Biosafety Monograph, the new audited LibreTexts Español ES-science lane, and the Sphere resources on-demand pack — all license-gated, within the 64 GB core budget (Sphere excepted: pack).

**Architecture:** Rows 1–12 of the spec's table ride EXISTING lanes (`payload: pdf`, `payload: fema-is`): manifest entries + live probes only, no new fetch machinery. The wave's new code is two small well-bounded modules: `src/compendium/libretexts.py` (per-book export fetch + per-page license audit + PDF ZIM; a book is admitted only if every exported page footer resolves to an allowlisted license — the license filter before consumers, inside the lane) and `src/compendium/sphere.py` (per-item download + license filter → pack artifact under `packs/humanitarian-standards/`, never core `zims.json`).

**Tech Stack:** Python pipeline (existing fetch cache + sha256 discipline), zimwriterfs PDF lane, pytest (fixture books/items built in-test; conftest network kill-switch untouched).

**Spec:** `docs/superpowers/specs/2026-12-10-content-tranche2-design.md` (DRAFT at plan time; controller/owner reviews spec + this plan together before execution)

## Global Constraints (standing rules — do not reopen)

- License gate binding: every source carries the spec's verbatim evidence quotes (`licenses.yaml` allowlist + per-source `license_note`). Documented rejections are NOT revisited (Pathology Outlines, OpenWHO, Sphere Handbook itself, NCBI Bookshelf-as-a-lane, MSH, MAF/GHM, MSD Manuals, AHRQ pending Q2).
- Preservation standing rule: every US-gov source = official URL + Wayback `id_` pin + sha256 (byte-identical verification; archive.cdc.gov / Stacks first fallback for CDC). NIH Monograph: live source may BE a preserved copy — pin it anyway.
- NEVER invent URLs: every manifest URL is an href/UUID resolved live during the task's probe step (iris DSpace REST chain `pid/find → bundles → bitstreams`; FEMA `courseMaterials.aspx?code=` pages; ready.gov/listo.gov item pages). Unresolvable → drop with a ledger note, never force.
- Tests never touch the network (conftest kill-switch); live fetches only in designated probe/fetch steps through the cache; sha256 pins backfilled at first fetch from `data/bundle-manifest.json` discipline.
- `uv run pytest -q` + `uv run ruff check src tests` (ALWAYS scoped to `src tests`, never repo-wide) green at every commit; conventional commits; no new dependencies.
- Bundle arithmetic: current 33.6 GiB; tranche core ≈ 0.5–0.8 GB — everything is CORE except the Sphere pack (spec §Core-vs-pack). If the live rebuild contradicts the estimate by >2×, STOP-and-report.
- Owner gate (Q1): Task 3 (NIH Monograph) proceeds under the spec's default — include-if-license-clean — unless the owner has vetoed before execution starts; record the ruling in the ledger either way.
- Bilingual: ES editions ship wherever a live official ES source resolves (iris per-title check, FEMA per-course materials page, listo.gov per item); never silently EN-only where ES was confirmed.

## Review Focus

1. The `libretexts` lane is the wave's main new attack surface: the per-page license audit is the compliance core — fixture books must cover uniform-allowlisted (admit), one mixed footer (loud reject), unresolvable footer (loud reject), and a book whose export fetch 404s (loud reject). No audited-evidence path may build a ZIM.
2. `sphere.py` per-item filter: CC BY 4.0 admit; CC BY-NC-ND 4.0 default-drop (verbatim-only if ever wanted); ARR drop — each pinned by a fixture.
3. Probe discipline: tests assert every new manifest entry records its probe provenance (the live page/REST chain the URL was seen on), same pattern as the tranche-1 FEMA entries.
4. Budget: live rebuild must land within the spec's arithmetic (>36 GiB → STOP-and-report).
5. Generated index pages pass the link-audit hard-fail (all new PDF-ZIM indexes are generated pages).

---

### Task 1: iris/PAHO batch completion (spec rows 1–6)

**Files:** Modify `manifest.yaml` (+ `licenses.yaml` only if a new license key appears — none expected); Test `tests/test_manifest.py` (extend)

**Probe step (live, designated):** resolve each title on iris.who.int / iris.paho.org via the DSpace REST chain; record the bitstream URL, content-length, and the item's dc.rights; open the fetched PDF's copyright page. Titles: WHO/PAHO IPC-outbreak framework & toolkit (2021; ES edition check), PAHO ES admin curation (B1: 6–10 hand-picked titles — health-services management, immunization-program management, epi-surveillance field guides), WHO WASH FIT 2e (ES check), WHO Hospital Safety Index (ES check), WHO *Quality immunization services* planning guide (ES check), WHO Laboratory Biosafety Manual 4e (**[NEW]**: verify dc.rights + copyright page; DROP with ledger note if either is not CC BY-NC-SA 3.0 IGO — never assumed).

- [ ] **Step 1: Failing tests** — manifest loads all probe-surviving entries with license-gate evidence quotes (verbatim from the research/spec); IPC-toolkit entry present (asserts the tranche-1 gap closure); LBM4 entry either present with first-hand CC evidence or assert-documented as dropped; Wayback pin present per non-US-gov entry where a byte-identical replay exists.
- [ ] **Step 2: Probe live; record resolutions** (URL, bytes, dc.rights, copyright-page line per title; ES editions resolved or noted absent).
- [ ] **Step 3: Implement** manifest entries (pdf lane needs no code).
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: WHO/PAHO batch completion (IPC toolkit, PAHO ES admin, facility resilience)`

**Done criteria:** every entry carries a live-resolved URL + byte count + sha256 pin + verbatim license evidence + ES disposition note; license gate green; suite green.

### Task 2: FEMA per-file completion (spec rows 7–10)

**Files:** Modify `manifest.yaml`; Test `tests/test_manifest.py`, `tests/test_fema.py` (extend)

**Probe step (live):** for IS-800.d, IS-3, IS-360 and each PDS course probed: fetch `courseMaterials.aspx?code=<CODE>`; list every downloadable href. Complete-course zip → `payload: fema-is` (existing lane); per-file student-manual PDFs only → `payload: pdf` entries. ES: check each page's Español section; an ES href that 404s at fetch time fails loudly, never silently EN-only. No hrefs on the page → drop the code with a ledger note (tranche-1 discipline: IS-230.e/241.b/288/362 precedent).

- [ ] **Step 1: Failing tests** — every admitted course's entry asserts: URL is probe-recorded (provenance in license_note), EMI §105 quote + NDEMU attribution + third-party caveat, per-course third-party front-matter check noted, ES disposition explicit.
- [ ] **Step 2: Probe live** (record hrefs, bytes, ES sections; cap the probe at the spec's course list + ≤4 extra high-value codes suggested by the materials catalog).
- [ ] **Step 3: Implement** entries.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: FEMA course completion via per-file PDFs (IS-800.d, IS-3, IS-360, PDS)`

**Done criteria:** every entry probe-sourced; no invented URLs; suite green.

### Task 3: NIH Biosafety Monograph (spec row 12) — owner-gated, default include-if-license-clean

**Files:** Modify `manifest.yaml`; Test `tests/test_manifest.py`

- [ ] **Step 1: Check the ledger for the owner's Q1 ruling.** Veto → drop the task with a ledger note (done). No ruling → proceed under the default.
- [ ] **Step 2: Failing tests** — entry asserts: official/live URL + Wayback `id_` pin (the ors.od.nih.gov host is dead; the pinned preserved copy is the source — license gate applies to content, not transport), §105 evidence quote, front-matter third-party-credit check result recorded in license_note, byte count ≈ 94 MB with tolerance for the real fetch.
- [ ] **Step 3: Probe live** — resolve a serving source (Wayback `id_` capture of the official path first); full-byte fetch; verify front matter; byte-identical second transport if one exists.
- [ ] **Step 4: Implement** entry + run full suite.
- [ ] **Step 5: Commit** — `feat: NIH Biosafety Monograph 2015 (biosafety-methods depth)`

**Done criteria:** entry pinned and license-noted, or a documented owner-veto drop; suite green.

### Task 4: Ready.gov / listo.gov L0 civil-defense layer (spec row 11)

**Files:** Modify `manifest.yaml`; Test `tests/test_manifest.py`

**Probe step (live):** pick the household-emergency guides with official PDF forms from ready.gov (e.g., *Are You Ready?*-family and the hazard-specific guides) + listo.gov ES counterparts where they exist; record hrefs and bytes. No-PDF targets drop (html lane not extended this wave). Cap ~20 MB total (B3).

- [ ] **Step 1: Failing tests** — entries assert §105 evidence, probe provenance, ES disposition per item.
- [ ] **Step 2: Probe live; record.**
- [ ] **Step 3: Implement** entries.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: L0 civil-defense layer (Ready.gov/listo.gov household guides)`

**Done criteria:** L0 household-preparedness coverage exists in at least one ES or EN+ES form; suite green.

### Task 5: LibreTexts Español audited lane (spec rows 13–14)

**Files:**
- Create: `src/compendium/libretexts.py`
- Modify: `src/compendium/pipeline.py` (payload dispatch), `manifest.yaml`, `licenses.yaml` (only if a new license key appears)
- Test: `tests/test_libretexts.py`, `tests/test_pipeline.py` (extend)

**Interfaces:**
- `audit_book_license(export_pages: list[Page]) -> AuditResult` in `libretexts.py` — extracts each page's license footer; returns the per-page license census; raises `LibreTextsLicenseError` naming the offending page(s) unless EVERY page resolves to an allowlisted license key. This is the license filter before consumers: no audit pass → no staging → no ZIM.
- Pipeline `payload: libretexts-book`: fetch the pinned per-book export through the cache; run the audit; stage the audited export; build one PDF ZIM via the existing `build_pdf_zim`/`build_structured_zim` record shape so zims.json/bundle pick it up unchanged. Per-book manifest entries stay hand-picked (W2-R7 — no catalog enumeration).
- First book: *Microbiología ("Sin límites")* (espanol.libretexts.org). Further titles only per B2 after the first audit passes.

- [ ] **Step 1: Failing tests** — fixture exports in-test (saved page sets): uniform CC BY-SA 4.0 footers → admitted with census recorded; one CC BY-NC-ND page → `LibreTextsLicenseError` naming it; footer missing/unparseable → loud reject; export fetch 404 → loud reject; manifest loads the book entry with the per-page census summarized in license_note; pipeline builds the ZIM via mocked fetch (OCW pipeline-test pattern) ONLY after an audit pass (a test proves no-ZIM-on-audit-failure).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** libretexts.py + dispatch + manifest/licenses entries.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: LibreTexts Español audited lane + ES microbiology book`

**Done criteria:** the three audit outcomes are pinned by tests; the admitted book's license_note carries its per-page census; suite green.

### Task 6: Sphere resources on-demand pack (spec row 15)

**Files:**
- Create: `src/compendium/sphere.py`
- Modify: `src/compendium/pipeline.py` (payload dispatch), `manifest.yaml`, pack wiring per `packs.py` conventions
- Test: `tests/test_sphere.py`

**Interfaces:**
- `classify_item(page) -> str` in `sphere.py` — reads the item's license statement: "CC BY 4.0" (per the site IP page's "Unless otherwise stated…" grant) → admit; CC BY-NC-ND 4.0 → default-drop (verbatim-only if ever wanted — not this wave); anything else/ambiguous → drop. Ambiguous → placeholder posture, never admit.
- Pipeline `payload: sphere-resource`: per-item fetch through the cache with the license classification BEFORE staging; admitted items build into the `packs/humanitarian-standards/` artifact (outside core zims.json); harvest capped at ~20 items / ~150 MB (B4); per-item admission recorded in the ledger + the source's license_note.

- [ ] **Step 1: Failing tests** — fixture item pages across the three outcomes (admit/drop-ND/drop-ARR) + an ambiguous one; an admitted item lands under `packs/humanitarian-standards/` and is asserted ABSENT from the core zims record; cap enforcement.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** sphere.py + dispatch + manifest entry + pack wiring.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: Sphere resources humanitarian-standards pack (per-item license filter)`

**Done criteria:** filter pinned by fixtures; pack artifact outside the core bundle; suite green.

### Task 7: Curriculum wiring

**Files:** Modify `curriculum.yaml`; Test `tests/test_curriculum.py` (extend, if present — else the hub curriculum validator covers it)

- [ ] **Step 1:** map each new core ZIM into its school per the spec's School/facet column: chw (Ready.gov/listo.gov L0, IS-360), nurse-tech (WASH FIT, PAHO immunization/surveillance titles), clinical (LBM4, IPC toolkit, LibreTexts ES books), admin (PAHO admin curation, Hospital Safety Index, IS-800.d, quality-immunization guide). ES-first item ordering where a Spanish ZIM exists (existing curriculum rule).
- [ ] **Step 2:** every `kind: zim` ref resolves against the rebuilt `zims.json`; every text field bilingual; each touched module's checklist gains a competency line referencing the new material where the module's sequence warrants it.
- [ ] **Step 3: Run full suite** (the hub startup validator enforces schema).
- [ ] **Step 4: Commit** — `feat: curriculum wiring for content tranche 2`

**Done criteria:** validator green; no dangling refs; ES-first ordering preserved.

### Task 8: Rebuild + sha256 backfill + gates + VM validation + docs

Designated live task. No new interfaces.

- [ ] **Step 1: Rebuild** — `just pipeline` (background+poll; new fetches cached, pins verified). Record per-source bytes, tranche total, new bundle total vs 64 GB (expected ≈34 GiB; >36 GiB → STOP-and-report). Build the Sphere pack artifact.
- [ ] **Step 2: Gate** — `uv run pytest -q` && `uv run ruff check src tests`.
- [ ] **Step 3: Backfill** — sha256 pins + byte counts into `manifest.yaml` from the staged files; bundle manifest updated.
- [ ] **Step 4: VM** — `just vm-stop`, reprovision, `image/smoke-test.sh` green. Spot-checks through the hub proxy: a new WHO facility-resilience title opens; the LibreTexts ES book index renders and opens its first audited page; a Ready.gov guide resolves (ES if shipped); the Sphere pack exists outside the core zims set; link-audit smoke green.
- [ ] **Step 5: Docs** — spec Status → implemented (with date); runbook source list updated; ledger closure with per-source sizes and the Q1/Q2 dispositions.

**Done criteria:** validated rebuild within budget, VM smoke green, docs consistent, conventional commits throughout.
