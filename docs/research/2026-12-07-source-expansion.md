# ARCA source-expansion research — pathology depth, public health, administration, preservation mirrors

Date: 2026-12-07 · Researcher: content-source research subagent · Status: research, not a decision
Scope per owner direction (2026-12-06/07): 20+-year disconnected survival — deep
pathology/immunology/microbiology for EMERGING/UNKNOWN illness; public health, emergency
management, civil defense; health-system/hospital administration; community/public-health
angle; bilingual EN/ES strongly preferred; open licenses only (PD, CC-BY, CC-BY-SA,
CC-BY-NC variants; ND = byte-verbatim only); no pirated content; note political-resilience
mirrors for US-government sources.

Already bundled (manifest.yaml, do not duplicate): Wikipedia EN/ES medicine, MedlinePlus
EN/ES, OpenStax EN (A&P 2e, Microbiology, Biology 2e), WHO guidelines EN/ES (IPC, BEC,
Pregnancy complications, AWaRe) + WHO training EN/ES (PEN, IMCI, ANC), CDC Yellow Book +
Field Epi Manual (HTML lanes), CDC Principles of Epidemiology SS1978, FDA Bad Bug Book,
CDC Travelers' Health ZIM, StatPearls, WikEM 2020, Borden military medicine, FAS military
medicine, MIT OCW 8 courses (incl. Human Pathology, Intro Biology, Biochem, Health Info
Systems) + OCW videos, Khan EN/ES, NHS Medicines A–Z, MDWiki, Wikibooks EN/ES, Wikivet,
Medical Sciences SE, TED medicine/surgery, DailyMed/EML formulary. Hesperian = placeholder
(permission pending). OpenLearn = placeholder (Cloudflare-gated).

---

## Verification status (updated 2026-12-07, after tranche-1 implementation findings)

- **Implementation-verified** (tranche-1 build disproved or confirmed claims first-hand):
  - OpenStax Spanish A&P / Biología 2e — **DISPROVEN** (see §2.1): es.openstax.org does not
    resolve (no DNS, zero Wayback snapshots ever); OpenStax's live Wagtail catalog API
    (locale=es) holds exactly 11 Spanish titles, all math/physics/chemistry/stats; the EN
    catalog API has no Spanish editions. The original claim rested on search-engine
    bibliographic snippets (Studocu citations) and is withdrawn as confabulated.
  - CDC emergency-response guide ES edition — CONFIRMED real: direct bitstream
    stacks.cdc.gov/view/cdc/80173/cdc_80173_DS1.pdf (200, application/pdf). The
    "cdcresponseguide.pdf" filename hint in the catalog text was stale.
  - MIT OCW HST.176 zip — CONFIRMED real via the course /download path.
- **Verified live by this research pass (fetched 2026-12-07, quoted in-line below)**:
  WHO iris items 10665/272442 + 10665/336661 + iris.paho.org 10665.2/56398 (license lines);
  WHO publications page /b/78348 (CHW guide); PAHO permissions page (full CC BY-NC-SA 3.0
  IGO terms); FEMA NDEMU IS FAQ (§105 quote, verbatim re-fetch); AHRQ FAQ page 3 (US-only
  public-domain quote, verbatim re-fetch); cdc.gov/labs/bmbl (BMBL 6th ed); EMT Blue Book PDF
  at extranet.who.int (200 application/pdf); CDC Stacks EN + ES guide bitstreams;
  PathologyOutlines copyright page; Medical Aid Films terms page; Hesperian catalog page;
  Sphere IP page; OpenWHO terms; Kiwix OPDS zero-results for q=openstax and q=fema.
- **Still unverified (do not treat as vetted)**:
  - iris EMT item 10665/341857 — reported WHO-side misconfigured (serves the CHW pdf; the
    EMT ships from extranet.who.int instead). My re-fetch returned only a cookie-consent
    shell, so this stands on the implementation report.
  - OCHA "CC BY 4.0 unless otherwise noted" footer — seen in search snippets of
    centre.humdata.org pages; NOT present in the text extraction of pages I fetched. Confirm
    at harvest time before relying on it.
  - LibreTexts / LibreTexts Español per-page CC BY-SA 4.0 footers — page URLs resolve, but
    the license footers came from search snippets, not from my fetch. The per-book audit
    requirement stands regardless.
  - NCBI Bookshelf copyright notice (NBK554842) — page exists but its full notice text was
    not extractable via text fetch; the quoted posture text comes from NLM disclaimer
    reproductions. Per-title checks remain mandatory anyway.
  - MSH terms, UNLP/SEDICI veterinary immunology record, Global Health Media terms,
    NIH Biosafety Manual / NIH rDNA Guidelines companion docs (named as BMBL companions but
    never fetched) — record/snippet evidence only.
  - Preservation-mirror figures (Harvard LiL 16 TB/311k datasets, DataLumos, PEDP tool
    archive dates, Policy Commons) — secondhand via university library guides, not verified
    against the primary sites.
  - All byte-size figures are estimates until first live fetch.

