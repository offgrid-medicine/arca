# Content-Quality Wave Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make OCW course ZIMs navigable courses (real titles, order, sections, transcripts) and re-source Borden Institute books as clean, fully-offline book ZIMs, with a link-audit guard so externally-linked pages can't ship again.

**Architecture:** Parse OCW course zips' own metadata (`resources/*/data.json`) into a `CourseStructure`; render it with a new structured-ZIM builder in `zim.py`. Read the already-pinned Borden zimit ZIM as a build-host input via `libzim.reader`, enumerate books from its pages, extract chapter PDFs/EPUBs from it, and build per-book ZIMs with the same structured builder. Add a build-time external-link audit on all generated index pages and ZIM garbage collection to the update applier.

**Tech Stack:** Python 3.12, uv, pytest, zimscraperlib (writing), libzim.reader (reading — already installed as a zimscraperlib dependency), zimwriterfs (PDF ZIMs), stdlib `zipfile`/`json`/`re`.

**Spec:** `docs/superpowers/specs/2026-12-06-content-quality-design.md`

## Global Constraints

- Tests never touch the network (conftest kill-switch); live fetches only in designated pipeline-run steps, through the fetch cache.
- `uv run pytest -q` and `uv run ruff check src tests` must pass at every commit. Ruff is ALWAYS scoped to `src tests`.
- Conventional commits. No new dependencies (libzim comes with zimscraperlib).
- ZIM filenames for OCW courses are unchanged (`ocw_<slug>_<lang>_<edition>.zim` via `pipeline.zim_filename`).
- The 64 GB bundle budget is the **never-connected core image** budget (user decision 2026-12-06): everything shipped by this plan is first-install content and must fit it. On-demand content packs (fetched post-install when connectivity exists) are a separate, later delivery path — this wave's ZIMs stay core.
- The offline rule is binding: generated pages contain no absolute external `href`/`src`; links are unwrapped to anchor text (the `khan.py` pattern).
- Every ZIM footer carries the source's real attribution via `_zim_attribution(source, license_map)`; license gate (manifest `license_note` + `licenses.yaml`) stays binding.
- Verified recon facts (2026-12-06, HST.S14 zip + borden ZIM via VM proxy):
  - OCW zips: root `data.json` (keys incl. `course_title`, `course_description`), `content_map.json` (uid → `/resources/<slug>/data.json`), per-resource `data.json` (keys incl. `title`, `parent_title`, `parent_type`, `file`, `file_type`, `learning_resource_types`, `resourcetype`, `content`), files under `static_resources/<32hex>_<name>` — except stray transcripts like `1uPv6pWVh68QBXK3cQ0C-lszadvX9E9Bj_transcript.webvtt` (non-hex prefix; strip any `<prefix>_` before a known suffix, else keep name).
  - Borden ZIM: book pages at `/medcoe.army.mil/<slug>/` whose HTML links `../pfw-images/dbimages/<name>.pdf|.epub|.mobi`; those files exist as ZIM entries (verified 200, 3.3 MB chapter).
  - medcoe.army.mil is unreachable from the build host — the zimit ZIM is the ONLY Borden source.

## Review Focus

1. OCW zip with no `resources/*/data.json` (older/odd course format) → lane degrades to today's flat PDF index, never fails. (Tests: Tasks 1, 3.)
2. A Borden book page whose chapter PDF is absent from the ZIM → chapter skipped with a logged warning, book still builds; a book with zero extractable files is skipped entirely. (Test: Task 4.)
3. URL-encoded and duplicate filenames (`Laser%20Ch%201.pdf`; same chapter name in two books) → names are percent-decoded, deduplicated per book. (Test: Task 4.)
4. Update GC must never delete an operator-added ZIM (a file the updater never managed). (Test: Task 6.)
5. Link audit must flag only absolute `http(s)://` hrefs/srcs — relative, `#fragment`, and `mailto:` links are lawful. (Test: Task 5.)

---

### Task 1: OCW course-structure parser

**Files:**
- Create: `src/compendium/ocw_structure.py`
- Test: `tests/test_ocw_structure.py`

