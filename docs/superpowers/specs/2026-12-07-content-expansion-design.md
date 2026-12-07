# Content Expansion Wave (Tranche 1) — Design

Date: 2026-12-07
Status: IMPLEMENTED (2026-12-07; live rebuild + VM validation per plan
`docs/superpowers/plans/2026-12-07-content-tranche1.md`; owner review at
check-in)
Parent: `2026-12-05-offline-medical-compendium-design.md` (library spec)
Evidence base: `docs/research/2026-12-07-source-expansion.md`

## Intent and the why

The owner's direction is a system that may run disconnected for 20+
years: it must let its users *discover* answers to emerging or unknown
illnesses, not just look up known ones. This is the research leg of the
wraparound cycle the owner articulated on 2026-12-07 ("produces the next
generations of talent, heals the sick, and researches emerging ailments
and issues, and the cycle continues") — the compendium is where the
research leg's source material lives.

Today's bundle is strong on clinical reference and training but thin on
exactly the areas a decades-long disconnection punishes: deep
pathology/immunology/microbiology for *unknown* pathogens, the
civil-defense/emergency-management backbone no current source covers, an
ES-native public-health administration corpus, and the community-health
worker school scaffold. The research (2026-12-07) surveyed the open
landscape, verified licenses per title, and recommended a first tranche.
This spec turns that tranche into a buildable wave.

## Goals

- **Emerging/unknown illness depth**: WHO *Managing Epidemics* (the
  outbreak-prone-disease reference shelf), CDC **BMBL 6e** + NIH
  Biosafety Manual (containment and risk-assessment methodology for
  pathogens we have not met yet), MIT OCW **HST.176 Cellular and
  Molecular Immunology** (closes the immunology half of the triad;
  HST.035 pathology and OpenStax Microbiology EN already bundled).
- **Civil-defense / emergency-management backbone**: the FEMA
  Independent Study core (IS-100/200/700/800 NIMS/ICS canon, IS-3
  radiological, IS-907, IS-360, PDS series) and the CDC Public Health
  Emergency Response Guide v2.0 **EN + official ES edition** — first-24-
  hours incident playbooks nothing bundled covers today.
- **Health-system administration, ES-native**: WHO *Quality health
  services* planning guide EN+ES plus a hand-picked set of 5–10 PAHO
  iris titles (health-services management, immunization-program
  management, epidemiological surveillance) — ES administrative depth
  with zero machine translation.
- **Community health**: WHO *Global curriculum guide for community
  health workers* (2025) EN+ES — the official sequencing/competency
  scaffold the CHW school (L1) is built against.
- **ES parity for the science foundation**: OpenStax ES editions of
  *Anatomía y fisiología* and *Biología 2e* via the existing PDF lane.
- **A preservation standing rule** (adopted, see below) so US-government
  sources survive political link-rot, not just link-rot.

## Non-goals

- No new scraping frameworks. Every tranche item ships through an
  existing lane (pdf, ocw-zip) except the one new FEMA lane (a download
  lane, not a scraper).
- No permission-required content. Sphere Handbook, MSH, Medical Aid
  Films, Global Health Media stay out until written permission lands
  (letters batched with Hesperian — see Controller calls).
- No video lanes this tranche (hub media route is still the recorded
  fast-follow; nothing here adds video bytes).
- No translation work. The ES microbiology/immunology gap is recorded,
  not closed (see Known gaps).
- AHRQ corpus — deferred (see Controller calls).

## Approaches considered

1. **Recommended first tranche as one wave (chosen).** Five items,
   ordered value÷effort per the research: WHO iris batch → CDC/FEMA
   public-domain batch → OpenStax ES pair → OCW HST.176 → PAHO ES admin
   curation. Everything except FEMA rides proven lanes; the wave's only
   new machinery is small and well-bounded.
2. **Bigger single wave including deferred items** (LibreTexts ES,
   Sphere resources, AHRQ) — rejected: each carries unresolved gate
   questions (per-book license audit surface, per-item license filter,
   US-only public-domain caveat). They get their own waves after owner
   review of the calls below.
3. **FEMA via scrape or catalog enumeration** — rejected: per-course
   manifest entries with license evidence are the established OCW
   discipline (W2-R7); the EMI catalog page is not a fetch target.

## Design

### Tranche contents and lane mapping

| Source | Lane | Languages | Tiers | Core/on-demand |
|---|---|---|---|---|
| WHO Managing Epidemics (2018) | existing `payload: pdf` (iris bitstream) | en | 3, 4 | **core** — the outbreak canon; bytes are trivial (~1–5 MB) |
| WHO EMT Blue Book 2e (2021) | existing pdf (iris) | en | 2, 3, 4 | **core** — field-hospital/team standards; small |
| WHO Quality health services planning guide (2020) + PAHO ES edition | existing pdf (iris + iris.paho.org) | en, es | 3, 4 | **core** — L4 quality-management manual; small |
| WHO Global CHW curriculum guide (2025) + confirmed ES edition | existing pdf (iris) | en, es | 1, 2, 4 | **core** — the CHW school's official scaffold; small |
| WHO/PAHO IPC-outbreak framework & toolkit (2021) | existing pdf (iris) | en | 2, 3 | **core** — outbreak IPC companion; small |
| FEMA IS core set (IS-100/200/700/800, IS-3, IS-360, IS-907, PDS series) | **new `fema-is` lane** — per-course PDF downloads, one manifest entry per course | en | 1–4 | **core** — the emergency-management backbone; ~50–100 MB total |
| CDC Public Health Emergency Response Guide v2.0 EN + ES (CDC Stacks) | existing pdf | en, es | 3, 4 | **core** — the first-24-hours playbook; ~2 MB ×2 |
| CDC/NIH BMBL 6e (2020) | existing pdf | en | 3 | **core** — the unknown-pathogen containment bible; ~10–15 MB |
| NIH Biosafety Manual (+ NIH rDNA Guidelines companion) | existing pdf | en | 3 | **core** — BMBL's working companion; small |
| OpenStax *Anatomía y fisiología* (ES) | existing pdf (OpenStax assets) | es | 2, 3 | **core** — ES parity for the Tier-2/3 science foundation; ~200–450 MB, largest tranche item but foundational |
| OpenStax *Biología 2e* (ES) | existing pdf | es | 2, 3 | **core** — same justification; ~200–450 MB |
| MIT OCW HST.176 Cellular and Molecular Immunology (Fall 2005) | existing `payload: ocw-zip` + standard per-course vetting | en | 2, 3 | **core** — the immunology gap; ~10–30 MB zip |
| PAHO admin/quality curation (5–10 titles: health services mgmt, immunization program mgmt, epi surveillance field guides) | existing pdf lane pointed at iris.paho.org | es | 3, 4 | **core** — ES-native admin corpus; ~1–5 MB each |

Nothing in this tranche is on-demand: the entire wave is roughly
**1.0–1.2 GB**, all of it high-criticality reference/training material
whose absence an offline appliance cannot recover from. On-demand stays
reserved for the big deferred items (video permissions, LibreTexts ES
books, AHRQ corpus).

### Budget arithmetic (64 GB core)

Current bundle ≈ **28.6 GiB**; the university pack adds ≈ **5 GiB**
(Khan EN/ES media, OCW videos, Kolibri runtime). Post-university
footprint ≈ **33.5 GiB** (validated on the 2026-12-07 live VM build),
leaving ≈ **30 GiB headroom** against the
never-connected core budget (platform design: the 64 GB budget bounds
the never-connected core image only).

Tranche 1 estimated additions:

- WHO/PAHO iris batch (incl. outbreak toolkit): ~10–14 PDFs × 1–5 MB ≈ **~50 MB**
- FEMA IS core set: ~8–10 courses × 1–10 MB ≈ **~100 MB**
- CDC/NIH batch (response guide EN+ES, BMBL 6e, NIH manual): **~30 MB**
- OpenStax ES pair: 2 × 200–450 MB ≈ **~0.6–0.9 GB**
- OCW HST.176 zip: **~10–30 MB**

Total ≈ **1.0–1.2 GB** → post-tranche footprint ≈ 34.7 GiB, ≈ 29 GiB
headroom retained. The tranche is comfortably core-eligible; no item
approaches the curation criteria's on-demand triggers (bytes,
criticality, update cadence — all four PDF lanes are
`update_policy: pinned` material).