## 1. Prioritized source table

| # | Source | Value | Effort | License | Est. size | Lang | Packaging path |
|---|--------|-------|--------|---------|-----------|------|----------------|
| 1 | WHO iris batch: Managing Epidemics (2018); EMT Blue Book 2e (2021); Quality health services planning guide (2020); Global CHW curriculum guide (2025) | High (outbreak depth + admin + community) | **Low** — existing iris bitstream PDF lane | CC BY-NC-SA 3.0 IGO (per-title, verified below) | ~1–5 MB each | EN + ES (ES editions confirmed for CHW guide + quality guide) | Existing `payload: pdf` iris lane, one source per language |
| 2 | FEMA Independent Study (EMI) core set: IS-100/200/700/800 (NIMS/ICS), IS-907, IS-360, IS-3 radiological, + PDS series | High (emergency mgmt / civil defense / admin school backbone) | Medium — new download lane (course PDFs from training.fema.gov; no Kiwix ZIM exists, OPDS q=fema = 0 results) | **Public domain** (17 U.S.C. §105, EMI FAQ quote below) | ~1–10 MB per course PDF | EN (ES: a few IS courses exist in ES; per-course check) | New `fema-is` lane; per-course manifest entries (same discipline as OCW W2-R7); Wayback fallback per PDF |
| 3 | CDC emergency-response guides: Public Health Emergency Response Guide v2.0 **EN + official ES** (CDC Stacks); BMBL 6th ed (2020, CDC/NIH); NIH Biosafety Manual | High (biosafety depth for unknown pathogens; incident command) | **Low** — plain PDF downloads (CDC Stacks / archive.cdc.gov) | Public domain (CDC "Use of Agency Materials", already quoted in manifest) | Guide ~2 MB; BMBL ~10–15 MB | EN + ES (response guide); EN (BMBL) | Existing `payload: pdf` lane; add Wayback pins |
| 4 | ~~OpenStax ES editions: Anatomía y fisiología; Biología 2e~~ **DISPROVEN 2026-12-07** (implementation): es.openstax.org does not resolve (no DNS, zero Wayback snapshots); OpenStax's live catalog API (locale=es) holds 11 Spanish titles, all math/physics/chem/stats — no A&P, no Biología 2e; EN catalog has no Spanish editions. Original claim rested on search-engine bibliographic snippets. See §2.1 and the structural ES gap below. | — | — | — | — | — | — |
| 5 | MIT OCW HST.176 Cellular and Molecular Immunology (Fall 2005) | High (the immunology gap; existing HST.035 covers pathology) | **Low** — existing ocw-zip lane | CC BY-NC-SA 4.0 (OCW terms, per-course JSON-LD check needed like wave 2) | ~10–30 MB zip | EN | Existing `payload: ocw-zip` lane |
| 6 | PAHO iris ES-native admin/public-health picks (per-title curation: health services management, immunization program management, epidemiological surveillance field guides) | High (ES-native admin corpus, no MT needed) | **Low** — iris.paho.org DSpace REST chain already used in wave 2 | CC BY-NC-SA 3.0 IGO (all PAHO publications, PAHO permissions page quote below) | ~1–5 MB each | ES (some EN/PT) | Existing iris PDF lane pointed at iris.paho.org |
| 7 | WHO/PAHO outbreak-response canon: Framework & toolkit for IPC in outbreak preparedness/readiness/response (2021); COVID-era outbreak modules as reference | Medium-high | **Low** — same iris lane | CC BY-NC-SA 3.0 IGO | ~1–3 MB each | EN + ES | Existing iris lane |
| 8 | Sphere **resources** (non-Handbook downloads on spherestandards.org) | Medium (humanitarian minimum standards: WASH, shelter, food) | Medium — per-item harvest; Handbook itself EXCLUDED (see §2) | CC BY 4.0 (IP page quote below) | ~1–10 MB each | EN (some ES/FR/AR) | New lightweight scrape/download lane; per-item license filter |
| 9 | AHRQ patient-safety & quality corpus (SOPS surveys + action-planning tools, quality indicators docs, PSNet-derived guides) | Medium-high (hospital operations/admin) | Medium — AHRQ site restructure risk (see preservation notes); bulk = many small PDFs | Public domain **in the US** (AHRQ FAQ quote below; "foreign users need permission" caveat — see §4) | ~1–5 MB each | EN | New scrape lane or hand-picked PDF list |
| 10 | LibreTexts / LibreTexts Español (per-book CC; e.g. Microbiología "Sin límites" immunology chapters CC BY-SA 4.0) | Medium (fills ES micro/immuno gap partially) | **High** — license is PER BOOK / PER PAGE; needs per-book audit + own scrape/export lane; no Kiwix ZIM | Mixed CC (CC BY, CC BY-SA, CC BY-NC-SA per page footer); official notice: "Most, but not all, pages in the library have licenses that may allow individuals to make changes, save, and print this book. Carefully consult the applicable license(s)" | ~50–200 MB per book as PDF export | EN + ES | Own lane only; per-book license gate like OCW W2-R7 |
| 11 | Hesperian full catalog (Where There Is No Doctor 2025, Where Women Have No Doctor, A Book for Midwives, Where There Is No Dentist, A Community Guide to Environmental Health, Workers' Guide to Health and Safety, Disabled Village Children, HIV Health and Your Community, Helping Children Who Are Deaf/Blind) | Very high for Tier 1 — **already placeholder-pending-permission** | Low once permission lands; catalog page: languages.hesperian.org/pages/en/pdf.html | hesperian-free-distribution (written permission required — manifest ruling R7 stands) | ~10–20 MB per PDF | EN + ES (+90 languages) | Existing placeholder; this research only extends the title list to request |
| 12 | UN OCHA / humanitarian info management (humanitarianaction.info response plans; HDX-adjacent guidance) | Medium (public-sector/humanitarian admin) | Medium — web content, would need scrape | CC BY 4.0 claimed ("Except where otherwise noted…" — centre.humdata.org footer) — **UNVERIFIED**: footer seen in search snippets only, absent from fetched pages 2026-12-07 | small | EN (some ES) | Scrape lane; low priority vs items 1–6; confirm license on target pages at harvest time |
| 13 | MSH *Managing Drug Supply* / MDS-3 (supply-chain canon; aligns with ERP pack) | High topically | Blocked pending license check — MSH publications historically "free for non-commercial use with attribution" (permission-style, like Hesperian, NOT a CC license); MSH's drug-price-guide site retired 2024-06-30 | Unverified permission-based | ~10 MB PDF | EN (some ES via partners) | Defer: verify current MSH terms or request permission |
| 14 | Medical Aid Films / Global Health Media Project videos | Medium-high (training video, ES dubs exist) | Blocked pending permission — MAF terms: films "remain the copyright of Medical Aid Films… must be used 'in whole' and not altered"; GHM free for non-commercial use; neither grants redistribution in a bundled appliance | Permission-based, not CC | GBs | EN + ES | Defer: draft permission requests (same posture as Hesperian R7) |

Rejected this round (documented so they are not re-litigated):

- **Pathology Outlines** — REJECT. copyrightinfo.html. **VERIFIED 2026-12-07** (page fetched in
full; "Last revised: 16 June 2026"): "Reproduction of any of our databases (including but not
limited to the Directory, Question Bank, Textbook, Jobs, Fellowships, Conferences, and Books)
in any form is strictly prohibited. This includes full or partial reproductions of the
database or individual entries." Text reproduction online AND in print is "strictly
prohibited"; scraping and AI/RAG use are separately banned. (Amusing footnote: their AFIP
image subsets are US-government property and PD — images only, never the text.)
- **OpenWHO** — REJECT for bundling. Terms of use (openwho.org/terms_of_use, fetched live in full 2026-12-07): "You may download content from OpenWHO only for your personal, non-commercial use" and prohibits "reproducing, transferring, selling, reselling, or otherwise misusing any content from OpenWHO." Personal-use license, no redistribution. (Its course topics overlap heavily with WHO iris publications, which ARE redistributable — cover the ground via iris instead.)
- **Sphere Handbook itself** — REJECT as-shipped. spherestandards.org/intellectual-property/ (accessed 2026-12-07): "All rights reserved. This material is copyrighted but may be reproduced without fee for educational purposes… For copying in other circumstances, posting online, reuse in other publications or for translation or adaptation, prior written permission must be obtained." Offline-bundling = "copying in other circumstances" → permission needed (candidate for a Hesperian-style permission request; the Handbook has official ES/FR/AR editions, so it is worth the letter).
- **NCBI Bookshelf generally** — NOT a lane. Bookshelf's own copyright notice (ncbi.nlm.nih.gov/books/about/copyright/, NBK554842) plus the standing NLM disclaimer: NLM-hosted pages that are US-gov creations are public domain, but "this site contains resources which incorporate material contributed or licensed by individuals, companies, or organizations that may be protected by U.S. and foreign copyright laws." Most Bookshelf titles (e.g. Immunobiology 5e, LANGE texts, AHRQ/AGENCY deposits with third-party chapters) are publisher-copyrighted, free-to-read only. StatPearls (already bundled) is the exception that proves the rule: per-book license page must be checked; only titles with an explicit open license (CC) or US-gov authorship qualify. Do not build a Bookshelf scrape lane. (The copyright-notice page itself, ncbi.nlm.nih.gov/books/about/copyright/ = NBK554842, resolves but its full notice text was not extractable via text fetch 2026-12-07 — PARTIAL; the posture quote above comes from NLM disclaimer reproductions. Either way the per-title gate is what governs.)
- **OpenLearn** — remains placeholder (Cloudflare bot gate; wave-2 finding stands).
- **MSD Manuals** — remains excluded per spec ("free-to-read-but-not-redistributable… dropped").

