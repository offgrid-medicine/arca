# Content Expansion Tranche 1 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the tranche-1 content set: FEMA Independent Study civil-defense courses (EN+ES), the WHO iris emerging-illness batch, CDC emergency-response + biosafety manuals (EN+ES), OpenStax ES editions, OCW immunology, and PAHO ES administration titles — all license-gated, within the 64 GB core budget.

**Architecture:** Almost everything rides EXISTING lanes (`payload: pdf`, `payload: ocw-zip`). The one new lane is a thin `payload: fema-is` wrapper: FEMA ships complete-course ZIPs (with official Español editions), so the lane extracts the course PDFs defensively (zip-slip guard, byte cap, loud-empty — the ocw.py discipline) and builds one PDF ZIM per course through the existing machinery. Per-course manifest entries stay hand-picked (W2-R7).

**Tech Stack:** Python pipeline (existing fetch cache + sha256 discipline), zimwriterfs PDF lane, pytest (fixture zips built in-test).

**Spec:** `docs/superpowers/specs/2026-12-07-content-expansion-design.md` (DRAFT; autonomy mandate)

## Global Constraints

- License gate binding: every source carries the spec's verbatim evidence quotes (`licenses.yaml` + per-source `license_note`). Documented rejections are NOT revisited (Pathology Outlines, OpenWHO, Sphere, NCBI Bookshelf generally, MSH, MAF/GHM).
- Preservation standing rule: every US-gov source = official URL + Wayback `id_` pin + sha256 (fallback chain per spec §Preservation).
- Tests never touch the network; live fetches only in designated fetch steps through the cache; sha256 pins backfilled at first fetch.
- `uv run pytest -q` + `uv run ruff check src tests` (scoped) green at every commit; conventional commits; no new dependencies.
- Bundle arithmetic: current 33.5 GiB; tranche ≈ 1.0–1.2 GB — everything is CORE (per-source one-line justifications in the spec); if the live rebuild contradicts the estimate, STOP and report.
- Recon facts (verified live 2026-12-07):
  - FEMA materials listing endpoint: `https://training.fema.gov/programs/independent-study/courseMaterials.aspx?code=<CODE>`; ZIPs live at `/programs/independent-study/_course-files/<dir>/…` (the `Español` path segment is percent-encoded in URLs).
  - Confirmed: IS-100.c EN zip 42.3 MB + ES zip 17.2 MB; IS-200.c EN `IS-200c-complete-course.zip` + ES `IS0200c_curso-completo.zip`; IS-700.b `IS-700b_Complete.zip` (plus per-file PDFs incl. `Student Manual/SMIS0700b.pdf`); IS-907 `IS-907-Complete.zip`.
  - Confirmed: IS-800.d / IS-3 / IS-360 / IS-5.a list NO course-files via the materials endpoint — do not invent URLs; the curation step probes a handful more codes and takes what exists.
  - FEMA license: US federal government work, public domain (17 U.S.C. §105) per the EMI FAQ quote in the research; per-course `license_note` checks third-party credits ("unless otherwise indicated") and carries NDEMU attribution.

## Review Focus

1. FEMA ZIP extraction is the wave's only new attack surface: fixture zips must include a zip-slip entry (`../evil.pdf`), an absolute-path entry, an oversized archive, and a zip with no PDFs — each rejected loudly (ocw.py's existing guard semantics).
2. ES parity: every FEMA course with a confirmed Español edition ships BOTH languages as separate ZIMs; an ES entry whose zip 404s at fetch time fails loudly, never silently EN-only.
3. Preservation pins: every US-gov manifest entry carries the Wayback `id_` fallback URL alongside the official one (assert in tests).
4. Budget: the live rebuild must land within the spec's arithmetic; a >2× estimate error means STOP-and-report, not silent growth.
5. Generated index pages pass the link-audit hard-fail (all new PDF-ZIM indexes are generated pages).

---

### Task 1: FEMA Independent Study lane + course set

**Files:**
- Create: `src/compendium/fema.py`
- Modify: `src/compendium/pipeline.py` (payload dispatch), `manifest.yaml`, `licenses.yaml`
- Test: `tests/test_fema.py`, `tests/test_pipeline.py` (extend)

**Interfaces:**
- Produces: `extract_course_pdfs(zip_path: Path, dest_dir: Path, cap_bytes: int = 200_000_000) -> list[Path]` in `fema.py` — same guard semantics as `ocw.extract_course_files` (zip-slip/absolute rejection, cap, loud-empty via a `FemaError`), keeps `*.pdf` only, hash-prefix stripping NOT applied (FEMA names carry no prefix); `_COURSE_ZIP = re.compile(...)` not needed — the manifest pins exact zip filenames per course.
- Pipeline `payload: fema-is`: per source, fetch the pinned zip through the cache (manifest `url` = the zip URL; `sha256:` map pins the filename), extract to `staging/<source>/pdfs/`, build one PDF ZIM via `build_pdf_zim`/`build_structured_zim` (whichever fits: flat index with the course title is fine — keep the existing pdf-lane record shape so zims.json/bundle pick it up unchanged).
- Manifest (confirmed floor): `fema-is-100c-en`, `fema-is-100c-es`, `fema-is-200c-en`, `fema-is-200c-es`, `fema-is-700b-en`, `fema-is-907-en` — payload `fema-is`, license `public-domain-us-gov`, per-source `license_note` with the EMI §105 quote + NDEMU attribution + "unless otherwise indicated" third-party caveat. Curation sub-step: probe `courseMaterials.aspx?code=` for ≤6 additional high-value codes (suggestions: IS-230.d, IS-240.b, IS-241.b, IS-242.b, IS-288, IS-362) and add any with confirmed complete-course zips (ES edition where present), same entry shape. NEVER guess zip URLs — only hrefs seen on a live materials page.
- Edition date in ZIM name: `fema_is_<code>_<lang>_<edition>.zim` where edition is the fetch date's YYYY-MM.

