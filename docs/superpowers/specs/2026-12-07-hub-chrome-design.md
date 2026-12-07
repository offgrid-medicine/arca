# Hub Chrome Unification + Mobile — Design

Date: 2026-12-07
Status: draft (user-driven; autonomy mandate — proceed, owner reviews at check-in)
Parent: library spec + user-direction 2026-12-07 UX entry

## Intent and the why

Owner click-through (2026-12-07): the hub header and the top bar injected
into kiwix content pages are visually divergent (dark-blue hub chrome vs
light content chrome) while carrying the same menu items. They must be ONE
component, and the menu must be mobile responsive. Both surfaces are the
appliance's front door; a staff member moving between /library and a
Wikipedia article should never feel the room change.

## Goals

- One header component: `_topbar.html` is the single source of markup,
  rendered identically (same classes, same tokens) in `base.html` and in
  the proxy's injection payload.
- Mobile responsive: at narrow viewports the nav collapses to a toggle;
  works on hub pages and inside proxied content pages.
- CSS-first: the toggle uses a checkbox/details pattern — zero new JS for
  proxied content pages (JS is fragile inside arbitrary ZIM HTML).
- University card follows the pack (final-review follow-up): hub unit no
  longer hardcodes `--university-url`; enablement is a marker file the
  pack installer writes, so a bare appliance doesn't render a dead card.
- Bilingual + design-token discipline preserved (guard tests stay green).

## Non-goals

- Restyling ZIMs' own content (only the injected chrome).
- A framework/CSS build step — plain CSS, same toolchain as today.
- Perf overhaul of the injection (existing buffering cap stands).

## Design

1. **Component unification.** Audit `style.css` vs `content.css` header
   rules; collapse them into one shared header block (tokens only), remove
   per-surface overrides. `_topbar.html` emits `<header class="site-chrome
   …">…</header>` used by both renderers. Injection payload in app.py
   renders the same template (context differs only where forced: active
   item, toggle URL).
2. **Mobile chrome.** Below a `--breakpoint` (pick a token value, e.g.
   640px — builder's call within token scale): nav items collapse under a
   toggle (`<details class="nav-toggle">` — no JS, keyboard accessible).
   Hub pages and injected pages both get it because they share the
   component. Bilingual labels via existing STRINGS.
3. **Pack-driven University enablement.** `image/university/
   install-university.sh` writes `/etc/arca/university-enabled` (and a
   removal hook exists in the unit's ExecStop or a pack-removal script —
   v1: installer writes, nothing removes; document). Hub unit drops the
   hardcoded flag; `--university-url` is passed only when the marker
   exists (unit fragment or ExecStartPre-generated env). Unit tests assert
   enable/disable rendering; smoke university block unchanged (already
   skip-with-note).
4. **Testing.** Template-identity test (injection payload contains the
   same site-chrome markup as base.html's header), CSS guard tests
   extended (one header rule set across both files; media query present),
   mobile toggle present in both renderers, pack-marker gating test.
   VM: screenshot pass at desktop + phone widths on hub and a content
   page; visual parity check.

## Decided by the user

- One component; mobile responsive (2026-12-07).

## Builder's calls

- Breakpoint value within the token scale; `<details>` vs checkbox
  (prefer details: no form semantics, keyboard free).
- Marker-file enablement shape (unit fragment vs ExecStartPre).
- Screenshot evidence (playwright) for the parity check.

## Follow-ups

- Toast/ARIA polish pass on the chrome (when the owner asks).
- Rest of the deferred minors from the university wave ledger (packs.py
  wording, channel cleanup on lane removal) — separate sweep.
