# Content Expansion Wave (Tranche 2) — Design

Date: 2026-12-10
Status: IMPLEMENTED 2026-12-11 (Task 8: full live rebuild validated at
33.8 GiB / 17,363 artifacts against the 64 GB core; all 21 core ZIMs +
the humanitarian-standards pack built, pins verified; suite 1132 green;
VM smoke + spot-checks green — see the runbook §19 and the wave ledger)
Parent: `2026-12-05-offline-medical-compendium-design.md` (library spec)
Tranche-1 spec: `docs/superpowers/specs/2026-12-07-content-expansion-design.md`
Evidence base: `docs/research/2026-12-07-source-expansion.md` (all license
quotes below are verbatim from that research or from manifest license_notes
already vetted live); newly proposed sources are marked **[NEW]** and carry
explicit license-verification notes

## Intent and the why

Tranche 1 put the outbreak canon, the FEMA ICS/NIMS backbone, the biosafety
reference (BMBL 6e), immunology depth (HST.176), and the CHW school
scaffold on the appliance — validated live at 33.6 GiB against the 64 GB
never-connected core (runbook §17). It also left a written list of deferred
items and, on inspection, three quiet gaps: a spec'd source that never
shipped, a spec'd curation the plan explicitly pushed to a follow-up wave,
and a parked owner question (the 94 MB NIH Biosafety Monograph
substitution) recorded in the manifest header and the runbook.

Tranche 2 closes those gaps and pushes into the two areas the owner's
standing direction keeps weighting: **emerging/unknown-illness depth**
(ES-side pathology/immunology/microbiology is now a *structural* gap after
the OpenStax ES disproof) and **civil defense / emergency management**
(the L0 household layer and the second tier of FEMA courses tranche 1
could not complete-course-zip). Everything ships bilingual where a real
edition exists; machine translation remains out of scope.

Per the platform rule, 64 GB bounds only the never-connected core; this
wave is ~0.5–1.0 GB shipped, so everything proposed is **core** except the
Sphere resources harvest, which lands as an on-demand pack (reasoning
below).

## Goals

