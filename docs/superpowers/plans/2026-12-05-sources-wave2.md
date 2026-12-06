# Expanded Sources Wave 2 — Training & Schools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn ARCA from a reference shelf into a school: onboard wave-2 training content (Kiwix catalog ZIMs, MedlinePlus EN+ES, CDC HTML manuals, MIT OCW courses, WHO/PAHO training PDFs) through new ingest lanes, and ship a `curriculum.yaml`-driven "schools" layer on the hub — four sequenced, bilingual learning paths (CHW, nurse/technician, clinical, administration) that route learners through the compendium's own content.

**Architecture:** Three new ingest lanes join the existing `pdf` and `zim-download` lanes: `xml` (MedlinePlus topics → HTML pages → ZIM), `html` (CDC manual index → scrape chapters → ZIM), and `ocw-zip` (MIT OCW course zip → extract PDFs → existing PDF ZIM builder). `zims.json` becomes the single source of truth for ZIM metadata (title/lang/tiers/license) flowing manifest → pipeline → hub, replacing the hub's hardcoded `ZIM_TIER_PREFIXES`. A new repo-root `curriculum.yaml` (validated by tests against the manifest and zims.json) drives hub `/schools` pages.

**Tech Stack:** existing pipeline (uv, Python 3.12, httpx, pytest, zimwriterfs), plus `beautifulsoup4` (new dependency, for CDC HTML extraction). Kiwix OPDS catalog documented as the future refresh path for dated ZIM URLs.

**Spec:** `docs/superpowers/specs/2026-12-05-offline-medical-compendium-design.md` (learning paths / "schools", content sources, license gate, EN/ES, anti-goals)

## Global Constraints

- License gate unchanged and binding: every source vetted with `license_note` evidence (quote + terms URL + date). Ambiguous → `placeholder: true` + documented findings (Hesperian precedent, R7).
- New `licenses.yaml` keys allowed this wave, exactly these three: `ogl-3.0` (NHS), `cc-by-nc-nd-3.0` (WikiVet), `cc-by-nc-nd-4.0` (TED). **ND-licensed ZIMs ship byte-verbatim**: download lane only, never re-packaged, excerpted, or translated.
- Kiwix ZIM URLs: canonical host `https://download.kiwix.org/zim/<collection>/<file>.zim` (301s to a load balancer — fetcher must follow redirects); exact dated filenames live-verified at implementation time and sha256-pinned after first fetch. Old dated URLs rot — runbook documents OPDS (`https://opds.library.kiwix.org/catalog/v2/entries`) as the refresh path.
- Offline rule: generated HTML (MedlinePlus, CDC) must contain **no external hyperlinks** — outbound links are dropped or rendered as plain text; attribution footers name source + date + license.
- Budget: wave-2 additions ≤ 20 GB; total bundle ≤ 64 GB (spec). **Amended 2026-12-06 (ruling W2-R11, user directive): the "wave-2 additions ≤ 20 GB" line is superseded — the 20 GB cap applies to the video budget alone; actual wave-2 additions are ~25 GiB and the 64 GB spec cap still holds (bundle total 27.92 GiB).** VM disk `VM_DISK_SIZE` 8G→40G; Pi image `IMAGE_GROW_SIZE` 8G→40G.
- EN-only content keeps the existing `(solo en inglés)` hub marking. Spanish gaps are documented, not hidden.
- ruff scoped to `src tests` only (this ruff version reformats Python inside Markdown). Conventional commits. All 144 existing tests stay green.

## Review Focus

1. **Kiwix dated URLs rot** (2023 openstax ZIMs now 404; catalog moved to OPDS) → zim-download failure must name every candidate URL tried; live-verify each pinned URL in the task that adds it. Test (T2): fetch error message for a dead ZIM URL names the URL.
2. **MedlinePlus summaries embed outbound links** (`<site>` records + in-summary hrefs) — shipping them breaks the offline rule → parser strips/stubs all external hrefs. Test (T3): rendered pages contain no `href="http` outside the attribution footer.
3. **CDC template drift** (page missing `div#content`, or index link pattern changes) → loud per-page failure naming the slug; a scrape yielding zero pages is a hard error, never an empty ZIM. Test (T4).
4. **OCW zip hazards**: zip-slip entry names (`../`, absolute), non-PDF bulk → extraction rejects unsafe paths, keeps only `*.pdf`, enforces a 500 MB per-course cap. Test (T5).
5. **ND sources accidentally re-packaged** (TED, WikiVet) → zim-download lane never passes artifacts through zimwriterfs; pinned by test (T1: `payload: zim` sources bypass the ZIM builder entirely).