---

## 2. Per-source evidence (quotes + URLs, all accessed 2026-12-07 unless noted)

### 2.1 Pathology / immunology / microbiology depth

**OpenStax ES editions — DISPROVEN (2026-12-07, tranche-1 implementation).** The
claim that OpenStax publishes Spanish *Anatomía y fisiología* and *Biología 2e* editions is
withdrawn. Implementation evidence: (1) es.openstax.org does not resolve — no DNS record and
zero Wayback Machine snapshots ever captured; (2) OpenStax's live Wagtail CMS catalog API with
locale=es returns exactly 11 Spanish titles, all mathematics/physics/chemistry/statistics —
no anatomy & physiology, no biology; (3) the EN catalog API lists no Spanish editions of any
life-science title. The original "evidence" (a site-wide CC footer string and Studocu-style
bibliographic citations naming es.openstax paths) came from search-engine snippets and could
not survive a direct fetch; it is recorded here as a confabulation and a process lesson:
**bibliographic snippets are not evidence — every catalog claim needs a direct fetch or API
check.** The ES Tier-2/3 science-textbook gap this leaves is recorded as a structural gap
below. (Bundled EN OpenStax titles are unaffected.)

**LibreTexts** — license model is per-book and per-page. Official OER notice carried on its
texts: "Most, but not all, pages in the library have licenses that may allow individuals to make
changes, save, and print this book. Carefully consult the applicable license(s) before pursuing
such effects." (LibreTexts standard front-matter, e.g. the 2019 UA Little Rock text mirrored at
readkong.com, and libretexts.info pages.) Español mirror exists: espanol.libretexts.org hosts
e.g. *Microbiología (Sin límites)* whose immunology chapter pages are footed "shared under a
CC BY-SA 4.0 license and was authored, remixed, and/or curated by LibreTexts"
(espanol.libretexts.org/Bookshelves/Biologia/Microbiologia/…/11:-Inmunología — license footer
from search-index evidence; the page itself resolves but the footer did not survive text
extraction when fetched 2026-12-07, so confirm per-page at audit time).
Verdict: viable but requires a per-book (arguably per-page) license audit — same per-item
discipline as OCW ruling W2-R7, at 10× the audit surface. Not a first-tranche item.

