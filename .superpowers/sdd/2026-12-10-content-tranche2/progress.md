# Content tranche 2 — SDD wave ledger (drafting phase)

- Wave: content-expansion tranche 2 (gaps tranche 1 left/deferred + ES
  science depth + L0 civil defense).
- Branch: `content-tranche2` (worktree `.worktrees/content-t2`, fresh off
  `origin/main @ 3020f00`).
- Spec (for controller/owner review):
  `docs/superpowers/specs/2026-12-10-content-tranche2-design.md` (DRAFT).
- Plan: `docs/superpowers/plans/2026-12-10-content-tranche2.md`.
- This ledger records the drafting phase only; execution appends per-task
  entries below.

## Wave summary

15 proposed sources in 6 groups: (A) iris/PAHO batch completion —
IPC-outbreak toolkit (tranche-1 spec item that never shipped), PAHO ES
admin curation (tranche-1 plan-deferred), WASH FIT 2e, Hospital Safety
Index, quality-immunization guide, Laboratory Biosafety Manual 4e [NEW];
(B) FEMA per-file completion (IS-800.d / IS-3 / IS-360 / PDS — no
complete-course zips exist, so per-file student-manual PDFs through the
generic pdf lane); (C) Ready.gov/listo.gov L0 household guides; (D) NIH
Biosafety Monograph 2015 (94,210,958 B, owner-gated); (E) LibreTexts
Español audited lane + *Microbiología ("Sin límites")* (new module
`src/compendium/libretexts.py`, per-page license audit); (F) Sphere
resources subset → on-demand pack `humanitarian-standards` (new module
`src/compendium/sphere.py`, per-item license filter).

Core-vs-pack: everything core except the Sphere harvest (aggregate
growth, humanitarian-ops density → pack). Estimated core addition
~0.5–0.8 GB on a validated 33.6 GiB bundle → ~34 GiB, ~29 GiB headroom.

## Rulings (drafting phase)

- **T2-R1 (tranche-1 spec/manifest gap):** the WHO/PAHO IPC-outbreak
  framework & toolkit (2021) is in the tranche-1 spec's table but was
  never planned or shipped (manifest tranche-1 Task 2 carries only
  managing-epidemics, EMT, quality EN+ES, CHW EN+ES). Recorded as a
  gap-closure in this wave (spec row 1), not a new idea.
- **T2-R2 (NIH Monograph default):** the parked 94 MB substitution
  (manifest header + runbook §17 "open owner question") defaults to
  **include-if-license-clean** per the license gate — NIH federal work →
  §105 PD, front-matter third-party check + Wayback pin at fetch. Owner
  veto stands; Task 3 checks the ledger for the ruling before starting.
- **T2-R3 (LibreTexts admission):** a book is admitted only if EVERY
  exported page's license footer resolves to an allowlisted license;
  mixed/unresolvable → loud rejection, no staging, no ZIM (license
  filter before consumers inside the lane, Khan W3-R4 posture applied to
  page-level metadata). The research's search-index footer evidence
  (CC BY-SA 4.0 on the ES microbiology shelf) is a lead, never the gate.
- **T2-R4 (FEMA completion path):** courses without complete-course zips
  ship per-file PDFs through the generic pdf lane, URLs only from live
  materials pages (tranche-1 "never guess zip URLs" discipline extended
  to per-file hrefs). Codes with no downloadable files drop with a
  ledger note (IS-230.e/241.b/288/362 precedent).
- **T2-R5 (no LibreTexts EN):** EN micro/immuno depth is already bundled
  (OpenStax Microbiology, HST.176, HST.035); the audit budget buys ES gap
  closure only (spec B5).
- **T2-R6 (LBM4 is [NEW]):** WHO Laboratory Biosafety Manual 4e was not
  in the research survey; it enters as an explicitly newly proposed
  source with a first-hand per-title license verification requirement
  (dc.rights + copyright page at probe; drop if not CC BY-NC-SA 3.0 IGO)
  — the tranche-1 OpenStax ES disproof lesson applied.
- **T2-R7 (Sphere stays a pack):** CC BY 4.0 subset only, per-item
  filter, ~20 items / ~150 MB cap; CC BY-NC-ND items default-drop;
  Handbook itself remains excluded (ARR, permission letter with owner as
  sender). Pack output never enters core `zims.json`.
- **T2-R8 (AHRQ stays out):** still gated on the owner's US-only PD
  ruling (tranche-1 controller call 1); re-flagged as spec Q2, not
  re-litigated.

## Open questions handed to the controller/owner

Q1 NIH Biosafety Monograph include? (recommendation: include-if-license-clean)
Q2 AHRQ US-only public domain / international circulation?
Q3 Permission letters batch — owner sends (Hesperian pending + Sphere, MSH, MAF, GHM)?
Q4 LibreTexts per-page audit risk appetite (10× OCW W2-R7 surface)?
Q5 ES MT-with-label textbooks — still an owner decision, unaffected by this wave?

## Execution log

### Task 1 — iris/PAHO batch completion (spec rows 1-6) — 2026-12-10 — DONE

Live probe 2026-12-10 via the DSpace REST chain (pid/find → item → bundles →
bitstreams) on iris.who.int / iris.paho.org; every URL a bitstream UUID
resolved that day, full-byte fetched, sha256-pinned. Per-title gate: iris
dc.rights AND fetched-PDF copyright page must both carry CC BY-NC-SA 3.0 IGO.

ADMITTED (16 PDFs, 67,506,672 B total; rows 1–6 estimate was ~80 MB — inside):

- Row 1 (gap closure, T2-R1): who-ipc-outbreak-toolkit EN (2021 national
  level, 10665/345251, 779,557 B) + -es (iris 10665/384371 ES translation,
  2,235,083 B). Both dc.rights + copyright page CC. Wayback pin EN only
  (20251207234118, byte-identical).
