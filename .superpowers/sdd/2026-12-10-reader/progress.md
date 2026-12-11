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
  URL 502/503s, pinned by a test. *(Superseded by Task 3: the nav fetch
  now happens but fails soft to an empty nav — see Task 3 entry.)*

## Task 3 — Bundle navigation model (done 2026-12-10)

- `src/compendium/reader.py`:
  - `parse_index_nav(html, index_url, current_href)` → `[{title, href,
    is_current}]` via stdlib `html.parser` (`_AnchorParser`: text across
    nested inline markup; nested `<a>` closes the previous; unclosed
    anchors flushed at EOF — real indexes are not well-formed). Hrefs
    resolved with `urljoin` against the index URL; entries restricted to
    the book's own `/content/<book>/` tree; returned hub-relative
    (path+query+fragment) so sidebar links re-enter the reader through
    the hub proxy.
  - `load_book_nav(path, current_href, *, base_url, transport, timeout,
    cache)` — async fetch of `/content/<book>/` through the SAME httpx
    transport seam as the proxy (`kiwix_transport` in tests; offline).
    Any failure (transport error, non-200, non-`text/html`, parser fault)
    → `[]`, never an error page.
  - `build_reader_context(..., *, nav=None)` gains `nav` +
    `nav_available` (False when no entries — Task 4 hides the sidebar
    instead of rendering an empty drawer). Placeholder `reader.html`
    unchanged per plan (Task 4 renders the nav).
- `src/compendium/web/app.py`: app-owned `reader_nav_cache` dict created
  in `create_app` and passed into `load_book_nav` from the interception
  branch (so cache entries never cross upstreams/transports — each test
  app stubs its own kiwix).
- `tests/test_reader_nav.py`: 28 tests, fully offline via MockTransport —
  Borden-like fixture (EPUB + chapter PDFs under section headings),
  OCW-like fixture (table layout, mixed relative/absolute hrefs, noise
  links), current-marking variants (exact, `../`-relative, index.html ≡
  directory, unquote, `raw=1` stripped, fragment ignored), cache
  hit/miss/per-book, redirect-to-final-URL resolution, five failure
  paths + transport-error + empty-book, and app-level wiring (one index
  fetch across repeated renders; shell renders 200 with upstream down).
- `just check`: lint clean; 714 passed; the two pre-existing
  `test_pipeline.py` environmental failures (missing `zimwriterfs`)
  remain, unrelated.

### Rulings

- **R11 (nav fetch semantics):** `follow_redirects=True` — kiwix serves
  `/content/<book>/` via redirect onto the book's main page, and anchors
  resolve against the FINAL url (`response.url` after redirects; verified
  with MockTransport). Only 200 + `text/html` is parsed. Timeout is
  `NAV_TIMEOUT` (5s, the search-like bound), tighter than the document
  proxy's 10s: a wedged upstream should cost the sidebar, not the page;
  loopback connect failures are instant anyway.
- **R12 (nav entry shape/filtering):** the nav lists the book's own
  files: entries whose resolved decoded path leaves `/content/<book>/`
  (kiwix chrome like `/catalog/search`, other books, external sites) are
  dropped, as are empty and fragment-only hrefs and non-http(s) schemes.
  Returned hrefs are hub-relative with any `raw` param stripped — sidebar
  links must open in the reader, not bypass it (consistent with R8's
  case-exact matching). Titles fall back to the filename for empty/image-
  only anchors. kiwix-serve injects its own header into served HTML, so
  this filtering is what keeps the reader sidebar a bundle file list.
- **R13 (cache ownership/policy):** successful parses — including an
  index with zero usable anchors — are cached per book for the process
  lifetime (content immutable per boot). Failures are NOT cached so a
  kiwix that comes back appears without a reboot; a miss is a cheap
  loopback GET. Cache is keyed `(base_url, book)` and app-owned; the
  module-level `_NAV_CACHE` fallback exists only for direct callers that
  pass no cache.
- **R14 (current-marking normalization):** identity = unquoted path +
  query with the exact `raw=1` pair removed (other params — including
  `raw=0` — still count), fragment ignored, and a trailing
  `index.html` equivalent to its directory (`/A/index.html` == `/A/`,
  slash preserved). Applied to both the resolved entry href and the
  current document's hub path.
- **R15 (parser fault handling):** stdlib `html.parser` is lenient by
  design (non-strict mode never raises on malformed markup), so the
  defensive catch in `parse_index_nav` is narrowed to `(ValueError,
  AssertionError)` — no blind `except Exception` (BLE001, no noqa
  precedent in-tree). Malformed/nested/unclosed anchors are exercised by
  tests and still parse.

### Deferred / follow-ups

- Task 4 renders `nav`/`nav_available` in the reader chrome (sidebar
  drawer): `href` re-enters the reader for `.pdf`/`.epub` targets and
  proxies for anything else, `is_current` marks the active entry.

