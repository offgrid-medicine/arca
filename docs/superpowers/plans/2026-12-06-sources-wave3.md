# Sources Wave 3 (StatPearls, Khan, WikEM) + Automatic Updates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add StatPearls, Khan Academy, and WikEM to the offline library, and give every appliance catalog-driven, atomic, rollback-safe automatic updates plus a bare-appliance image variant.

**Architecture:** Three new manifest-gated sources following the established lane pattern (bespoke Python lane → HtmlPage records → `zim.build_html_zim`; catalog ZIMs → download lane). Updates are a new `updates.py` module + CLI that resolves newer dated files for `update_policy: track` sources via download.kiwix.org directory listings + `.meta4` checksums (ruling W3-R6), verifies upstream sha256, swaps files atomically with rollback, and keeps its own state file so the on-appliance `manifest.yaml` stays immutable.

**Tech Stack:** Python 3.12 (uv), httpx, BeautifulSoup/lxml, zimscraperlib, sqlite3 (stdlib, Khan channel db), `cryptography` (ed25519, dormant signature layer — add via uv only if absent), pytest, systemd units, bash (image scripts).

**Spec:** `docs/superpowers/specs/2026-12-06-wave3-sources-updates-design.md`

## Global Constraints

- License gate is binding: every source needs an allowlisted `license`, `redistributable: true`, and a `license_note` with verbatim quote + terms URL + access date (2026-12-06). License keys used this wave already exist: `cc-by-nc-nd-4.0` (StatPearls), `cc-by-nc-sa-4.0` (Khan), `cc-by-sa-4.0` (WikEM).
- StatPearls is CC BY-NC-ND: chapter article HTML ships **unaltered** (chrome/script/style stripping and link removal only; never reword, abridge, or annotate article content). Attribution: "StatPearls Publishing LLC".
- Khan ships only nodes licensed CC BY-NC-SA; every generated page footer carries the plain-text notice `All Khan Academy content is available for free at www.khanacademy.org` (text, never a hyperlink).
- Offline rule: generated HTML contains **no external hyperlinks** — outbound links dropped or rendered as plain text.
- NCBI fetch policy: `tool=arca&email=ops@offgrid-medicine.org` params on every E-utilities call, ≤3 requests/second, identifying User-Agent.
- No network in tests: `tests/conftest.py` socket kill-switch is absolute. All HTTP in tests uses recorded fixtures or `httpx.MockTransport`. Live fetches happen only in steps that say so.
- Pipeline cache: every live lane caches fetched pages/files so re-runs never re-download.
- Budgets (mechanically enforced): StatPearls ≤3 GB, Khan ≤8 GB, wave-3 total ≤11 GB, bundle ≤64 GB (`BUDGET_GB` in `pipeline.py`).
- ruff ALWAYS scoped: `uv run ruff check src tests` / `uv run ruff format src tests` (never repo-wide — Markdown contains Python snippets).
- Conventional commits; uv for everything (`uv run pytest`, `uv add`); GPL-3.0 posture stands (zimscraperlib) — noted for open-sourcing, no action.
- PAYLOADS enum unchanged: bespoke lanes use `payload: api`.
- Git: push over SSH (`git@github.com:offgrid-medicine/arca.git`, repo-local `core.sshCommand` already set); `gh` per-command with `export GH_TOKEN=$(gh auth token --user rhonda-rodododo)`; NEVER `gh auth switch`.

## Review Focus

1. **Upstream quirks** — directory listings with no matching stem, and `.meta4` files lacking a sha256 hash: `resolve_latest` must return clean results/None and `apply` must REFUSE any entry without a checksum (never install unverified bytes). Tests in Tasks 6–7.
2. **Power cut mid-`apply`** — a `.part` file and untouched previous ZIM must be the only observable state; next run cleans the orphan and retries. Test in Task 7.
3. **Pinned sources drift** — a newer upstream file for an `update_policy: pinned` source (WikEM) must be invisible to `check`/`apply`. Test in Task 6.
4. **Khan partner content** — non-CC nodes (test-prep partners) must be dropped with a logged count, never rendered or staged. Test in Task 3.
5. **StatPearls layout change** — a chapter page whose article container is missing must fail loudly naming the NBK id, never emit an empty page into the ZIM. Test in Task 2.

---

### Task 1: `update_policy` manifest key

**Files:**
- Modify: `src/compendium/manifest.py` (SOURCE_KEYS, Source dataclass, `_parse_source`)
- Test: `tests/test_manifest.py`

**Interfaces:**
- Consumes: existing `Source`, `_parse_source`.
- Produces: `Source.update_policy: str` — `"track" | "pinned"`. Explicit manifest key wins; default is `"track"` when `fetch_method == "zim-download"` else `"pinned"`. Validation: unknown value → `ManifestError`; `track` with `fetch_method != "zim-download"` → `ManifestError` (only catalog ZIMs are OPDS-refreshable). Later tasks rely on the field name `update_policy` and both rules.

- [ ] **Step 1: Write the failing tests**