- **Ship what tranche 1 spec'd but didn't land**: the WHO/PAHO IPC-outbreak
  framework & toolkit (in the tranche-1 table, absent from the shipped
  manifest) and the PAHO ES administration curation (deferred by the
  tranche-1 plan's own Task-2 note).
- **Resolve the parked NIH question with a recommendation**: the 2015 NIH
  Biosafety Monograph ("Safety by Design", 94,210,958 bytes, live-fetched
  2026-12-07) recorded as a decision-needed item — recommendation:
  **include if license-clean**, per the license gate default (see Open
  questions Q1).
- **ES science depth via the audited path**: a new LibreTexts Español
  per-book license-audit lane (the research's only in-the-wild candidate
  for ES microbiology/immunology), admitted only where every exported
  page's license footer matches an allowlisted license.
- **Facility/lab resilience for unknown pathogens**: WHO Laboratory
  Biosafety Manual 4e **[NEW]** — the lab-methods companion standing in
  for the dropped NIH Biosafety Manual, alongside WASH FIT 2e and the
  Hospital Safety Index (both named in the research as same-family
  companions worth picking).
- **The L0 civil-defense layer**: Ready.gov/listo.gov household guides
  (DHS, §105 public domain; named in the research) — nothing bundled
  addresses the general public in plain language today.
- **Complete the FEMA set tranche 1 couldn't**: IS-800.d / IS-3 / IS-360 /
  PDS series — the recon found no complete-course zips, so these ship as
  per-file student-manual PDFs through the generic pdf lane, never
  guessed URLs.

## Non-goals

- **AHRQ corpus** — still gated on the owner's US-only public-domain
  ruling (Q2). Not this wave, again, by decision, not oversight.
- **Permission-required content** — Hesperian, Sphere Handbook, MSH,
  Medical Aid Films, Global Health Media stay out until written
  permission lands; letters remain drafted with the owner as sender.
- **UN OCHA scrape** — license footer still unverified (research §2.2);
  low priority; not this wave.
- **Machine-translated ES textbooks** — the MT-with-label path remains a
  recorded owner decision, not wave scope.
- **LibreTexts EN books** — EN microbiology/immunology depth is already
  bundled (OpenStax Microbiology, HST.176, HST.035); the ES gap is the
  target. Per-book audit budget goes to ES titles only (Builder's call B5).
- **No video lanes** (standing; hub media route remains the fast-follow).

## Approaches considered

1. **Close tranche-1 gaps + ES science lane + L0 civil defense as one
   wave (chosen).** Everything except the LibreTexts lane rides existing
   machinery (`payload: pdf`, `payload: fema-is`, pack plumbing); the one
   new module is well-bounded and fixture-testable offline.
2. **Fold AHRQ and Sphere Handbook in now** — rejected: AHRQ is
   owner-blocked (US-only PD), the Sphere Handbook itself is
   all-rights-reserved pending the permission letter. Neither is
   re-litigated.
3. **Skip LibreTexts and wait for an official ES OpenStax line** —
   rejected: the research records no such line exists (disproven 2026-12-07)
   and no alternative ES source surfaced; audited LibreTexts Español is
   the only in-the-wild candidate, so the audit-lane cost is justified
   once, here, or the ES gap stands open indefinitely.

## Design

### Tranche contents and lane mapping

Byte figures are estimates until first live fetch (research standing
note); every manifest entry gets a real byte count + sha256 backfill at
fetch time, and any estimate that proves >2× off triggers STOP-and-report
in the plan, same discipline as tranche 1.

| # | Source | URL (catalog; bitstreams resolved at probe) | License (evidence §below) | Est. bytes | Lang | ES availability | Lane / module | School / facet | Core/pack |
|---|---|---|---|---|---|---|---|---|---|
| 1 | WHO/PAHO IPC-outbreak framework & toolkit (2021) | iris.who.int item page (resolve bitstream at probe) | CC BY-NC-SA 3.0 IGO (per-title, §License gate) | ~1–3 MB | en | per-title check; ship ES if a live edition resolves | existing `payload: pdf` (iris) | clinical (L2–L3), outbreak IPC companion | **core** — spec'd in tranche 1, never shipped |
| 2 | PAHO ES admin curation (6–10 titles: health-services management, immunization-program management, epidemiological-surveillance field guides) | iris.paho.org, hand-picked per title at plan time | CC BY-NC-SA 3.0 IGO — all PAHO publications (PAHO permissions quote, §License gate) | ~1–5 MB each, ~30 MB total | es | ES-native, zero MT | existing `payload: pdf` (iris.paho.org REST chain) | admin (L4), nurse-tech (L2) — ES administration corpus | **core** — tranche-1 plan deferred item |
| 3 | WHO WASH FIT 2e (WHO/UNICEF 2022) | iris.who.int item page | CC BY-NC-SA 3.0 IGO (per-title) | ~5–10 MB | en | per-title check | existing pdf lane | nurse-tech (L2), admin (L4) — facility WASH operations | **core** |
| 4 | WHO Hospital Safety Index materials | iris.who.int item page | CC BY-NC-SA 3.0 IGO (per-title) | ~5–15 MB | en | per-title check | existing pdf lane | admin (L4), clinical (L3) — facility resilience/civil defense | **core** |
| 5 | WHO *Quality immunization services: a planning guide* (2022) | iris.who.int item page | CC BY-NC-SA 3.0 IGO (per-title) | ~5–10 MB | en | per-title check | existing pdf lane | admin (L4), nurse-tech (L2) | **core** |
| 6 | WHO *Laboratory Biosafety Manual*, 4th ed. **[NEW]** | iris.who.int item page (resolve bitstream at probe) | CC BY-NC-SA 3.0 IGO expected per WHO per-title policy — **verify dc.rights + copyright page at probe; drop if not CC** (§License gate) | ~10–20 MB | en | per-title check | existing pdf lane | clinical (L3) — lab-methods companion to BMBL 6e | **core** |
| 7 | FEMA IS-800.d (National Response Framework) student manual | training.fema.gov materials page for IS-800.d (href seen live at probe) | Public domain, 17 U.S.C. §105 (EMI FAQ quote, §License gate) | ~1–5 MB | en | per-course materials-page check | existing `payload: pdf` (per-file PDFs) or `fema-is` if a complete zip exists | admin (L3–L4) — NIMS/ICS canon completion | **core** — tranche-1 spec item, dropped for lack of zip |
| 8 | FEMA IS-3 (radiological emergency management) | materials page for IS-3 (href at probe) | Public domain §105 | ~1–5 MB | en | per-course check | same as #7 | admin + clinical (L2–L4) — radiological incident playbook | **core** |
| 9 | FEMA IS-360 (mass-casualty prep, schools/houses of worship) | materials page for IS-360 (href at probe) | Public domain §105 | ~1–5 MB | en | per-course check | same as #7 | chw + admin (L1–L4) | **core** |
| 10 | FEMA PDS series (any course with downloadable materials beyond the above) | per-course materials pages (hrefs at probe) | Public domain §105 | ~1–10 MB | en | per-course check | same as #7 | admin (L4) | **core** |
| 11 | Ready.gov / listo.gov household emergency guides + FEMA *Are You Ready?* | ready.gov / listo.gov / fema.gov pages — only PDF hrefs seen live at probe; a target with no PDF form is dropped or routed to the html lane | Public domain §105 (DHS/FEMA; research §2.2) | ~5–20 MB total | en | listo.gov is the official ES counterpart — per-item check | existing pdf lane | chw (L0–L1) — the public/household civil-defense layer | **core** |
| 12 | NIH Biosafety Monograph (2015), "Safety by Design" — **owner-gated, Q1** | live URL + Wayback `id_` pin resolved at probe (official ors.od.nih.gov host is dead; a preserved copy is the source) | Public domain §105 (NIH federal work; verify front matter for third-party credits at fetch) | 94,210,958 B (live-fetched 2026-12-07) | en | none known | existing pdf lane | clinical (L3) — biosafety-methods depth | **core if approved** |
| 13 | LibreTexts Español *Microbiología ("Sin límites")* — per-book audited | espanol.libretexts.org book pages (export fetched per-book) | Per-book/per-page CC (CC BY-SA 4.0 per research footer evidence) — **admit only if EVERY exported page footer matches an allowlisted license** | ~50–200 MB per book export | es | ES-native | **new `libretexts` lane** (`src/compendium/libretexts.py`) | clinical (L2–L3) — the ES micro/immuno gap | **core** |
| 14 | 1–2 further LibreTexts Español titles on the immunology / infectious-disease shelf | per-book, decided at plan time after the first audit | same per-book gate | ~50–200 MB each | es | ES-native | same new lane | clinical (L2–L3) | **core** |
| 15 | Sphere **resources** subset (WASH, shelter, food, protection handbooks) | spherestandards.org resources pages (hrefs at probe) | CC BY 4.0 where stated ("Unless otherwise stated…" quote, §License gate); third-party items (CC BY-NC-ND 4.0 / ARR) dropped or verbatim-only per item | ~50–150 MB aggregate | en (some es/fr/ar) | some ES items | **new `sphere` harvest** (`src/compendium/sphere.py`), per-item license filter, pack output | admin (L4) + chw (L1) — humanitarian minimum standards | **on-demand pack** (`humanitarian-standards`) |

### Core-vs-pack reasoning

- Everything in rows 1–14 is small (≤ ~0.6 GB aggregate shipped),
  high-criticality reference/training material whose absence a
  never-connected appliance cannot recover from, and mostly
  `update_policy: pinned` — the curation criteria's on-demand triggers
  (bytes, criticality, update cadence) do not fire. Tranche 1 already
  set the precedent that the entire wave is core at this size.
- Row 15 (Sphere) is deliberately a **pack**: aggregate size grows with
  the harvest breadth, its density is humanitarian-operations rather
  than clinical, and it is the exact profile the platform design assigns
  to on-demand packs. It never enters the core bundle or `zims.json`;
  it ships through the packs plumbing as `packs/humanitarian-standards`.

### Budget arithmetic (64 GB core)

Validated post-tranche-1 bundle: **33.6 GiB** (runbook §17, 2026-12-07
live rebuild), leaving ≈ **30 GiB** headroom. Tranche-2 estimated core
additions:

- iris/PAHO batch (rows 1–6): ~10–14 PDFs ≈ **~80 MB**
- FEMA per-file batch (rows 7–10): ~**30 MB**
- Ready.gov/listo.gov (row 11): ~**20 MB**
- NIH Monograph (row 12): ~**90 MB**
- LibreTexts ES (rows 13–14): 1–3 exports ≈ **~0.2–0.5 GB**

Total ≈ **0.5–0.8 GB** → post-tranche footprint ≈ 34 GiB, ≈ 29 GiB
headroom retained. The Sphere pack is outside this arithmetic by design.

### Pipeline mechanics — which modules absorb what

- **Rows 1–6, 11, 12** → the existing pdf lane end to end:
  `src/compendium/fetch.py` (cache + sha256 pin verification),
  `src/compendium/pipeline.py` pdf staging (`#name.pdf` fragments),
  `src/compendium/zim.py` (`build_pdf_zim` / `build_structured_zim`),
  `src/compendium/manifest.py` (license gate). iris/PAHO bitstream UUIDs
  resolve at probe time via the pid/find → bundles → bitstreams DSpace
  REST chain already used for `who-training-es` — never invented.
- **Rows 7–10** → `src/compendium/fema.py` when a complete-course zip
  exists; otherwise the generic pdf lane per file. URL discipline is
  tranche-1's: every URL is an href seen on the course's live
  materials page (`courseMaterials.aspx?code=<CODE>`), recorded as the
  entry's provenance. A code with no downloadable files is dropped with
  a ledger note, never forced.
- **Row 11** → pdf lane; per-item probe decides ready.gov PDF vs
  listo.gov ES vs drop.
- **Rows 13–14** → **the wave's one new content lane**:
  `src/compendium/libretexts.py`, `payload: libretexts-book`. Per-book
  manifest entry (hand-picked, W2-R7 discipline — no catalog
  enumeration). The lane (a) fetches the book's export form, (b) runs
  the **per-page license audit** — every page's license footer must
  match an allowlisted key or the whole book is rejected loudly
  (the license filter *before* consumers, inside the lane; the Khan
  W3-R4 posture applied to page-level metadata), (c) stages the audited
  export and builds one PDF ZIM per book. Audit results (per-page
  license census) are recorded in the source's `license_note`.
- **Row 15** → **one small new module**: `src/compendium/sphere.py`,
  `payload: sphere-resource`. A per-item download+filter harvest (no
  scrape framework): each admitted item's page states its license; CC
  BY 4.0 items are admitted, CC BY-NC-ND 4.0 items ship byte-verbatim
  only if ever wanted (default: dropped), anything else is dropped.
  Output is a pack artifact under `packs/humanitarian-standards/`, not
  a core ZIM.
- No other new modules. `src/compendium/audit.py` link-audit covers the
  new generated index pages with the standing hard-fail rule.

### License gate (evidence, verbatim)

- **WHO iris / PAHO (rows 1–6)** — CC BY-NC-SA 3.0 IGO (allowlisted).
  Per-title evidence at probe (dc.rights + PDF copyright page), the
  standing iris discipline. Research baseline (verified 2026-12-07):
  "you may copy, redistribute and adapt the work for non-commercial
  purposes, provided the work is appropriately cited" (iris item
  10665/272442 license line); PAHO permissions page: "PAHO's open
  access applies to: all publications published by PAHO CC BY-NC-SA 3.0
  IGO" and "Permission from PAHO is not required for the use of PAHO
  materials issued under the Creative Commons
  Attribution-NonCommercial-ShareAlike 3.0 Intergovernmental
  Organization (CC BY-NC-SA 3.0 IGO) license." IGO condition recorded in
  the manifest since wave 2: verbatim copies keep the IGO notice; any
  adapted/translated derivative re-licenses CC BY-NC-SA (plain) with
  the WHO/PAHO non-endorsement disclaimer.
- **[NEW] WHO Laboratory Biosafety Manual 4e (row 6)** — expected CC
  BY-NC-SA 3.0 IGO under WHO's per-title open-access policy, but this
  title was not in the research survey; the probe step verifies
  dc.rights and the fetched PDF's copyright page first-hand, and the
  title is **dropped, never assumed**, if either disagrees. (Process
  lesson from the tranche-1 OpenStax ES disproof: bibliographic claims
  that did not survive a direct fetch are not evidence.)
- **FEMA/NDEMU (rows 7–10)** — public domain. EMI IS FAQ (verified
  2026-12-07, verbatim): "Unless otherwise indicated in the course
  materials, under 17 USC § 105 these government produced materials are
  not afforded copyright protection and are within the public domain.
  Changes to original NDEMU content are not authorized by NDEMU. When
  using NDEMU curriculum materials or portions thereof, agencies,
  organizations and individuals should cite NDEMU as the originator of
  the material." Per-course front-matter third-party check + NDEMU
  attribution footer (tranche-1 discipline, unchanged).
- **Ready.gov / DHS / FEMA guides (row 11)** — public domain under
  17 U.S.C. §105 (research §2.2 names these as "Related PD complements"
  with the same posture). Per-item third-credit check at probe, same as
  every US-gov source.
- **NIH Biosafety Monograph (row 12)** — NIH federal work, public
  domain under §105 (usa.gov government-copyright quote already in
  license notes). Condition: front matter checked at fetch for
  third-party-credited chapters; any hit is documented in the
  license_note or the title drops. The owner gate (Q1) governs whether
  the title enters at all.
- **LibreTexts Español (rows 13–14)** — per-book/per-page. Research
  evidence: the official OER notice carried on its texts ("Most, but
  not all, pages in the library have licenses that may allow individuals
  to make changes, save, and print this book. Carefully consult the
  applicable license(s)") and, for the ES microbiology shelf,
  page footers "shared under a CC BY-SA 4.0 license and was authored,
  remixed, and/or curated by LibreTexts" (search-index evidence — the
  page resolves but the footer did not survive text extraction when
  fetched 2026-12-07, so the lane's per-page audit at fetch time is
  the binding gate, exactly as the research prescribes). A book is
  admitted only if **every** exported page footer resolves to an
  allowlisted license (cc-by-sa-4.0 / cc-by-4.0 / cc-by-nc-sa-4.0);
  mixed or unresolvable footers reject the book loudly.
- **Sphere resources (row 15)** — CC BY 4.0 where stated
  (spherestandards.org/intellectual-property/, fetched live 2026-12-07,
  verbatim): "Unless otherwise stated, Sphere resources (except for
  third party intellectual property within Sphere resources) are
  released under the Attribution 4.0 International (CC BY 4.0)
  creative commons license." Third-party resources on the site are
  CC BY-NC-ND 4.0 (verbatim-only posture) or all-rights-reserved; the
  per-item filter applies, item by item.
