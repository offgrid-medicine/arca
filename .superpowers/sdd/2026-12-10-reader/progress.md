# Reader wave — SDD progress ledger

- Wave: embedded PDF.js/EPUB viewer with bundle navigation (owner directive
  2026-12-10, auto mode).
- Branch: `reader-viewer` (worktree `.worktrees/reader`).
- Spec (binding): `docs/superpowers/specs/2026-12-10-reader-design.md`
- Plan: `docs/superpowers/plans/2026-12-10-reader.md`

## Task 1 — Vendor assets + license vet (done 2026-12-10)

- `scripts/fetch-reader-vendor.sh` + `scripts/reader-vendor-pins.yaml`:
  downloads each pinned npm tarball once, extracts the pinned members,
  verifies per-file sha256, writes into
  `src/compendium/web/static/vendor/{pdfjs,epubjs}/`. Fails loudly on
  mismatch; runtime never fetches.
- Vendored (npm registry tarballs):
  - pdfjs-dist 6.5.438 (Apache-2.0): `legacy/build/pdf.min.mjs` (537,769 B),
    `legacy/build/pdf.worker.min.mjs` (1,327,591 B), `web/pdf_viewer.css`
    (168,800 B), `LICENSE` (10,174 B).
  - epubjs 0.3.93 (BSD-2-Clause): `dist/epub.min.js` (223,875 B),
    `license` → `LICENSE` (1,516 B).
  - Total vendored: ~2.27 MB.
- `licenses.yaml`: vet lines `pdfjs-dist` (Apache-2.0) and `epubjs`
  (BSD-2-Clause) with evidence quotes (registry-declared identifiers +
  quoted license-text excerpts).
- Test `tests/test_reader_vendor.py`: pins YAML parses with expected shape,
  pinned files exist in-tree with matching sha256, fetch script passes
  `bash -n`. Fully offline (conftest kill-switch untouched).
- `just check` green.

### Rulings

- **R1 (pins layout):** plan says "version, url, sha256 per file". The two
  files from one package share version and tarball url, so the pins YAML
  records `version`/`url`/`license` once per package and the per-file pin
  is `member` + `dest` + `sha256` (the verified value). All three required
  keys are present per package; sha256 — the security-relevant pin — is
  strictly per file.
- **R2 (pdf.js build flavor):** vendored the `legacy/` builds of pdf.min.mjs
  / pdf.worker.min.mjs (transpiled, wider browser support) rather than the
  modern builds — the appliance may be read by older offline browsers. The
  modern builds are ~7% smaller but drop older engines.
- **R3 (viewer css):** pdfjs-dist 6.x no longer ships the old full
  `web/viewer.css`; the viewer stylesheet is `web/pdf_viewer.css`
  (identical in the legacy tree). Task 4's shell builds its own chrome, so
  this is the correct "viewer css as needed".
- **R4 (epubjs license file):** the npm tarball's license file is named
  `license` (lowercase); vendored as `LICENSE` for consistency, sha256 pin
  covers content, not name.
- **R5 (cmaps/standard_fonts/etc. not vendored):** pdf.js pulls CMaps/ICC/
  standard fonts lazily only for documents needing them; the Borden/OCW
  fixtures render without them. If a future document needs CMaps, extend
  pins then — do not pre-vendor hundreds of unused files.

### Deferred / follow-ups

- Task 4 must reference these vendored paths from the reader template:
  `static/vendor/pdfjs/pdf.min.mjs` (+ `pdf.worker.min.mjs`,
  `pdf_viewer.css`) and `static/vendor/epubjs/epub.min.js`.

## Task 2 — Reader routing + settings (done 2026-12-10)

- New pure module `src/compendium/reader.py`:
  - `wants_reader(path, query, method, accept)` — the spec's interception
    table: `.pdf`/`.epub` suffix (case-insensitive), no exact `raw=1`
    query pair, GET only, Accept including `text/html` or `*/*`. Accepts
    the query as a mapping (`request.query_params`) or a raw string.
  - `reader_settings(environ)` → frozen `ReaderSettings(theme, sidebar)`
    dataclass; `ARCA_READER_THEME` (light|dark|system) and
    `ARCA_READER_SIDEBAR` (open|closed), matched case-insensitively after
    stripping; unrecognized/unset falls back to the default.
  - `build_reader_context(path, query, environ)` — the Task 3 seam:
    settings + `raw_url` (same URL + `raw=1`, existing query preserved,
    prior `raw` param replaced) + filename-derived `title` + `nav: []`
    (Task 3 fills it). Also `title_from_path` / `raw_url` helpers.
- `src/compendium/web/app.py` `kiwix_content`: interception branch before
  the proxy (renders `templates/reader.html` with the reader context);
  route now registered `methods=["GET", "HEAD"]` — see R7. HEAD gets the
  upstream GET's status+headers with no body.
- `templates/reader.html`: minimal placeholder shell (topbar with title +
  download link to `?raw=1`, `data-theme`/`data-sidebar-default`/
  `data-raw-url` attributes). Task 4 replaces the body with the real
  chrome and the PDF.js viewer reading `data-raw-url`.
- `tests/test_reader.py`: 53 tests — full decision table (36 cases:
  case/extensions, raw=0/raw=yes/raw key case, HEAD/POST/lowercase get,
  non-doc paths incl. `.pdf`-less and trailing-dotless names, Accept
  variants incl. q-values, text/*, XHR JSON, empty Accept), query-string
  form, 15 settings cases, context/raw_url/title units, and app-level
  MockTransport tests (reader shell rendered, `?raw=1` byte-identical,
  HEAD/XHR passthrough, env overrides render into the shell, shell
  renders with upstream down).
- `just check` green apart from the two pre-existing environmental
  `test_pipeline.py` failures (missing `zimwriterfs` binary), unrelated
  to this task.

### Rulings

- **R6 (sidebar env default):** plan leaves "default open desktop/closed
  mobile is presentation" to Task 4; the server-side `ARCA_READER_SIDEBAR`
  default is `open`, and the value lands in `data-sidebar-default` for
  Task 4's client-side presentation logic.
- **R7 (HEAD registration):** Starlette 1.10 no longer auto-adds HEAD to
  GET routes, so a HEAD on `/content/*.pdf` 405'd at routing before ever
  reaching the handler — the spec's "HEAD passes through raw" was
  unreachable. The route is now `methods=["GET", "HEAD"]`; HEAD is never
  intercepted (`wants_reader` requires GET) and returns the upstream
  GET's status and headers with no body. This is new behavior for HEAD
  on ALL `/content/` paths (previously 405), a strict improvement and
  required by the spec's interception table.
- **R8 (raw= matching):** only the exact pair `raw=1` opts out of the
  reader (`raw=0`, `raw=yes`, key-case variants like `RAW=1` do not);
  pinned in the decision table. `raw_url` replaces any existing
  case-exact `raw=` param rather than duplicating it.
- **R9 (Accept matching):** only literal `text/html` and `*/*` media
  ranges intercept; `text/*`, `application/*`, and empty/missing Accept
  pass through raw. q-values are not interpreted (split off before
  matching) — browsers never q=0 their html offer in practice, and
  pinning the literal table keeps the decision auditable.
- **R10 (reader render touches no upstream):** the reader branch renders
  from path + env only — no kiwix fetch. Sidebar nav (Task 3) will add an
  upstream fetch with its own cache/degradation; until then a dead kiwix
  still serves reader shells for `.pdf` GETs while `?raw=1` on the same
  URL 502/503s, pinned by a test.
