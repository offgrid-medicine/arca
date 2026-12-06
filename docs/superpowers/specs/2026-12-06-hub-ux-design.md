# ARCA Hub UX — Search, Information Architecture & Reading Experience: Design

**Date:** 2026-12-06 · **Status:** awaiting user approval
**Parent spec:** `2026-12-06-arca-platform-design.md` (library pack surface)
**Evidence:** Playwright walkthrough of the wave-2 hub (2026-12-06): home, /schools, school detail, formulary, kiwix-serve catalog.

## Intent

The hub is the front door of the appliance, and today it is three
disconnected things: a tier-column link wall (wave 1), a schools layer
(wave 2) that nothing links to, and a stock kiwix-serve UI that content
links abandon the user in. This milestone makes ARCA feel like **one
fluid system**: search-first, role-guided, with reading that never
strands the user outside the product.

## Goals

- **Unified fulltext search** as the primary verb: one search box that
  queries kiwix-serve's cross-ZIM fulltext index (every ZIM we ship or
  build carries a fulltext index) plus the formulary database, presented
  in one results page in hub chrome.
- **New home page:** search box first; the four schools as the guided
  paths (with per-device progress); formulary and library-browse as
  tools; "continue where you left off".
- **Persistent navigation:** Search / Schools / Library / Formulary, on
  every hub page and every reading page (see kiwix wrap below).
- **Library browse page:** all sources as cards faceted by content type
  (encyclopedia / textbook / guideline / course / talks / reference) and
  language; L0–L4 tiers demoted to filter tags.
- **Language as a layer, not a duplicate:** the EN/ES toggle filters
  default views; single-language sources are badged, not repeated per
  column; "show all languages" is one click.
- **Anonymous per-device progress** (user decision 2026-12-06): school
  module checkboxes + resume state in `localStorage` — no accounts, no
  server state, works offline. Competency checklists stay printable;
  digital supervisor sign-off waits for the identity pack.
- **Reading inside hub chrome** (user decision 2026-12-06): kiwix content
  served under the hub with a slim persistent header (logo, nav, search,
  language) so the user is never stranded.
- **One design system across apps** (user decision 2026-12-06): a single
  design-token stylesheet (color palette, type scale, spacing, component
  primitives) drives every hub page AND is injected — as a conservative,
  additive layer — into proxied kiwix reading pages, so typography,
  palette, and chrome feel like one product everywhere. The token file
  is the foundation future packs (university, EMR) reuse.

## Non-goals

- Accounts, identity, sign-off records (identity pack, per platform
  sequencing; the library stays open — no login wall anywhere).
- Media serving (Khan/OCW videos stay store-now-serve-later; the hub IA
  must not promise playback).
- Deep re-theming of kiwix's JS-heavy internal chrome (viewer UI,
  search overlays) or forking kiwix; unification happens through the
  proxy-injected design-token stylesheet and our own pages. ZIM article
  content styles are additive-overridden, never stripped — readability
  wins over brand purity on odd layouts.
- The university LMS (Kolibri) — schools remain content paths this
  milestone; progress is device-local, not a gradebook.

## Anti-goals

- No JS framework / build step: server-rendered FastAPI + Jinja +
  vanilla JS + one CSS file, Pi-class performance, zero CDN references
  (offline rule).
- No search feature that silently degrades: if kiwix-serve is down, the
  search page says so plainly and still serves formulary results.

## Approaches considered

**Home IA** (user picked A, 2026-12-06):
- **A. Search-first + schools (chosen):** search box, four school cards,
  tools row. Tiers become filter metadata.
- B. Refine tier columns + add search: keeps two competing schemes.
- C. Search-only minimal: hides the guided paths from first-time users.

**Personal features** (user picked A, 2026-12-06):
- **A. Anonymous localStorage progress (chosen).** Zero identity infra;
  ships now; accounts arrive with the identity pack.
- B. Pull identity forward: large scope growth.
- C. No personalization: misses the "fluid system" goal.

**Kiwix seam** (user picked A, 2026-12-06):
- **A. Wrap kiwix in hub chrome (chosen).** Mechanism RESOLVED by spike
  (2026-12-06, evidence in `.superpowers/sdd/2026-12-06-sources-wave3/hub-ux-kiwix-spike.md`):
  FastAPI reverse proxy at hub `/content/` with a slim top-bar injected
  into `text/html` responses. Live-verified: article asset refs are
  relative (proxy mount-point-agnostic), `<body>` present for injection,
  cross-book search works via repeated `content` params on
  `/search?pattern=…`, per-book `/suggest` JSON for autocomplete. Iframe
  wrapper remains the documented fallback if injection breaks on a major
  ZIM during implementation (record the call in the ledger).
- B. Leave kiwix stock: rejected — the seam is the main "not a system"
  complaint.