- The Sphere **Handbook itself** remains excluded (all-rights-reserved;
  permission letter drafted, owner sends) — unchanged from tranche 1.
- Standing rejections are not revisited: Pathology Outlines, OpenWHO,
  NCBI Bookshelf-as-a-lane, MSH, MAF/GHM, MSD Manuals.

### Testing

- Unit tests per existing lane patterns, fixture-based, no network
  (conftest kill-switch stands): manifest license-gate tests extended
  with the new entries (verbatim evidence quotes asserted); iris
  `#name.pdf` staging fixtures extended; FEMA per-file entries follow
  the pdf-lane tests; the new `libretexts` lane ships fixture books
  with (a) uniform allowlisted footers → admitted, (b) one mixed
  footer → loud rejection, (c) unresolvable footer → loud rejection;
  `sphere.py` fixture items across the three license outcomes (CC BY
  admit / ND verbatim-or-drop / ARR drop).
- Pipeline: full `just pipeline` build with the new sources; sha256
  pins backfilled from the live fetch per the manifest header's
  discipline; pack build for `humanitarian-standards`.
- VM smoke: a new WHO facility-resilience title opens through the hub
  proxy; a LibreTexts ES book's ZIM index renders and opens its first
  audited page; a Ready.gov guide resolves; the Sphere pack artifacts
  exist outside the core zims set; the link-audit smoke step stays
  green.