## Task 4 — Reader shell: template, chrome, PDF.js (done 2026-12-10)

- `templates/reader.html` replaced with the full shell: topbar (back
  link, contents toggle, title, zoom −/+, light/dark/system group,
  download → `?raw=1`, EN/ES toggle), server-rendered sidebar nav with
  `aria-current` on the current entry, scrim, document surface, status
  line, `<noscript>` notice. Sidebar chrome is omitted entirely when
  `nav_available` is False.
- `static/reader.css` (tokens values, single inline block via the
  content-page concat in `create_app`) + `static/reader.js` (vanilla
  IIFE like progress.js): theme select with localStorage override,
  sidebar column/drawer behavior, hand-rolled PDF.js viewer.
- `reader.py`: `bundle_url(path)` (the `/content/<book>/` root),
  `referer_back_url(referer, path, origin)` (the referring page when it
  is a same-origin page inside the document's own book, else None);
  `build_reader_context` gains `format` (pdf/epub/other) and prefers
  the current nav entry's title over the filename.
- `app.py`: reader chrome STRINGS (back/contents/download/theme/zoom/
  loading/error/epub-pending/js-required — parity covered by the global
  guard); the interception branch passes `t`, `toggle_url`, `back_url`,
  and `reader_styles` (tokens.css + reader.css, built once at startup).
- EPUB documents (intercepted since Task 2) now render the shared shell
  with a pending notice + download link; Task 5 wires the epub.js
  rendition into the same surface.
- `tests/test_reader_shell.py`: 31 tests — pure helpers (bundle_url,
  referer_back_url tables, title/format context), shell rendering
  (chrome, sidebar + current marking, hidden chrome without nav, back
  link both modes, EN/ES strings, epub pending, offline-only reference
  guard, inline-style-block pattern, env attributes, static serving),
  and static guards (reader.css tokens/no-external/breakpoint lockstep/
  drawer mechanics; reader.js same-origin + vendored paths + storage
  key). JS behavior proper is Task 6's VM smoke.
- `just check`: lint clean; 745 passed, 1 skipped; the two pre-existing
  environmental `test_pipeline.py` failures (missing `zimwriterfs`)
  remain, unrelated.

### Rulings

- **R16 (hand-rolled PDF viewer):** the vendored `pdf.min.mjs` exports
  the pdf.js CORE API only (`getDocument`, `TextLayer`,
  `GlobalWorkerOptions`, ...); the `PDFViewer`/`PDFPageView` component
  classes live in `web/pdf_viewer.mjs`, which Task 1 deliberately did
  not vendor. Task 4's viewer is hand-rolled on the core API:
  IntersectionObserver lazy rendering, `devicePixelRatio` sharpness,
  a `TextLayer` per page for selection, and a generation token so zoom
  re-renders cancel stale text layers. Extending Task 1's pins with
  `pdf_viewer.mjs` stays available if the Task 6 smoke shows the
  hand-rolled viewer lacking.
- **R17 (reader styles):** tokens.css + reader.css are concatenated once
  at startup into the single inline `<style>` block (the content-page
  pattern the spec names). The 169 KB vendored `pdf_viewer.css` stays a
  cacheable same-origin `<link>` — inlining it into every shell render
  was rejected as pure waste on a LAN appliance.
- **R18 (dark PDF pages):** the vendored builds have no built-in page
  recoloring, so dark mode = pdf.js viewer variable overrides
  (`--background-color-canvas`, `--page-bg-color`, `--main-color`) plus
  the classic `invert(0.92) hue-rotate(180deg)` filter on the page
  canvas. Embedded images in scanned pages invert too (pdf.js's full
  viewer re-inverts them selectively); accepted for night-shift reading
  unless the Task 6 smoke shows it harming clinical figures.
- **R19 (back link):** server-side from the Referer — a same-origin page
  inside the document's own `/content/<book>/` tree becomes the target;
  anything else (hub page, other book, cross-origin, missing header)
  falls back to `/content/<book>/`, which kiwix redirects onto the
  book's main page. Query/fragment dropped (the back link targets the
  bundle page itself).
- **R20 (title + format):** the document title prefers the current nav
  entry's title (the bundle's own name for the file) and falls back to
  the humanized filename; `format` (pdf/epub/other) rides the context
  so the template renders the EPUB pending notice and gates the zoom
  buttons server-side.
- **R21 (theme plumbing):** `data-theme` on `<body>` carries the server
  default; reader.js overrides it from the localStorage key
  `arca.reader.theme.v1` (progress.js pattern). "system" resolves in
  pure CSS via `prefers-color-scheme` — no JS media listener, since
  every theme effect (including the canvas filter) is a CSS rule; JS
  only sets the attribute and the buttons' `aria-pressed`.