---

### Task 1: ZIM metadata single source of truth + disk headroom

**Files:**
- Modify: `src/compendium/manifest.py` (add optional `title: str` to SOURCE_KEYS), `src/compendium/pipeline.py` (zims.json schema v2; fix `--skip-zim` partial clobber; payload/fetch_method consistency validation), `src/compendium/web/app.py` (delete `ZIM_TIER_PREFIXES`/`_tiers_for_zim`; tiers from zim_meta), `image/build-vm.sh` (`VM_DISK_SIZE="40G"`), `image/build-image.sh` (`IMAGE_GROW_SIZE="40G"`)
- Test: `tests/test_manifest.py`, `tests/test_pipeline.py`, `tests/test_web.py`, `tests/test_vm_layout.py`, `tests/test_image_layout.py`

**Interfaces:**
- Produces (all later tasks rely on this):
  - `Source.title: str | None` — human display title; falls back to derived slug when absent.
  - zims.json v2: JSON list of `{"name": str, "title": str, "lang": str, "tiers": list[int], "source": str, "license_name": str}` — one entry per ZIM, written only when the zims stage actually ran (never clobbered to a partial list by `--skip-zim` runs).
  - `create_app(db_path, kiwix_base_url=..., zim_names=..., zim_meta=...)` — unchanged signature; `zim_meta[name]["tiers"]` now drives hub tier chips; `ZIM_TIER_PREFIXES` gone. Unknown ZIM with no meta renders under "all tiers" with its raw name (loud, not hidden).
  - Manifest validation: `payload: zim` requires `fetch_method: zim-download`; `payload: pdf` requires `fetch_method: http`; violation → ManifestError.
- Consumes: existing pipeline/web behavior; all 144 tests stay green (update the ones asserting prefix-based tiers).

- [ ] **Step 1: Write failing tests** — `title` key round-trip; zims.json v2 fields present for a fake run; `--skip-zim` run leaves an existing zims.json untouched; payload/fetch_method mismatch raises; hub renders tier chips from zim_meta tiers (not name prefix); a ZIM named with no known prefix still appears under its declared tiers; VM/image disk sizes are 40G.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement** — add `beautifulsoup4` here via `uv add beautifulsoup4` (needed by T4; adding it in T1 keeps lockfile churn out of the content tasks).
- [ ] **Step 4: Run, verify pass (full suite)**
- [ ] **Step 5: Commit** — `git commit -am "feat: zims.json as single metadata source, disk headroom for wave 2"`

---

### Task 2: Kiwix catalog wave (zim-download sources)

**Files:**
- Modify: `manifest.yaml`, `licenses.yaml` (add `ogl-3.0`, `cc-by-nc-nd-3.0`, `cc-by-nc-nd-4.0`)
- Test: `tests/test_manifest.py` (extend), `tests/test_fetch.py` (dead-URL error names candidate)

