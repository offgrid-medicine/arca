# University Pack (Kolibri LMS) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the university pack: Kolibri LMS on the appliance with pre-installed license-filtered Khan Academy EN + ES (curated topics), hub integration, and the pack-manifest schema every later pack reuses.

**Architecture:** Pipeline emits Kolibri-importable filtered channel databases + staged media (license filter BEFORE Kolibri, per W3-R4). Provisioning pushes a pinned Kolibri pex + channels into the guest; a first-boot oneshot hardlinks media into Kolibri's storage layout, runs `importcontent`, and provisions facility + admin non-interactively. The hub gains a University card and `/learn/` proxy. Pack schema v1 (`packs/university/pack.yaml` + `appliance.yaml` validation) is the reusable deliverable.

**Tech Stack:** Python 3.12 pipeline (uv, pytest), Kolibri 0.19.5 pex (pinned sha256, systemd), sqlite3 (channel filtering + MPTT rebuild), libzim/zimwriterfs (ES ZIM), bash (provisioning).

**Spec:** `docs/superpowers/specs/2026-12-06-university-pack-design.md`

## Global Constraints

- Tests never touch the network; live fetches only in designated pipeline/provision steps, through the fetch cache.
- `uv run pytest -q` and `uv run ruff check src tests` must pass at every commit. Ruff ALWAYS scoped to `src tests`. Conventional commits. No new Python dependencies.
- **License filter is unconditional and runs BEFORE Kolibri**: only `license_name == 'CC BY-NC-SA'` nodes are importable; "Special Permissions" and "CC BY-NC-ND" nodes never reach the appliance (W3-R4). The filter widens topics, never licenses.
- Verified pins (recon 2026-12-06):
  - Kolibri **v0.19.5 pex**: `https://github.com/learningequality/kolibri/releases/download/v0.19.5/kolibri-0.19.5.pex` (105.4 MB; sha256 pinned at first fetch into the manifest `sha256:` map, same discipline as other binaries).
  - Khan ES channel: id `c1f2b7e6ac9f56a2bb44fa7a48b66dce` ("Khan Academy (Español)", v14, es), db `https://studio.learningequality.org/content/databases/c1f2b7e6ac9f56a2bb44fa7a48b66dce.sqlite3` (47.8 MB). License census: 16,055 CC BY-NC-SA / 7,933 Special Permissions / 7 CC BY-NC-ND / 6,074 topics.
  - Khan EN channel (existing wave-3 pin): id `c9d7f950ab6b5a1199e3d6c10d7f0103` v5.
  - ES curated selectors (verified against the real ES db): `Lecciones de biología`, `Aritmética`, `Preálgebra`, `Álgebra I` — mirroring EN's Biology/Arithmetic/Pre-algebra/Algebra 1 (KHAN_TOPIC_SELECTORS).
  - Kolibri storage layout: `storage/<c1>/<c2>/<checksum>.<ext>` (first two checksum chars); staged media filenames ARE md5 checksums (khan.py `_storage_relpath`).
- Budget (64 GB never-connected core): current bundle 28.6 GiB + ES media cap 8 GiB + ES ZIM (~0.2 GiB) + pex (0.1 GiB) ≈ 37 GiB. Kolibri content storage hardlinks staged media — bytes counted once.
- The library stays open: no login on any library route, university enabled or not (platform-map decision).
- `bare + university` is refused by appliance validation with a plain-language message (design decision).
- EN/ES parity: every user-visible string the pack adds is bilingual via the hub's existing lang mechanism.

## Review Focus

1. Filtered channel db must remain importable: after pruning non-redistributable nodes, MPTT (`tree_id`/`lft`/`rght`) is rebuilt and verified; a pruned db with dangling `content_file` rows or broken tree ordering must fail the emitter loudly, never ship. (Test: Task 2; live proof: Task 6 import.)
2. An ES selector matching zero nodes (upstream renamed a topic) → loud stage failure naming the selector, never a silently empty course. (Test: Task 3.)
3. First-boot import must be idempotent: re-running the oneshot after a partial failure (power cut mid-import) completes cleanly — no duplicate facilities, no corrupt content. (Test: Task 4 unit + Task 6 live re-run.)
4. The generated admin password never appears in logs/journal/unit output; the credential file is root-only 0600. (Test: Task 4.)
5. Hardlink failure across filesystems (staging and KOLIBRI_HOME on different mounts) → logged fallback to copy, never a failed import. (Test: Task 4.)
6. Library stays open: with the university enabled, hub library routes serve 200 with no login redirect. (Test: Task 5; smoke: Task 6.)