### The `fema-is` lane (the wave's only new machinery)

- Per-course manifest entries (same discipline as OCW W2-R7): course
  PDFs downloaded from training.fema.gov, staged via the existing
  generic `payload: pdf` machinery; the "lane" is a naming/manifest
  convention plus the two FEMA-specific checks below, not a new
  framework. No Kiwix ZIM exists (OPDS q=fema = 0 results, 2026-12-07),
  so direct download is the transport.
- **Per-course third-party check**: the EMI FAQ's grant is conditional —
  "Unless otherwise indicated in the course materials" — so each course
  PDF's front matter is checked at vetting time for third-party-credited
  material; any hit is documented in the license_note or the course is
  dropped.
- **NDEMU attribution footer** on every generated index page, plus the
  no-implied-endorsement notice (FEMA/EMI names are attribution text,
  never branding — same posture as the MIT name/logo rule).
- **Course materials only**: exams/certificates need Login.gov + FEMA
  SID and are out of scope (see Controller calls).
- ES: a few IS courses have ES versions; per-course check at plan time,
  ES shipped where it exists.

### Preservation standing rule (adopted)

Every US-government source in the manifest carries, per staged file:
(1) the official URL, (2) a Wayback `id_` timestamp pin or IA item
pin as the second transport, (3) a sha256 pin — the exact pattern wave 1
used for `fda-emergency-reference` and `cdc-principles-epidemiology`.
Non-US-gov tranche sources (WHO/PAHO iris, OpenStax assets) get a
Wayback pin too — Geneva/Washington hosting is outside the US-political
blast radius but not outside link-rot. Documented fallback fetch paths
from the research, in priority order for US-gov content:
`archive.cdc.gov` (byte-identical preserved copies) → `stacks.cdc.gov`
(catalog of record; carries the ES response-guide edition) → Wayback
`id_` pin → archive.org items → DataLumos / Harvard LIL data.gov mirror
(datasets) → End of Term Web Archive (vanished pages). Licensing posture
is unchanged by host: 17 U.S.C. §105 follows the content; the license
gate applies to the content, not the transport.