```python
def test_update_policy_defaults_track_for_zim_download():
    # minimal zim-download entry without update_policy -> "track"

def test_update_policy_defaults_pinned_for_http():
    # minimal http entry -> "pinned"

def test_update_policy_explicit_pinned_wins():
    # zim-download + update_policy: pinned -> "pinned"

def test_update_policy_rejects_unknown_value():
    # update_policy: daily -> ManifestError naming the source

def test_update_policy_track_requires_zim_download():
    # http + update_policy: track -> ManifestError
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_manifest.py -k update_policy -v`
Expected: FAIL (unknown key `update_policy` / no attribute)

- [ ] **Step 3: Implement** — add `"update_policy"` to `SOURCE_KEYS`; add field `update_policy: str = "pinned"` to `Source` with a comment ("track = OPDS may replace this artifact; pinned = human-vetted, updater ignores it"); in `_parse_source` validate value and the zim-download-only rule, derive the default as specified, pass through to `Source`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_manifest.py -v`
Expected: PASS (all, including pre-existing)

- [ ] **Step 5: Commit**

```bash
git add src/compendium/manifest.py tests/test_manifest.py
git commit -m "feat: update_policy manifest key (track|pinned)"
```

---

### Task 2: StatPearls lane

**Files:**
- Create: `src/compendium/statpearls.py`
- Modify: `src/compendium/pipeline.py` (new stage after the MedlinePlus stage)
- Modify: `manifest.yaml` (one source entry)
- Test: `tests/test_statpearls.py`, `tests/fixtures/statpearls/` (recorded esearch/esummary XML + one chapter HTML page)

**Interfaces:**
- Consumes: `compendium.medlineplus.HtmlPage` (path, title, html), `zim.build_html_zim(name, title, lang, pages, attribution, license_name, out_dir, *, creator, publisher)`, pipeline `_stage`/`_log` helpers, `manifest.Source`.
- Produces:
  - `class StatPearlsError(Exception)`
  - `@dataclass ChapterRef: nbk: str; title: str`
  - `enumerate_chapters(client: httpx.Client, *, email: str, tool: str = "arca") -> list[ChapterRef]` — esearch `db=books`, term `"statpearls"[book] AND chapter[rtype]` (live-verified 2026-12-06: 8504 hits), paged with `retstart`/`retmax=500`; esummary batches of 200 → `RID` field yields `NBK\d+` via regex, `Title` yields the title. Records with no `NBK\d+` in RID are skipped and counted.
  - `scrape_statpearls(cache_dir: Path, *, email: str, transport: httpx.BaseTransport | None = None, max_chapters: int | None = None) -> list[HtmlPage]` — fetches `https://www.ncbi.nlm.nih.gov/books/<NBK>/` per chapter at ≤3 rps (monotonic-clock limiter), caches each page under `cache_dir/<NBK>.html` (cache hit = no request), extracts the chapter article container, strips `script/style/nav/form/iframe` chrome and ALL `href`/`src` attributes pointing off-page, and wraps the **unaltered** article HTML in a minimal page shell with the attribution footer `From StatPearls (StatPearls Publishing LLC), CC BY-NC-ND 4.0, fetched <date>. Chapter reproduced unaltered.` Page path: `chapters/<NBK>.html`.
  - Missing article container on any chapter → `StatPearlsError` naming the NBK (Review Focus 5).

- [ ] **Step 1: Write the failing tests** (fixtures: a recorded esearch page, an esummary batch, one real chapter HTML saved during a one-off manual fetch — store under `tests/fixtures/statpearls/`)

```python
def test_enumerate_chapters_parses_nbk_and_title(): ...      # fixture XML -> ChapterRef list
def test_enumerate_chapters_skips_records_without_nbk(): ... # counted, not fatal
def test_scrape_extracts_article_verbatim(): ...             # article inner HTML in page == fixture bytes (modulo href/src stripping)
def test_scrape_strips_chrome_and_external_links(): ...      # no <script>, no http(s) hrefs in output
def test_scrape_missing_article_container_fails_loudly(): ...# StatPearlsError names the NBK
def test_scrape_uses_cache_no_second_request(): ...          # MockTransport call-count == 1 across two runs
def test_attribution_footer_present(): ...                   # "StatPearls Publishing LLC" + "reproduced unaltered"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_statpearls.py -v`
Expected: FAIL (`ModuleNotFoundError: compendium.statpearls`)