---

### Task 1: Pack schema v1 + appliance.yaml validation

**Files:**
- Create: `packs/university/pack.yaml`, `appliance.yaml`, `src/compendium/packs.py`
- Test: `tests/test_packs.py`

**Interfaces:**
- Produces:
  - `Pack` dataclass: `name: str`, `klass: str` (`content|system`, from yaml key `class`), `version: int`, `services: list[str]`, `ports: dict[str, int]`, `hardware_floor: dict[str, int]` (`ram_gb`, `storage_gb`), `state: list[str]`, `depends: list[str]`, `content: dict`.
  - `load_pack(path: Path) -> Pack` — validates required keys, unknown `class` → `PackError`.
  - `load_appliance(path: Path) -> Appliance` — `Appliance` dataclass: `packs: list[str]`, `ram_gb: int`, `storage_gb: int`, `shape: str` (`full|bare`).
  - `validate_appliance(appliance: Appliance, packs: dict[str, Pack]) -> list[str]` — returns plain-language refusal strings (empty = valid): unknown pack name; `bare` shape with any pack whose content requires pre-sourcing (university — mark via pack.yaml key `requires_content_at_first_boot: true`); floor exceeded (`pack.hardware_floor[k] > appliance[k]` → name the pack, the need, the target); duplicate ports across enabled packs.
