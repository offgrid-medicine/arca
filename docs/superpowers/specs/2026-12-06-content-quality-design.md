# Content-Quality Wave: OCW Course Structure + Borden Re-source — Design

Date: 2026-12-06
Status: approved-pending-review (builder-checked; all five builder
questions settled by the controller, recorded below)
Parent: `2026-12-05-offline-medical-compendium-design.md` (library spec)

## Intent and the why

User click-through of the preview VM (2026-12-06) surfaced two
content-quality failures in shipped lanes:

1. **MIT OCW course ZIMs are unusable as courses.** The wave-2 lane
   extracts only PDFs from each course zip and lets the generic PDF
   indexer list them, producing flat pages of raw filename slugs
   (`MITHST_S14S12_lec01_1101`, stray `…_transcript` blobs). A learner
   cannot tell lecture 1 from lecture 21, what order to study in, or
   which transcript belongs to which lecture.
2. **The Borden Institute ZIM links off-site.** The wave-2 zimit scrape
   of medcoe.army.mil captured the Gatsby site's HTML (and, verified
   2026-12-06, the chapter PDFs themselves — `Laser Ch 1.pdf` serves
   200/3.3 MB from inside the ZIM), but the pages carry **absolute**
   `https://medcoe.army.mil/…` URLs for chapter PDFs, EPUB/MOBI buttons,
   and images, so an offline reader's clicks escape to the dead
   internet. Content present, signposts broken.

Both violate the appliance's core promise: everything reachable, offline,
in an order a human can follow.

## Goals

- Every OCW course ZIM (8 courses) opens on a structured course page:
  human lecture titles in course order, grouped by unit/section as the
  course itself organizes them, transcripts attached to their lecture,
  syllabus/course-info pages reachable, PDFs as the payload.
- Borden Institute content fully offline-usable: every book's chapters
  reachable through internally-linked pages, no external URLs required
  for any content, EPUBs included as whole-book downloads.
- A **link-audit guard** so this bug class cannot silently return: a
  build-time check (plus VM smoke step) that fails when our generated
  index pages contain absolute external `href`/`src` URLs.

## Non-goals

- Serving OCW/Borden *videos* in the hub (media-serving route is a
  recorded hub fast-follow; video ZIM lanes unchanged this wave).
- Re-scraping other zimit sources (WikEM, Hesperian ZIMs are
  kiwix-published and already internally linked; audit will confirm).
- Changing the per-source manifest-listing posture (W2-R7): OCW courses
  and Borden books stay hand-picked manifest entries with license
  evidence.

## Approaches considered

**OCW structure:**
1. **Parse the course zip's own site structure (chosen direction).**
   OCW zips carry the rendered course site (HTML pages with real titles,
   nav, syllabus). Build the course index from that; PDFs stay the
   payload. Exact parse target (page HTML vs embedded course JSON) is
   decided by a plan-time spike on a real zip — both are "use upstream's
   own metadata," which is the requirement.
2. Hand-curated titles in the manifest — rejected: 8 courses × dozens of
   lectures of manual data entry, rots on re-fetch.
3. Filename prettifying (strip hashes, title-case slugs) — rejected:
   cosmetics without order, grouping, or transcript association.