- [ ] **Step 1: Failing tests** — fixture zips in-test (zipfile): happy path (2 PDFs extracted, names preserved, ZIM record shape matches the pdf lane's); zip-slip + absolute entries rejected never written; cap exceeded → FemaError naming the limit; no-PDF zip → FemaError; manifest loads all floor entries (license gate passes with evidence); pipeline test: fema-is source builds via mocked fetch (existing OCW pipeline test's pattern).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** fema.py + payload dispatch + manifest/licenses entries (+ any curated additions with their probed URLs).
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: FEMA Independent Study lane + civil-defense course set (EN+ES)`

### Task 2: WHO iris emerging-illness batch

**Files:** Modify `manifest.yaml`, `licenses.yaml`; Test `tests/test_manifest.py` (extend)
- [ ] **Step 1: Failing tests** — manifest loads: `who-managing-epidemics`, `who-emt-blue-book`, `who-quality-health-services` (+ `who-quality-health-services-es` from iris.paho.org if the ES edition's bitstream URL resolves — probe first; else single EN entry with the ES note deferred), `who-chw-curriculum` (+ `-es` where confirmed). License gate: CC BY-NC-SA 3.0 IGO evidence quotes verbatim from the research file.
- [ ] **Step 2: Run, verify fail** (probe first: resolve each title's bitstream URL on iris.who.int / iris.paho.org live — DSpace REST or search; record the resolved URL + content-length; a title that cannot be resolved to a direct PDF URL → drop it from the manifest with a ledger note, never invent).
- [ ] **Step 3: Implement** (manifest entries only — the pdf lane needs no code).
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: WHO emerging-illness batch (Managing Epidemics, EMT, quality, CHW)`

(Broader PAHO ES administration titles beyond the quality-services ES
edition are a follow-up wave; the spec records them.)

### Task 3: CDC + biosafety batch (EN+ES)

**Files:** Modify `manifest.yaml`, `licenses.yaml`; Test `tests/test_manifest.py`
- [ ] **Step 1: Failing tests** — entries: `cdc-emergency-response-guide` (EN, cdc.gov PDF + Wayback id_ pin) and `cdc-emergency-response-guide-es` (CDC Stacks cdc/80173, ES edition); `cdc-bmbl-6e` (BMBL 6th ed.); `nih-biosafety-manual`. Each US-gov entry asserts: official URL + Wayback `id_` fallback in the manifest + license_note with the CDC agency-materials / public-domain quote from the research.
- [ ] **Step 2: Probe live** — resolve each URL (200, application/pdf or redirect chain ending in PDF; the Stacks entry's direct bitstream link); unresolvable → drop with ledger note.
- [ ] **Step 3: Implement** entries.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: CDC emergency-response guide (EN+ES) + biosafety manuals`

### Task 4: OpenStax ES + OCW immunology + PAHO administration

**Files:** Modify `manifest.yaml`; Test `tests/test_manifest.py`, `tests/test_ocw.py` (extend)
- [ ] **Step 1: Failing tests** — `openstax-anatomy-physiology-es`, `openstax-biology-2e-es` (payload pdf, CC BY-NC-SA 4.0 footer quote from research); `ocw-immunology` (payload ocw-zip — probe `https://ocw.mit.edu/courses/hst-176-cellular-and-molecular-immunology-fall-2005/` for the zip URL like the other 8 courses; if no zip exists, drop with ledger note).
- [ ] **Step 2: Probe live** — resolve OpenStax ES PDF URLs (openstax.org details pages → PDF asset) and the OCW zip.
- [ ] **Step 3: Implement** entries.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: OpenStax ES editions + OCW immunology course`

### Task 5: Rebuild + VM validation + budget + docs

Designated live task. No new interfaces.
- [ ] **Step 1: Rebuild** — `just pipeline` (background+poll; all new fetches cached). Record: per-source bytes, tranche total, new bundle total vs 64 GB (expected ≈34.7 GiB; >36 GiB → STOP-and-report).
- [ ] **Step 2: Gate** — `uv run pytest -q` && `uv run ruff check src tests`.
- [ ] **Step 3: VM** — reprovision (`just vm-stop`, provision), smoke green. Spot-check through the proxy: a FEMA course index lists its lesson PDFs; the ES edition renders; a WHO title opens. (Curriculum integration of the civil-defense courses into `curriculum.yaml` is OPTIONAL this wave — only if validation is clean and time is cheap; else follow-up.)
- [ ] **Step 4: Docs** — spec Status → implemented; runbook source list updated (test_coverage_docs expectations); ledger closure with per-source sizes.
- [ ] **Step 5: Commit** — `chore: content tranche 1 rebuild + validation`