### License gate (evidence from the research, verbatim)

- WHO/PAHO iris + PAHO titles, CC BY-NC-SA 3.0 IGO (allowlisted):
  "you may copy, redistribute and adapt the work for non-commercial
  purposes, provided the work is appropriately cited" (per-title
  copyright pages + iris dc.rights, verified 2026-12-07); PAHO:
  "PAHO's open access applies to: all publications published by PAHO CC
  BY-NC-SA 3.0 IGO".
- FEMA/NDEMU, public domain: "Unless otherwise indicated in the course
  materials, under 17 USC § 105 these government produced materials are
  not afforded copyright protection and are within the public domain.
  Changes to original NDEMU content are not authorized by NDEMU."
  (training.fema.gov IS FAQ, 2026-12-07).
- CDC/NIH, public domain: CDC "Use of Agency Materials" quote already
  in the manifest (verified 2026-12-06) covers the response guide, BMBL
  (CDC/NIH joint HHS publication), and the NIH Biosafety Manual.
- OpenStax ES: site-wide statement on es.openstax.org book pages —
  "Except where otherwise noted, textbooks on this site are licensed
  under a Creative Commons Attribution-NonCommerical-ShareAlike 4.0
  International License" (2026-12-07); key already allowlisted. The
  served PDFs' copyright pages are re-verified at fetch time (the
  wave-1 lesson: OpenStax current editions moved to BY-NC-SA).
- OCW HST.176: CC BY-NC-SA 4.0 (OCW terms, already vetted); standard
  per-course JSON-LD + citation/credits check before manifest entry.

### Rejected this round — with evidence, do not re-litigate

- **Pathology Outlines** — "Reproduction of any of our databases … in
  any form is strictly prohibited." Free-to-read only; scraping banned.
- **OpenWHO** — "You may download content from OpenWHO only for your
  personal, non-commercial use." No redistribution. Cover the same
  ground via WHO iris publications, which are redistributable.
- **Sphere Handbook** — all rights reserved; offline bundling needs
  written permission (letter candidate; official ES edition exists, so
  it is worth the letter). Sphere *resources* subset (CC BY 4.0) is a
  later wave with a per-item filter.
