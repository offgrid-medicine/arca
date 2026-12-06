# Expanded Sources Wave 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Grow the ARCA library beyond the pilot: fallback-URL/mirror support in the pipeline (so politically removed government content is sourced from preservation archives), plus wave-1 content — clinical depth (OpenStax, WHO guidelines) and public health (CDC/NIH via official + archived mirrors) — all through the license gate, all packaged as ZIMs the hub links to.

**Architecture:** Manifest schema v2 adds `urls:` (ordered candidate list: official first, mirrors after) and per-source license vetting notes. The fetcher walks candidates in order and records which served. New sources are PDF-shaped so the existing generic `build_pdf_zim` packages them; the pipeline gains a generic "zim sources" stage driven by the manifest instead of hardcoded Hesperian-only logic. The hub derives ZIM links from the bundle instead of the hardcoded `KIWIX_ZIM_NAMES`.

**Tech Stack:** existing pipeline (uv, httpx, pytest), zimwriterfs (via `src/compendium/zim.py`), Wayback Machine timestamp-pinned URLs, Harvard data.gov archive / Internet Archive CDC mirror as fallback hosts.

**Spec:** `docs/superpowers/specs/2026-12-05-offline-medical-compendium-design.md` (content sources; license gate; EN/ES; anti-goals)

## Global Constraints

- License gate unchanged and binding: every source vetted; ambiguous redistribution terms → `placeholder: true` + documented (Hesperian precedent, R7). US federal works are `public-domain-us-gov` regardless of mirror host — transport never overrides the gate.
- Archived-mirror URLs must be timestamp-pinned (`web.archive.org/web/<14-digit-ts>id_/<url>`) — never "latest" Wayback links.
- Every artifact hash-pinned after first successful fetch (expected_sha256 filled in manifest by the pipeline run, recorded in bundle manifest).
- EN/ES: wave-1 sources are mostly EN; every EN-only ZIM is labeled as such in the hub (untranslated-content rule). Spanish where a source provides it.
- Bundle budget: wave-1 additions ≤ 8 GB total.
- Python 3.12, uv, pytest, ruff (scoped `src tests`), conventional commits.

## Review Focus

1. Fallback chain masking a dead official source forever → fetcher logs which candidate served; pipeline prints a per-source provenance line; official-source failure is visible in output, not silent.
2. Wayback serving HTML error pages as "PDFs" → content sniffing: fetched PDFs must start with `%PDF`; failure moves to next candidate.
3. License vetting done by assertion instead of evidence → each new source's manifest entry carries a `license_note` (key added to SOURCE_KEYS) quoting/paraphrasing the terms page + its URL; placeholder if ambiguous.
4. Hub links breaking as ZIM set changes → `KIWIX_ZIM_NAMES` hardcoding removed; links derived from the bundle's actual ZIM set (library.xml or data/zims listing passed to create_app).
5. ZIM stage regressing the Hesperian exclusion → the generic zim-stage must skip `placeholder: true` sources (R7) — pinned by test.

---

### Task 1: Manifest schema v2 + mirror-aware fetcher

**Files:**
- Modify: `src/compendium/manifest.py` (add optional `urls: list[str]` — alternative to `url` — and `license_note: str`; extend SOURCE_KEYS), `src/compendium/fetch.py` (candidate walk + content sniffing + provenance in FetchResult)
- Test: `tests/test_manifest.py`, `tests/test_fetch.py` (extend)

**Interfaces:**
- Produces (used by all later tasks):
  - `Source.urls: list[str]` (normalized: single `url` becomes one-element list; both `url` and `urls` present → ManifestError)
  - `Source.license_note: str | None`
  - `FetchResult.served_url: str` (which candidate served), `FetchResult.from_cache` unchanged
  - `fetch_source(source, dest_dir, sniff: str | None = None)` — `sniff="pdf"` requires `%PDF` magic; a candidate failing sniff or HTTP moves to the next; all fail → FetchError naming every candidate tried
- Consumes: existing manifest/fetch behavior; all existing tests must stay green (backward compatible).

- [ ] **Step 1: Write failing tests** — urls-list parsing; url+urls conflict raises; license_note round-trip; candidate walk (first 404s → second serves, served_url recorded); sniff rejects non-PDF and falls through; all-candidates-fail error names each.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run, verify pass (full suite)**
- [ ] **Step 5: Commit** — `git commit -am "feat: fallback-URL manifest schema and mirror-aware fetcher"`

---

### Task 2: Clinical depth sources (OpenStax + WHO guidelines)

**Files:**
- Modify: `manifest.yaml`, `licenses.yaml` (if new license keys needed)
- Create: `src/compendium/sources.py` (per-source fetch+stage glue: PDF sources → staging dirs)
- Test: `tests/test_sources.py`

**Interfaces:**
- Produces:
  - `stage_pdf_source(source: Source, dest_dir: Path) -> list[Path]` — fetch all PDFs for a manifest source (multi-file via `urls` list of PDFs, or single), return staged paths for `build_pdf_zim`
  - Manifest entries (each with license_note evidence):
    - `openstax-anatomy-physiology` (CC BY 4.0; OpenStax A&P 2e PDF, EN)
    - `openstax-microbiology` (CC BY 4.0; PDF, EN)
    - `openstax-biology-2e` (CC BY 4.0; PDF, EN — foundations for the clinical school)
    - `who-guidelines-bundle` (who-free-use; 3–5 high-value WHO clinical PDFs EN, e.g. surgical care, severe illness/pediatric emergency, infection prevention — implementer picks from who.int publications with license_note per file; ES editions where WHO publishes them, as separate `urls` entries or sibling sources)
  - ZIM names: `openstax_<slug>_en_2026-12.zim`, `who_guidelines_<lang>_2026-12.zim`
