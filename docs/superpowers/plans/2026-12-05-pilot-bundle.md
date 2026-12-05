# Pilot Bundle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the pilot deliverable from the spec: a reproducible content pipeline plus a Raspberry Pi appliance image serving WHO essential-medicines formulary, Hesperian guides, and Wikipedia medicine (EN/ES) with zero internet at the point of use.

**Architecture:** Python pipeline (uv-managed) fetches open sources through a license-gated manifest, normalizes WHO EML + DailyMed into a SQLite formulary, and packages Hesperian PDFs as a ZIM. On the appliance, `kiwix-serve` serves ZIMs and a small FastAPI "hub" app serves the landing page + formulary. A build script assembles a flashable Pi image with systemd units.

**Tech Stack:** Python 3.12, uv, FastAPI + uvicorn, SQLite (stdlib `sqlite3`), pytest, httpx, openpyxl; zimwriterfs (ZIM packaging); kiwix-serve (appliance ZIM serving); Raspberry Pi OS Lite (image base).

**Spec:** `docs/superpowers/specs/2026-12-05-offline-medical-compendium-design.md`

## Global Constraints

- No content enters the bundle without a manifest entry whose license is on the allowlist (`licenses.yaml`). Transport (HTTP, torrent, archive.org) never overrides the license gate.
- Languages: EN + ES only. Untranslated content must be visibly marked; MT output must carry the "unverified translation" label (no MT in the pilot — only source-provided translations).
- Every hub/formulary page renders: source name + version, build date, and the medical disclaimer; dosing/label pages additionally render the "trained personnel" warning. EN and ES.
- Everything runs offline at point of use: no CDN links, no external fonts/scripts/telemetry in any served page.
- Core bundle target ≤ 64 GB; the pilot bundle is far smaller (~5 GB).
- Python 3.12, dependency management via `uv`, lint via `ruff`, tests via `pytest`. Conventional commits.

## Review Focus

1. WHO EML spreadsheet layout changes → parser must **fail loudly** (raise, non-zero exit), never emit an empty/partial drug list. Pinned by test in Task 3.
2. EN/ES EML merge mismatches → unmatched drugs are kept and flagged (`translation_status`), never silently dropped. Pinned by test in Task 3.
3. DailyMed fetch interrupted mid-run → resume from on-disk cache without re-fetching completed drugs; a failed drug is recorded, not fatal. Pinned by test in Task 4.
4. Network-external references leaking into served pages (CDN/fonts/telemetry) → test scans all rendered hub/formulary HTML for `http://`/`https://` references to non-local hosts. Pinned by test in Task 6.
5. zimwriterfs absent or wrong version on the build machine → Task 7 step verifies `zimwriterfs --version` and fails with install instructions before doing work.

---

### Task 1: Project scaffold + license-gated manifest

**Files:**
- Create: `pyproject.toml`, `licenses.yaml`, `manifest.yaml`, `src/compendium/__init__.py`, `src/compendium/manifest.py`
- Test: `tests/test_manifest.py`

**Interfaces:**
- Produces (used by Tasks 2–7):
  - `Source` dataclass: `name: str`, `license: str`, `url: str`, `languages: list[str]`, `tiers: list[int]`, `fetch_method: str` (`"http"`|`"zim-download"`), `expected_sha256: str | None`, `redistributable: bool`
  - `load_manifest(path: Path, licenses_path: Path) -> list[Source]` — raises `ManifestError` on any violation
  - `ManifestError(Exception)`

- [ ] **Step 1: Scaffold the project**

Run: `git init && uv init --package --name compendium && uv add fastapi uvicorn httpx openpyxl && uv add --dev pytest ruff httpx`
Layout: src layout (`src/compendium/`), `tests/`. Add `.gitignore` (`.venv/`, `__pycache__/`, `data/`, `dist/`, `*.zim`).

- [ ] **Step 2: Write `licenses.yaml` allowlist**

Keys: `public-domain-us-gov`, `cc-by-4.0`, `cc-by-sa-4.0`, `cc-by-nc-sa-4.0`, `hesperian-free-distribution`, `who-free-use`, `cdla-permissive-2.0`. Each entry: `spdx_or_url`, `redistribution: true`.

- [ ] **Step 3: Write the failing test**