**NCBI Bookshelf** — see Rejected list. Key posture quote (NLM/PMC copyright notice as
republished by NCBI): "Information that is created by or for the US government on this site is
within the public domain. Public domain information on the National Library of Medicine (NLM)
Web pages may be freely distributed and copied… NOTE: This site contains resources which
incorporate material contributed or licensed by individuals, companies, or organizations that may
be protected by U.S. and foreign copyright laws."
(ncbi.nlm.nih.gov/books/about/copyright/ = NBK554842; same text carried in NLM E-utilities
disclaimer.) So: per-title gate only.

**BMBL 6th ed.** — *Biosafety in Microbiological and Biomedical Laboratories*, CDC/NIH joint
publication, 6th ed. released 2020-11-17 (HHS Publication No. (CDC) 300859; 5th ed. at
stacks.cdc.gov/view/cdc/5564). Federal work → public-domain-us-gov. CDC's current BMBL
landing page VERIFIED 2026-12-07 (cdc.gov/labs/bmbl fetched — sixth edition, foreword signed
by the CDC Office of Laboratory Safety and NIH Division of Occupational Health and Safety
directors, page dated through Mar. 18, 2026). Directly serves the
"unknown/emerging illness" mandate: risk-assessment methodology, BSL-1–4 containment
practices, agent summary statements. Companions: NIH Biosafety Manual and NIH *Guidelines for
Research Involving Recombinant or Synthetic Nucleic Acid Molecules* (both NIH, PD). BMBL
itself is advisory; CDC hosts the current PDF on cdc.gov/labs/bmbl — add Wayback id_ pins
(political-resilience note in §4).