## Verification (mirrors tranche 1)

- **Manifest pins + sha256 backfill**: every new source carries its
  resolved URL, byte count, and a per-staged-file `sha256` pin
  backfilled from the first live fetch; a mismatch fails the build
  loudly (existing fetch.py behavior). Every US-gov entry carries
  official URL + timestamped Wayback `id_` pin (or archive.cdc.gov /
  Stacks where applicable) as the second transport, byte-identical to
  the official copy — including the NIH Monograph, whose only live
  source may be a preserved copy (the license gate applies to content,
  not transport). Non-US-gov entries (iris/PAHO, LibreTexts export,
  Sphere) get a Wayback pin where a byte-identical replay exists.
- **License filter before consumers** (W3-R4 posture): the LibreTexts
  lane's per-page audit and the sphere harvest's per-item filter run at
  fetch time, before any artifact is built; rejected books/items never
  reach staging, ZIMs, or packs.
- **Live VM validation**: full rebuild → `just check` → reprovision →
  `image/smoke-test.sh` green → spot-checks through the hub proxy as in
  Testing above; budget re-validated against the 64 GB core (>36 GiB →
  STOP-and-report).
- **Probe-first, never invent**: every URL in this wave's manifest
  entries is an href/UUID resolved live during the wave's probe steps;
  anything unresolvable is dropped with a ledger note.