**Interfaces:**
- Produces manifest entries (`payload: zim`, `fetch_method: zim-download`, canonical download.kiwix.org URLs, `title:`, license_note with quote+URL+date; sha256 backfilled by the live run). Vetting done 2026-12-05 (sizes verified live via 206 range requests; implementer re-verifies each URL is still 200/206 before pinning):
  - `borden-military-medicine` — `zimit/medcoe.army.mil_en_borden_2026-12c.zim` (~6.1 GB), public-domain-us-gov, EN, tiers [2,3], title "Borden Institute: Textbooks of Military Medicine". **Highest-value single addition** (trauma/surgery/disaster).
  - `fas-military-medicine` — `zimit/irp.fas.org_en_military-medicine_2026-10.zim` (~65 MB), public-domain-us-gov, EN, [1,2].
  - `nhs-medicines-az` — `nhs.uk_en_medicines_2026-09b.zim` (~15 MB), ogl-3.0, EN, [0,1,2,3], license_note quotes NHS terms §3.3 ("released free-of-charge under the current version of the Open Government Licence").
  - `cdc-travelers-health` — `zimit/wwwnc.cdc.gov_en_all_2024-11.zim` (~178 MB), public-domain-us-gov, EN, [0,1,2].
  - `mdwiki` — `mdwiki/mdwiki_en_all_maxi_2025-11.zim` (~2.3 GB), cc-by-sa-4.0, EN, [2,3].
  - `wikibooks-en` — `wikibooks/wikibooks_en_all_maxi_2026-10.zim` (~4.7 GB), cc-by-sa-4.0, EN, [0,1,2].
  - `wikibooks-es` — `wikibooks/wikibooks_es_all_maxi_2026-10.zim` (~281 MB), cc-by-sa-4.0, ES, [0,1,2].
  - `wikivet` — `zimit/wikivet.net_en_all_maxi_2026-07a.zim` (~57 MB), cc-by-nc-nd-3.0, EN, [1,2] — verbatim (ND).
  - `medical-sciences-se` — `stack_exchange/medicalsciences.stackexchange.com_en_all_2026-10.zim` (~61 MB), cc-by-sa-4.0, EN, [2,3].
  - `ted-medicine` — `ted/ted_mul_medicine_2026-09.zim` (~3.6 GB), cc-by-nc-nd-4.0, lang `mul`, [0,1,2,3] — verbatim (ND).
  - `ted-surgery` — `ted/ted_mul_surgery_2026-09.zim` (~271 MB), cc-by-nc-nd-4.0, lang `mul`, [3] — verbatim (ND).
  - Rejected/considered (document in Task 8, not manifest): zimgit-medicine, quickguidesformedicine, Urban Prepper (no license); MedlinePlus full-site scrape (A.D.A.M./ASHP copyrighted content); wikivoyage (poor value/GB); StatPearls (CC BY-NC-ND but no bulk transport — deferred); WikEM (CC BY-SA, no ZIM exists — self-scrape deferred to wave 3).
- Consumes: Task 1 `title` key; existing `_download_zims` lane.

- [ ] **Step 1: Live-verify** each URL (200/206 + Content-Length matches expectation ±respin; if a dated filename has rotated, resolve the current one from the OPDS catalog and use it, noting the change).
- [ ] **Step 2: Write failing tests** — manifest parses with new license keys; `title` present on every new entry; dead-ZIM fetch error names the URL; `payload: zim` sources never reach zimwriterfs (Review Focus 5).
- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement manifest + licenses entries**
- [ ] **Step 5: Run, verify pass; then live-fetch** all new ZIMs through the pipeline download lane (~18 GB), backfill sha256 pins.
- [ ] **Step 6: Commit** — `git commit -am "feat: wave-2 Kiwix catalog sources (Borden, NHS, MDWiki, Wikibooks, TED)"`

---

### Task 3: MedlinePlus XML lane (bilingual L0/L1)

**Files:**
- Create: `src/compendium/medlineplus.py`
- Modify: `src/compendium/zim.py` (add `build_html_zim`), `src/compendium/pipeline.py` (xml stage dispatch), `manifest.yaml` (flip `nih-medlineplus-topics` placeholder → real `payload: xml` source)
- Test: `tests/test_medlineplus.py`, `tests/test_zim.py`, `tests/fixtures/` (small fixture XML)

**Interfaces:**
- Produces:
  - `parse_topics(xml_path: Path) -> list[Topic]`; `Topic(id: str, lang: str, title: str, slug: str, summary_html: str | None, also_called: list[str], groups: list[str], mapped_id: str | None)`. Both languages live in ONE file (`language="English"|"Spanish"` attributes; 2033 EN + 2032 ES topics in the 2026-12-05 file).
  - `render_pages(topics: list[Topic]) -> list[HtmlPage]`; `HtmlPage(path: str, title: str, html: str)` — internal topic links rewritten to local slugs; `<site>` outbound records and any external href dropped (org name kept as plain text); footer: "Information from MedlinePlus.gov" + fetch date; topics with no `full-summary` (2 known) render a stub page, never dropped.
  - `zim.py: build_html_zim(name: str, title: str, lang: str, pages: list[HtmlPage], attribution: str, license_name: str, out_dir: Path) -> Path` — shares scaffolding with `build_pdf_zim`.
  - Manifest: `nih-medlineplus-topics` → `payload: xml`, `url: https://medlineplus.gov/xml/mplus_topics_2026-12-05.xml` (~30 MB; dated names rotate — pipeline resolves the newest `mplus_topics_YYYY-MM-DD.xml` linked from `https://medlineplus.gov/xml.html` when the pinned date 404s), `languages: [en, es]`, tiers [0,1,2,3], license public-domain-us-gov, license_note already vetted ("welcome to download and use … indicate that the information is from MedlinePlus.gov"). One source → TWO ZIMs: `medlineplus_en_2026-12.zim`, `medlineplus_es_2026-12.zim` (ES records carry full Spanish text — verified).
  - `payload` enum extended: `xml`. SOURCE_KEYS unchanged.