**MIT OCW HST.176 Cellular and Molecular Immunology (Fall 2005, Shiv Pillai)** —
**VERIFIED 2026-12-07**: course page fetched live (description + lecture-notes resource types
match); course zip confirmed real by the tranche-1 implementation through the course
/download path (that path resolves, HTTP 200 after redirect, re-checked this pass). OCW-wide terms already vetted (manifest wave 2): CC BY-NC-SA 4.0, NC use-based,
MIT name/logo trademark-restricted. Fits the existing ocw-zip lane; needs the standard
per-course JSON-LD + citation/credits check before manifest entry.

**WHO Managing Epidemics: key facts about major deadly diseases (2018)** — iris handle
10665/272442. **VERIFIED 2026-12-07** (iris item page fetched): "License: CC BY-NC-SA 3.0
IGO", 257 p., ISBN 9789241565530. One chapter per
major epidemic-prone disease (cholera, Ebola, YF, measles, meningitis, plague, influenza…) —
exactly the emerging-illness reference shelf. Third-party citation confirms the license line
(PLOS NTD 2019: "Managing epidemics: key facts about major deadly diseases. Geneva: WHO; 2018.
Licence: CC BY-NC-SA 3.0 IGO").

**Structural gap — ES Tier-2/3 science textbooks (pathology / immunology /
microbiology).** There is no OpenStax ES life-science line (DISPROVEN above), and no
human-pathology or human-immunology ES open textbook with a clean license surfaced in this
research. The only in-the-wild candidate is the **LibreTexts Español** derivative layer
(e.g. espanol.libretexts.org's *Microbiología* shelf carrying OpenStax-derived pages with
per-page CC licenses) — deferred: it needs a per-book/per-page license audit and its own
scrape/export lane (same discipline as OCW ruling W2-R7, larger surface). A marginal find,
Universidad Nacional de La Plata (EDULP) *Fundamentos de inmunología en los animales
domésticos* (2024; CC license per the SEDICI repository record, sedici.unlp.edu.ar/handle/10915/177145;
license itself not read first-hand — UNVERIFIED), is veterinary and low priority. Practical
ES coverage today = Wikilibros ES (bundled) + PAHO/WHO ES translations + eventual Hesperian
ES. Long-term options: (a) accept partial coverage via LibreTexts ES after its audit, and/or
(b) an MT-with-label adaptation per the spec's machine-translation posture. Recorded as a
standing gap either way.

### 2.2 Public health / emergency management / civil defense

**FEMA / NDEMU Independent Study** — the decisive quote, training.fema.gov IS FAQ.
**VERIFIED 2026-12-07** (page re-fetched, quote verbatim): "Unless otherwise indicated in the
course materials, under 17 USC § 105
these government produced materials are not afforded copyright protection and are within the
public domain. Changes to original NDEMU content are not authorized by NDEMU. When using
NDEMU curriculum materials or portions thereof, agencies, organizations and individuals should
cite NDEMU as the originator of the material." Note the two conditions: per-course check for
"otherwise indicated" third-party material, and attribution + no-implied-endorsement. Catalog:
training.fema.gov/programs/independent-study/crslist.aspx — IS-100/200/700/800 (NIMS/ICS —
the US incident-command canon every administrator needs), IS-3 (radiological emergency
management), IS-907 (active shooter), IS-360 (mass-casualty prep for schools/houses of worship),
Professional Development Series. Some courses have ES versions (per-course check). No Kiwix
ZIM exists (OPDS q=fema → 0 results, 2026-12-07) → own download lane, per-course manifest
entries, Wayback fallback per PDF. Related PD complements: Ready.gov guides (DHS) and FEMA
"Are You Ready?" — same 17 U.S.C. 105 posture.

**CDC Public Health Emergency Response Guide for State, Local, and Tribal Public Health
Directors v2.0 (2011)** — EN: stacks.cdc.gov/view/cdc/5972; **official Spanish edition exists**:
stacks.cdc.gov/view/cdc/80173. **VERIFIED 2026-12-07**: implementation confirmed the ES
edition's direct bitstream stacks.cdc.gov/view/cdc/80173/cdc_80173_DS1.pdf (HTTP 200,
application/pdf — re-checked by this pass); the EN bitstream
stacks.cdc.gov/view/cdc/5972/cdc_5972_DS1.pdf also 200/application/pdf. Note: the
"cdcresponseguide.pdf" filename appearing in the catalog text is a stale hint — use the
cdc_<id>_DS1.pdf bitstream form. First-24-hours incident playbook; PD under the CDC
agency-materials quote already in the manifest.