**Borden:**
1. **Bespoke re-source from the existing zimit ZIM (chosen; amended
   after builder check + live probe 2026-12-06).** The original plan
   ("download chapter PDFs + EPUBs from medcoe.army.mil") fails on
   contact: medcoe.army.mil is unreachable from the build host (two
   probes, 000/timeout) — the wave-2 ZIM came from download.kiwix.org,
   scraped by Kiwix's browser crawler, not by us. But the chapter PDFs
   and EPUBs are *inside that ZIM* (verified serving through the proxy,
   200/3.3 MB). So: the pinned zimit ZIM becomes a **build-host input**
   (already sha256-pinned in the manifest). A new lane reads its book
   pages (Gatsby pre-rendered HTML, already browser-rendered by Kiwix —
   builder Q1's enumeration concern dissolves), enumerates each book's
   chapter PDFs + EPUB from those pages, extracts the file bytes from
   the ZIM, and builds clean book-index ZIMs via the existing PDF-ZIM
   machinery. Zero new scraping, fully repeatable, honors the
   minimize-refetch rule. A book whose files are absent from the ZIM is
   skipped with a logged warning (best-effort live fetch may be added
   later if medcoe becomes reachable; not required).
2. Re-scrape with zimit + link-rewrite rules — rejected: fighting a
   JS-rendered site generator; the failure mode we just hit.
3. Patch the existing ZIM's HTML in place — rejected: ZIMs are
   immutable; rewriting means re-scraping anyway.

## Design

### OCW structured course pages

- New module (extends `ocw.py`): after PDF extraction, parse the course
  zip for structure into a `CourseStructure` record. Parse target
  **pinned by recon (2026-12-06, HST.S14 zip)**: per-resource
  `resources/*/data.json` files carry real titles, `parent_title`/
  `parent_type` section grouping, `file` paths, `file_type`, and
  `learning_resource_types`; the root `data.json` carries course title/
  description/instructors; `content_map.json` maps uids → resources.
  Ordering source (nav HTML vs title order) is the one remaining spike
  item, pinned against fixtures in the plan. Parser is defensive
  (missing structure degrades to today's flat index, never a failed
  build) and unit-tested against fixture JSON/HTML captured from the
  real zip (no network in tests).
- `zim.py` gains a structured-index render for the OCW lane (sections,
  ordered titled links, transcript sub-links); generic PDF sources keep
  the flat index.
- All 8 `ocw-zip` sources rebuild. ZIM names unchanged (updates stay
  compatible).

### Borden bespoke lane (re-source from the zimit ZIM)

- New `payload: borden-books` lane: reads the pinned zimit ZIM
  (build-host input; kept in `manifest.yaml` as a `payload: zim-input`
  entry that is *not* shipped), enumerates book pages, extracts each
  book's chapter PDFs + whole-book EPUB bytes from the ZIM, and builds
  one `borden_<slug>_en_<edition>.zim` per book through the PDF-ZIM
  machinery with a structured book index (Front Matter / chapters in
  order / Index; EPUB linked as whole-book download). Missing files →
  logged skip, never a silent empty book.
- Manifest: one entry per book is *derived* (the lane emits one ZIM per
  enumerated book); the license gate attaches to the lane's single
  input with per-book attribution quoted from each book's own page
  (public-domain US government work). The zimit ZIM stops shipping in
  the bundle (~6.1 GB freed toward the budget).
- Book set: whatever the ZIM's catalog pages enumerate (Textbooks of
  Military Medicine, specialty titles, etc.), within a lane byte cap
  sized at plan time; ES availability: Borden is EN-only (recorded, not
  blocking).

### Builder-check resolutions (controller calls, 2026-12-06)

- **Syllabus/course-info (Q2):** the OCW payload stays PDF-only, but
  HTML-only course pages (syllabus etc.) are re-rendered as clean ARCA
  pages (text/tables kept, links unwrapped — the `khan.py` pattern), so
  "syllabus reachable" holds without shipping upstream HTML/CSS/JS.
- **Transcripts (Q3):** transcript PDFs stay PDFs; `.vtt`/`.txt`
  transcripts are parsed to plain text and attached to their lecture
  entry (the `khan.py` VTT pattern). Transcript bytes count against the
  per-course cap.
- **ZIM garbage collection (Q4):** in scope. The update applier gains
  GC of ZIMs absent from the applied bundle (same atomic/rollback
  discipline), so deployed appliances actually shed the 6.1 GB zimit
  ZIM; fresh builds never see it. (Today's applier only adds/swaps —
  verified gap.)
- **Link-audit scope (Q5):** the build-time hard-fail covers *generated
  index/navigation pages only* (`_render_index`, `_render_pages_index`,
  the new OCW/Borden structured indexes). Rendered content pages are
  report-only: Khan pages already ship zero hyperlinks by design;
  StatPearls/MedlinePlus may lawfully carry upstream outbound links —
  listed in the audit report, never build-breaking.

### Link-audit guard

- Build-time check in the pipeline: for every ZIM we *generate*
  (PDF/HTML lanes), scan generated index pages for absolute external
  `href`/`src`; fail the build listing offenders. (Scraped third-party
  ZIMs are out of scope for the build check; the smoke step below
  samples them.)
- VM smoke addition: crawl a small sample of bundle pages through the
  hub proxy (seeded from each lane's index) and report external-URL
  links; starts as report-only for scraped ZIMs, hard-fail for
  generated ones.

### Testing

- Unit: OCW structure parser (fixtures), structured-index render,
  Borden landing-page enumerator (fixture HTML), link-audit checker.
- VM smoke: an OCW course page shows ordered titled lectures; a Borden
  book page's chapter links resolve 200 through the proxy; link-audit
  step passes.
- Network only in designated fetch steps; everything cached.

## Decided by the user

- Content-quality wave runs before the university pack (2026-12-06).
- Both problems confirmed as bugs to fix, not accepted limitations
  (2026-12-06).

## Builder's calls (open to correction)

- All five builder-check questions settled by the controller — see
  "Builder-check resolutions" above (syllabus re-render, transcript
  handling, ZIM GC in the update applier, link-audit scope, Borden
  enumeration from the ZIM).
- OCW ordering source (nav HTML vs title sort) pinned by fixture spike.
- Borden lane byte cap sized at plan time; EN-only accepted.
- The zimit Borden ZIM becomes a build-host input and stops shipping
  (its content is re-sourced, not lost).

## Follow-ups (recorded)

- Media-serving hub route (videos for OCW/Khan) — hub fast-follow.
- If the link-audit smoke crawl finds other scraped ZIMs leaking
  external links, each gets its own triage.
