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