```python
def test_load_manifest_valid(tmp_path): ...        # two valid sources load, fields populated
def test_rejects_unlisted_license(tmp_path): ...   # license "proprietary" -> ManifestError
def test_rejects_missing_license(tmp_path): ...    # no license key -> ManifestError
def test_rejects_non_redistributable(tmp_path): ...# redistributable: false -> ManifestError
```

- [ ] **Step 4: Run tests, verify fail** — `uv run pytest tests/test_manifest.py -v` → FAIL (module missing)

- [ ] **Step 5: Implement `manifest.py`** — dataclass + YAML load (add `pyyaml` via `uv add pyyaml`) + validation against `licenses.yaml`; every failure mode raises `ManifestError` with the source name and reason.

- [ ] **Step 6: Run tests, verify pass** — same command → 4 PASS

- [ ] **Step 7: Write the real `manifest.yaml`** with the four pilot sources:
  - `who-eml-en` / `who-eml-es` (WHO Model List of Essential Medicines, 23rd list 2023; URL to the xlsx on who.int; license `who-free-use`; tiers [3])
  - `dailymed-labels` (NLM DailyMed SPL; `public-domain-us-gov`; tiers [3])
  - `wikipedia-en-medicine` (`https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim`, license `cc-by-sa-4.0`, `fetch_method: zim-download`, tiers [0,1,2,3,4])
  - `wikipedia-es-medicine` (`wikipedia_es_medicine_maxi_2026-10.zim`, same metadata)
  - `hesperian-guides` (title list added in Task 7; license `hesperian-free-distribution`)

- [ ] **Step 8: Commit** — `git add -A && git commit -m "feat: project scaffold with license-gated source manifest"`

---

### Task 2: Fetcher framework

**Files:**
- Create: `src/compendium/fetch.py`
- Test: `tests/test_fetch.py`

**Interfaces:**
- Consumes: `Source` from Task 1.
- Produces (used by Tasks 3, 4, 7, 9):
  - `fetch_source(source: Source, dest_dir: Path) -> FetchResult`
  - `FetchResult` dataclass: `path: Path`, `sha256: str`, `bytes: int`, `from_cache: bool`
  - `FetchError(Exception)`
  - Behavior: streams to `dest_dir/<source.name>.part`, renames on completion; if final file exists and (no `expected_sha256` or hash matches) returns `from_cache=True` without network; hash mismatch → `FetchError`.

- [ ] **Step 1: Write failing tests** (use `httpx.MockTransport` or a local `http.server` fixture):

```python
def test_fetch_downloads_and_hashes(...): ...   # content lands, sha256 correct, from_cache False
def test_second_fetch_uses_cache(...): ...      # no network hit (mock asserts), from_cache True
def test_hash_mismatch_raises(...): ...         # FetchError, .part file removed
def test_interrupted_download_resumes_or_restarts_cleanly(...): ... # no corrupt final file
```

- [ ] **Step 2: Run, verify fail** — `uv run pytest tests/test_fetch.py -v`
- [ ] **Step 3: Implement `fetch.py`** with httpx streaming; atomic rename; no external tools required.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: resumable cached source fetcher"`

---

### Task 3: EML parser (eEML) + Spanish names + merger

**Files:**
- Create: `src/compendium/eml.py`, `src/compendium/esnames.py`, `tests/fixtures/eeml_sample.html`, `tests/fixtures/wikidata_es_sample.json`
- Modify: `manifest.yaml` (replace `who-eml-es` entry), `licenses.yaml` (add `cc0-1.0`)
- Test: `tests/test_eml.py`, `tests/test_esnames.py`