- **NCBI Bookshelf generally** — most titles are publisher-copyrighted,
  free-to-read; per-title gate only, no Bookshelf scrape lane.
  (StatPearls remains the checked exception.)
- **MSH Managing Drug Supply / MDS-3** — permission-style terms, not
  CC; web properties being retired. Permission request or skip.
- **Medical Aid Films / Global Health Media** — free use, no
  redistribution grant, no derivatives. Permission requests drafted
  with the Hesperian batch.
- (Standing, unchanged: MSD Manuals excluded per the library spec;
  OpenLearn placeholder behind the Cloudflare bot gate.)

### Known gap: ES microbiology/immunology

No open-license Spanish human-pathology or microbiology/immunology
textbook was found. Coverage this wave: OpenStax EN *Microbiology*
(already bundled), OpenStax ES *Anatomía y fisiología* + *Biología 2e*
(foundations), HST.176 EN immunology, Wikilibros ES (bundled), and the
WHO/PAHO ES titles above. The gap is recorded in the coverage docs;
machine-translated adaptation with the spec's "unverified translation"
label is the long-term candidate and is **out of scope** for this wave
(Controller calls).

### Testing

- Unit tests per existing lane patterns, fixture-based, no network
  (conftest kill-switch stands): iris/PAHO bitstream URL→staging with
  `#name.pdf` fragments (existing pdf-lane tests extended with the new
  fixtures); FEMA per-course manifest validation (third-party-credit
  check, attribution footer render); OCW HST.176 structure parse
  through the wave-3 fixture path; link-audit checker coverage for the
  new generated index pages (FEMA, PDF-bundle indexes) — hard-fail on
  absolute external `href`/`src`, same rule as wave 3.
- Pipeline: full `just pipeline` build with the new sources; sha256
  pins backfilled from the live fetch per the manifest header's
  discipline.
- VM smoke: a FEMA IS index page resolves its course PDFs through the
  hub proxy; the ES response guide and ES OpenStax titles open; the
  link-audit smoke step stays green.

## Controller calls (drafted under the 2026-12-07 autonomy mandate; flagged for owner review)

1. **AHRQ caveat → defer AHRQ.** Its public domain is US-only ("the
   public domain does not extend outside the United States"); until the
   owner rules on whether ARCA images circulate internationally, the
   administration lane leans on WHO/PAHO CC-licensed titles.
2. **FEMA scope → course materials only.** IS exams and certificates
   require Login.gov + FEMA SID and are excluded; every page carries
   the NDEMU attribution + no-endorsement footer.
3. **Permission-letter batch → join the pending Hesperian letter.**
   Sphere Handbook, MSH (Managing Drug Supply), Medical Aid Films, and
   Global Health Media requests are drafted alongside Hesperian
   (runbook §5c pattern); the **owner sends** — no request goes out
   without owner sign-off.
4. **ES micro/immuno gap → record + EN-first.** Ship the EN sources,
   document the gap, defer any MT-with-label adaptation to a future
   owner decision.

## Builder's calls (open to correction)

- FEMA set sized at plan time: IS-100/200/700/800, IS-3, IS-360,
  IS-907, plus the PDS series; ES versions where they exist.
- PAHO admin curation: 5–10 titles, hand-picked from iris.paho.org at
  plan time against the administration school's syllabus needs.
- NIH companions (Biosafety Manual, rDNA Guidelines) ride the same
  public-domain pdf lane as BMBL.
- OpenStax ES staged filenames and ZIM naming follow the existing
  per-language conventions (`openstax-anatomia-fisiologia-es` etc.).

## Follow-ups (recorded)

- AHRQ corpus wave once the owner rules on the US-only caveat.
- LibreTexts / LibreTexts Español ES micro/immuno books — per-book
  license audit lane (10× the OCW W2-R7 audit surface), own wave.
- Sphere resources harvest (CC BY 4.0 subset, per-item filter).
- Permission outcomes: Hesperian (pending), Sphere Handbook, MSH,
  Medical Aid Films, Global Health Media — letters drafted, owner sends.
- UN OCHA humanitarian info-management scrape — low priority.
- Hub media route for staged videos (standing fast-follow).
