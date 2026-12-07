# Hub Chrome Unification + Mobile — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One shared, mobile-responsive header component across hub and injected content chrome; University card enablement follows the pack.

**Architecture:** `_topbar.html` becomes the single header component rendered by both `base.html` and the proxy injection payload; one shared token-driven header rule set replaces the per-surface CSS divergence; `<details>` collapses the nav below a breakpoint with zero new JS; the hub unit drops the hardcoded `--university-url` and a pack-installer marker gates it.

**Tech Stack:** FastAPI/Jinja2 hub, plain CSS, shell (unit/installer), pytest (+ existing CSS guard-test pattern), playwright screenshots for the VM parity check.

**Spec:** `docs/superpowers/specs/2026-12-07-hub-chrome-design.md`

## Global Constraints

- Design tokens additive-only; guard tests stay green. All new user-visible strings bilingual (existing STRINGS dict in app.py).
- No new JS for proxied content pages (CSS/details only). progress.js is the only injected JS and stays untouched.
- Library stays open: no login, no gating changes.
- Tests never touch the network; ruff ALWAYS scoped to `src tests`; conventional commits.
- The injection's existing behavior contract stands (top-bar injection into proxied pages; `topbar_toggle_url` semantics preserved).

## Review Focus

1. Injected chrome inside arbitrary ZIM HTML must not break ZIMs' own layout — the bar is a sibling at body start, not a wrapper; test asserts injection into a fixture page leaves the original body intact below the bar.
2. `<details>` toggle on touch devices: default open state behavior when JS-less — test asserts the toggle exists and the closed state hides nav at mobile widths (CSS-level assertion).
3. University card OFF on bare appliances (marker absent): card/nav absent, /learn/ 404 — test both directions.
4. Template drift regression: injection payload and base.html header must render from the same template — a structural test (same site-chrome markup) prevents re-divergence.
5. Bilingual toggle label (e.g. "Menu"/"Menú") in both renderers.

---

### Task 1: Unified header component + shared chrome CSS

**Files:**
- Modify: `src/compendium/web/templates/_topbar.html`, `base.html`, `app.py` (injection payload)
- Modify: `src/compendium/web/static/style.css`, `content.css`, `tokens.css` (breakpoint token only if needed)
- Test: `tests/test_web.py`, `tests/test_chrome.py` (new or extend the CSS guard tests' home)

**Interfaces:**
- Produces: `_topbar.html` is the single header template; injection renders it with the same context keys as base.html (only `active` and `toggle_url` differ per surface); header rule set consolidated into one block (in content.css, included by both surfaces — decide placement and document).
- [ ] Step 1: Failing tests — template-identity (injection payload contains the same `site-chrome` header markup as base.html's rendered header), header CSS single-source (parse both CSS files: header rules identical, no per-surface override left), bilingual toggle label present.
- [ ] Step 2: Run, verify fail.
- [ ] Step 3: Implement the unification (extract `_topbar.html`, route both renderers through it, consolidate CSS, delete divergent overrides).
- [ ] Step 4: Run full suite.
- [ ] Step 5: Commit — `refactor: unified hub/content header component`

### Task 2: Mobile-responsive nav (details toggle)

**Files:**
- Modify: `_topbar.html`, `content.css`/`tokens.css` (media query + breakpoint token), `app.py` STRINGS (menu label)
- Test: `tests/test_chrome.py`

- [ ] Step 1: Failing tests — `<details class="nav-toggle">` with a `<summary>` toggle label in both renderers (bilingual); CSS guard: media query below breakpoint collapses `.site-nav` and shows the toggle (assert rule existence + breakpoint token); keyboard/accessibility minimal (details/summary is native).
- [ ] Step 2: Run, verify fail.
- [ ] Step 3: Implement (details toggle + media query; ensure ZIM body content stays unwrapped below the bar — injection places the bar as first body child).
- [ ] Step 4: Run full suite.
- [ ] Step 5: Commit — `feat: mobile-responsive collapsible nav (CSS-only)`

### Task 3: Pack-driven University enablement

**Files:**
- Modify: `image/compendium-hub.service`, `image/university/install-university.sh`, `src/compendium/web/__main__.py` (flag handling stays), `tests/test_university.py` (installer test), `tests/test_web.py` (gating)
- Test: `tests/test_university.py`, `tests/test_web.py`

- [ ] Step 1: Failing tests — installer writes `/etc/arca/university-enabled` marker (grep-level shell test); hub unit does NOT hardcode `--university-url` (test_image_layout-style assertion); web gating: marker absent → no card/nav, /learn/ 404 (the web side is unit-level: app factory with university_url=None already hides it — assert the unit passes no flag by default).
- [ ] Step 2: Run, verify fail.
- [ ] Step 3: Implement (unit drops flag; installer writes marker; unit gains an ExecStartPre fragment or drop-in that adds the flag when the marker exists — keep minimal, document in runbook §16 one line).
- [ ] Step 4: Run full suite.
- [ ] Step 5: Commit — `feat: university card enablement follows the pack`

### Task 4: VM parity validation + screenshots

**Files:** `docs/superpowers/specs/2026-12-07-hub-chrome-design.md` (Status: implemented)
- [ ] Step 1: Re-provision the VM (`just vm-stop && just vm-up`), smoke.
- [ ] Step 2: Playwright screenshots at 1280px and 375px widths: hub home, /library, a /content/ article page (both surfaces, both widths, both languages if cheap). Save under `.superpowers/sdd/<this-plan>/` and eyeball 4 of them.
- [ ] Step 3: Assert visual parity: same header background, same nav, toggle present at 375px on both surfaces.
- [ ] Step 4: Full gate; commit — `chore: hub chrome VM validation`