- [ ] **Step 3: Implement `statpearls.py`** — httpx client with `User-Agent: arca/1.0 (offline medical compendium; contact ops@offgrid-medicine.org)`; E-utilities calls carry `tool`/`email` params; rate limiter shared across esearch/esummary/chapter fetches; BeautifulSoup extraction of the chapter article container (verify the live container selector during Step 5's live run and record it in the module docstring).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_statpearls.py -v`
Expected: PASS

- [ ] **Step 5: Live-verify on 5 chapters, then add the manifest entry**

Run a bounded live fetch (`max_chapters=5`) to confirm the esearch query, RID→NBK extraction, and article selector against the real site; record counts + selector in the SDD ledger. Then add to `manifest.yaml` (pattern: existing sources):

```yaml
  - name: statpearls
    title: StatPearls
    license: cc-by-nc-nd-4.0
    url: https://www.ncbi.nlm.nih.gov/books/NBK430685/
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned
    license_note: >-
      Book page NBK430685 (accessed 2026-12-06): "This book is distributed
      under the terms of the Creative Commons Attribution-NonCommercial-
      NoDerivatives 4.0 International (CC BY-NC-ND 4.0) ... which permits
      others to distribute the work, provided that the article is not
      altered or used commercially." Chapters ship verbatim; E-utilities
      usage policy honored (tool+email params, <=3 rps).
```

- [ ] **Step 6: Wire the pipeline stage** — in `run_pipeline`, after the MedlinePlus stage: call `scrape_statpearls` (skipped under `--skip-fetch` if no cache, same posture as other lanes), build `statpearls_en_all_<YYYY-MM>.zim` via `build_html_zim(..., creator="StatPearls Publishing LLC", publisher="compendium")`, append to `built_zims` so zims.json and the bundle manifest pick it up. Reuse the existing `zim_filename`-style date-stem convention.

- [ ] **Step 7: Test the wiring, ruff, commit**

Add a pipeline-level test (MockTransport/fixtures, `--skip-zim`-style isolation as neighboring stage tests do) asserting the stage produces a `built_zims` record. Run `uv run pytest tests/test_statpearls.py tests/test_pipeline.py -v`, `uv run ruff check src tests && uv run ruff format src tests`.

```bash
git add src/compendium/statpearls.py src/compendium/pipeline.py manifest.yaml tests/test_statpearls.py tests/fixtures/statpearls/
git commit -m "feat: StatPearls lane (E-utilities enumeration, verbatim chapters)"
```

- [ ] **Step 8: Full live fetch (designated live step, run in background)**

Run the full 8504-chapter fetch + ZIM build (`uv run python -m compendium.pipeline` scoped to the new stage per the runbook's stage-selection flags, or the module entrypoint with a small driver). Expect ~1–2 h at 3 rps; the cache makes it resumable. Verify: ZIM size ≤3 GB, page count == enumerated count minus documented skips; record both in the ledger.

---

### Task 3: Khan channel access + extract module

**Files:**
- Create: `src/compendium/khan.py`
- Test: `tests/test_khan.py`, `tests/fixtures/khan/` (tiny synthetic channel sqlite built by the test itself + one recorded storage file)

**Interfaces:**
- Consumes: `compendium.medlineplus.HtmlPage`; storage-file layout of a Kolibri channel database.
- Produces:
  - `class KhanError(Exception)`
  - `@dataclass ChannelFile: checksum: str; extension: str; size: int; storage_relpath: str`
  - `@dataclass ChannelNode: node_id: str; title: str; description: str; kind: str; license_name: str; topic_path: str; files: list[ChannelFile]`
  - `load_channel(db_path: Path) -> list[ChannelNode]` — stdlib `sqlite3` over a Kolibri channel `.sqlite3` (`contentnodes` + `licenses` + `file_models` tables); `topic_path` is the `/`-joined topic titles from root to the node's parent.
  - `select_topics(nodes: list[ChannelNode], topics: list[str]) -> list[ChannelNode]` — subtree match on `topic_path` prefix, case-insensitive.
  - `filter_redistributable(nodes) -> tuple[list[ChannelNode], int]` — keep only `license_name` equal to `CC BY-NC-SA`; return (kept, dropped_count). Partner/other-license nodes are NEVER returned (Review Focus 4).
  - `render_lessons(nodes: list[ChannelNode], *, fetch_date: str) -> list[HtmlPage]` — one catalog page per node: title, description, and (when the node has a `video_subtitle` file staged alongside) the transcript rendered as plain text; the video file reference becomes a static placeholder block ("Video stored on this appliance — playback arrives with the media-serving update."); footer carries the mandatory Khan notice verbatim + `CC BY-NC-SA 4.0` + fetch date. Page path `lessons/<node_id>.html`. (Exercises never reach this function — the license filter drops them all, ruling W3-R4.)
  - `download_files(nodes, base_url: str, media_dir: Path, *, transport=None) -> list[Path]` — per-file download to `media_dir/khan/<topic-slug>/<checksum>.<ext>` with `.part` + rename, sha256 == checksum verification (the checksum IS the filename in Kolibri storage), cache reuse on re-run.

- [ ] **Step 1: Access route (RESOLVED — ruling W3-R4, spike report at `.superpowers/sdd/2026-12-06-sources-wave3/khan-access-spike.md`)** — Studio direct download, all endpoints live-verified 2026-12-06, anonymous: channel db `GET https://studio.learningequality.org/content/databases/c9d7f950ab6b5a1199e3d6c10d7f0103.sqlite3` ("Khan Academy (English - US curriculum)", v5, 2026-01-23, 119.6 MB); channel metadata `GET /api/public/v1/channels/lookup/<id>?channel_versions=true`; media `GET /content/storage/<c1>/<c2>/<checksum>.<ext>` (c1/c2 = first two checksum chars; Range supported; ~1/30 stale-checksum 404s — tolerate, log, never abort). ricecooker chef is a publisher (wrong direction) — fallback only. Schema (verified against the real sqlite): `content_contentnode` (id, title, description, kind ∈ video/exercise/topic, parent_id, MPTT `tree_id/lft/rght`, denormalized `license_name`), `content_file` (`checksum` md5 = storage filename stem, `extension`, `file_size`, `preset`, `contentnode_id` FK); license strings exactly `'CC BY-NC-SA'` / `'CC BY-NC-ND'` / `'Special Permissions'` / `''`. Video preset is `low_res_video` only; subtitles are `video_subtitle` (.vtt). Dedupe downloads by checksum (duplicate rows exist).

- [ ] **Step 2: Write the failing tests** — build a synthetic channel sqlite in a fixture helper (3 topics, 5 nodes: 3 CC BY-NC-SA videos/lessons, 1 partner-license node, 1 exercise):

```python
def test_load_channel_reads_nodes_files_licenses(): ...
def test_select_topics_subtree_match(): ...
def test_filter_redistributable_drops_partner_content(): ...  # dropped_count == 1, partner node absent
def test_render_lessons_video_placeholder_not_link(): ...     # no <video>, no http href; placeholder text present
def test_render_lessons_mandatory_notice_verbatim(): ...      # exact notice string on every page
def test_download_files_verifies_checksum(): ...              # corrupt payload -> KhanError naming the file
def test_download_files_cache_reuse(): ...
```

- [ ] **Step 3: Run tests to verify they fail** — `uv run pytest tests/test_khan.py -v` → `ModuleNotFoundError`.

- [ ] **Step 4: Implement `khan.py`** per the Interfaces block; storage URL layout confirmed during the spike goes in the module docstring.

- [ ] **Step 5: Run tests to verify they pass, ruff, commit**

```bash
uv run pytest tests/test_khan.py -v && uv run ruff check src tests && uv run ruff format src tests
git add src/compendium/khan.py tests/test_khan.py tests/fixtures/khan/
git commit -m "feat: Khan channel extract module (CC-only filter, lesson render, verified media staging)"
```

---

### Task 4: Khan manifest entries + pipeline wiring + live fetch

**Files:**
- Modify: `manifest.yaml` (one entry per topic, pattern below)
- Modify: `src/compendium/pipeline.py` (Khan stage + `KHAN_BUDGET_BYTES`)
- Test: `tests/test_pipeline.py` (stage test), `tests/test_coverage_docs.py` if it enumerates sources

**Interfaces:**
- Consumes: everything Task 3 produces; `pipeline._stage/_log`; `zim.build_html_zim`.
- Produces: `KHAN_BUDGET_BYTES = 8 * 1024**3` in `pipeline.py`; built artifact `khan_academy_en_all_<YYYY-MM>.zim`; staged media under `data/media/khan/`; media records appended to `media_records` (kind: media) so the bundle manifest covers them.

- [ ] **Step 1: Manifest entries** — topic list amended by ruling W3-R4 (the channel's "Health & Medicine" topic no longer exists; medical content lives under Biology), priority order: `Biology` (Human biology subtree first — 277 videos, ~2.5 GB, live-verified), `Arithmetic`, `Pre-algebra`, `Algebra 1`. One entry per topic:

```yaml
  - name: khan-biology
    title: Khan Academy — Biology
    license: cc-by-nc-sa-4.0
    url: https://www.khanacademy.org/science/biology
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned
    license_note: >-
      Khan Academy ToS (2026-01-30), section 8.3.2: items not otherwise
      identified are "Creative Commons Attribution-NonCommercial-
      ShareAlike 4.0"; section 8.3 default forbids redistribution, so the
      lane filters to nodes whose channel license_name is exactly
      "CC BY-NC-SA" (partner/"Special Permissions" content — including
      ALL exercises — excluded; ruling W3-R4). Mandatory notice shipped
      on every page: "All Khan Academy content is available for free at
      www.khanacademy.org". Content consumed from the official Kolibri
      Studio channel c9d7f950ab6b5a1199e3d6c10d7f0103 (v5, published
      2026-01-23). Accessed 2026-12-06.
```

(Remaining topics identical except name/title/url path: `math/arithmetic`, `math/pre-algebra`, `math/algebra`.)

- [ ] **Step 2: Write the failing pipeline test** — stage test with a synthetic channel db fixture: Khan stage produces one `built_zims` record + media records, partner node absent, budget guard trips when staged bytes would exceed `KHAN_BUDGET_BYTES` (monkeypatched small cap).

- [ ] **Step 3: Run it, watch it fail** — `uv run pytest tests/test_pipeline.py -k khan -v` → FAIL (no stage).

- [ ] **Step 4: Implement the stage** — after the OCW stage: download the channel db (`https://studio.learningequality.org/content/databases/c9d7f950ab6b5a1199e3d6c10d7f0103.sqlite3`) through the pipeline cache, `load_channel`, resolve each manifest `khan-*` entry to its topic subtree (URL path tail → topic title path mapping table in the stage, e.g. `science/biology` → the Biology topic node; measure each subtree's distinct-checksum byte total and log it), `filter_redistributable` (log kept/dropped — the dropped count MUST include the Special-Permissions exercises), `render_lessons` (with staged `.vtt` transcripts when present) → `build_html_zim(..., creator="Khan Academy", ...)`; `download_files` (`https://studio.learningequality.org/content/storage/...`, 4–8 concurrent, tolerate+log ~1/30 stale-checksum 404s) for kept video nodes in topic priority order until `KHAN_BUDGET_BYTES` would be exceeded (stop cleanly, log the cutoff, never exceed).

- [ ] **Step 5: Tests pass, ruff, commit**

```bash
uv run pytest tests/test_pipeline.py tests/test_khan.py -v && uv run ruff check src tests
git add manifest.yaml src/compendium/pipeline.py tests/test_pipeline.py
git commit -m "feat: Khan Academy pipeline stage (topics, CC filter, 8 GiB media cap)"
```

- [ ] **Step 6: Live fetch (designated live step, background)** — run the Khan stage end-to-end; verify ZIM opens (spot-read 3 lesson pages), media staged ≤8 GiB, dropped-count logged; record sizes/counts in the ledger.

---

### Task 5: WikEM catalog entry + consent email

**Files:**
- Modify: `manifest.yaml` (one zim-download entry)
- Modify: `docs/pilot-runbook.md` (new §5c)
- Test: `tests/test_manifest.py` (entry loads; update_policy pinned)

**Interfaces:**
- Consumes: existing zim-download lane (`_download_zims`), `update_policy` from Task 1.
- Produces: manifest source `wikem` that the zims stage downloads like the other 11 catalog ZIMs; runbook §5c.

- [ ] **Step 1: Write the failing test** — load the real `manifest.yaml`; assert a `wikem` source exists with `license == "cc-by-sa-4.0"`, `update_policy == "pinned"`, `fetch_method == "zim-download"`, and a `license_note` mentioning both CC BY-SA versions and the consent clause.

- [ ] **Step 2: Run, watch fail** — `uv run pytest tests/test_manifest.py -k wikem -v` → FAIL.

- [ ] **Step 3: Add the entry** (URL/artifact amended by ruling W3-R5 — Kiwix removed WikEM from its catalog; the IA mirror is the compliant artifact, live-verified 2026-12-06)

```yaml
  - name: wikem
    title: WikEM — Emergency Medicine Wiki (2020 edition)
    license: cc-by-sa-4.0
    url: https://archive.org/download/wikem_en_all_maxi_2020-06.zim/wikem_en_all_maxi_2020-06.zim
    languages: [en]
    tiers: [1, 2]
    fetch_method: zim-download
    payload: zim
    expected_sha256: null   # pin after first fetch (step 5); IA sha1 32c4be46b8983bb8f89a9efcb803eabfdfa439fc, 62,896,704 bytes
    redistributable: true
    update_policy: pinned
    license_note: >-
      Content CC BY-SA: copyright page says 4.0, Terms of Use say 3.0
      (both accessed 2026-12-06); the stricter reading governs and both
      permit redistribution with attribution + share-alike. WikEM ToU
      prohibits automated bulk harvesting without written consent, so
      ARCA ships ONLY this pre-built Kiwix ZIM (2020-06, the newest
      obtainable — Kiwix removed WikEM from its catalog; fetched via
      archive.org as transport) and does not scrape wikem.org; consent
      request for a fresh dump/scrape drafted in runbook section 5c.
      Edition date shown in the title wherever the source appears.
      Trademark: never imply WikEM endorsement.
```

- [ ] **Step 4: Runbook §5c** — draft consent-request email to the OpenEM Foundation (user sends it, same posture as §5a Hesperian / §5b MSF): who we are, non-commercial offline appliance, request written consent for a fresh mwoffliner scrape or an official dump, offer attribution/share-alike compliance. Also one paragraph in the runbook's sources chapter explaining the pinned posture.

- [ ] **Step 5: Live fetch + pin (designated live step)** — run the zims stage for `wikem` only; record the served sha256 into `expected_sha256`; verify the ZIM opens in kiwix-serve and appears in zims.json.

- [ ] **Step 6: Tests pass, commit**

```bash
uv run pytest tests/test_manifest.py tests/test_pipeline.py -v && uv run ruff check src tests
git add manifest.yaml docs/pilot-runbook.md tests/test_manifest.py
git commit -m "feat: WikEM catalog ZIM (pinned) + OpenEM consent email draft"
```

---

### Task 6: Update-discovery client + `update check`

**Files:**
- Create: `src/compendium/updates.py`
- Test: `tests/test_updates.py`, `tests/fixtures/updates/` (recorded directory-listing HTML + a recorded `.meta4` XML, incl. one listing with no newer file and one meta4 missing its sha256 hash)

**Interfaces:**
- Consumes: `manifest.load_manifest`, `Source.update_policy` (Task 1).
- Produces (Task 7 and the CLI rely on these exact names):
  - `class UpdateError(Exception)`
  - `@dataclass CatalogEntry: collection: str; filename: str; url: str; sha256: str | None; size: int | None; date: str` (`date` = the `YYYY-MM` suffix; `collection` = the `download.kiwix.org/zim/<collection>/` directory name)
  - `catalog_location(source: Source) -> tuple[str, str] | None` — parse a track source's URL into `(listing_url, stem_prefix)` where listing_url is `https://download.kiwix.org/zim/<collection>/` and stem_prefix is the filename minus its `_YYYY-MM.zim` suffix (e.g. `wikipedia_en_medicine_maxi`); returns `None` for non-Kiwix URLs (e.g. the archive.org WikEM entry — already `pinned`, but never crash on it).
  - `parse_listing(html: bytes, stem_prefix: str) -> list[tuple[str, str]]` — (filename, date) pairs from the directory-index HTML matching `<stem_prefix>_YYYY-MM.zim`, redirects already followed by the client.
  - `parse_meta4(xml_bytes: bytes) -> tuple[str | None, int | None]` — (sha256 from `<hash type="sha-256">`, size from `<size>`) — live-verified element shapes 2026-12-06 (spike: `.superpowers/sdd/2026-12-06-sources-wave3/opds-spike.md`).
  - `resolve_latest(client: httpx.Client, source: Source) -> CatalogEntry | None` — GET the listing, pick the max date, GET `<file-url>.meta4` for sha256/size; `None` when the listing has no match for the stem. A meta4 without a sha256 yields `CatalogEntry(sha256=None)` — `check` may display it but Task 7's `apply` MUST refuse it.
  - `@dataclass AvailableUpdate: source_name: str; installed: str; available: CatalogEntry`
  - `check_updates(sources: list[Source], zims_dir: Path, client: httpx.Client) -> list[AvailableUpdate]` — considers ONLY `update_policy == "track"` zim-download sources; installed date parsed from the on-disk filename's `_YYYY-MM` suffix; only strictly-newer dates are reported; `pinned` sources never appear (Review Focus 3).
  - `main(argv=None) -> int` — `prog="compendium.update"`, subcommand `check`: prints a table (source, installed, available, size), exit 0 always unless a fetch/parse fails (then 1 with a plain-language message naming the source).

**Why listing+meta4, not OPDS (ruling W3-R6, live spike 2026-12-06):** the OPDS catalog search matches title tokens only — filename-stem queries return zero entries, so "newest file for collection X" cannot be resolved via OPDS. Directory listings on `download.kiwix.org` (same host/trust as the original downloads) list current files; `.meta4` metalinks carry the sha256. OPDS remains a future discovery surface for NEW collections, out of this wave's scope.

- [ ] **Step 1: Write the failing tests**

```python
def test_catalog_location_parses_kiwix_url(): ...        # listing url + stem prefix
def test_catalog_location_none_for_archive_org(): ...    # wikem-style URL -> None
def test_parse_listing_extracts_dated_files(): ...       # fixture index -> (filename, date) pairs, other stems ignored
def test_parse_meta4_extracts_sha256_and_size(): ...
def test_parse_meta4_missing_hash_is_none(): ...
def test_resolve_latest_picks_newest(): ...              # MockTransport listing+meta4 -> 2027-01 entry
def test_check_updates_skips_pinned_sources(): ...       # wikem-style pinned entry invisible
def test_check_updates_reports_only_strictly_newer(): ...# installed 2026-10 vs catalog 2026-10 -> nothing; vs 2027-01 -> one
def test_check_updates_ignores_non_catalog_sources(): ...# http/api sources never fetched
```

- [ ] **Step 2: Run, watch fail** — `uv run pytest tests/test_updates.py -v` → `ModuleNotFoundError`.

- [ ] **Step 3: Implement** the Interfaces block; fixtures only, no network in tests.

- [ ] **Step 4: Live-verify (designated live step)** — one manual `check` run against the live site: confirm `wikipedia_en_medicine_maxi` resolves to `2026-10` (matching the installed bundle — expect "up to date") and record the output + a sample meta4 in the ledger.

- [ ] **Step 5: Tests pass, ruff, commit**

```bash
uv run pytest tests/test_updates.py -v && uv run ruff check src tests
git add src/compendium/updates.py tests/test_updates.py tests/fixtures/updates/
git commit -m "feat: update-discovery client (listing + meta4) + compendium.update check"
```

### Task 7: `update apply` — atomic swap, rollback, state, signature hook

**Files:**
- Modify: `src/compendium/updates.py` (apply path)
- Modify: `src/compendium/pipeline.py` (promote the zims.json catalog-writer to a reusable function)
- Modify: `pyproject.toml` (`cryptography` dependency — ONLY if `uv pip list` shows it absent)
- Test: `tests/test_updates.py`

**Interfaces:**
- Consumes: Task 6 names; `pipeline` zims.json schema v2 (keys `name, title, lang, tiers, source, license_name`).
- Produces:
  - `load_state(path: Path) -> dict` / `save_state(state: dict, path: Path) -> None` — schema `{"installed": {source_name: {"filename": str, "sha256": str, "updated": "YYYY-MM-DD"}}}`; missing file → empty state; corrupt JSON → `UpdateError` naming the path (never silently reset).
  - `apply_updates(sources, zims_dir: Path, state_path: Path, client, *, budget_gb: float, smoke=None) -> list[str]` — per available update: stream to `<name>.part` → verify sha256 vs the catalog checksum (mismatch → delete `.part`, `UpdateError`, previous file untouched) → fsync → `os.replace` → run `smoke` (callable; default: kiwix-serve restart hook, injectable for tests) → on smoke failure restore the previous file and raise → update state → regenerate `zims.json` → delete the superseded file. Orphan `.part` files from a crashed run are deleted on entry (Review Focus 2). Refuses (before downloading) if the projected bundle total would exceed `budget_gb`.
  - `verify_signature(payload: Path, sig_path: Path, pubkey_path: Path) -> None` — ed25519 (`cryptography` lib), detached base64 signature; called on a fetched `bundle-manifest.json` ONLY when `updates.pubkey` exists next to the config; absent pubkey = layer-1 only (dormant layer, spec §updates).
  - `main` gains `apply` subcommand with `--if-online` (DNS/connect probe; offline → log "offline, nothing to do", exit 0).

- [ ] **Step 1: Write the failing tests**

```python
def test_apply_happy_path_swaps_and_updates_state(): ...   # MockTransport; old file gone, new present, state written
def test_apply_checksum_mismatch_keeps_previous(): ...     # UpdateError; previous ZIM bytes untouched; .part deleted
def test_apply_smoke_failure_rolls_back(): ...             # injected smoke raising -> previous restored, state unchanged
def test_apply_cleans_orphan_part_files(): ...
def test_apply_refuses_without_checksum(): ...             # CatalogEntry.sha256 None -> UpdateError before any download
def test_apply_respects_budget(): ...                      # tiny budget_gb -> refusal, nothing downloaded
def test_state_corrupt_json_fails_loudly(): ...
def test_zims_json_regenerated_with_schema_v2_keys(): ...
def test_verify_signature_roundtrip_and_tamper(): ...      # generate keypair in-test; tampered payload -> UpdateError
def test_if_online_offline_exits_zero(): ...               # probe monkeypatched to fail
```

- [ ] **Step 2: Run, watch fail** — `uv run pytest tests/test_updates.py -v` → failures on missing names.

- [ ] **Step 3: Refactor pipeline zims.json writer** — extract the catalog-list construction + `write_text` block (pipeline.py ~lines 1147–1174) into `write_zims_json(zims_dir: Path, catalog: list[dict]) -> Path`; pipeline calls it; updates.py composes catalog dicts from manifest + state (title/license via the same helpers — promote `_source_title`/`_license_name` to public `source_title`/`license_display_name` with the old private names kept as aliases ONLY if call sites are numerous; otherwise update call sites). Existing pipeline tests must pass unchanged.

- [ ] **Step 4: Implement the apply path** per the Interfaces block.

- [ ] **Step 5: Tests pass, ruff, commit**

```bash
uv run pytest tests/test_updates.py tests/test_pipeline.py -v && uv run ruff check src tests && uv run ruff format src tests
git add src/compendium/updates.py src/compendium/pipeline.py tests/test_updates.py pyproject.toml uv.lock
git commit -m "feat: update apply — atomic swap, rollback, state file, dormant ed25519 verify"
```

---

### Task 8: systemd update timer + provisioning

**Files:**
- Create: `image/systemd/arca-update.service`, `image/systemd/arca-update.timer`
- Modify: `image/provision-vm.sh` and the Pi image build script that installs units (match how existing units — e.g. the kiwix/hub units — are installed; read the scripts first and follow their pattern)
- Test: `tests/test_vm_layout.py`, `tests/test_image_layout.py`

**Interfaces:**
- Consumes: `python -m compendium.updates apply --if-online` (Task 7).
- Produces: units `arca-update.service` (Type=oneshot, `ExecStart=<same interpreter/venv path the hub unit uses> -m compendium.updates apply --if-online`, runs as the same user as the hub unit, `Nice=19`, `IOSchedulingClass=idle`) and `arca-update.timer` (`OnCalendar=daily`, `RandomizedDelaySec=2h`, `Persistent=true`). Layout tests assert both files land in the image staging tree and that the timer is enabled the same way existing units are.

- [ ] **Step 1: Write the failing layout tests** — assert both unit files exist in the staged image tree, the service ExecStart names `compendium.updates`, and the timer has `Persistent=true` (mirror the assertions style of the existing unit-file tests).

- [ ] **Step 2: Run, watch fail** — `uv run pytest tests/test_vm_layout.py tests/test_image_layout.py -k update -v` → FAIL.

- [ ] **Step 3: Write the units + wire installation** into both provisioning paths, following the existing unit-install pattern exactly.

- [ ] **Step 4: Tests pass, commit**

```bash
uv run pytest tests/test_vm_layout.py tests/test_image_layout.py -v
git add image/systemd/ image/provision-vm.sh tests/test_vm_layout.py tests/test_image_layout.py
git commit -m "feat: daily opportunistic update timer (systemd) in both image paths"
```

---

### Task 9: Bare-appliance image variant

**Files:**
- Modify: `image/build-vm.sh` (`--bare` flag), `image/provision-vm.sh` (bare branch), Pi build script if it has an equivalent content-bake step (read first; if the Pi path shares provision-vm.sh, one change covers both)
- Modify: `docs/pilot-runbook.md` (bare vs pre-sourced section + update-ops section)
- Test: `tests/test_vm_layout.py`

**Interfaces:**
- Consumes: Tasks 6–8 (a bare appliance is only useful once `update apply` exists).
- Produces: `build-vm.sh --bare` builds an image with the app, `manifest.yaml`, `licenses.yaml`, update timer, and NO `data/zims`/media/formulary content; a `/etc/arca/bare` marker file; first-boot doc (runbook) tells the operator to run `compendium.update apply` (or let the timer do it). Test asserts: bare staging tree contains the app + manifest + units and no `zims/` payload directory.

- [ ] **Step 1: Write the failing layout test** — bare staging assertions above.

- [ ] **Step 2: Run, watch fail.**

- [ ] **Step 3: Implement** — `--bare` skips the content-copy step and drops the marker; provision-vm.sh branches on the marker only for the smoke checks (bare images skip content smoke, run `compendium.update check --help`-level sanity instead). Follow the scripts' existing flag/branch style.

- [ ] **Step 4: Runbook** — new section: two distribution shapes (pre-sourced vs bare), when to choose which, operator update flow (timer + manual), rollback story, and the dormant signature layer (how a future ARCA update server publishes `updates.pubkey`).

- [ ] **Step 5: Tests pass, commit**

```bash
uv run pytest tests/test_vm_layout.py -v
git add image/build-vm.sh image/provision-vm.sh docs/pilot-runbook.md tests/test_vm_layout.py
git commit -m "feat: bare-appliance image variant (--bare) + operator update docs"
```

---

### Task 10: Wave close-out — full run, budget, docs, schools wiring

**Files:**
- Modify: `curriculum.yaml` (add StatPearls/WikEM/Khan to school reading lists where they fit: StatPearls + WikEM → clinical school references; Khan Health & Medicine + Biology → chw/nurse-tech foundations; match existing module/reference syntax exactly)
- Modify: `docs/pilot-runbook.md` (wave-3 counts table, new lanes, update ops)
- Modify: `tests/test_coverage_docs.py` if it pins source counts/lists
- Test: full suite + live end-to-end

**Interfaces:**
- Consumes: all prior tasks.
- Produces: a validated `data/bundle-manifest.json` with all wave-3 artifacts ≤64 GB; curriculum validator green (`curriculum.py` refuses invalid refs, so a bad wiring fails the hub boot test).

- [ ] **Step 1: Wire curriculum.yaml** — add the new ZIMs to the appropriate schools' reading/reference lists using the existing entry shape; run `uv run pytest tests/test_curriculum.py -v` (validator must stay green).

- [ ] **Step 2: Full pipeline run (designated live step)** — `uv run python -m compendium.pipeline` complete, no skip flags (caches make prior lanes no-ops). Verify the bundle stage passes the 64 GB budget and print the totals.

- [ ] **Step 3: VM end-to-end (designated live step)** — rebuild + boot the VM (`image/build-vm.sh`), smoke: hub `/schools` lists the new references; kiwix-serve serves `statpearls_en_all_*`, `wikem_en_all_maxi_2021-02`, `khan_academy_en_all_*`; `compendium.update check` runs against the live catalog from inside the VM; record results in the ledger. Stop the VM afterward unless the user asks to keep it.

- [ ] **Step 4: Update the runbook** — wave-3 section: per-source artifact table (names, sizes, sha256 prefixes), update-ops quick reference, bare-appliance pointer.

- [ ] **Step 5: Full suite, ruff, commit**

```bash
uv run pytest -v && uv run ruff check src tests && uv run ruff format --check src tests
git add curriculum.yaml docs/pilot-runbook.md tests/
git commit -m "docs: wave-3 close-out — schools wiring, runbook, validated bundle"
```

---

## Self-review notes (plan author)

- **Spec coverage:** StatPearls (T2), Khan (T3–T4), WikEM (T5), update-discovery check (T6), apply/atomic/rollback/state/signature (T7), timer (T8), bare appliance (T9), budgets/bundle/docs/schools (T4 cap, T10). Consent email (T5 step 4). All spec sections map to a task.
- **Type consistency:** `CatalogEntry`/`AvailableUpdate`/`load_state`/`apply_updates` names identical in T6/T7/T8; `HtmlPage` reused from `medlineplus` everywhere; `update_policy` field name identical in T1/T5/T6.
- **Live steps** are explicitly marked (T2 S5/S8, T3 S1, T4 S6, T5 S5, T6 S4, T10 S2–S3) — everything else is fixture-only per the socket kill-switch.