**WHO EMT Blue Book** — *Classification and minimum standards for emergency medical teams*,
2nd ed. 2021: "Geneva: World Health Organization; 2021. Licence: CC BY-NC-SA 3.0 IGO"
(extranet.who.int/emt/sites/default/files/BlueBook2021.pdf). **Transport caveat
(implementation-verified 2026-12-07): the iris EMT item 10665/341857 is WHO-side
misconfigured — it serves the CHW curriculum PDF**; the EMT shipped from
extranet.who.int instead. The extranet PDF itself is verified live (HTTP 200,
application/pdf, re-checked 2026-12-07); my re-fetch of the iris item returned only a
cookie-consent shell, so treat iris bitstreams for new titles as fetch-time-verified, never
assumed. The field-hospital/team standards canon — direct civil-defense value.

**Sphere** — see table rows and Rejected list. The clean subset: "Unless otherwise stated,
Sphere resources (except for third party intellectual property within Sphere resources) are
released under the Attribution 4.0 International (CC BY 4.0) creative commons license."
(spherestandards.org/intellectual-property/, fetched live in full 2026-12-07). Handbook itself is
all-rights-reserved (quote in Rejected list); third-party resources on their site are
CC BY-NC-ND 4.0 (verbatim-only if ever used).

**UN OCHA** — reported CC BY 4.0 on its info-management properties: "Except where otherwise
noted, content on this site is licensed under a Creative Commons Attribution 4.0 International
license." **UNVERIFIED**: this footer string came from search snippets of centre.humdata.org
pages and did NOT appear in the text extraction of the pages I fetched 2026-12-07. Treat as
lead, not vetting; confirm on the target pages at harvest time before relying on it.
Value is humanitarian-operations procedure (response plans, cluster coordination) — real but
lower clinical density; medium priority.

**WHO Global curriculum guide for community health workers (2025)** — "Geneva: World Health
Organization; 2025. Licence: CC BY-NC-SA 3.0 IGO" (iris.who.int bitstream — license line from search-index evidence, bytes to be confirmed
at fetch time);
**Spanish edition exists**: "Guía curricular mundial para los agentes de salud comunitarios…
ISBN 978-92-4-012304-5" (iris.who.int bitstream 3e728bea-…, search-index evidence).
**EN publication page VERIFIED 2026-12-07** (who.int/publications/b/78348 fetched — overview
text matches). This is the scaffold document
for the CHW school itself — sequencing + competency framing from WHO. Pairs with the WHO
CHW optimization literature (Belize CHW report cites the same license for derivatives).

### 2.3 Health administration / hospital operations

**AHRQ** — FAQ (ahrq.gov/faqs/index.html?page=3). **VERIFIED 2026-12-07** (page fetched,
quote verbatim): "Many of the materials provided on the AHRQ
website are government works and therefore in the public domain within the United States only.
Such materials may be used and reproduced without special permission within the United States,
but citation of the source is requested. Foreign countries and users who want to make electronic
versions for their websites with global access need to request specific permission to use or
reproduce these materials because the public domain does not extend outside the United States."
SOPS tools carry the shorter form: "These documents are in the public domain and may be used
and reprinted without permission in the United States for noncommercial purposes"
(ahrq.gov/sops/resources/planning-tool). Implication for ARCA: fine if deployment is US-domestic
(the spec says "statewide network"); if ARCA images might circulate internationally, prefer WHO/
PAHO admin titles and treat AHRQ as US-context content. Flag for the owner.

**WHO Quality health services: a planning guide (2020)** — iris 10665/336661.
**VERIFIED 2026-12-07** (item page fetched): "License: CC BY-NC-SA 3.0 IGO"; the page names
the PAHO Spanish edition (iris.paho.org/handle/10665.2/56398), whose own record was also
fetched and identifies it as the official Spanish version (OPS, 2022, DOI
10.37774/9789275325957; PAHO-wide license per the permissions page, §2.3).
The facility-level quality-management planning manual — core L4 content. Same-family
companions worth picking in the same lane: WHO Hospital Safety Index materials, WASH FIT
2nd ed. (WHO/UNICEF 2022, CC BY-NC-SA 3.0 IGO), *Quality immunization services: a planning
guide* (2022).

