# Reader wave — embedded PDF.js / EPUB viewer with bundle navigation

Date: 2026-12-10. Status: verified live on the preview VM (task 6, 2026-12-10).
Authority: `docs/user-direction.md` 2026-12-10 entry.

## Problem

Bundle pages (e.g. Borden book indexes at `/content/<book>/A/index.html`)
link a book's files — an EPUB plus a suite of chapter PDFs in near-consistent
structure. Today clicking one downloads/serves the raw file. Reading
long-form clinical content needs an embedded reader: consistent theming
(dark mode for night-shift reading), and the bundle's own file list beside
the document so a clinician can move between chapters without leaving the
reader.

## Design

### Interception

`kiwix_content` in `src/compendium/web/app.py` gains a branch before the
upstream proxy: if the request path (case-insensitive) ends in `.pdf` or
`.epub` and `raw=1` is NOT in the query, serve a reader HTML page instead
of proxying. The reader page loads the document from the SAME url with
`?raw=1` appended, which streams through the existing proxy untouched
(binary passthrough, Range requests work as today).

- Non-PDF/EPUB paths: zero behavior change.
- `?raw=1`: byte-identical to today's passthrough (this is also the
  "download" URL the reader chrome links to).
- HEAD requests and any request with an `Accept` that excludes `text/html`
  (e.g. fetch/XHR from the viewer itself) pass through raw.
- 404/5xx upstream behavior for raw is unchanged.

### Vendor assets (offline, license-gated)

`pdfjs-dist` (Apache-2.0) and `epubjs` (BSD-2-Clause) dist builds are
fetched ONCE at development time by a script into
`src/compendium/web/static/vendor/{pdfjs,epubjs}/`, with sha256 pins
recorded in a `vendor-pins.yaml` next to the script and verified on every
fetch. `licenses.yaml` gains vet lines with evidence quotes (pinned
versions, license file URLs + quoted license text), same pattern as the
Kanidm debs. No runtime download, ever; the wheel/pin test asserts the
pinned files exist in-tree.

### Reader chrome (shared by PDF and EPUB)

- Topbar: document title (from the bundle nav entry or filename), back link
  to the referring bundle page, download button (`?raw=1`), sidebar toggle.
- Sidebar: the bundle's file navigation (below), collapsible; on mobile it
  is an overlay drawer with a scrim, default closed; on desktop default
  open per setting.
- Theme: light / dark / system, default from server-side config
  (`ARCA_READER_THEME` env, values light|dark|system, default system),
  per-user override in localStorage. PDF.js gets dark via its viewer CSS
  variable overrides + a dark page background; epub.js gets a dark theme
  registered on the rendition.
- Bilingual: chrome strings EN/ES following the hub `lang` cookie/param
  convention used by the rest of the hub.

### Bundle navigation

Server-side: on reader render, the hub fetches the bundle root's
`index.html` from the kiwix upstream via the existing httpx client
(`/content/<book>/`), parses its anchors with `html.parser` (stdlib), and
builds a nav model: `{title, href, is_current}`. Anchors are resolved
relative to the index URL; entries pointing at the current document are
marked current. The parse result is cached in-process per book for the
process lifetime (content is immutable per boot; kiwix is localhost so a
miss is cheap). If the index is missing/unparseable, the reader renders
with no sidebar (graceful degradation, not an error page).

The index.html of a bundle already links every file of interest (EPUB,
chapter PDFs) — this works for Borden today and any future bundle whose
root index lists its files, with zero per-source code.

### Templates/assets

`src/compendium/web/templates/reader.html` (shared shell) +
`static/reader.js` + `static/reader.css`, following the hub's existing
static-concat pattern (inline single <style> block like content pages) and
token values from tokens.css. No new runtime dependencies; JS is
hand-rolled, no build step.

## Out of scope (recorded)

- In-document search UI beyond what PDF.js provides natively.
- Annotation/highlights sync (no accounts on the library surface).
- Other formats (djvu, mobi) — mobi links stay raw downloads.
- Kiwix-injected topbar on reader pages (reader has its own chrome).

## Verification

- Unit tests (offline, conftest kill-switch): interception decision table
  (path/query/accept/head), raw passthrough equality, settings resolution,
  nav parsing on Borden-like and OCW-like fixtures, current-marking, cache
  behavior, graceful no-index path.
- `just check` green.
- Live smoke on the preview VM: open a Borden chapter PDF → reader with
  sidebar listing EPUB + chapters; theme toggle persists; download button
  serves identical bytes to `?raw=1`.

## Status (2026-12-10, task 6 close-out)

Verified live on the preview VM (hub :8081), reprovisioned with this
branch's wheel; Playwright (headless Chromium) + curl against the Borden
book `borden_borden_tb_med_mgmt_chemical_casualties_en_2026-12`:

- Borden chapter PDF (`/content/<book>/I/Chem Ch 1.pdf`) serves the reader
  shell; sidebar lists the book's EPUB + 12 chapter PDFs; the open chapter
  is `aria-current` in the nav; pdf.js rendered 14 page canvases.
- Theme toggle light/dark/system applies (`data-theme` + computed colors)
  and persists across reload via `arca.reader.theme.v1` in localStorage.
- Download button bytes identical to the same URL with `?raw=1`
  (271,541 B, `%PDF-1.7`).
- The book's EPUB opens in the epub.js rendition (spread, 2 page views);
  dark theme applies inside the rendition iframe (`body` computed
  background rgb(20, 21, 25) = #141519).
- Non-PDF/EPUB path unchanged: the book's `A/index.html` serves the plain
  kiwix page with no reader chrome.
- `image/smoke-test.sh` (appliance smoke) fully green.

Live-smoke fix folded into the wave: the EPUB dark theme had been
registered in an object form epub.js 0.3.93's `registerRules` serializer
does not support (it emitted empty `body {}` rules — invisible to the
offline unit guards), so the rendition stayed white in dark mode.
Re-registered in the supported `[selector, [[prop, value, important]]]`
array form and pinned by a test guard.