**Interfaces:**
- Consumes: `FetchResult` paths from Task 2.
- Produces (used by Task 5):
  - `EmlEntry` dataclass: `name: str` (INN, lowercased), `section: str`, `atc_code: str | None`, `forms: list[str]`, `notes: str | None`
  - `FormularyDrug` dataclass: `name_en: str`, `name_es: str | None`, `section: str`, `atc_code: str | None`, `forms: list[str]`, `notes: str | None`, `translation_status: str` (`"source-es"`|`"missing-es"`)
  - `parse_eeml(html_path: Path) -> list[EmlEntry]` — parses the saved eEML full-list page (`https://list.essentialmeds.org/`, the WHO's official machine-readable EML); raises `EmlParseError` if expected structure is absent or fewer than 400 entries parse
  - `fetch_es_labels(drug_names: list[str], cache_dir: Path) -> dict[str, str]` — one Wikidata SPARQL query (VALUES over EN labels, exact match) returning EN name → ES label; results cached on disk; per-run failure falls back to cache, then to empty dict (never fatal)
  - `merge_eml(en: list[EmlEntry], es_map: dict[str, str]) -> list[FormularyDrug]` — unmatched names kept and flagged `missing-es`
  - `EmlParseError(Exception)`

(Plan amendment R4: WHO publishes the 23rd EML as PDF only, and no official Spanish 23rd list exists. Source of truth is the eEML web list; Spanish names come from Wikidata (CC0) with exact INN matching, everything unmatched visibly flagged — per the spec's documented-coverage-gap posture.)

- [ ] **Step 1: Create fixtures** — `tests/fixtures/eeml_sample.html`: a trimmed page mirroring the real eEML list structure (fetch the live page to copy its markup), ~8 entries covering: single form, multiple dosage forms, a combination product, an entry with notes. `tests/fixtures/wikidata_es_sample.json`: recorded SPARQL JSON response mapping some of those EN names to ES labels, with at least one EN name absent (→ `missing-es`).
- [ ] **Step 2: Write failing tests**

```python
def test_parse_extracts_entries(...): ...          # fields correct for a known fixture entry
def test_parse_too_few_entries_raises(...): ...    # empty/garbled file -> EmlParseError (Review Focus 1)
def test_es_labels_from_fixture(...): ...          # fetch_es_labels with mocked httpx returns the fixture mapping
def test_es_labels_network_failure_falls_back(...): ...  # cache hit, then empty dict; never raises
def test_merge_marks_translation_status(...): ...  # in es_map -> source-es, absent -> missing-es (Review Focus 2)
def test_merge_normalizes_names(...): ...          # case/whitespace differences still join
```

- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement `eml.py` + `esnames.py`** — HTML parsing via stdlib `html.parser` or lxml (add via `uv add` if used); entry-count floor of 400 makes eEML layout changes fail loudly; SPARQL query uses a VALUES clause over the EN names, exact label match, results cached as one JSON file in `cache_dir`. Also update `manifest.yaml`: replace the `who-eml-es` placeholder entry with a `wikidata-inn-es` source (`https://query.wikidata.org/sparql`, license `cc0-1.0`, fetch_method `http`) and add `cc0-1.0` to `licenses.yaml`; extend `SOURCE_KEYS`/manifest tests only if new keys are needed.
- [ ] **Step 5: Run, verify pass**
- [ ] **Step 6: Commit** — `git commit -am "feat: eEML parsing, Wikidata ES names, and merge"`

---

### Task 4: DailyMed label fetcher

**Files:**
- Create: `src/compendium/dailymed.py`
- Test: `tests/test_dailymed.py`, `tests/fixtures/dailymed_spls.json`, `tests/fixtures/dailymed_label.xml`

**Interfaces:**
- Consumes: `FormularyDrug` names from Task 3.
- Produces (used by Task 5):
  - `LabelDoc` dataclass: `drug_name: str`, `setid: str`, `sections: dict[str, str]` (keys from `SECTIONS`), `source_url: str`
  - `SECTIONS: tuple = ("indications_and_usage", "dosage_and_administration", "warnings", "contraindications", "pregnancy", "pediatric_use", "geriatric_use")`
  - `fetch_labels(drug_names: list[str], cache_dir: Path) -> LabelReport`
  - `LabelReport` dataclass: `labels: list[LabelDoc]`, `failed: list[str]`
  - Per-drug cache file `cache_dir/<slug>.json`; cached drugs skip network (Review Focus 3); per-drug failure is caught, recorded in `failed`, run continues. Rate limit: 0.4 s between live requests (DailyMed fair use).

- [ ] **Step 1: Write failing tests** (mock httpx with recorded DailyMed JSON + SPL XML):

```python
def test_fetches_and_parses_sections(...): ...   # sections dict contains dosage_and_administration text
def test_cached_drug_skips_network(...): ...     # second run: zero mock calls, same result
def test_failed_drug_recorded_not_fatal(...): ...# one 404 among three -> failed==[that drug], two labels
```

- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `dailymed.py`** — DailyMed API `GET /dailymed/services/v2/spls.json?drug_name=<name>` → first setid → `GET /spls/<setid>.xml`, parse section text with `xml.etree`; slugify cache keys.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: resumable DailyMed label fetcher"`

---

### Task 5: Formulary SQLite builder

**Files:**
- Create: `src/compendium/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: `FormularyDrug` (Task 3), `LabelDoc`/`LabelReport` (Task 4).
- Produces (used by Task 6):
  - `build_formulary_db(drugs: list[FormularyDrug], labels: list[LabelDoc], db_path: Path, source_versions: dict[str, str]) -> None`
  - Schema:
    - `drugs(id INTEGER PK, name_en TEXT NOT NULL, name_es TEXT, atc_code TEXT, eml_section TEXT, forms TEXT /*json*/, notes TEXT, translation_status TEXT NOT NULL)`
    - `label_sections(drug_id INTEGER FK, section TEXT, text_en TEXT, source_url TEXT)`
    - `meta(key TEXT PK, value TEXT)` — rows: `built_at` (ISO), `disclaimer_version`, one `source:<name>` per source version
  - `DEFAULT_DISCLAIMER_VERSION = "1.0"`

- [ ] **Step 1: Write failing tests**

```python
def test_builds_schema_and_rows(...): ...        # drug + label rows queryable; forms round-trip as list
def test_meta_records_versions(...): ...         # built_at + source:* rows present
def test_unmatched_translation_status_persisted(...): ...
```

- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `db.py`** — stdlib `sqlite3`, single transaction, `PRAGMA journal_mode=WAL`, index on `drugs(name_en)` and `drugs(name_es)`.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: formulary SQLite builder"`

---

### Task 6: Hub + formulary web service

**Files:**
- Create: `src/compendium/web/__init__.py`, `src/compendium/web/app.py`, `src/compendium/web/templates/` (Jinja2: `base.html`, `hub.html`, `search.html`, `drug.html`), `src/compendium/web/static/style.css`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: SQLite db from Task 5.
- Produces (used by Tasks 8, 9):
  - `create_app(db_path: Path, kiwix_base_url: str = "http://localhost:8080") -> FastAPI`
  - Routes: `GET /` (hub: language toggle EN/ES, five audience cards L0–L4, links into kiwix ZIMs and formulary), `GET /formulary` (search box), `GET /api/drugs?q=<str>&lang=en|es` (JSON list of `{id, name, translation_status}`), `GET /drug/{id}` (detail incl. label sections)
  - Uvicorn entry: `python -m compendium.web --db <path> --port 8081`

- [ ] **Step 1: Write failing tests** (FastAPI `TestClient` against a tiny fixture db):

```python
def test_hub_lists_five_audience_tiers(...): ...       # L0..L4 cards, both languages
def test_search_matches_en_and_es(...): ...            # "paracetamol" and "acetaminophen" both hit
def test_missing_es_label_visible(...): ...            # translation_status rendered as visible badge
def test_drug_page_shows_disclaimer_and_trained_warning(...): ...
def test_every_page_has_source_and_build_metadata(...): ...
def test_no_external_urls_in_rendered_html(...): ...   # Review Focus 4: regex scan, only localhost/relative
```

- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement the app** — Jinja2 templates; all copy inline in a `STRINGS: dict[str, dict[str, str]]` (`en`/`es`) in `app.py`; disclaimer text (EN/ES) as module constants with `DISCLAIMER_VERSION = "1.0"`; CSS local only; kiwix links built from `kiwix_base_url`.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Manual check** — build a fixture db, run uvicorn, eyeball both languages.
- [ ] **Step 6: Commit** — `git commit -am "feat: bilingual hub and formulary web service"`

---

### Task 7: Hesperian ZIM packaging

**Files:**
- Create: `src/compendium/zim.py`, `src/compendium/hesperian.py`
- Test: `tests/test_zim.py`

**Interfaces:**
- Consumes: `Source`/`fetch_source` (Tasks 1–2).
- Produces (used by Task 8):
  - `build_pdf_zim(pdf_paths: list[Path], title: str, lang: str, out_path: Path) -> Path` — generates `index.html` (linked list of PDFs, per-title source/license footer) + runs `zimwriterfs`
  - `ZimToolError(Exception)` — raised with install instructions when `zimwriterfs` is missing (check via `shutil.which` before any work; Review Focus 5)
  - `hesperian.py`: `HESPERIAN_TITLES: list[dict]` (title, lang, url) for the pilot set: *Where There Is No Doctor* EN+ES, *Where Women Have No Doctor* EN+ES, *A Book for Midwives* EN+ES; `fetch_hesperian(dest_dir) -> list[Path]` via Task 2 fetcher

- [ ] **Step 1: Write failing tests**

```python
def test_missing_zimwriterfs_raises_with_instructions(monkeypatch): ...  # which()->None -> ZimToolError mentioning "zimwriterfs"
def test_index_html_lists_all_pdfs_and_license(...): ...                 # generated html contains each title + license line
def test_build_invokes_zimwriterfs_with_lang_and_title(...): ...         # mock subprocess; assert args
```

- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `zim.py` + `hesperian.py`**
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: Hesperian PDF-to-ZIM packaging"`

---

### Task 8: Appliance image assembly

**Files:**
- Create: `image/build-image.sh`, `image/compendium-hub.service`, `image/kiwix-serve.service`, `image/smoke-test.sh`, `image/README.md`
- Test: `image/test-build-image.bats` is **not** used (no bats in toolchain) — instead a pytest shell-out test `tests/test_image_layout.py`

**Interfaces:**
- Consumes: everything above; ZIMs from Tasks 2 (Wikipedia) and 7 (Hesperian); db from Task 5.
- Produces:
  - `image/build-image.sh <content-dir> <out-img>` — downloads Raspberry Pi OS Lite (arm64) base, loop-mounts, installs kiwix-serve (official release binary for arm64) + this repo's wheel + content, enables the two systemd units, writes image. Refuses to run without `sudo` and without `zimwriterfs --version`/`kiwix-serve --version` checks passing.
  - systemd units: `kiwix-serve.service` (`--port 8080 --library /opt/compendium/library.xml`), `compendium-hub.service` (uvicorn on 8080? **no** — hub on port 80, kiwix_base_url `http://<host>:8080`; unit runs `python -m compendium.web --db /opt/compendium/formulary.db --port 80`)
  - `image/smoke-test.sh <host>` — curls `/` (hub), `/api/drugs?q=paracetamol`, kiwix `/` and one Wikipedia article; exits non-zero on any failure

- [ ] **Step 1: Write the failing layout test**

```python
def test_units_reference_existing_scripts_and_paths(...): ...  # ExecStart paths exist in repo/image context
def test_smoke_test_script_is_executable_and_checks_all_services(...): ...
```

- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement units, smoke test, build script** — build script is bash with `set -euo pipefail`; each phase (download, mount, install, content, units, unmount) is a function; requires `pi-gen`-free direct image modification to stay simple.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Commit** — `git commit -am "feat: Pi appliance image assembly and smoke test"`

---

### Task 9: End-to-end pilot build and validation

**Files:**
- Create: `pipeline.py` (orchestrator CLI), `tests/test_pipeline.py`, `docs/pilot-runbook.md`

**Interfaces:**
- Consumes: all tasks.
- Produces:
  - `python -m compendium.pipeline --content-dir data/ [--skip-fetch] [--skip-zim]` — runs manifest load → fetch → EML parse/merge → DailyMed labels → db build → Hesperian ZIM → prints a bundle manifest (files, sizes, source versions) and validates total size against the 64 GB budget
  - `docs/pilot-runbook.md`: how to build content, flash the image, run `smoke-test.sh`, and hand a unit to a clinic

- [ ] **Step 1: Write failing orchestrator test** — small manifest + fixtures, `--skip-fetch`-style offline mode produces a db and a bundle manifest listing every artifact.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement the orchestrator** — each stage logs source name + version + artifact path; any stage failure exits non-zero naming the stage.
- [ ] **Step 4: Run, verify pass**
- [ ] **Step 5: Live end-to-end run on this machine** — full fetch (Wikipedia ZIMs ~2.2 GB, EML, DailyMed for EML drug list, Hesperian PDFs), build db + ZIMs, run hub + `kiwix-serve` locally on x86, run `image/smoke-test.sh localhost`. Record results in the runbook.
- [ ] **Step 6: Write the runbook; commit** — `git commit -am "feat: pipeline orchestrator, pilot runbook, validated end-to-end build"`

---

## Post-pilot (separate plans)

Full source onboarding (StatPearls, WikEM, MSF, OpenStax, OCW courseware), MT pipeline with unverified-translation labels, drug-interaction and dosing services, learning-path curricula, delta updates, x86 appliance target.