- `packs/university/pack.yaml` exactly per the spec's schema block (name university, class content, services [kolibri], ports {kolibri: 8082}, floor 2/20, state [learner-records], channels with the pinned ids + topics from Global Constraints, `requires_content_at_first_boot: true`).
- `appliance.yaml` at repo root: `packs: [university]`, `ram_gb: 4`, `storage_gb: 40`, `shape: full` (the preview VM's real numbers).

- [ ] **Step 1: Failing tests** — load the real pack.yaml + appliance.yaml (valid, no refusals); unknown pack; bare+university refused with message naming the pack and shape; floor exceeded message contains pack name + numbers; duplicate ports refused; missing required key → PackError.
- [ ] **Step 2: Run, verify fail** — `uv run pytest tests/test_packs.py -q`.
- [ ] **Step 3: Implement** `packs.py` + the two yaml files (PyYAML already a dependency — verify in pyproject before importing).
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat: pack manifest schema v1 + appliance.yaml validation`

### Task 2: Filtered-channel emitter

**Files:**
- Create: `src/compendium/channel_emit.py`
- Test: `tests/test_channel_emit.py`

**Interfaces:**
- Consumes: `khan.load_channel`/`filter_redistributable`/`select_topics` semantics (khan.py) — but operates on the raw sqlite, not ChannelNode records.
- Produces:
  - `emit_filtered_channel(src_db: Path, selectors: list[str], dest_db: Path) -> EmitReport` — copies the channel sqlite, then: keeps every topic node on the path from root to any selected subtree; within selected subtrees keeps only nodes that are topics or have `license_name == 'CC BY-NC-SA'`; deletes all other nodes, their `content_file` rows, and rebuilds MPTT `lft`/`rght` per `tree_id` (DFS from each root, children ordered by old `lft`). A selector matching zero top-level-subtree nodes raises `ChannelEmitError` naming it (Review Focus 2).
  - `EmitReport` dataclass: `kept_nodes: int`, `dropped_nodes: int`, `needed_checksums: list[str]` (sorted, deduped — every `content_file.checksum` still referenced).
  - `verify_channel_integrity(db: Path) -> None` — raises `ChannelEmitError` unless: no `content_file.contentnode_id` without a node; every node's (tree_id,lft) unique; lft/rght consistent with parent nesting (recompute-and-compare); no non-CC-BY-NC-SA licensed node remains (empty license on topics allowed — topics carry NULL/'').
- Checksum→storage relpath: reuse `khan._storage_relpath` logic (promote it to a public `storage_relpath` in khan.py; keep the private alias).

- [ ] **Step 1: Failing tests** — build a small fixture channel sqlite in-test (sqlite3, real schema subset: `content_contentnode(id,title,kind,parent_id,tree_id,lft,rght,license_name)`, `content_file(id,checksum,extension,file_size,preset,contentnode_id,lang_id)`): (a) happy path — selected subtree keeps CC-BY-NC-SA video + topic, drops a Special-Permissions exercise and an out-of-selection subtree, MPTT verifies, needed_checksums exact; (b) selector matching nothing → ChannelEmitError naming it; (c) verify_channel_integrity catches a hand-broken db (dangling file row; swapped lft); (d) CC BY-NC-ND node dropped.
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** `channel_emit.py` (+ the `storage_relpath` promotion in khan.py).
- [ ] **Step 4: Run, verify pass.**
- [ ] **Step 5: Commit** — `feat: license-filtered Kolibri channel emitter (MPTT rebuilt + verified)`

### Task 3: Khan ES pipeline lane

**Files:**
- Modify: `manifest.yaml` (four `khan-es-*` sources + channel db pin), `licenses.yaml` (evidence), `src/compendium/pipeline.py` (`_stage_khan` generalization)
- Test: `tests/test_pipeline.py`, `tests/test_manifest.py` (extend)

**Interfaces:**
- Consumes: the existing khan lane end-to-end (load_channel → select_topics → filter_redistributable → render_lessons → ZIM + media staging).
- Produces: `KHAN_ES_TOPIC_SELECTORS = {"khan-es-biology": "Ciencia/Lecciones de biología", "khan-es-arithmetic": "Matemáticas/Aritmética", "khan-es-pre-algebra": "Matemáticas/Preálgebra", "khan-es-algebra-1": "Matemáticas/Álgebra I"}`; `KHAN_ES_BUDGET_BYTES = 8 * 1024**3`; per-source ZIM `khan_academy_es_<topic-slug>_<edition>.zim` (mirror the EN naming); ES media staged under `data/media/khan-es/<lesson-slug>/<checksum>.<ext>` (same shape as EN). `_stage_khan` generalizes to take (channel db cache key, selectors, budget, media subdir, zim name prefix) — the EN behavior byte-identical (existing tests pass unchanged).
- Manifest: four `khan-es-*` entries (payload api, lang es, license cc-by-nc-sa-4.0, same license_note shape as EN with the ES channel id + census numbers from Global Constraints as evidence, fetched date). The ES channel db fetched once through the cache (pin its sha256 at first fetch, backfill note like other lanes).

- [ ] **Step 1: Failing tests** — manifest loads the ES entries (license gate passes with evidence); pipeline test mirroring the existing EN khan pipeline test but with an ES fixture channel db (Spanish titles, one exercise to drop); selector-miss on the ES fixture → loud StageError (Review Focus 2).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** the generalization + manifest/licenses entries.
- [ ] **Step 4: Run full suite — EN khan tests unchanged and green.**
- [ ] **Step 5: Commit** — `feat: Khan Academy ES lane (curated topics, license-filtered, 8 GiB cap)`

### Task 4: Appliance Kolibri integration

**Files:**
- Create: `image/university/kolibri.service`, `image/university/arca-university-import.service`, `image/university/import-university.sh`, `src/compendium/university.py`
- Modify: `src/compendium/pipeline.py` (emit `data/university/`: filtered channel dbs + needed-checksum manifest + pex artifact), `image/provision-vm.sh` (push + enable)
- Test: `tests/test_university.py`, `tests/test_pipeline.py` (extend)

**Interfaces:**
- Consumes: Task 1 pack.yaml (ports/services), Task 2 emitter, Task 3 ES staging.
- Produces:
  - Pipeline `university` stage (after khan stages): `data/university/channels/<channel_id>.sqlite3` (filtered, integrity-verified), `data/university/needed-<lang>.txt` (sorted checksums), `data/university/kolibri-0.19.5.pex` (fetched once, sha256-pinned in manifest under a `university-kolibri` source entry, `payload: tool`, excluded from zims.json like zim-input).
  - `university.py`: `build_import_plan(university_dir, media_dirs: dict[str, Path]) -> ImportPlan` — pure function mapping each needed checksum to its staged source file via `storage_relpath`; missing staged file → logged + collected in `ImportPlan.missing` (import proceeds; Kolibri shows the lesson without that file — same posture as khan lane 404s); `write_import_script(plan, dest)` renders the guest-side manifest the shell script consumes.
  - `import-university.sh` (guest, run by the oneshot): hardlink (fallback copy, logged — Review Focus 5) each needed file from `/opt/compendium/university/media/...` into `$KOLIBRI_HOME/content/storage/<c1>/<c2>/`; run `kolibri manage importcontent` per channel db from the local path (implementer: pin the exact 0.19.5 invocation from `kolibri manage importcontent --help` during the VM spike, record it in the report); create facility "ARCA" + superuser `arca-admin` with a generated password (openssl rand) written `install -m 0600 -o root` to `/etc/arca/university-admin` (Review Focus 4: never echoed, never in the unit's StandardOutput); enable learner self-signup; touch `/var/lib/kolibri/.arca-import-done` only on full success; re-run is a no-op when the marker exists AND `kolibri manage` reports the channels present (Review Focus 3).
  - `kolibri.service`: runs the pex as user `kolibri` (`KOLIBRI_HOME=/var/lib/kolibri`, `--port 8082`, loopback bind), Restart=on-failure, hardening matching the existing units' style.

- [ ] **Step 1: Failing tests** — `build_import_plan` (happy, missing-file collected not fatal, c1/c2 mapping exact); pipeline university stage emits filtered dbs + needed lists + pex record (mock transport, fixture channel dbs); password-handling test: rendered unit/script contains no `echo` of the password and installs the credential file 0600 root (grep-level test on the rendered artifacts); idempotency: marker+channels-present short-circuits (shell tested via the existing shell-test pattern if one exists, else structure the script so the guard is a testable `if` at top and assert on rendered text).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** university.py + pipeline stage + shell + units + provision wiring.
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: appliance Kolibri integration (pinned pex, filtered channels, first-boot import)`

### Task 5: Hub integration — University card + /learn/

**Files:**
- Modify: `src/compendium/web/` (routes, templates, nav), `image/university/kolibri.service` or hub proxy config per spike
- Test: `tests/test_web.py` (extend)

**Interfaces:**
- Consumes: Task 1 ports (kolibri 8082), hub's existing kiwix-proxy pattern (`/content/`).
- Produces: bilingual University card on home + nav entry (design-token styled); `/learn/` reverse proxy to `http://127.0.0.1:8082/` IF the spike shows Kolibri tolerates the subpath (Kolibri serves absolute `/` asset URLs — check `kolibri start --help`/settings for a url-prefix option; try proxying and loading the login page's assets). If subpath fails: hub card links to `http://<appliance-host>:8082/` (kolibri.service binds the LAN interface, not loopback), `/learn/` 302s there, and the VM gains a `127.0.0.1:8082` hostfwd for preview. Record the spike outcome in the report; both are spec-acceptable.
- Library-open guard: a web test asserting `/`, `/library`, `/search`, `/schools`, `/formulary` all return 200 (no redirect to any login) with the university card enabled (Review Focus 6).

- [ ] **Step 1: Failing tests** — card renders bilingual with tokens; nav entry present; library-open guard; `/learn/` behavior per spike outcome (proxy 200 via mocked upstream, or 302 to :8082).
- [ ] **Step 2: Run, verify fail.**
- [ ] **Step 3: Implement** (spike first; then the chosen path).
- [ ] **Step 4: Run full suite.**
- [ ] **Step 5: Commit** — `feat: hub University card + /learn/ integration`

### Task 6: VM end-to-end validation + docs

**Files:**
- Modify: `image/build-vm.sh` or provision (university payload push + 8082 forward if the spike chose ports), `image/smoke-test.sh`, `docs/pilot-runbook.md`, spec status
- Test: smoke additions

Designated live task. Steps:
- [ ] **Step 1: Rebuild** — run the pipeline (background; ES channel + media fetch is the designated live fetch, ~8 GiB cap). Record: ES media size, ES ZIM sizes, bundle total vs 64 GB.
- [ ] **Step 2: Gate** — `uv run pytest -q && uv run ruff check src tests`.
- [ ] **Step 3: VM E2E** — `just vm-stop && just vm-up`; smoke additions: kolibri service active; `/learn/` (or :8082) login page 200 with no default credentials; imported channels present (kolibri content listing via its API or `kolibri manage` in-guest: both channel ids, EN + ES); library routes open (no login); university card links correctly. Re-run the import oneshot manually in-guest → idempotent no-op (Review Focus 3 live proof). Confirm import integrity: a sampled lesson's video plays (file present in storage, non-zero).
- [ ] **Step 4: Docs** — runbook: university operations (admin credential location + rotation, adding learners, Kolibri's built-in online import as the WAN escape hatch, learner-records-not-yet-backed-up warning per spec); spec Status: implemented; README source list if it enumerates content.
- [ ] **Step 5: Commit** — `chore: university pack VM validation + docs`