- Row 2 (B1 curation, 8 ES-native titles, grouped paho-es-admin):
  redes-integradas-marco-2025 (10665.2/69016, 1,668,453 B — health-services
  mgmt); evaluacion-sistemas-informacion-salud-2022 (10665.2/55941,
  1,532,671 B — mgmt/info systems); estrategia-nacional-inmunizacion-2023
  (10665.2/58584, 351,593 B); plan-despliegue-vacunacion-covid19-2021
  (10665.2/53345, 20,157,180 B; Wayback 20261013013929 byte-identical);
  plan-accion-inmunizacion-2030-2025 (10665.2/67808, 5,601,173 B);
  brotes-patogenos-establecimientos-2026 (10665.2/72286, 1,980,008 B);
  alerta-respuesta-temprana-dengue-2021 (10665.2/53961, 7,852,443 B; Wayback
  20261012201351 byte-identical); vigilancia-eventos-comunidad-2026
  (10665.2/71960, 8,859,047 B). All dc.rights + copyright page CC.
- Row 3: who-wash-fit-2e EN (2e 2022, 10665/353411, 5,810,085 B; Wayback
  20251104054642 byte-identical) + -es (10665/368026, 4,563,540 B).
- Row 5: who-quality-immunization-2022 EN (10665/354403, 486,484 B) + -es
  (10665/365327, 633,544 B).
- Row 6 [NEW, T2-R6 first-hand gate PASSED]: who-laboratory-biosafety-
  manual-4e EN (10665/337956, 3,142,655 B; dc.rights "CC BY-NC-SA 3.0 IGO" +
  copyright page CC — both agree) + -es (10665/365600, 1,853,156 B; Wayback
  20260925013604 byte-identical). NOTE: the EN Wayback capture that exists
  (20251106193410) is NOT byte-identical — iris re-served the PDF after
  capture — so it is documented, not pinned.

DROPPED / REJECTED at probe (never assumed):