## Controller calls (drafted under the standing autonomy mandate; flagged for owner review)

1. **Tranche-1 spec/manifest gap → ship it here.** The IPC-outbreak
   framework & toolkit was in the tranche-1 spec table but never entered
   the plan or the manifest; the PAHO ES curation was deferred by the
   tranche-1 plan itself. Both ship in this wave (rows 1–2) — recording
   the gap-closure rather than silently re-adding.
2. **NIH Biosafety Monograph → default include-if-license-clean** (Q1).
   The manifest parked it as "flagged to the owner as an explicit
   substitution candidate, not silently swapped in." This spec keeps
   the owner veto but sets the default: an NIH federal work passes the
   license gate like any source; if the owner does not object at
   review, it ships.
3. **FEMA completion → per-file PDFs.** Courses with no complete-course
   zip (IS-800.d, IS-3, IS-360, PDS) ship their downloadable
   student-manual PDFs through the generic pdf lane rather than waiting
   for zips that the tranche-1 recon showed do not exist.

## Builder's calls (open to correction)

- **B1** PAHO curation: 6–10 titles hand-picked from iris.paho.org at
  plan time against the admin school's syllabus gaps (health-services
  management, immunization-program management, epi-surveillance field
  guides).
- **B2** LibreTexts ES: start with *Microbiología ("Sin límites")*; add
  1–2 further titles only if the first audit passes cleanly and the
  shelf review surfaces another ES immunology/infectious-disease book.