- Consumes: Task 1 fetcher; `zim.py:build_pdf_zim`.

- [ ] **Step 1: License vetting** — for each candidate, fetch the actual license/terms page; record quote + URL in `license_note`. Ambiguous → `placeholder: true` + note (do not force it).
- [ ] **Step 2: Write failing tests** (mocked transport; staging returns PDFs; placeholder sources skipped)
- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement `sources.py` + manifest entries**
- [ ] **Step 5: Run, verify pass**
- [ ] **Step 6: Commit** — `git commit -am "feat: clinical depth sources (OpenStax, WHO guidelines)"`

---

### Task 3: Public health via preservation mirrors

**Files:**
- Modify: `manifest.yaml`, `src/compendium/sources.py` (if needed)
- Test: `tests/test_sources.py` (extend)

**Interfaces:**
- Produces manifest entries (each: official URL first, archived fallback second, license_note):
  - `cdc-yellow-book` — CDC Health Information for International Travel (public-domain-us-gov; current official PDF + Wayback timestamp-pinned fallback)
  - `cdc-field-epi-manual` — CDC Field Epidemiology Manual (public-domain-us-gov; official + Wayback fallback)
  - `nih-medlineplus-topics` — evaluate: if no clean bulk/redistribution path, document as placeholder with findings (MedlinePlus has XML bulk with terms — vet honestly)
  - `fda-emergency-reference` — one high-value FDA public-domain reference (implementer picks, license_note)
  - Every fallback URL timestamp-pinned per Global Constraints; live-verify each fallback actually serves (HTTP 200 + sniff).
- Produces: same `stage_pdf_source` flow; ZIM names `publichealth_<slug>_<lang>_2026-12.zim` or grouped `cdc_guides_en_2026-12.zim` (implementer's call, documented).

- [ ] **Step 1: Vet + verify** each source and fallback live (200 + %PDF); record evidence in license_note / report
- [ ] **Step 2: Write failing tests** (fallback order honored; provenance recorded; placeholder-skip)
- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement manifest entries + any glue**
- [ ] **Step 5: Run, verify pass**
- [ ] **Step 6: Commit** — `git commit -am "feat: public health sources with preservation-mirror fallbacks"`

---

### Task 4: Pipeline zim-stage + hub link derivation + live rebuild

**Files:**
- Modify: `src/compendium/pipeline.py` (generic manifest-driven zim stage replacing hardcoded Hesperian-only path; provenance lines; expected_sha256 backfill report), `src/compendium/web/app.py` (derive kiwix links from provided zim set instead of `KIWIX_ZIM_NAMES`)
- Test: `tests/test_pipeline.py`, `tests/test_web.py` (extend)

**Interfaces:**
- Produces:
  - Pipeline stage `zims`: for every non-placeholder source tagged `fetch_method: http` with PDF payload (new manifest field `payload: pdf|zim|api`, default inferred — add to SOURCE_KEYS), stage → `build_pdf_zim` → `data/zims/`; placeholder sources logged-skipped (R7 test)
  - `create_app(db_path, kiwix_base_url=..., zim_names: list[str] | None = None)` — hub cards link per available ZIM; `python -m compendium.web` gains `--zims-dir` to derive the set at startup
  - Bundle manifest lists every ZIM with sha256 + served_url provenance
- Consumes: Tasks 1–3.

- [ ] **Step 1: Write failing tests** — placeholder skip in zim stage (R7); zim set derivation (create_app with explicit zim_names renders links only for those); web tests updated for the new signature (KIWIX_ZIM_NAMES gone)
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run, verify pass (full suite)**
- [ ] **Step 5: Live run** — full pipeline (cached where possible): new sources fetched through fallback chains, ZIMs built (zimwriterfs needed — download openzim zimwriterfs release binary to data/tools if absent), bundle manifest regenerated, size check ≤ budget; re-provision the running VM (`image/provision-vm.sh`) and re-run smoke 5/5 + spot-check one new ZIM serves via kiwix (`/content/<newzim>/`).
- [ ] **Step 6: Commit** — `git commit -am "feat: manifest-driven zim stage, derived hub links, wave-1 bundle"`

---

### Task 5: Coverage report + docs

**Files:**
- Modify: `docs/pilot-runbook.md` (wave-1 section: what's in the library now, per-source provenance and license notes, how mirrors are used, coverage gaps), `README.md` (repo intro — currently near-empty)
- Test: `tests/test_vm_layout.py` or docs test (extend: runbook names new sources + mirror policy)

- [ ] **Step 1: Failing docs test**
- [ ] **Step 2: Write docs** — including a "Preserved government sources" section explaining the fallback-chain policy and listing every mirror used in this build with its timestamp pin
- [ ] **Step 3: Verify pass + full suite**
- [ ] **Step 4: Commit** — `git commit -am "docs: wave-1 coverage report and mirror policy"`

---

## Post-wave-1 (separate plans)

Training/schools wave (MIT OCW, OpenLearn, MSF curricula, learning-path structure); automatic opportunistic updates; interactions/dosing services; MedlinePlus/WikEM onboarding if vetting resolves.