- **R22 (sidebar state is session-only):** the plan grants localStorage
  persistence to the THEME override only, so the sidebar default comes
  from `data-sidebar-default` on desktop (always closed on mobile),
  and toggling lasts for the session. Below the 720px breakpoint the
  sidebar is an off-canvas drawer with a scrim; Escape, scrim click, or
  the close button dismiss it.

### Deferred / follow-ups

- Task 5: epub.js rendition replaces the pending notice on this same
  shell (sidebar/chrome/theme already shared); spread + keyboard nav.
- Task 6: VM smoke of the JS behavior (theme persist across reloads,
  drawer/scrim, zoom, download bytes equal to `?raw=1`), whole-branch
  review, PR.

## Task 5 — EPUB rendering (done 2026-12-10)

- `reader.js` gains `initEpub()` (format-gated on `data-format="epub"`):
  `ePub(raw_url)` → `book.renderTo(#reader-pages, {width/height 100%,
  spread "auto", minSpreadWidth 768})`; topbar prev/next buttons + arrow/
  page-key navigation; `relocated` → CFI persisted per document;
  `rendition.display(storedCfi)` on reopen; `openFailed` → status-line
  error with the topbar download button as the fallback; window resize →
  `rendition.resize()`.
- Theme plumbing shared with PDF via a `themeListeners` bridge: theme
  clicks notify listeners; the epub side resolves "system" through
  `matchMedia` (with a change listener) and calls
  `rendition.themes.select(light|dark)`; light/dark registered on the
  rendition (dark body declarations injected `!important` so publisher
  styles cannot override night-reading colors; light stays normal
  specificity).
- `reader.html`: EPUB pending notice removed; the status line is live for
  both formats (the shared failure surface); format-gated topbar prev/
  next buttons (EN/ES strings `reader_prev`/`reader_next`); the
  `pdfViewer` class becomes pdf-only; EPUB pages load jszip → epub.min.js
  → reader.js, all `defer`, all vendored.
- `reader.css`: the epub surface hugs the main area (padding 0) and its
  backdrop rides `--reader-canvas-bg`, which both dark blocks re-bind.
- Tests (`tests/test_reader_shell.py`, +3 net): EPUB rendition wiring
  (script order, page-nav chrome, live status, pending notice gone,
  pdf-only classes/strings, download fallback), ES page-nav strings,
  static JS guards (openFailed signal, loc key, theme registration/
  select, relocated, spread, keys), CSS epub-surface guard; vendor/asset
  list extended with the two epub runtime files.
- `just check`: lint clean; 748 passed, 1 skipped; the two pre-existing
  `test_pipeline.py` environmental failures (missing `zimwriterfs`)
  remain, unrelated.

### Rulings