- **B3** Ready.gov: prefer guides with official PDF forms; listo.gov
  per-item; total ≤ ~20 MB.
- **B4** Sphere pack: cap the harvest at ~20 items / ~150 MB; breadth
  over depth; the Handbook stays out regardless.
- **B5** No LibreTexts EN titles this wave (EN depth covered); the
  audit budget buys ES gap closure, not duplication.

## Open questions (owner-level)

1. **NIH Biosafety Monograph (94 MB) — include?** Parked item from
   tranche 1: the NIH Biosafety Manual is unobtainable (host dead, only
   a per-lab template remains), and the 2015 Monograph is a different,
   much larger document. Recommendation: **include if license-clean**
   (NIH federal work → §105 public domain; front-matter third-party
   check at fetch; Wayback `id_` pin alongside whatever live source
   resolves). It is the only biosafety-methods depth beyond BMBL 6e,
   and 94 MB is trivial against ~30 GiB headroom. Owner veto stands.
2. **AHRQ US-only public domain — does ARCA circulate internationally?**
   Until ruled, AHRQ stays out and the administration lane leans on
   WHO/PAHO CC titles (tranche-1 call 1, re-flagged; a "US-domestic
   only" ruling unblocks a future AHRQ wave).
3. **Permission letters — owner sends.** Hesperian (pending) plus
   Sphere Handbook, MSH, Medical Aid Films, Global Health Media
   (drafted, runbook §5c pattern). Tranche 2 does not wait on these.
4. **LibreTexts audit-lane risk appetite.** The per-page audit is the
   research's estimated 10× the OCW W2-R7 surface, concentrated in one
   new module. Owner confirms the wave budget, or rows 13–14 defer.
5. **ES micro/immuno MT-with-label** — long-term option per the
   library spec's MT posture; still an owner decision, unblocked by
   nothing in this wave.

## Follow-ups (recorded)

- AHRQ corpus wave once Q2 is ruled.
- Permission outcomes (Q3) → Hesperian placeholder swap, Sphere
  Handbook, MSH, MAF/GHM video lanes (with the hub media route).
- UN OCHA harvest if its license footer is ever confirmed on-target
  (research §2.2 — unverified).
- LibreTexts EN shelf — only if an ES-audit success proves the lane and
  an EN gap is identified that OCW/OpenStax don't cover.
- Hub media route for staged videos (standing fast-follow).
- ES OpenStax line — monitor; if OpenStax ever publishes real ES
  life-science editions, prefer them over LibreTexts derivatives.