**Interfaces:**
- Consumes: `compendium.khan.parse_vtt(text: str) -> list[str]`.
- Produces:
  - `CourseItem` dataclass: `title: str`, `kind: str` (`"pdf" | "transcript" | "info"`), `file: str | None` (staged filename for pdf/transcript), `text: str | None` (transcript plain text or cleaned info-page text), `resource_type: str`.
  - `CourseSection` dataclass: `title: str`, `items: list[CourseItem]`.
  - `CourseStructure` dataclass: `title: str`, `description: str`, `sections: list[CourseSection]`.
  - `parse_course_structure(zip_path: Path) -> CourseStructure | None` — `None` when the zip has no `resources/*/data.json` entries (degrade signal, Review Focus 1).
  - `natural_key(title: str) -> tuple` — case-folded, digit-runs as ints (`"Lecture 2" < "Lecture 10"`).

Behavior pinned by tests:
- Course title/description from root `data.json` (`course_title`, `course_description` — strip HTML tags from the description).
- Resources grouped by `parent_title` (missing → `"Course Materials"`); sections ordered by the `natural_key` of their first item; items natural-sorted by title within a section.
- `kind`: `pdf` when the resource `file` ends `.pdf`; `transcript` when it ends `.webvtt`/`.vtt`/`.txt` (text = `"\n".join(parse_vtt(...))` for vtt, raw text for txt — read from the zip's `static_resources/`); `info` when the resource has non-empty `content`/`body` HTML and no file (text = tags stripped, links unwrapped to anchor text). Resources with a `file` not present in the zip are skipped with a logged warning.
- Transcript attachment: a transcript item whose slug/title contains a token matching `lec(?:ture)?[\s_]*(\d+)` (case-insensitive) that matches exactly one pdf item's same token is folded into that pdf item (`pdf_item.text = transcript text`) and not listed separately; unmatched transcripts stay standalone items.

- [ ] **Step 1: Write failing tests** in `tests/test_ocw_structure.py`. Build fixture zips in-test with `zipfile` (the `test_ocw.py` pattern), mirroring the real layout: root `data.json`, `resources/<slug>/data.json` files, `static_resources/<32hex>_<name>.pdf` + a `.webvtt`. Tests: (a) happy path — two sections, ordering by natural key, transcript folded into its lecture; (b) `natural_key("Lecture 2") < natural_key("Lecture 10")`; (c) no `resources/` dir → returns `None`; (d) resource whose `file` is absent from the zip → skipped, other items survive; (e) info page: `content` HTML with an external link → text keeps anchor text, no `http` in output.
- [ ] **Step 2: Run tests, verify they fail** — `uv run pytest tests/test_ocw_structure.py -q` → import error.
- [ ] **Step 3: Implement `src/compendium/ocw_structure.py`** per the Interfaces block. Stdlib only (`json`, `re`, `zipfile`, `dataclasses`, `logging`, `html`). Reuse `compendium.khan.parse_vtt`.
- [ ] **Step 4: Run tests, verify pass** — `uv run pytest tests/test_ocw_structure.py -q`.
- [ ] **Step 5: Commit** — `git add src/compendium/ocw_structure.py tests/test_ocw_structure.py && git commit -m "feat: OCW course-structure parser (titles, sections, transcripts)"`

### Task 2: Structured-ZIM builder in zim.py

**Files:**
- Modify: `src/compendium/zim.py` (append; do not change existing functions)
- Test: `tests/test_zim.py` (append)

**Interfaces:**
- Consumes: `CourseStructure`/`CourseSection`/`CourseItem` from Task 1 (import under `TYPE_CHECKING` or duck-type — zim.py must not import ocw_structure at runtime; both Borden and OCW feed it).
- Produces:
  - `build_structured_zim(structure, files_dir: Path, title: str, lang: str, out_path: Path, *, creator: str, attribution: str, tools_dir: Path | None = None) -> Path` — stages every `item.file` found in `files_dir`, writes generated pages (`index.html`; `transcripts/<n>.html` for standalone transcript items; `pages/<n>.html` for info items), and shells out to zimwriterfs exactly like `build_pdf_zim` (same favicon, lang codes, `--welcome index.html`).
  - `render_structured_index(structure, title: str, attribution: str) -> str` — pure function: `<h1>`, then one `<h2>` + `<ol>` per section; pdf items link their file with the item title as anchor; an item with `text` gets a ` — <a href="transcripts/N.html">transcript</a>` suffix (pdf items) or links its page (info/standalone-transcript items); footer = `Source: {creator}` line is the caller's `attribution` (same footer shape as `_render_index`).

- [ ] **Step 1: Write failing tests** (append to `tests/test_zim.py`): (a) `render_structured_index` — sections in order, item titles as anchors, transcript suffix present, no `href="http`; (b) `build_structured_zim` with a stub `tools_dir` containing a fake `zimwriterfs` shell script (the existing `test_zim.py` pattern for `build_pdf_zim` — follow it) → staging dir received index.html + copied PDFs + transcript pages; (c) an item whose `file` is missing from `files_dir` raises `ZimToolError` naming it (loud, not silent).
- [ ] **Step 2: Run, verify fail** — `uv run pytest tests/test_zim.py -q`.
- [ ] **Step 3: Implement** the two functions in `zim.py`. Reuse `_favicon_png`, `_LANG_CODES`, `_zim_name`, and the subprocess block shape from `build_pdf_zim`.
- [ ] **Step 4: Run, verify pass** — `uv run pytest tests/test_zim.py -q`.
- [ ] **Step 5: Commit** — `git add src/compendium/zim.py tests/test_zim.py && git commit -m "feat: structured-ZIM builder (sections, transcripts, info pages)"`

### Task 3: Wire the OCW lane to structure

**Files:**
- Modify: `src/compendium/ocw.py` (generalize extraction)
- Modify: `src/compendium/pipeline.py:1069-1163` (`_build_ocw_source_zims`)
- Test: `tests/test_ocw.py`, `tests/test_pipeline.py` (append)

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces: `extract_course_files(zip_path: Path, dest_dir: Path, cap_bytes: int = MAX_COURSE_BYTES) -> list[Path]` in `ocw.py` — same guards as `extract_course_pdfs` (zip-slip, cap, loud-empty) but keeps `.pdf`, `.webvtt`, `.vtt`, `.txt`. `extract_course_pdfs` stays (delegates to a shared private helper; existing tests must pass unchanged).

Pipeline behavior: `_build_ocw_source_zims` extracts files, calls `parse_course_structure(zip_path)`; on a `CourseStructure` → `build_structured_zim(...)` with `creator=_zim_creator(source.name)`, `attribution=_zim_attribution(source, license_map)`; on `None` → the existing `build_pdf_zim` path (log "no course structure; flat index"). ZIM filename, record shape, and the mtime up-to-date guard are unchanged.

- [ ] **Step 1: Write failing tests**: (a) `test_ocw.py` — `extract_course_files` keeps a `.webvtt` and a `.txt`, still rejects `..` entries and enforces the cap; (b) `test_pipeline.py` — an OCW source whose staged zip carries structure builds a ZIM whose record is unchanged in shape (follow the existing OCW pipeline test's fixture/mocking pattern; no network).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** `extract_course_files` + pipeline wiring.
- [ ] **Step 4: Run `uv run pytest -q` — whole suite green.**
- [ ] **Step 5: Commit** — `git commit -am "feat: OCW lane builds structured course ZIMs (flat-index fallback)"`

### Task 4: Borden re-source lane

**Files:**
- Create: `src/compendium/borden.py`
- Modify: `src/compendium/pipeline.py` (`_download_zims` ~line 253: new `zim-input` payload; `_build_source_zims` ~line 397: dispatch `borden-books`)
- Modify: `manifest.yaml` (borden entry ~line 597)
- Test: `tests/test_borden.py` (create), `tests/test_manifest.py`/`tests/test_pipeline.py` (extend)

**Interfaces:**
- Consumes: `build_structured_zim` (Task 2) — the lane constructs Task 1's `CourseStructure`/`CourseSection`/`CourseItem` records for each book; `libzim.reader.Archive` for reading the zimit ZIM.
- Produces:
  - `BookFile` dataclass: `name: str` (percent-decoded basename), `entry_path: str` (path inside the source ZIM).
  - `BordenBook` dataclass: `slug: str`, `title: str`, `chapters: list[BookFile]`, `epub: BookFile | None`.
  - `enumerate_books(zim_path: Path) -> list[BordenBook]` — scans HTML entries under the ZIM; a page is a book page when its HTML contains ≥1 `pfw-images/dbimages/` `.pdf` link. Title from the page's `<h1>` (fallback `<title>`). Chapter names percent-decoded, order = first appearance in page, duplicates removed (Review Focus 3). `epub` = the page's `.epub` link if present.
  - `extract_book_files(zim_path: Path, book: BordenBook, dest_dir: Path) -> list[Path]` — writes each chapter/EPUB entry's bytes to `dest_dir/name`; a missing entry → logged warning, skipped (Review Focus 2).

Pipeline behavior:
- The single source entry `borden-military-medicine` changes to `payload: borden-books`; its `url`/`sha256` still pin the zimit ZIM. The lane downloads it into `staging/borden-military-medicine/` (NOT `data/zims/` — it is a build input, never shipped, never in the zims.json catalog), enumerates books, extracts files, and builds one `borden_<slug>_en_<edition>.zim` per book into `data/zims/` via `build_structured_zim`. Each book's `CourseStructure` is a single section "Chapters" whose items are `kind="pdf"` file links in page order, preceded by a `kind="pdf"` item titled "Whole book (EPUB)" when the book has one (kind `"pdf"` means "staged file link" — the builder is kind-agnostic about extensions). Each book ZIM record carries the source's `content_type` and attribution. A book with zero extracted files is skipped with a warning (Review Focus 2). Per-lane byte cap `BORDEN_BUDGET_BYTES = 8_000_000_000` — exceeding it raises a loud `StageError`.
- Manifest edit: `payload: zim` → `payload: borden-books` on the borden entry; extend its `license_note` with one sentence: book pages and chapter files are re-packaged from the pinned Kiwix zimit scrape; per-book attribution is quoted from each book page at build time and logged.

- [ ] **Step 1: Write failing tests** (`tests/test_borden.py`): build a tiny fixture ZIM in-test with `zimscraperlib.zim.Creator` (the `test_zim.py` dependency, no network) containing two book pages (one with 2 chapter PDF links + epub, one with a link whose entry is missing) and the linked file entries; assert enumeration (titles, decoded names, dedupe) and extraction (missing entry → skipped with warning; Review Focus 2/3). Manifest test: the borden entry loads with `payload: borden-books` and is not catalog-shipped (extend the existing manifest/pipeline test that asserts payload handling).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** `borden.py`, the `zim-input`/`borden-books` pipeline handling, and the manifest edit.
- [ ] **Step 4: Run `uv run pytest -q` — green.**
- [ ] **Step 5: Commit** — `git commit -am "feat: Borden lane re-sources books from the pinned zimit ZIM"`

### Task 5: Link-audit guard

**Files:**
- Create: `src/compendium/audit.py`
- Modify: `src/compendium/zim.py` (call the guard in `build_pdf_zim`, `build_html_zim`, `build_structured_zim` on their generated index pages)
- Modify: `image/smoke-test.sh` (crawl checks)
- Test: `tests/test_audit.py` (create)

**Interfaces:**
- Produces:
  - `external_links(html: str) -> list[str]` — absolute `http(s)://` values of `href`/`src` attributes only (regex or `html.parser`; `mailto:`, `#fragment`, relative, and protocol-relative `//` — protocol-relative IS flagged) — Review Focus 5.
  - `assert_no_external_links(html: str, context: str) -> None` — raises `ExternalLinkError(context, links)`.
  - `ExternalLinkError(Exception)`.
- `zim.py` builders call `assert_no_external_links` on every page they *generate* (index pages; Task 2's transcript/info pages) before writing — context = ZIM title + page path. Rendered content pages from other lanes are NOT scanned here (spec: report-only via smoke).

Smoke additions (`image/smoke-test.sh`, follow its existing check style): (a) hard-fail — through the hub proxy, fetch one OCW course index and one Borden book index (paths resolved from `zims.json`), assert HTTP 200, assert zero matches for `href="http` / `src="http`, and follow one chapter link asserting 200; (b) report-only — fetch one page each from two scraped third-party ZIMs (e.g. wikipedia_en_medicine, wikem), print any external-link counts without failing (spec: scraped ZIMs are report-only this wave; findings get their own triage).

- [ ] **Step 1: Write failing tests** (`tests/test_audit.py`): external `href` and `src` flagged; `mailto:`, `#frag`, `/relative`, `page.html` not flagged; protocol-relative `//evil` flagged; `assert_no_external_links` raises with context and links in the message.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** `audit.py` + builder calls + smoke checks.
- [ ] **Step 4: Run `uv run pytest -q` — green.**
- [ ] **Step 5: Commit** — `git commit -am "feat: link-audit guard on generated ZIM pages + smoke crawl checks"`

### Task 6: Update-applier ZIM garbage collection

**Files:**
- Modify: `src/compendium/updates.py` (`apply_updates` ~line 567; state helpers ~lines 302-334)
- Modify: `image/provision-vm.sh` (seed managed set)
- Test: `tests/test_updates.py` (extend)

**Interfaces:**
- Produces:
  - State gains `managed: list[str]` (ZIM filenames the appliance's bundle/updater owns). `load_state` tolerates its absence (existing states → `managed: []`, GC is then a no-op — never guess ownership).
  - `gc_removed_zims(zims_dir: Path, state: dict, manifest_stems: set[str]) -> list[Path]` — for each `managed` filename on disk whose stem matches no current manifest source stem: move it into `zims_dir/.gc/`, return the moved paths. Files NOT in `managed` are never touched (Review Focus 4).
- `apply_updates` integration: GC runs after a successful swap + catalog regen, before finalize; on rollback the `.gc/` files are moved back; on success `.gc/` is deleted and `managed` is rewritten to the surviving set. `library.xml` regen (existing `_update_kiwix_catalog`) already picks up removals.
- `provision-vm.sh`: after pushing content, seed the appliance's update state `managed` list from the bundle's shipped ZIM filenames (`bundle-manifest.json` artifacts under `data/zims/`).

- [ ] **Step 1: Write failing tests** (`tests/test_updates.py`): (a) managed file whose stem left the manifest → moved to `.gc/`, zims.json/library regenerate without it (follow existing apply-test fixtures); (b) unmanaged file with unknown stem → untouched; (c) rollback path restores `.gc/` files; (d) absent `managed` key → no-op.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** state change, `gc_removed_zims`, apply integration, provision seeding.
- [ ] **Step 4: Run `uv run pytest -q` — green.**
- [ ] **Step 5: Commit** — `git commit -am "feat: update applier garbage-collects ZIMs retired from the manifest"`

### Task 7: Rebuild, VM validation, docs

**Files:**
- Modify: `docs/runbook.md` (or the repo's ops doc — follow existing name), `README.md` if it lists sources
- Modify: `docs/superpowers/specs/2026-12-06-content-quality-design.md` (Status: implemented)

No new interfaces. This is the designated live-run task.

- [ ] **Step 1: Rebuild content.** Delete the 8 stale `data/zims/ocw_*.zim` (mtime guard would skip them) and the shipped `data/zims/medcoe.army.mil_en_borden_*.zim`; run `just pipeline` (fetches are cached; the zimit ZIM re-downloads into staging only if the cache misses — allowed once, log it). Verify: 8 structured OCW ZIMs, N `borden_*.zim` books, zims.json v3 records for all, bundle ≤ 64 GB (record the new total).
- [ ] **Step 2: Full gate** — `uv run pytest -q && uv run ruff check src tests`.
- [ ] **Step 3: VM validation.** `just vm-stop && just vm-up` (re-provision), then `HUB_PORT=8081 image/smoke-test.sh 127.0.0.1` — including the new Task 5 crawl checks. Manually curl one OCW course index and one Borden book index through the proxy and confirm: real lecture titles in order; chapter PDF link returns 200.
- [ ] **Step 4: Docs.** Runbook: Borden lane description (zim-input posture), the one-time stale-ZIM deletion note, GC behavior on appliances (managed-set rule). Update the design doc status. Check `test_coverage_docs.py` expectations and update any source-listing docs it enforces.
- [ ] **Step 5: Commit** — `git commit -am "chore: rebuild bundle with structured OCW + Borden books; docs"`.