- **R23 (jszip is a hard external dependency):** epub.min.js 0.3.93's
  UMD wrapper calls `window.JSZip` at load time — JSZip is NOT bundled
  (Task 1's vendor set was incomplete; without it `ePub` is undefined
  and the shell dead). Vendored jszip 3.10.1 (`dist/jszip.min.js` +
  LICENSE, tarball's `LICENSE.markdown` normalized per R4): dual
  MIT/GPLv3 — **MIT chosen** (GPLv3 would infect appliance bundling);
  pins YAML gains a third package, `licenses.yaml` a vet line with the
  evidence quote, fetch script re-run (all packages re-verified).
- **R24 (corrupt-book signal is `openFailed`, not `ready`):** the Book
  constructor catches `open()` rejections and emits `openFailed` instead,
  so `book.ready` can HANG on a corrupt file — listening on `ready`
  alone would spin the status line forever. reader.js binds
  `book.on("openFailed", fail)` plus a `.catch(fail)` on the display
  chain; the failure text is the shared `reader_load_error` string and
  the topbar download button stays as the way to read a broken book.
- **R25 (spread "auto", not "always"):** the plan's "spread display" is
  implemented as `spread: "auto"` with `minSpreadWidth: 768` — two-page
  spread at desktop widths, single page below 768px. `"always"` forces
  two columns on phones; that is a readability regression, not a spread.
- **R26 (epub dark theme needs a JS bridge):** R21 made PDF dark mode
  pure CSS, but the epub theme lives inside the rendition iframe where
  page CSS cannot reach — so theme changes cross a `themeListeners`
  bridge and the epub side selects the registered theme, resolving
  "system" via `matchMedia` plus a change listener (re-syncs only while
  `data-theme="system"`). Registered themes: light `{body: bg #fff, ink
  #1a1c20}` normal specificity; dark `{body: bg #141519, ink #e6e8eb}`
  via epub.js's array-rule form with `!important`, matching the reader
  dark tokens so night-shift EPUB matches night-shift PDF.
- **R27 (resume location = CFI in a per-document storage key):** the
  `relocated` event's `location.start.cfi` is stored under
  `arca.reader.epub-loc.v1:` + the document's raw URL and replayed
  through `rendition.display(cfi)`. Per-document key (not one shared
  JSON map) keeps with the R21/progress.js key pattern and never grows a
  stale map of finished books; storage-blocked clients start at the
  beginning, same as the theme override.
- **R28 (one template, format-gated — no separate EPUB shell):** the
  plan's escape hatch (separate template if epubjs quirks demanded) was
  not needed: the EPUB page differs only by format-gated topbar buttons
  (prev/next vs zoom), three deferred vendored `<script>` tags, and the
  now-format-conditional `pdfViewer` class. Chrome/sidebar/download/
  EN-ES/theme are byte-identical to the PDF shell.

### Deferred / follow-ups

- Task 6: VM smoke of the epub rendition proper (open a Borden EPUB,
  spread/prev/next, theme follows toggle, resume after reload, corrupt
  file error path), whole-branch review, PR.
- Whole-branch review (non-blocking a11y): drawer focus management —
  move keyboard/screen-reader focus into the nav drawer when it opens
  and trap/restore it on close — plus `:focus-visible` styles so
  keyboard users get a visible focus ring on reader chrome controls.

## Task 6 — Whole-branch review, VM smoke, PR (done 2026-12-10)

- Whole-branch review closed before this task: 2 findings, both fixed in
  `f9c0548` (`fix(reader): reject dot-segments before interception; handle
  InvalidURL nav fetch`); 751 tests green (2 known environmental
  `zimwriterfs` failures ignored).
- **VM reprovision (bootstrap):** this worktree is fresh — no `data/`.
  Bootstrapped per the runbook: `data/` → symlink to
  `.worktrees/pilot-bundle/data` (ssh key, known_hosts, kiwix tarball,
  formulary.db, 97 ZIMs; guest zim set verified identical before
  touching anything), `--content-dir` pointed at the same dir. The VM
  (pilot-bundle's qemu, forwards :2222/:8081/:8082) was running the
  identity+notify wave's build; that wave's verification is complete and
  reprovisioning was pre-authorized. `uv build` →
  `image/provision-vm.sh --content-dir …/pilot-bundle/data` (idempotent:
  ZIMs/media size-gated, wheel always refreshed). Guest hub now runs this
  branch's wheel.
- **Live smoke (Playwright headless Chromium + curl, hub :8081)**, Borden
  book `borden_borden_tb_med_mgmt_chemical_casualties_en_2026-12`, all
  PASS (23 checks, `/tmp/reader-smoke.py`):
  - `…/I/Chem Ch 1.pdf` GET → reader shell (`text/html`); sidebar lists
    EPUB + 12 chapter PDFs; open chapter `aria-current="page"`; pdf.js
    rendered 14 page canvases.
  - Theme light/dark/system toggle flips `data-theme` + computed colors
    (dark body rgb(20,21,25)); persists across reload in
    `arca.reader.theme.v1`.
  - Download (topbar `?raw=1`) bytes identical to `?raw=1` curl
    (271,541 B, `%PDF-1.7`).
  - EPUB `…/I/9780160925375.epub` → epub.js rendition (spread, 2 views);
    dark theme inside the rendition iframe body rgb(20,21,25).
  - Non-PDF/EPUB (`A/index.html`) unchanged: plain kiwix page, no reader
    chrome.
  - `image/smoke-test.sh` (appliance smoke): all green.
- **Live-only fix (this task):** EPUB dark theme registered as
  `{body: [[prop, value, important], …]}` — an object form epub.js
  0.3.93's `registerRules` serializer does NOT support: it iterates
  `Object.keys` over each declaration tuple, producing invalid
  `0:background;1:#141519;2:true` declarations that the browser drops,
  i.e. an empty `body {}` rule — the rendition stayed white in dark mode.
  The offline static guards only matched the `register("dark"` prefix, so
  the suite was green while the feature was broken. Fixed in reader.js to
  the supported array form `["body", [["background", "#141519", true],
  ["color", "#e6e8eb", true]]]`; regression guard added pinning the exact
  working form + colors. Wheel rebuilt, VM re-provisioned, smoke re-run:
  dark theme now applies inside the rendition. `just check` green
  (754 passed at close; the 2 environmental `test_pipeline.py`
  zimwriterfs failures are absent in this host environment).
- PR opened and merged per repo convention (merge commit, as PRs #7–#11).

### Deferred / follow-ups

- Non-blocking a11y items from the whole-branch review remain deferred:
  drawer focus management (trap/restore on open/close) and
  `:focus-visible` styles on reader chrome controls.
- R18's scanned-page image inversion in dark PDF mode was not observed
  harming figures in the Borden smoke; revisit if clinical figure-heavy
  scans get complaints.