**PAHO publications generally** — PAHO permissions page
(paho.org/en/publications/permissions-and-licensing). **VERIFIED 2026-12-07** (page fetched,
full quote): "PAHO's open access applies to: all publications published by PAHO CC BY-NC-SA
3.0 IGO; articles or chapters published in non-PAHO publications that are authored or
co-authored by PAHO staff CC BY-NC 3.0 IGO…" and "Permission from PAHO is not required for the
use of PAHO materials issued under the Creative Commons Attribution-NonCommercial-ShareAlike
3.0 Intergovernmental Organization (CC BY-NC-SA 3.0 IGO) license." Caveat on the same page:
third-party-credited material inside PAHO publications still needs the originator's permission.
iris.paho.org is a full DSpace 7 with the same REST bitstream chain already used for
who-training-es — ES-native health-system management, surveillance, immunization-program, and
emergency-department titles at zero new-lane cost.

**MSH Managing Drug Supply / MDS-3** — the supply-chain textbook that matches the ERP pack.
License posture unverified as open: MSH's historic terms are permission-style ("free for
non-commercial use with attribution"), not CC; and MSH is retiring web properties (its drug
price guide site shut 2024-06-30 per msh.org). Defer to a permission request; WHO's own
procurement/logistics guidance (CC BY-NC-SA 3.0 IGO titles on iris) covers part of the ground
license-clean today.

### 2.4 Community / public-health angle

**Hesperian** — free-download catalog page languages.hesperian.org/pages/en/pdf.html.
**VERIFIED 2026-12-07** (page fetched live; it carries Hesperian's "link to this page, not
the PDF" notice — the per-title list itself came from search-index and IIAB-mirror evidence,
so enumerate titles from the live page at permission time). Titles beyond what the placeholder entry names:
*Where There Is No Doctor* (2025 ed., ~500 pp PDF), *Where Women Have No Doctor*, *A Book
for Midwives*, *Where There Is No Dentist*, *A Community Guide to Environmental Health*,
*A Workers' Guide to Health and Safety*, *Disabled Village Children*, *HIV, Health and Your
Community*, *Helping Children Who Are Deaf / Blind*. All are EN+ES (many +90 languages).
License posture unchanged: written permission required (manifest ruling R7); this list is what
the permission request should enumerate. Sizes ~10–20 MB per PDF per language.

**Video training (Medical Aid Films, Global Health Media)** — MAF terms page
(medicalaidfilms.org/terms-of-access-to-our-films/). **VERIFIED 2026-12-07** (page fetched,
quotes verbatim): films are available "for personal and non-commercial use"; "If you would
like to use our films for any other reason or to download them, please contact us to arrange
for a license"; downloads/licensing via license@medicalaidfilms.org; the paid-license criteria
explicitly include "Adding to an existing film library" and "Making available on social media
or any other media including apps and websites"; and "All films streamed and/or downloaded
remain the copyright of Medical Aid Films and/or their Partners. The films must be used 'in
whole' and not altered…" — free viewing, but bundling needs a license, not just permission.
GHM is similar per secondary evidence (free for non-commercial use; redistribution not
granted — its own terms page was NOT fetched, UNVERIFIED). Both have strong ES dub catalogs
and are exactly the Tier 0–2 video layer the spec wants — but both need Hesperian-style
requests before entering the manifest. Draft both letters alongside the pending Hesperian one
(runbook §5c pattern).

### 2.5 Preservation mirrors & political-resilience notes

Licensing posture of mirrored US-gov content: unchanged by the host. 17 U.S.C. §105 makes
federal works public domain "no matter who hosts the bytes" (manifest wave-1 ruling; usa.gov
/government-copyright quote already in license notes). A mirror is a *transport*, and the license
gate applies to the content, not the delivery mechanism (spec §Content sources). Two cautions
that survive mirroring: (a) verify the specific artifact really is a federal work — CDC/FDA pages
can embed third-party-credited figures (Yellow Book wave-2 finding); (b) keep attribution
anyway (CDC "Use of Agency Materials" asks for it).

Mirror/transports that exist today (catalogued 2026-12-07 — NOTE: the items below are
secondhand, mediated by university-library guides; the primary sites were NOT re-fetched this
pass, so treat names/dates as leads):

- **Wayback Machine timestamped `id_` URLs** — already the manifest's fallback pattern
  (fda-emergency-reference, cdc-principles-epidemiology). Keep as the default second transport
  for every US-gov URL. Raw-bytes replay makes it compatible with sha256 pins.
- **CDC's own preservation hosts** — archive.cdc.gov (byte-identical to removed www.cdc.gov
  files, proven for SS1978) and stacks.cdc.gov (catalog of record; also carries the ES
  emergency-response-guide edition). First fallback before Wayback for CDC.
- **archive.org item pins** — the wikem + OCW-video pattern (IA metadata sha1 + our sha256;
  licenseurl re-verified at fetch). Also hosts large CDC dataset mirrors referenced by
  university rescue guides.