- Consumes: Task 1 zims.json v2; zimwriterfs via `find_zimwriterfs`.

- [ ] **Step 1: Write failing tests** — fixture XML (3 EN + 3 ES topics, mapped ids, one summary-less): parse counts + ES text preserved; external hrefs stripped (Review Focus 2); internal link rewrite; stub page for missing summary; zims.json gets both EN and ES entries.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `medlineplus.py`, `build_html_zim`, pipeline dispatch, manifest flip**
- [ ] **Step 4: Run, verify pass; live-fetch** the real XML and build both ZIMs; spot-check an ES topic page renders Spanish.
- [ ] **Step 5: Commit** — `git commit -am "feat: MedlinePlus XML lane — bilingual consumer health ZIMs"`

---

### Task 4: CDC HTML scrape lane (Yellow Book + Field Epi Manual)

**Files:**
- Create: `src/compendium/htmlscrape.py`
- Modify: `src/compendium/pipeline.py` (html stage dispatch), `manifest.yaml` (flip `cdc-yellow-book` and `cdc-field-epi-manual` placeholders → `payload: html`)
- Test: `tests/test_htmlscrape.py`, `tests/fixtures/` (fixture index + chapter pages)

**Interfaces:**
- Produces:
  - `scrape_manual(index_url: str, link_regex: str, transport=None) -> list[HtmlPage]` — fetches index, enumerates chapter links matching `link_regex`, fetches each (sequential, ≥0.5 s politeness delay), extracts `div#content` via BeautifulSoup, strips scripts/nav, rewrites same-manual links local, drops external hrefs, appends attribution footer (source + edition + fetch date + "US government work, public domain").
  - Loud failures (Review Focus 3): page missing `div#content` → error naming the slug; zero pages extracted → hard error.
  - Manifest: new optional key `link_regex: str` (SOURCE_KEYS +1). `cdc-yellow-book`: `payload: html`, url `https://www.cdc.gov/yellow-book/hcp/contents/index.html`, link_regex for `/yellow-book/hcp/<section>/<chapter>.html` (105 content pages, verified live 2026-12-05) → `publichealth_cdc_yellow_book_en_2026-12.zim`, tiers [2,3]. `cdc-field-epi-manual`: url `https://www.cdc.gov/field-epi-manual/php/chapters/index.html`, 25 flat chapter links → `publichealth_cdc_field_epi_manual_en_2026-12.zim`, tiers [3,4]. Both public-domain-us-gov; license_notes updated to the CDC agency-materials quote; Yellow Book footer carries plain attribution (CDC Yellow Book™ is a trademark — never the ZIM's brand); pages with third-party-credited figures keep their credit lines (scraper preserves in-content attribution).
  - No Wayback fallback for multi-page scrapes (documented in Task 8); index fetch failure = loud stage failure.
- Consumes: Task 1 (bs4 dependency, zims.json v2), Task 3 `HtmlPage`/`build_html_zim`.

- [ ] **Step 1: Write failing tests** — fixture index (3 chapter links + 1 non-matching link) → 3 pages; `div#content` extraction drops nav/script; missing-content page → error naming slug; zero-page scrape → hard error; external hrefs dropped.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `htmlscrape.py`, pipeline dispatch, manifest flips**
- [ ] **Step 4: Run, verify pass; live scrape** both manuals, build ZIMs, spot-check a Yellow Book chapter.
- [ ] **Step 5: Commit** — `git commit -am "feat: CDC HTML lane — Yellow Book and Field Epidemiology Manual ZIMs"`

---

### Task 5: MIT OCW course lane + OpenLearn attempt

**Files:**
- Create: `src/compendium/ocw.py`
- Modify: `src/compendium/pipeline.py` (ocw-zip stage dispatch), `manifest.yaml`
- Test: `tests/test_ocw.py`, `tests/fixtures/` (small fixture zip)

**Interfaces:**
- Produces:
  - `extract_course_pdfs(zip_path: Path, dest_dir: Path, cap_bytes: int = 500_000_000) -> list[Path]` — rejects absolute/`..` entry names (Review Focus 4), extracts only `*.pdf`, enforces cap. Zips contain full-course HTML + PDFs in `static_resources/`; **videos are never in zips** (upstream policy — noted in license_note).
  - Manifest: `payload: ocw-zip` (enum +1), `fetch_method: http`, license cc-by-nc-sa-4.0, license_note quoting OCW terms ("CC BY-NC-SA 4.0 … copy and redistribute the material in any medium or format"; use-based NC reading) + per-course check of the course page's citation block for third-party-credited items. Courses (zip URLs verified live 2026-12-05; implementer re-verifies + resolves any rotation):
    - `ocw-intro-biology` — 7.016-fall-2018.zip (~28.5 MB), [2,3]
    - `ocw-pharmacology` — hst.151-spring-2005.zip (~22.4 MB), [3]
    - `ocw-quantitative-physiology` — hst.542j-spring-2004.zip (~21.6 MB), [2,3]
    - `ocw-global-medicine` — hst.934j-…-spring-2010.zip (~19 MB), [3,4]
    - plus implementer-verified additions from the vetted list (pick 3–4, must live-verify zip URL): HST.035 Principle and Practice of Human Pathology, HST.131 Introduction to Neuroscience, HST.S14 Health Information Systems in Resource-Poor Settings (L4), 7-05 General Biochemistry or 7-03 Genetics.
  - ZIM per course: `ocw_<slug>_en_2026-12.zim` via staged PDFs → existing `build_pdf_zim`.
  - OpenLearn: attempt live fetch of 2 course PDFs (e.g. "The science of nutrition and healthy eating") with a browser User-Agent; license is SHIP (CC BY-NC-SA 4.0) but the site is Cloudflare-bot-gated for curl — if httpx is blocked, add `openlearn-health` as `placeholder: true` with findings (license vetted, transport blocked, manual-download workaround noted). Do not fight the bot gate.
- Consumes: Task 1 fetcher/manifest; existing PDF ZIM lane.

- [ ] **Step 1: Write failing tests** — fixture zip (2 PDFs + 1 mp4 + 1 `../evil.pdf`) → 2 PDFs staged, evil entry rejected, mp4 skipped; cap enforcement; placeholder-skip for openlearn if blocked.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `ocw.py`, pipeline dispatch, manifest entries**
- [ ] **Step 4: Run, verify pass; live-fetch** all course zips, build ZIMs.
- [ ] **Step 5: Commit** — `git commit -am "feat: MIT OCW course lane (physician/admin tracks), OpenLearn attempt"`

---

### Task 6: WHO/PAHO training PDFs (incl. Spanish)

**Files:**
- Modify: `manifest.yaml`
- Test: `tests/test_sources.py` (extend)

**Interfaces:**
- Produces manifest entries (`payload: pdf`, license cc-by-nc-sa-3.0-igo, license_note per title with copyright-page quote + iris handle; sha256 backfilled on live run). Vetted 2026-12-05 — all SHIP titles carry "License: CC BY-NC-SA 3.0 IGO" in iris metadata; pre-2016 canon (IMCI 2014, Pocket Book 2013, mhGAP 2016, AIEPI 2002–2009) verified "All rights reserved" → excluded, documented in Task 8:
  - `who-training-en` → `who_training_en_2026-12.zim`, tiers [1,2,3]: WHO PEN interventions 2020 (iris 10665/334186); WHO/ICRC Basic Emergency Care participant workbook 2018 (10665/275635); IMCI chart booklet: sick young infant 2019 (10665/326448).
  - `who-training-es` → `who_training_es_2026-12.zim`, tiers [1,2,3]: PEN Spanish ed. (iris.paho.org 10665.2/52998, `9789275322987_spa.pdf`); WHO antenatal-care recommendations Spanish ed. 2018 (iris.paho.org 10665.2/49550).
  - Transport: iris legacy `/bitstream/handle/...` URLs return a 755-byte HTML stub — use `https://iris.who.int/server/api/core/bitstreams/<uuid>/content#name.pdf` (wave-1 pattern) or `…/bitstreams/<uuid>/download`; resolve UUIDs live from item pages; `sniff="pdf"` catches stubs.
  - license_note records the IGO re-license condition: verbatim copies keep the IGO notice; any adapted/translated derivative must be re-licensed CC BY-NC-SA (plain) with WHO/PAHO non-endorsement disclaimer.
- Consumes: existing PDF lane, wave-1 iris transport pattern.

- [ ] **Step 1: Live-verify** each bitstream URL (200 + %PDF), resolve UUIDs, record sizes.
- [ ] **Step 2: Write failing tests** — manifest parses; both sources stage through `stage_pdf_source_results`; placeholder/rejected titles absent.
- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement manifest entries; live-fetch; backfill sha256**
- [ ] **Step 5: Run, verify pass**
- [ ] **Step 6: Commit** — `git commit -am "feat: WHO/PAHO training PDFs (PEN, BEC workbook, IMCI, ANC) EN+ES"`

---

### Task 6b: OCW lecture videos — retrieve now, serve later (added by controller ruling W2-R11, user directive 2026-12-06)

**Files:**
- Create: `src/compendium/media.py` (video-collection staging lane)
- Modify: `src/compendium/pipeline.py` (media stage: stage files, no ZIM build), `manifest.yaml` (`payload: video` sources or per-course `videos:` extension — implementer's schema call, documented), `src/compendium/manifest.py` (PAYLOADS + schema keys as needed)
- Test: `tests/test_media.py`

**Interfaces:**
- Produces: per-course staged video trees at `data/media/<course-slug>/` with per-file sha256 pins and bundle-manifest entries (`kind: media`, no ZIM); zims.json untouched (nothing served yet).
- Rules: OCW terms license note re-verified per course to cover video (same CC BY-NC-SA 4.0 unless a per-item credit says otherwise — those items are skipped and documented); official OCW download endpoints preferred, Internet Archive per-course collections as approved fallback transport (openly licensed content only — the license gate applies to transport selection); lower-resolution mp4 variants preferred; total video budget ≤ 20 GB, courses prioritized by school relevance (pharmacology, pathology, intro-biology, neuroscience first); courses with no cleanly licensed/retrievable video are documented in the report, not forced.
- Consumes: Task 5 course entries; wave-1 fetcher (pins, cache, provenance).

- [ ] **Step 1: Vet + size** each course's video source live (endpoint/IA collection, license coverage, per-course byte estimate); record in report before fetching.
- [ ] **Step 2: Write failing tests** — media staging respects pins/cache; budget cap enforced loudly; per-item license exclusions skipped with log line; no-ZIM invariant (media stage never calls a ZIM builder).
- [ ] **Step 3: Run, verify fail**
- [ ] **Step 4: Implement `media.py` + pipeline stage + manifest entries**
- [ ] **Step 5: Run, verify pass; live-fetch** within budget; sha256 backfill; size report.
- [ ] **Step 6: Commit** — `git commit -am "feat: OCW lecture video retrieval (store now, serve later)"`

---

### Task 7: Schools — curriculum.yaml + hub learning paths

**Files:**
- Create: `curriculum.yaml` (repo root), `src/compendium/curriculum.py`
- Modify: `src/compendium/web/app.py` (`/schools`, `/schools/<id>` routes, home-page schools section), `src/compendium/web/__main__.py` (pass curriculum path)
- Test: `tests/test_curriculum.py`, `tests/test_web.py` (extend), `tests/fixtures/curriculum-*.yaml`

**Interfaces:**
- Produces:
  - `curriculum.yaml` schema: `schools: [{id, level: int, title: {en, es}, summary: {en, es}, modules: [{id, title: {en, es}, summary: {en, es}, items: [{kind: zim|formulary, ref: str, note: {en, es}}], checklist: [{en, es}]}]}]`. Four schools: `chw` (L1), `nurse-tech` (L2), `clinical` (L3), `admin` (L4); 4–6 sequenced modules each.
  - `curriculum.py: load_curriculum(path: Path) -> Curriculum`; `validate_curriculum(c: Curriculum, zim_names: set[str]) -> None` raising `CurriculumError` on: unknown `zim` ref (must match a zims.json name stem), missing en/es field, empty checklist, duplicate school/module id, module count outside 4–6.
  - Hub: `/schools?lang=` lists the four schools with level badges; `/schools/<id>?lang=` renders modules in sequence with item links into kiwix (`/content/<zim>/`) or the formulary, per-item EN-only markers, and the module competency checklist (supervisor sign-off framing); standard disclaimers; linked from the home page "schools" section.
  - Curation mapping (the content of curriculum.yaml — implementer writes real bilingual copy; every `ref` must resolve to a source shipped in Tasks 2–6 or wave 1):
    - `chw`: medlineplus (ES first) → wikibooks first aid → nhs-medicines-az → cdc-travelers-health → who_training (IMCI young infant, BEC).
    - `nurse-tech`: openstax A&P → openstax microbiology → who_training (PEN, BEC workbook) → nhs-medicines-az → wikibooks nursing → wikivet (zoonosis).
    - `clinical`: openstax biology → ocw-intro-biology → ocw-quantitative-physiology → ocw-pharmacology → ocw pathology/neuro → mdwiki + medical-sciences-se → who_guidelines + formulary → borden (trauma/surgery) → ocw-global-medicine.
    - `admin`: cdc-field-epi-manual + cdc-principles-epidemiology (SS1978) → ocw health-info-systems → ocw-global-medicine → fda-emergency-reference + bad-bug/outbreak refs → wikipedia administration topics.
- Consumes: Tasks 1–6 (zims.json names, formulary).

- [ ] **Step 1: Write failing tests** — validator: unknown zim ref raises naming the ref; missing `es` raises; empty checklist raises; dup id raises. Routes: `/schools` lists 4 schools in both langs; `/schools/clinical` renders module sequence + checklist + kiwix links; EN-only item shows `(solo en inglés)` under `lang=es`.
- [ ] **Step 2: Run, verify fail**
- [ ] **Step 3: Implement `curriculum.py` + routes; write `curriculum.yaml` content**
- [ ] **Step 4: Run, verify pass (full suite)**
- [ ] **Step 5: Commit** — `git commit -am "feat: schools — bilingual sequenced learning paths on the hub"`

---

### Task 8: Coverage docs + live rebuild + VM validation

**Files:**
- Modify: `docs/pilot-runbook.md`, `README.md`
- Test: `tests/test_coverage_docs.py` (extend)

**Interfaces:**
- Produces:
  - Runbook wave-2 section: new library contents with per-source license conditions stated plainly — NC (OpenStax, WHO/PAHO, MIT OCW, OpenLearn-if-shipped), ND-verbatim (TED, WikiVet), OGL attribution (NHS), CC BY-SA share-alike (Wikibooks, MDWiki, SE).
  - "Considered and excluded" table: MSF guidelines (placeholder — all-rights-reserved, permission email drafted in §5 alongside Hesperian's; ES site exists), Saylor course bundles, Khan exercises, OpenWHO, Global Health Media, Medical Aid Films, zimgit-medicine, quickguidesformedicine, Urban Prepper, MedlinePlus full-site scrape (A.D.A.M.), pre-2016 WHO/PAHO canon (IMCI 2014, Pocket Book 2013, mhGAP 2016, AIEPI) — each with one-line reason. Deferred with verdicts: StatPearls (ND-clean but no bulk transport), WikEM (CC BY-SA, needs self-scrape — wave 3), wikivoyage (value/GB), LibreTexts (per-book audit needed).
  - OPDS refresh note: dated Kiwix URLs rot; `https://opds.library.kiwix.org/catalog/v2/entries` is the refresh path (feeds the future updates milestone).
  - Disk sizing change documented (VM 40G, image grow 40G; rebuild VM disk from scratch — qcow2 resize of existing overlay optional).
  - Live validation: full pipeline run (cached + new) → size report vs 64 GB budget; rebuild + re-provision VM (`image/build-vm.sh --stop`, fresh disk, `image/provision-vm.sh`); smoke 5/5; spot-check: an ES MedlinePlus topic, `/schools/clinical` in ES, one new catalog ZIM via kiwix, Yellow Book chapter.
- Consumes: Tasks 1–7.

- [ ] **Step 1: Failing docs test** — runbook names the new sources, the excluded table, and the OPDS note.
- [ ] **Step 2: Write docs**
- [ ] **Step 3: Live run + VM validation** (per above; record sizes and smoke output in the task report)
- [ ] **Step 4: Verify pass + full suite**
- [ ] **Step 5: Commit** — `git commit -am "docs: wave-2 coverage report, exclusions, and license conditions"`

---

## Post-wave-2 (separate plans)

Automatic opportunistic updates (OPDS-driven ZIM refresh, signed/atomic/rollback); interactions & dosing services; wave-3 sources (WikEM self-scrape, StatPearls ingest under ND constraints, LibreTexts per-book audit, Khan-via-Kolibri videos); LMS integration (Kolibri); EMR/ERP complementary projects (spec §Future).