- Row 4 who-hospital-safety-index — DROPPED. Current edition (guide for
  evaluators 2e + evaluation forms, WHO/PAHO 2015, iris 10665/258966): both
  PDFs print "All rights reserved…" on their copyright pages; item has no
  dc.rights (LICENSE bundle: "Some rights reserved for titles under CC
  BY-NC-SA 3.0 IGO licence. OTHERWISE, ALL RIGHTS RESERVED."); no newer
  edition on iris. ES check moot. Recorded in the manifest section header
  (tranche-1 OpenStax-ES precedent) + asserted by test.
- Row-2 ARR candidates (fetched copyright pages all "Todos los derechos
  reservados", no dc.rights): Hospitales en redes integradas (2018),
  Inmunización materna y neonatal field guide (2017), Curso de gerencia PAI
  (2006), MOPECE Módulos 4+5 (2017 — ideal surveillance texts but ARR),
  Detección temprana y respuesta (2015). Documented in the section header.

ES disposition: all four per-title ES checks RESOLVED on iris.who.int (2023
Spanish translations of IPC toolkit / WASH FIT 2e / LBM4; 2022 for the
immunization guide) — zero EN-only rows among admitted titles; zero MT.

Verification: 8 new tests in tests/test_manifest.py (presence/gating, probe
provenance, verbatim evidence + pins, Wayback-pin-or-documented-absence per
entry, IPC gap closure, LBM4 first-hand + stale-capture record, PAHO curation
size/quotes, HSI drop record). Suite: 1048 passed; 3 failures pre-exist on
base a31547f (test_identity_install pinned-debs, 2 pipeline zims-json tests)
— unrelated to this task, reported not fixed. Ruff (scoped src tests) clean.

### Task 2 — FEMA per-file completion (spec rows 7-10) — 2026-12-10 — DONE

Review-nit fold-in first: the task-1 prose total is corrected from 67,513,572
to **67,506,672 B** in the manifest.yaml section header and this ledger
(reviewer nit; the per-entry byte counts and pins were already right).

Live probe 2026-12-10 via the courseMaterials.aspx?code=<CODE> traversal on
training.fema.gov (the server-rendered ShowFiles listing; probe machine
verified against IS-100.c / IS-241.b / IS-288, which reproduce the tranche-1
findings exactly). The 113-course live catalog (crslist.aspx) was swept for
extras per the plan's ≤4 allowance. Every admitted file was full-byte
fetched, sha256-pinned, %PDF/PK-magic checked, and its front matter text-
extracted (zero third-party credit lines anywhere). Wayback: CDX + the
availability API show **zero captures of any _course-files URL**, so no
byte-identical `id_` replay exists — documented absence per entry (no pins).

**SPEC ROWS 7-9 ALL RESOLVE EMPTY — DROPPED, never forced** (tranche-1
IS-230.e/241.b/288/362 precedent; the tranche-1 recon had already flagged
these four codes as listing no course-files):

- Row 7 IS-800.d (NRF): materials page lists NO files; overview carries an
  "IS-800.d Online Course is Temporarily Unavailable" banner pointing at the
  NRF document on fema.gov; delivery is FEMA-SID-sign-in-gated. Drop record
  in the manifest section header. (NRF document itself is a fema.gov
  framework item, not a course file — out of this lane's provenance rule;
  recorded here as a possible L0/framework follow-up for task 4's owner.)
- Row 8 IS-3 (radiological): RETIRED — overview 302-redirects to
  cdp.dhs.gov/training/course/AWR-923-W; materials page empty. Dropped.
- Row 9 IS-360 (mass-casualty prep): no course-files; content only via
  emilms.fema.gov/is_0360 behind sign-in. Dropped.

**ROW 10 (PDS series):** current-edition PDS course pages probed (IS-120.c,
IS-230.e, IS-235.c, IS-240.c, IS-242.c, IS-244.b, IS-288.a, IS-393.b) — all
empty except IS-288.a, whose single course-materials PDF ships per-file
(tranche-1 dropped legacy IS-288 only for not being a complete-course zip;
this task's per-file lane is exactly the mechanism that un-drops it, now at
its current edition). Zombie folders of retired codes whose overviews say
"Course cannot be found. This course may be retired." (is-279, is-809/810/
813, legacy is-288) excluded; low-value single training-aid PDFs (IS-274
Flood County USA, IS-995 ICS reference guide) passed over.

ADMITTED (6 entries, 67,036,488 B total; rows 7-10 estimate was ~30 MB for
the spec'd four courses — the shipped composition differs because rows 7-9
resolved empty; recorded, not forced; total is within the same magnitude and
the tranche budget):

- fema-is-288a-en (ROW 10, PDS): is0288a_course-materials_07062021.pdf,
  792,139 B, payload pdf. EN only (no Español section on the page).
- fema-is-703b-en (EXTRA 1): IS-703b_Complete.zip, 43,327,923 B, payload
  fema-is (complete-course zip; 8 PDFs inside: SM/IG/POI + 5 handouts).
  NIMS resource-management canon next to tranche-1's IS-700.b. EN only.
- fema-is-75-en (EXTRA 2): All Files Zipped.zip, 10,786,042 B, payload
  fema-is (SM+IG+visuals PDF + source pptx). DSCA playbook, admin school.
  EN only. (Upstream filename carries spaces; staged/pinned name keeps the
  percent-encoded form the pipeline derives: "All%20Files%20Zipped.zip".)
- fema-is-505-en (EXTRA 3): IS0505 SM.pdf (Student Manual subdir), 2,036,813
  B, payload pdf. IG/POI/pptx visuals not student payload, not staged.
  EN only.
- fema-is-909-en + fema-is-909-es (EXTRA 4, the L0 community-preparedness
  layer): the course's three-PDF downloadable set, official SPANISH editions
  hosted on the same materials page and fetched HTTP 200 — ES ships as its
  own entry, never silently EN-only. 5,064,487 B EN + 5,029,084 B ES,
  payload pdf each.

Verification: 9 new tests in tests/test_manifest.py (presence/gating,
probe-recorded _course-files hrefs, verbatim §105/NDEMU/third-party/provenance
evidence + pin-per-file, explicit ES disposition, documented Wayback absence,
rows 7-9 drop records with evidence, PDS-row-only-288a, extras cap ≤4 +
zombie-folder exclusion) + tests/test_fema.py extended with the two new
fema-is zips (flows through the tranche-1 lane tests). Suite: 1056 passed, 3
failures pre-exist on base (test_identity_install pinned-debs, 2 pipeline
zimwriterfs — this worktree lacks data/tools), unrelated, reported not
fixed. Ruff (scoped src tests) clean.

### Task 3 — NIH Biosafety Monograph (spec row 12) — 2026-12-10 — DONE (ADMITTED)

Owner gate Q1 ruling checked first: NO veto on record in this ledger; the
task proceeded under the spec's recorded default (ruling T2-R2):
include-if-license-clean. Ruling recorded here either way, per the plan.

Live probe 2026-12-10 — the tranche-1 "ors.od.nih.gov is dead" finding was
STALE: the NIH Division of Safety's SharePoint now serves the official path
again (Last-Modified 2026-09-28).

- Serving source: the OFFICIAL URL
  https://ors.od.nih.gov/sr/ds/Documents/biosafety-monograph.pdf — HTTP 200,
  application/pdf, Content-Length 94210958, exactly the byte count recorded
  from the 2026-12-07 fetch. Plan's resolution order (Wayback id_ capture of
  the official path first) was executed and found ZERO captures: CDX exact-
  URL query, availability API, and a direct id_ redirect probe all return
  empty/404 across http/https × bare/www host variants (plus the legacy
  /sr/dohs/ path and two filename variants). No byte-identical replay exists
  → no pin carried, documented absence per the Task-2 FEMA discipline (the
  preservation rule's license-gate-applies-to-content-not-transport clause
  was moot: the live transport IS the official origin).
- Full-byte fetch 2026-12-10: %PDF-1.4 magic, 94210958 bytes,
  sha256 5e325bd732d99c83d5fb0b8469f6fc1a2b4c3efd9a18dbd131227dd25095722f
  (pinned in the manifest entry).
- License gate (include-if-license-clean, live verification): PASS with a
  documented census. Front matter (pp. i–xii, title page through preface):
  pure NIH/DHHS/USPHS authorship ("Safety by Design: 2015 Biosafety
  Monograph", NIH Office of Research Services / Division of Occupational
  Health and Safety), zero third-party credits. Full-document text
  extraction found exactly three inline third-party credits, recorded
  verbatim in the entry's license_note: (1) p. 89 "Permission granted to
  reprint a portion of: Hughes & Cruise (2007) ... Anthology of Biosafety X
  ... ABSA" — a printed permission grant; (2) p. 172 "Courtesy of Welter
  and Clinton, 2011" — one facility figure; (3) Appendix B (p. 194) two
  bibliographic citations with publisher copyright lines (Cold Spring Harbor
  Laboratory 1973; ASM Press 2001) — citations, not reproductions.
  Aggregate ~2 pages + 1 figure of a 219-page federal work — inside de
  minimis; admitted per the spec's "any hit is documented in the license_note"
  option (same "unless otherwise indicated" posture as the FEMA entries).
  NOT dropped (the drop condition — third-party ARR material beyond de
  minimis — was not met).
- ES disposition: spec row 12's "none known" confirmed — no official Spanish
  edition exists; EN only, recorded (never silently EN-only).
- The tranche-1 manifest header comment parking the owner question carries a
  RESOLVED 2026-12-10 pointer to this entry.

Verification: 7 new tests in tests/test_manifest.py (presence/gating,
official-URL re-resolution + id_-replay rule, §105 + usa.gov verbatim
evidence + front-matter check + third-party census quotes, byte count within
±5% of 94210958, single 64-hex sha256 pin, documented Wayback absence, Q1
ruling recorded). Suite: 1063 passed, 3 failed — the same pre-existing
environmental failures reported at tasks 1–2 (test_identity_install pinned
debs, 2 test_pipeline zimwriterfs — this worktree lacks data/tools),
unrelated to this task, reported not fixed. Ruff (scoped src tests) clean.

Budget: 94210958 B — the row-12 estimate was ~90 MB; exact match, no
STOP-and-report trigger.

### Task 4 — Ready.gov/listo.gov L0 civil-defense layer (spec row 11) — 2026-12-10 — DONE

PROBE CONSTRAINT (recorded in full, manifest Task-4 header): www.ready.gov,
www.fema.gov and listo.gov HARD-BLOCK this network's egress — Akamai edge 403
"Access Denied" (errors.edgesuite.net) on every host/UA/http-https variant,
so the preview VM's shared NAT cannot reach them either and no live
byte-compare is possible from this network. Probe method (never-invent
intact, tranche-1 CDC Wayback discipline inverted): official item pages read
as same-week archived captures (2026-10..2026-12, timestamps per entry);
every PDF href full-byte fetched as a timestamp-pinned `id_` RAW-BYTES
replay (%PDF-magic verified, sha256-pinned 2026-12-10). Entries carry the
OFFICIAL URL FIRST + the id_ pin SECOND (pipeline falls back to the pin; a
future unblocked fetch self-heals to the origin). usa.gov/government-
copyright fetched LIVE (reachable) for the §105 verbatim evidence.

listo.gov ruling: 301/302-redirects to www.ready.gov/es (capture
20261204214507) — ready.gov/es IS the official ES lane; probed there.

ES verification was CONTENT-level (OpenStax-ES lesson): two ES-PAGE-linked
files extracted as ENGLISH and REPLACED — 2020-03/ready_emergency-supply-
kit-checklist.pdf (116466 B) and 2021-01/ready_financial-emergency_info-
sheet.pdf (326228 B); genuine _spanish files used instead. Every shipped ES
file's Spanish content verified by pdftotext 2026-12-10. Third-party scan:
full-text extraction of all shipped files, zero third-party credit lines.

ADMITTED (5 entries, 28 files, 19,220,845 B total — within B3 ~20 MB cap):

- ready-gov-household-en (4 files, 5825410 B): Are You Ready? in-depth guide
  (2021-11, 4233522 B), supply-kit checklist (2024-05, 242977 B), family
  communication plan fillable card (2025-06, 640035 B), safeguard critical
  documents (2020-03, 708876 B).
- ready-gov-household-es (4 files, 5119230 B): ¿Está listo? (2021-11,
  4255969 B), kit checklist ES (2021-03, 381864 B), family comms fillable
  form ES (2025-06, 185607 B), 12-maneras postcard ES (2020-11, 295790 B).
- ready-gov-hazards-en (10 files, 3856389 B): 2024 earthquake/flood/
  hurricane/wildfire/tornado/winter-storm/extreme-heat/power-outage/tsunami/
  volcano sheets. Flood note: the /be-informed 2024-11 flood href is STALE
  (its capture records a live 404); the current sheet per the /floods item
  page is 2025-01/fema_flood-hazard-info-sheet.pdf (352615 B).
- ready-gov-hazards-es (9 files, 2961202 B): ES counterparts — 2024-07/08
  sheets for earthquake/wildfire/tsunami/volcano/extreme-heat/power-outage/
  winter-storm from the es/* item pages + 2021-08 hurricane/tornadoes ES
  editions from es/publicaciones.
- fema-nrf (1 file, 1458614 B): National Response Framework FOURTH Edition
  (2019). LEDGER-FLAGGED CANDIDATE ADMITTED: the IS-800.d overview (fetched
  LIVE 2026-12-10 from training.fema.gov, which is not Akamai-blocked) links
  fema.gov/emergency-managers/national-preparedness/frameworks/response,
  whose capture 20261128071256 carries the NRF PDF href — the entry resolves
  the task-2 IS-800.d drop pointer; §105 clean; fits the L0-through-L4
  framework intent; recorded as ADMITTED in the manifest header.

DROPS (all recorded in the manifest Task-4 header):
- B3 budget: five EN 2024-03 sheets (thunderstorm, landslide, cyberattack,
  avalanche, novel-pandemic; all fetched + verified) with three fetched ES
  2021-08 counterparts; EN 12-ways postcard (ES ships); pet-owners pair
  (EN probed on /plan, ES on es/publicaciones); 2020-11 ES family-comms plan
  (superseded by the 2025-06 fillable ES form); EFFAK EN + know-your-alerts
  EN/ES (alerts content already inside Are You Ready?).
- Upstream-absent ES: NO ES flood hazard sheet exists (es/inundaciones links
  only a flood-insurance doc) — flood is EN-only, recorded; NRF has no ES
  edition on fema.gov — EN-only, recorded.

Verification: 8 new tests in tests/test_manifest.py (presence/gating,
official-URL-first + id_-replay-second pairing with replay==official-origin,
verbatim usa.gov §105 evidence + third-party caveat + per-file check result,
ES disposition explicit incl. content-level ES verification, same-week
capture freshness, 28-file/19,220,845-byte B3 budget record, NRF IS-800.d
pointer resolution, drop records incl. listo.gov redirect + EN-content
disproofs). Suite: 1071 passed, 3 failed — the same pre-existing
environmental failures reported at tasks 1-3 (test_identity_install pinned
debs, 2 test_pipeline zimwriterfs — this worktree lacks data/tools),
unrelated to this task, reported not fixed. Ruff (scoped src tests) clean.

### Task 5 — LibreTexts Español audited lane (spec rows 13-14) — 2026-12-11 — DONE (LANE SHIPPED; FIRST BOOK REJECTED AT PROBE)

The wave's main new code landed: `src/compendium/libretexts.py` (payload
`libretexts-book`), pipeline dispatch, 26 new tests. The live probe then ran
the lane against the spec's first book — and the audit did its job: the book
was REJECTED. Rulings and evidence below.

LIVE EXPORT MECHANISM (designated probe step, 2026-12-10/11, all live):
- The site's "Download Full Book (PDF)" toolbar button posts the coverpage
  URL to the export job API `https://downloads.libretexts.org/api/v1/job`;
  polling `GET /api/v1/job/<id>` finishes in ~7 min for a ~800-page book and
  returns a STABLE per-book bookID (`espanol-59862` — identical across two
  independently created jobs); `GET /api/v1/download/<bookID>/pdf` serves the
  whole-book PDF (49,064,204 bytes, 1807 pages, %PDF magic). Re-download was
  BYTE-IDENTICAL (sha256 234928c4d56a706bb5f4705d19cf347be91b0569756e08d70e20ae1a77559cd2),
  so the per-file pin is stable while the server artifact cache holds.
- Per-page license footers are real and extractable: every MindTouch page
  HTML carries a `div.autoattribution` footer ("... is shared under a
  <a href="creativecommons.org/licenses/by-sa/4.0">CC BY-SA 4.0</a> license
  and was authored, remixed, and/or curated by ..."). The page set enumerates
  breadth-first over the coverpage subtree from page HTML alone (each page
  links its children; no API token needed — the legacy @api/deki endpoints
  403 without a developer token, probed and abandoned).
- Wayback: ZERO captures of the export download URL (CDX + availability API
  2026-12-10) — documented absence, no pin (Task-2/3 discipline).

AUDIT DESIGN (ruling T2-R3, the license filter before consumers at page
granularity): stage the BFS page set under `staging/<source>/pages/` (URL-hash
cache, resumable, `pages.jsonl` index); `audit_book_license(export_pages)`
censuses every page's footer and raises `LibreTextsLicenseError` naming each
offending page unless EVERY page resolves to the spec's admission set
(cc-by-4.0 / cc-by-sa-4.0 / cc-by-nc-sa-4.0 — NOT the licenses.yaml
verbatim-only ND keys). Only after the audit passes does the lane fetch the
PDF export (sha256-pinned per staged filename) and build ONE PDF ZIM via the
existing record shape; the census is stamped into the ZIM attribution.
`--skip-fetch` re-audits the staged page set offline and fails loudly when
it is missing. The PDF text layer is NOT the audit source (5 exported pages
carry no license name there and the PDF has no link annotations; the site
HTML is authoritative). The staged set is a conservative superset of the
export's pages (verified: all 776 exported footer pages ⊆ the audited 782).

LIVE CENSUS — Microbiología (Sin límites), spec row 13 (2026-12-11):
782 pages staged and audited: 767 CC BY-SA 4.0; 15 REJECTED —
- 15.3A: Anatomía del Ojo + 15.3B: Microbiota ocular normal: footer license
  is an EMPTY-HREF anchor stating verbatim "not declared" (both SHIP in the
  PDF export);
- Licensing, Index, Glossary (+ Detailed Licensing, Front Matter, Back
  Matter, TitlePage, InfoPage, Table of Contents): no footer sentence at
  all (the first three SHIP in the export; their PDF footers read "is
  shared under a license" with no name);
- 4 "Scientific Calculator" helper pages under the book path: "not declared"
  (not exported, but audited — the conservative-superset posture).
The export's own DETAILED LICENSING section states: "Detailed licensing
information for this resource is not available at this time." Even
LibreTexts' server-side per-page census does not exist for this book.

VERDICT: REJECTED — the shipped artifact contains pages with no declared
license; shipping would violate the license gate. NO manifest entry is
carried (an entry would fail every pipeline run, breaking the task-8
rebuild); the rejection is recorded in the manifest Task-5 section header +
pinned by 3 tests in tests/test_manifest.py — the tranche-1 OpenStax-ES /
task-1 HSI drop discipline. Row 14 (further titles) does NOT proceed: B2
gates further titles on the first audit passing cleanly — it did not. The
ES micro/immuno gap stays OPEN (recorded follow-up); the lane stands ready
for the next hand-picked candidate. licenses.yaml: NO new keys — the only
license found on audited pages is CC BY-SA 4.0 (already allowlisted).

Verification: 26 new tests (18 in tests/test_libretexts.py — the plan's
step-1 fixture matrix incl. the live-observed "not declared" empty-href
anchor and no-footer-sentence variants; 4 in tests/test_pipeline.py —
audit-pass builds exactly one PDF ZIM with the census in the attribution,
no-ZIM-on-audit-failure pinned end to end, loud --skip-fetch miss, mock-
transport live lane; 3 in tests/test_manifest.py + 1 payload-consistency
assertion folded into the lane tests). Suite: see just-check summary in the
wave handoff (3 pre-existing environmental failures on base, unrelated).
Ruff (scoped src tests) clean.

### Task 6 — Sphere resources on-demand pack (spec row 15) — 2026-12-11 — DONE (PACK SHIPPED)

PROBE PATH (recorded in full, manifest Task-6 section header): the task-4
Wayback discipline, inverted probe order. spherestandards.org HARD-BLOCKS
this network's egress — Cloudflare "Just a moment..." challenge (HTTP 403)
on every content page/PDF, every host/http/www variant (only robots.txt
passes), probed 2026-12-11. The site's media CDN
sphere-standards-media.s3.eu-central-1.amazonaws.com IS reachable (the
2026 redesign serves files from S3). So: item pages + wp-content files
read as timestamp-pinned id_ RAW-BYTES replays (%PDF/PK magic verified,
sha256 pinned); S3 files fetched LIVE with a Wayback pin second where a
capture exists. Every manifest url pair is official-URL-first + id_-pin-
second (the pipeline's fallback chain walks 403 → pin; a future unblocked
fetch self-heals to the origin). The IP-page grant quoted verbatim from
the archived capture 20250816024526. NOTE for task 8: archive.org began
TLS-throttling this IP at the end of the probe session (curl AND httpx
SSL errors, both clients) — transient; the lane's live path was verified
end-to-end before the throttle (17 pages + pins).

CLASSIFICATION DESIGN (src/compendium/sphere.py, classify_item — the
license filter before consumers at item granularity): an explicit
license statement on the page wins (CC BY 4.0 → admit; CC BY-NC-ND →
drop-nd; ARR/other → drop-arr); otherwise the item page's VISIBLE
authorship declaration applies the site's license model — the pre-2026
layout's div.resource__providers ("By Sphere" / ES "Por Esfera"), the
2026 layout's "Published by" fact. RULING (probe evidence): the JSON-LD
"author" is NOT a usable signal — it is "Sphere" on every 2025+ page
including visibly third-party resources (INEE, CPMS, CaLP). Sphere or
Sphere-co-authored (the site's own attribution guidance treats Sphere
co-authored resources as Sphere resources) → admit under the verbatim CC
BY 4.0 grant; provider without Sphere → drop-nd (third-party CC BY-NC-ND
4.0 default, verbatim-only posture, default-drop this wave per T2-R7);
no usable signal → drop-ambiguous (never admit).

ADMITTED (17 items, 11 EN + 6 ES; 118,029,595 B of the B4 ~150 MB cap):
Sphere for Assessments, Sphere for M&E, Esfera en el seguimiento y la
evaluación (programme-cycle guides); Sphere in Context (AMEL) EN+ES;
Using the Sphere standards in urban settings (Unpacked) EN+ES; thematic
sheets environment/DRR/engaging NDMAs EN+ES; Sphere poster 2019; NbS
guide; Sphere emergency training toolkit (zip, 37.5 MB); Sphere online
training package EN (zip, 59.1 MB). All 17 sha256-pinned 2026-12-11; the
NbS guide pins the COMPLETE 2023-06-15 capture (the 2024-06 capture's id_
replay TRUNCATES at exactly 1,048,576 B, probed twice — recorded in the
manifest header). ES items probed on /es/recursos; all six shipped ES
files' Spanish content verified by pdftotext 2026-12-11.

CAP-CUT (recorded, design behavior): sphere-microlearning-assets
(39,361,328 B, admitted CC BY 4.0) — 118.0 MB + 39.4 MB > 150,000,000 B;
the byte cap cuts it (cached items pre-fetch, cold items post-download
never landing in the pack), replayed from the pack index on offline
rebuilds. Re-order the manifest urls to ship it.

DROPPED at probe, third-party CC BY-NC-ND 4.0 (provider evidence in the
manifest header; NOT manifest-listed): INEE Minimum Standards (INEE),
LEGS (LEGS), MISMA (CaLP), MERS (The SEEP Network), CPMS (Alliance CPHA),
inclusion standards (ADCAP), CHS-in-Handbook-2020 (Dr O. Hoffmann/ADH),
QAS in Action (Community World Service Asia), Sphere Challenge guide
(V. Foubert), Operationalising Sphere (N. Kumaim, A. Yagan). The famous
HSP standards are ALL third-party → the pack's value is Sphere's own
training/guides corpus; the spec anticipated this ("third-party items
(CC BY-NC-ND 4.0 / ARR) dropped or verbatim-only per item").

EXCLUDED at curation (recorded): the Sphere Handbook 2018 item page
itself — provider "Sphere" on the page, so the per-item page filter
alone would NOT stop it; the standing ARR rejection (T2-R7, permission
letter) excludes it at curation; sphere-short-workshop-pack-2023 and
sphere-training-package-2018-english (Sphere-authored but ZERO Wayback
captures of their wp-content zips + live host blocked — no transport,
never invented); water-in-the-humanitarian-response (no download on the
page); sphere-ndma-training-pack (page fetch failed); 15 uncaptured item
pages (recorded in the manifest header).

PACK WIRING: packs/humanitarian-standards/pack.yaml (class content,
no services of its own, requires_content_at_first_boot false — on-demand;
NOT enabled in appliance.yaml, operator decision; `compendium.packs
validate` clean, same 4 pre-existing warnings). The pipeline's new
"sphere" stage emits data/humanitarian-standards/ (files + index.json
with the live per-item census + verbatim grant) OUTSIDE the core bundle:
no bundle-manifest artifacts, no zims.json entries, no 64 GB budget
count (source-versions visibility only). --skip-fetch re-classifies the
staged page set and reuses staged pack files (strict; missing pages or
not-recorded-as-cut missing files fail loudly). licenses.yaml: NO new
keys (cc-by-4.0 already allowlisted).

Verification: 26 new lane tests (tests/test_sphere.py — the plan's
mandatory fixture matrix admit/drop-ND/drop-ARR/ambiguous across BOTH
site layouts incl. ES "Por Esfera" and the JSON-LD-unusability pin,
classification-before-staging proven by request logs, item+byte cap
enforcement incl. cold-cut and offline cap replay, Wayback 403 fallback,
offline strictness, pin mismatch loud) + 3 pipeline tests
(tests/test_pipeline.py — pack artifact exists and is ABSENT from
zims.json / the zims dir / the bundle manifest, offline
missing-staged-pages failure, mock-transport live stage) + 1 payload-
whitelist extension (tests/test_manifest.py). End-to-end against the
REAL probed artifacts + REAL manifest entry: 17 admits, all sha256 pins
verify, cap-cut recorded, 118,029,595 B. Suite: 1127 passed, 3 failed —
the same pre-existing environmental failures on base reported at tasks
1-5 (test_identity_install pinned-debs, 2 test_pipeline zimwriterfs —
this worktree lacks data/tools), unrelated, reported not fixed. Ruff
(scoped src tests) clean.

FOLLOW-UPS recorded: (a) guest-side installer image/humanitarian-
standards/install-*.sh does not exist — the pack lands dark until an
operator enables it AND the installer ships (platform follow-up, same
class as the hub media route); (b) the two no-transport Sphere zips
(Short Workshop Pack 2023, Training Package 2018) unblock if a Wayback
capture ever appears or the Cloudflare block lifts — re-run the probe;
(c) 15 uncaptured item pages (incl. several Sphere-authored candidates)
re-probe next wave; (d) re-order manifest urls to ship microlearning
inside the cap if the owner wants it over another item.

### Task 7 — Curriculum wiring — 2026-12-11 — DONE

All 21 admitted tranche-2 core ZIMs wired into `curriculum.yaml` (one
item per language ZIM, refs derived from the manifest with the
pipeline's own `zim_filename()` so they resolve against the rebuilt
zims.json semantics task 8 will produce). Dropped/rejected sources of
the wave carry NO reference (task-1 HSI, task-2 IS-800.d/IS-3/IS-360,
task-5 LibreTexts microbiologia, Sphere pack) — asserted by the new
test's positive list. Every note/checklist line is bilingual; ES-first
item ordering preserved (script-audited: zero violations across all
modules). `paho_es_admin_es_2026-12` is ONE ZIM bundling the 8-title
PAHO curation, so it is referenced four times with facet-appropriate
notes (validator permits repeated refs — existing precedent
who_training/ocw_global_medicine).

School/module mapping (new material in **bold**):

- **chw** — NEW module `household-emergency-preparedness` (module 3 of
  6, sequenced right after `first-aid-and-emergencies` since it assumes
  first-aid concepts — judgment call, placement recorded): the L0
  household layer — **ready_gov_household_es/en**, **ready_gov_hazards_es/en**,
  **fema_is_909_es/en**. IS-360 dropped at task 2 → correctly absent.
  Checklist +3 (family plan/kit, hazard-appropriate advice, the CHW's
  neighborhood role). Flood sheet documented EN-only inside the hazards
  notes (task-4 drop record).
- **nurse-tech** — `microbiology-and-infection-prevention`:
  **who_wash_fit_2e_es/en** (ES-first) + **paho_es_admin_es** (immunization
  program facet). Checklist +2 (WASH FIT steps; immunization
  strategy→daily work).
- **clinical** — `guidelines-trauma-and-global-health`: **who_ipc_outbreak_toolkit_es/en**
  (ES-first). Checklist +1 (toolkit core actions on a scenario).
  `clinical-reference-tools`: **who_laboratory_biosafety_manual_4e_es/en**
  (ES-first) + **nih_biosafety_monograph_2015_en** (EN-only, marked).
  Checklist +1 (LBM4 risk assessment on a specimen question).
- **admin** — `field-epidemiology`: **paho_es_admin_es** (surveillance
  facet: community event-based surveillance, dengue early alert, facility
  outbreaks). `health-information-systems`: **paho_es_admin_es** (info-
  systems evaluation facet). `global-health-programs`: **paho_es_admin_es**
  (networks framework + Immunization Plan of Action 2030 facets) +
  **who_quality_immunization_2022_es/en** (ES-first). NEW module
  `emergency-management-frameworks` (module 5 of 6, after
  `emergency-preparedness-and-outbreaks`, before
  `health-administration-reference`): the NRF-first resolution of the
  dropped IS-800.d per the controller's instruction — **fema_nrf_en** +
  **fema_is_703b_en**, **fema_is_75_en**, **fema_is_288a_en** (IS-288.a
  is the Role of VOLUNTARY ORGANIZATIONS course, spec row 10 PDS →
  admin L4, NOT the PIO course — manifest title verified before writing
  the note), **fema_is_505_en** (religious literacy). Checklists +1 each
  module.

Tests: `tests/test_curriculum.py` gains
`test_repo_curriculum_wires_every_tranche2_zim` — loads the real
manifest, derives each tranche-2 ZIM name via `zim_filename()` (the
same derivation zims.json uses), and asserts every one is a curriculum
item ref; the dropped-source names are absent from the positive list.
Ref resolution additionally verified locally by running
`validate_curriculum` against the simulated rebuilt inventory (tranche-1
refs ∪ 21 derived names): PASS, all four schools at 6 modules.

Suite: 1128 passed, 3 failed — the same pre-existing environmental
failures on base reported at tasks 1-6 (test_identity_install
pinned-debs, 2 test_pipeline zimwriterfs — this worktree lacks
data/tools), unrelated, reported not fixed. `test_curriculum.py`: 10
passed, 1 skipped (zims.json sync test — zims.json is pipeline output,
built by task 8; the simulated-inventory validation above stands in).
Ruff (scoped src tests) clean.


### Task 8 — Rebuild + sha256 backfill + gates + VM validation + docs — 2026-12-11 — DONE (WAVE CLOSED)

Worktree bootstrap: `data` symlinked → `.worktrees/pilot-bundle/data` for
the whole task (tools + caches + VM dir), removed at task end, per the
environment notes. With data present the 3 pre-existing environmental
failures re-baselined away (data/tools zimwriterfs pair + data/identity
pinned debs) — 1131 passed, 1 failed, the one failure being
`test_repo_curriculum_validates_against_shipped_zims` (expected: zims.json
is task-8 output; now green after the rebuild).

Review-nit fold-in first (committed `3bb5e74`,
`refactor(sphere): remove unreachable overrun guard and redundant
branch`): the post-admission `staged_bytes > max_bytes` SphereError guard
removed (both the cache-warm and the cold admission paths cut/record
BEFORE adding bytes — unreachable), the redundant double-return in
`_explicit_license` collapsed (behavior identical), the two stale
doc/comment references brought in line. Ruff + sphere/pipeline tests
green.

REBUILD (3 runs, all resumable-from-cache):
- Run 1 completed every stage through `media`, then failed the sphere
  stage: archive.org began TLS-throttling this host mid-stage (the T6
  end-of-probe throttle, intermittent — bursts of 4-6 archive.org
  requests then SSL resets at connect). All tranche-2 core fetches had
  already landed with pins verified (iris EN/ES ×8 titles incl. LBM4,
  PAHO ×8, fema.gov IS-288a/703b/75/505/909 EN+ES, ready.gov OFFICIAL
  URLs — the task-4 Akamai block has lifted, the self-healing
  official-first chain engaged as designed — and the NIH Monograph from
  the live ors.od.nih.gov, 94,287,375-byte ZIM).
- Runs 2-3: paced, pin-verified pre-fetch of the 11 remaining
  archive.org-hosted Sphere pack files from their manifest-pinned Wayback
  `id_` URLs (20-45 s spacing; every file sha256-checked against its
  manifest pin before landing in `data/humanitarian-standards/`; the
  pipeline's `fetch_source` re-verifies pins on cache reuse — fetch.py
  lines 84-99). DEVIATION RECORDED: those 11 files were transported by a
  paced manual curl of the pipeline's own pinned URLs rather than the
  pipeline's burst, solely because of the throttle; one pinned NbS URL
  302-redirects to an earlier capture (curl needed `-L`; the pipeline's
  httpx follows redirects by default — the pin covers the final bytes).
  All pins matched; no partial building; no URL invented.
- Run 3: sphere stage fully cache-warm, microlearning zip from S3 (cap-
  cut as recorded at T6), pack built: **17 admitted / 1 dropped, 112.6
  MiB**. db-build + bundle completed.

BUNDLE ARITHMETIC (vs 64 GB core): pre-wave 33.6 GiB → **33.8 GiB
(17,363 artifacts)** — inside the spec's ≈34 GiB estimate, nowhere near
the 36 GiB STOP-and-report line. zims.json: 123 entries, no sphere entry;
bundle-manifest: no sphere/humanitarian artifact (pack outside the core
by design); `/library` shows the pack as a source-version note only.
Per-source core ZIM sizes (21 ZIMs, 218,095,995 B = 207.99 MiB shipped):

| ZIM | bytes |
| --- | --- |
| who_ipc_outbreak_toolkit_en | 856,011 |
| who_ipc_outbreak_toolkit_es | 2,311,590 |
| paho_es_admin_es | 48,079,739 |
| who_wash_fit_2e_en | 5,886,566 |
| who_wash_fit_2e_es | 4,640,035 |
| who_quality_immunization_2022_en | 562,800 |
| who_quality_immunization_2022_es | 709,939 |
| who_laboratory_biosafety_manual_4e_en | 3,218,976 |
| who_laboratory_biosafety_manual_4e_es | 1,929,516 |
| fema_is_288a_en | 868,468 |
| fema_is_703b_en | 12,591,946 |
| fema_is_75_en | 10,188,054 |
| fema_is_505_en | 2,113,138 |
| fema_is_909_en | 5,141,054 |
| fema_is_909_es | 5,105,693 |
| ready_gov_household_en | 5,902,128 |
| ready_gov_household_es | 5,196,005 |
| ready_gov_hazards_en | 3,933,633 |
| ready_gov_hazards_es | 3,038,404 |
| fema_nrf_en | 1,534,925 |
| nih_biosafety_monograph_2015_en | 94,287,375 |

GATES: `uv run pytest -q` — **1132 passed, 0 failed** (the curriculum
zims.json sync test now green against the rebuilt catalog); `uv run ruff
check src tests` — clean. BACKFILL: manifest.yaml pins/byte evidence were
already complete from tasks 1-6 (this rebuild verified every pin live or
from cache — zero mismatches); `data/bundle-manifest.json` updated by the
pipeline's own bundle stage (normal discipline).

VM VALIDATION (fresh 60G overlay, provisioned from this branch):
`image/smoke-test.sh` — **all checks green** (hub, formulary, Wikipedia
via proxy with injected top bar, OCW + Borden link-audit crawls,
university card + Kolibri + SSO redirect, identity admin card + kanidm
JWKS + arca-people 302 + notify healthz). Spot-checks through the hub
proxy: WASH FIT 2e ES + LBM4 ES open under Spanish titles (facility
resilience), IPC toolkit EN + NRF EN open, `ready_gov_household_es`
renders in Spanish (ES shipped), IS-909 EN/ES resolve, NIH Monograph
opens, a WASH FIT chapter PDF serves byte-exact (4,563,540 B) via the raw
path (embedded PDF.js reader by default), Sphere pack confirmed OUTSIDE
the core zims set (not in zims.json, not a library card, payload at
`data/humanitarian-standards/` with index.json census). LibreTexts: no
check — rejected at T5, nothing shipped. VM left running per instructions.

Q DISPOSITIONS: Q1 (NIH Monograph) — no veto on record; shipped
include-if-license-clean under T2-R2 (license gate PASSED with documented
third-party census at T3). Q2 (AHRQ US-only PD) — still unruled; AHRQ
stays out, re-flagged for the owner in the spec (not re-litigated).
Q3-Q5 remain with the owner (permission letters, LibreTexts audit risk
appetite — moot for this wave after the T5 rejection — ES MT posture).

Wave follow-ups carried forward: ES micro/immuno gap OPEN (LibreTexts
lane ready for the next hand-picked book); Sphere pack guest-side
installer + 15 uncaptured item pages + 2 no-transport zips re-probe next
wave; microlearning cap-cut re-order if the owner wants it; archive.org
throttle behavior noted for future waves (paced fetches, same pinned
URLs, pins pipeline-verified).