- **Harvard Law School Library Innovation Lab data.gov mirror** — full data.gov harvest,
  "16TB collection of over 311,000 datasets" released 2025-02-06 (University of Michigan
  library guide, 2026-12-07). Relevant if ARCA later wants CDC/FDA *datasets* (WONDER,
  openFDA bulk) with an authenticated off-gov copy.
- **DataLumos (ICPSR)** — open-access archive for at-risk US-gov data, "an older version of
  many major datasets, including some from the CDC" (Macalester/UMBC guides).
- **Data Rescue Project + Data Rescue Tracker** (datrescueproject.org) — clearinghouse +
  catalog of who-has-what; **Find Lost Data** searches across the IA CDC mirror, Harvard
  Dataverse, DataLumos, etc. (Vassar/UMich guides). Use these to *locate* a copy when an
  official URL dies, then pin it ourselves.
- **Public Environmental Data Partners / EDGI** — archived CDC screening tools (EJI, SVI,
  CEJST v2 removed 2025-01-22) — environmental-health adjacent, available if wanted.
- **End of Term Web Archive** (archive-it) — whole-of-government web crawls (2012–2024
  cycles); the deepest backstop for vanished CDC/NIH *pages* (vs files).
- **Policy Commons 2025 Open Collection** — rescued policy/report PDFs from orgs that
  removed public information (Mount Holyoke guide).

Recommended standing policy (research suggestion, not a decision): every US-gov source entry
carries (1) official URL, (2) Wayback `id_` pin or IA item, (3) sha256 per staged file — the
exact pattern wave 1 used for fda-emergency-reference and cdc-principles-epidemiology — and
new non-US-gov sources (WHO iris, PAHO iris, OpenStax assets) get a Wayback pin too, since
WHO/PAHO are Geneva/Washington-hosted and outside the US-political blast radius but not
outside link-rot.

---

## 3. Recommended first tranche for the next content wave (value ÷ effort)

1. **WHO iris batch** (item 1 + 7): Managing Epidemics; EMT Blue Book 2e; Quality health
   services planning guide EN+ES; Global CHW curriculum guide EN+ES; IPC-outbreak
   framework/toolkit. Existing lane, all license-verified above, ~6–10 PDFs, EN+ES. Biggest
   capability jump per hour of work: outbreak response + facility quality + the CHW school's
   official scaffold.
2. **CDC/FEMA public-domain batch** (items 2–3): BMBL 6e, NIH Biosafety Manual, CDC
   emergency-response guide EN+ES, and a hand-picked FEMA IS core (IS-100/200/700/800,
   IS-907, IS-360, IS-3 + PDS series). Mostly plain PDFs; the FEMA lane is the only new
   machinery (per-course entries, "unless otherwise indicated" check, NDEMU attribution
   footer, Wayback pins). Fills emergency management / civil defense / administration-school
   backbone that nothing currently bundled covers.
3. ~~OpenStax ES pair~~ **DROPPED (2026-12-07)**: the ES editions were disproven by the
   tranche-1 implementation (see §2.1). ES Tier-2/3 science parity is now a structural gap;
   no replacement source ships this wave (LibreTexts Español audit is deferred).
4. **MIT OCW HST.176 immunology** (item 5): existing ocw-zip lane + standard per-course
   vetting. Closes the immunology half of the pathology/immunology/microbiology triad
   (HST.035 pathology and OpenStax Microbiology EN already bundled).
5. **PAHO ES admin curation** (item 6): 5–10 hand-picked ES-native administration/
   surveillance/immunization-program titles off iris.paho.org. ES administrative depth with
   zero MT.

Deferred: Sphere-resources harvest (needs per-item filter), AHRQ corpus (needs the US-only
public-domain ruling from the owner), LibreTexts ES (per-book audit surface), MSH + video
permissions (letters to MSH, Medical Aid Films, Global Health Media, Sphere — batch with the
pending Hesperian request), OpenWHO (excluded; cover via iris).

## 4. Open questions for the owner (recorded, not decided)

- AHRQ's "public domain within the United States only" caveat: acceptable for a statewide-US
  deployment, but does ARCA expect images to circulate internationally?
- FEMA IS exams/certificates are out of scope (need Login.gov + FEMA SID); ship course
  materials only, with the NDEMU attribution + no-endorsement footer — confirm.
- Permission-letter batch (Hesperian already pending): add Sphere Handbook, MSH, Medical Aid
  Films, Global Health Media? All four are high-value ES-capable sources blocked only on
  written permission.
- ES microbiology/immunology textbook gap (now structural — OpenStax ES disproven):
  fund the LibreTexts Español per-book audit lane, and/or commission an MT-with-label
  adaptation per the spec's MT posture?