**Unified search plumbing (builder's calls, 2026-12-06):** the hub's
`/search` page runs two queries server-side: (a) **formulary SQLite FTS5**
— the spec originally assumed this existed; it does not (today is a
`LIKE` over drug names). This milestone adds an FTS5 index over drug
names (EN+ES) **and DailyMed label-section text** to the pipeline's db
build — "what treats X" becomes answerable offline. (b) kiwix-serve's
cross-ZIM search — endpoint pinned by spike: `/search?pattern=<q>` with
one repeated `content=<book>` param per loaded book (no `content` =
"Invalid request"; `q=` is not accepted by this kiwix-serve version);
autocomplete via per-book `/suggest?content=<book>&term=<prefix>` JSON.
Results render in one hub page: formulary hits first
(structured, bilingual), then library hits grouped by source with
language badges. No separate library index is built — kiwix already
indexes every ZIM.

**Catalog metadata (builder's calls, 2026-12-06):** facets need data the
appliance doesn't ship today, so: (a) the manifest gains an optional
`content_type` key per source (allowlisted values: encyclopedia,
textbook, guideline, course, talks, reference, formulary; default
`reference`), gate-controlled like every other key — no name-pattern
heuristics; (b) `zims.json` becomes schema v3: each entry gains `type`
and `kind`, and media collections (kind: media — already recorded in the
bundle manifest) are included so `/library` can render "playback coming"
cards on real appliances.

**Reading-path enforcement (builder's call, 2026-12-06):** kiwix-serve
binds to localhost; the hub's `/content/` proxy is the only reading path
(port 8080 stays on loopback for debugging). Image units, VM port
forwards, smoke tests, and layout tests change accordingly — this is
what makes "never stranded outside the product" enforceable.

## Design

### Information architecture

- `/` — search box (autofocus, `/suggest`-backed autocomplete),
  "Continue where you left off" (only when progress exists), four school
  cards (name, one-line purpose, per-device progress %), tools row
  (Formulary, Browse library), footer (bundle version, update status).
- `/search?q=` — unified results (formulary + library), language-aware,
  each library hit linking into the wrapped reading view.
- `/schools`, `/schools/<id>` — kept, restyled; each module gains a
  "done" checkbox (localStorage) and each school a progress bar; module
  resource links open in the wrapped reading view.
- `/library` — new browse page: cards for every ZIM + formulary +
  media-staged collections (badged "playback coming"), faceted by type
  and language; tier shown as a tag.
- `/formulary`, `/drug/<id>` — kept; visual alignment only.
- `/content/<zim>/…` — wrapped reading view (proxy mechanism per spike).
- Old tier-column home retired; `zims.json` gains a `type` field per
  source (derived from the manifest, defaulting sanely) to drive facets.

### Language behavior

One `lang` state (query param + cookie, as today). Library and search
default to the current language + bilingual sources; a persistent
"include other language" toggle widens. Badges replace "(Spanish only)"
prose.

### Progress (anonymous)

`localStorage["arca.progress.v1"] = {school_id: {module_index: true}}`;
school cards render % complete; "continue" links to the first incomplete
module. Pure client-side; a `no-JS` fallback hides checkboxes (content
fully usable). Nothing is sent to the server.

### Visual system (amended 2026-12-06, user directive: unify styles across apps)

One **design-token layer** (CSS custom properties: palette, type scale,
spacing, radii, elevation) is the single source of truth. Three consumers:

1. `style.css` — hub pages, rebuilt on the tokens: cards, badges, nav,
   forms; system font stack; WCAG-AA contrast; 44px touch targets;
   responsive at 1280/800/480px; `@media print` (nav/footer/controls
   hidden; checklists and drug pages print clean).
2. `content.css` — a small additive stylesheet injected into proxied
   kiwix `text/html` responses (same mechanism as the top bar):
   token-driven typography (font stack, line-height, heading scale),
   link colors, and the top-bar styles. Conservative by design: element
   selectors and inherited properties only — no layout overrides, no
   `!important` wars with ZIM-internal stylesheets; a page whose own
   styles conflict keeps its own layout and gains only our type/colors
   where it doesn't.
3. Future packs — the token file is the shared foundation (documented
   for the university/EMR packs; not built for them now).

Both languages get identical layouts (Spanish strings run longer — test
at 1280px and 800px). Zero external URLs in any stylesheet (static guard
test).

## Constraints (carried, binding)

- Offline rule: zero external requests from any hub page (fonts, icons,
  CDN — all local or inline SVG).
- Bilingual parity: every new string lands in both languages in the same
  change (existing `es`/`en` template pattern).
- No network in tests (socket kill-switch); kiwix proxy/search tested
  against recorded fixtures + a stub upstream.
- ruff scoped to `src tests`; conventional commits; uv.
- The hub must stay bootable with an empty/partial library (bare
  appliance) — search and library pages degrade with plain-language
  empty states, never 500.

## Left to the builder

- Proxy-vs-iframe spike outcome (with evidence in the ledger).
- Exact kiwix search endpoint/params and result parsing (spike-verified).
- Card visual design, icon set (inline SVG), CSS organization.
- Whether `/suggest` autocomplete ships this wave or is cut if the spike
  shows it can't be proxied cleanly (record the call).
