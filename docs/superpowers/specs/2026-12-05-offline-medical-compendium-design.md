# Offline Medical Compendium — Design

Date: 2026-12-05
Status: awaiting approval

## Intent

Build an offline compendium of medical information so that a statewide
network of hospitals, clinics, and health administrative systems can keep
operating when normal infrastructure (internet, supply chains, staffing
pipelines) fails. It must serve everyone from members of the public up
through practicing physicians, pharmacists, technicians, and health
administrators — "an entire university medical library and then some."

Spanish and English are the only required languages for now.

## Goals

- Full-spectrum coverage: first aid / public health → community health
  worker → nurse/technician → physician/pharmacist → hospital operations
  and health administration.
- Bilingual (EN + ES) from day one; every content item carries a language
  tag and untranslated items are visibly marked as such.
- Fully offline operation: content served on a local LAN from cheap
  hardware (Raspberry Pi-class up to a small server), no internet required
  at the point of use.
- Accessible key databases, offline: drug formulary, drug interactions,
  dosing references, essential medicines lists.
- A reproducible content pipeline: sources are re-fetchable, transformable,
  and repackageable so the compendium can be updated when connectivity or
  a build machine is available.
- **Structured learning paths**: role-based curricula (e.g. "community
  health worker," "nurse/technician," "clinical foundations") assembled
  from openly licensed courseware, sequenced into courses and modules,
  and mapped onto the L0–L4 tiers — an offline medical school, not just
  a reference shelf. The organizing concept is a set of **"schools,"**
  one per role, each taking a motivated learner from no or semi
  experience to functional competence:
  - **Community Health Worker school** (L1): foundations → field skills
    → supervised-practice checklists.
  - **Nurse / Technician school** (L2): clinical fundamentals, medication
    administration, lab/imaging technique, ward operations.
  - **Clinical school** (L3): pre-med foundations → clinical medicine →
    pharmacy/compounding — a full physician/pharmacist track.
  - **Administration school** (L4): hospital operations, supply chain,
    staffing, emergency operations.
  Each school is sequenced (module N unlocks the concepts module N+1
  assumes), references the compendium's own content, and ends in
  competency checklists a supervisor can sign off against.
- **Beyond clinical medicine**: public health, emergency management,
  civil defense, and community-level resources — everything medical,
  administrative, and public-sector staff need to know for unforeseen
  circumstances. Training, knowledge, and information are the backbone
  of the whole system; resiliency of a complete medical system of any
  scale is the goal.
- **Deep biomedical sciences for the long haul**: comprehensive
  pathology, immunology, microbiology, epidemiology, and research
  methods. A system that may operate for decades without outside
  connection must let its users *discover* answers to emerging or
  unknown illnesses, not just look up known ones. This is what makes
  the compendium a "university hospital in a box": training any
  specialization, operating hospitals, and supporting medical research.
- Drug manufacturing section focused on **compounding and small-scale
  formulation** from existing APIs/precursors (WHO extemporaneous
  preparation guidance, pharmacopeial methods). Synthesis of active
  ingredients is included only as reference material aimed at trained
  pharmacists/chemists.

## Non-goals

- Real-time telemedicine, patient records, or live clinical decision
  support tied to patient data. (GNU Health / OpenMRS integration may be
  a later project; this one is the library, not the EHR.)
- Languages beyond EN/ES in the first version.
- Guaranteed completeness of any single specialty; curation beats volume.

## Anti-goals (failure even if it "works")

- **Pirated content.** No Z-Library / Anna's Archive / LibGen material.
  A system meant to run state infrastructure cannot be built on content
  that has to be deleted if audited. Only public-domain, openly licensed,
  or explicitly freely distributable sources.
- A pile of disconnected encyclopedias with no structure — the layered,
  audience-aware organization is the point.
- Anything that silently requires internet at the point of use.

## Constraints

- Must run on cheap hardware (target: Raspberry Pi 4/5 class for a
  clinic, x86 mini-PC or small server for a hospital), serving a LAN.
- Content must be redistributable: licenses must permit offline copying
  and redistribution. License per source is recorded in the content
  manifest.
- Storage budget: aim for a core bundle under ~64 GB so it fits on cheap
  SD cards/SSDs; a full bundle may go larger.
- Build/update happens on a connected machine; distribution to sites is
  via downloadable images/USB, with delta updates where practical.

## Approaches considered

1. **Kiwix appliance only.** Stand up `kiwix-serve`, load existing ZIM
   bundles (Wikipedia EN/ES, etc.). Fast and battle-tested, but content
   stays siloed per-encyclopedia with no audience layering or
   cross-linking. Rejected as the whole solution.
2. **Fully custom library.** Own pipeline and own offline web app.
   Maximum coherence, but we would rebuild serving, packaging, and update
   infrastructure that already exists and is proven. Rejected as too much
   reinvention.
3. **Hybrid (chosen).** Kiwix as the serving and distribution backbone;
   our curated, layered, bilingual content built as custom ZIM packages;
   structured databases (formulary, interactions, dosing) as small local
   web services alongside `kiwix-serve`. Proven platform + purpose-built
   content. Chosen by the user.

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│  Site appliance (Pi / mini-PC / server) on hospital LAN  │
│                                                          │
│  ┌─────────────┐  ┌──────────────────┐  ┌────────────┐  │
│  │ kiwix-serve │  │ compendium-hub   │  │ db services│  │
│  │ (ZIM reader)│  │ (landing page,   │  │ - formulary│  │
│  │             │  │  audience layers,│  │ - interact.│  │
│  │             │  │  search portal)  │  │ - dosing   │  │
│  └─────────────┘  └──────────────────┘  └────────────┘  │
│        ZIM files on local storage                        │
└─────────────────────────────────────────────────────────┘
                ▲  USB / LAN image distribution
┌───────────────┴─────────────────────────────────────────┐
│  Build machine (connected): content pipeline            │
│  fetch → normalize → translate-check → package (ZIM/DB) │
└─────────────────────────────────────────────────────────┘
```

### Content layers (audience tiers)

Every content item is tagged with the lowest tier it is written for:

- **L0 Public/first aid** — recognize emergencies, basic first aid,
  hygiene, water/food safety.
- **L1 Community health worker** — Hesperian-style primary care,
  maternal/child health, common illness management.
- **L2 Nurse / technician** — clinical procedures, medication
  administration, lab/imaging technician material, ward operations.
- **L3 Physician / pharmacist** — clinical references, formularies,
  surgical references, compounding/formulation, diagnostics.
- **L4 Administration / operations** — hospital operations, supply chain,
  staffing and training curricula, public-health administration,
  emergency operations planning.

The hub landing page routes users by "who are you?" rather than by
subject, and subject navigation exists underneath for experienced users.

### Content sources (open / redistributable only)

- WHO guidelines, Model Formulary, Essential Medicines List, training
  curricula (EN + ES)
- Hesperian Health Guides (EN + ES, freely distributable editions)
- NCBI Bookshelf, StatPearls, MSD Manuals (free full text)
- WikEM (open emergency medicine)
- CDC / NIH / OpenStax textbooks / OpenAnesthesia
- Global Health Media and Medical Aid Films (training video, offline
  rights permitting)
- Wikipedia/Wikivoyage medical subsets via existing ZIMs (EN + ES)
- Open drug data: DailyMed (NLM bulk), openFDA (public domain), WHO EML
- Internet Archive: public-domain and openly licensed collections only
  (US government publications, public-domain medical classics,
  openly licensed texts)
- Open courseware for the learning paths: MIT OpenCourseWare, OpenLearn
  (Open University), LibreTexts Medicine, Saylor Academy, Khan Academy,
  WHO/MSF training curricula — all CC-licensed or freely redistributable.
  (Coursera's own content is not redistributable and is excluded; the
  same universities' OCW material covers the ground.)
- Transport mechanisms: direct download, bulk data dumps, and torrents —
  torrents are an approved *transport* for open content (e.g. Kiwix's own
  ZIM distribution), never a route around the license gate

Each source gets a manifest entry: name, license, fetch method, languages,
tier mapping, update cadence. The license gate applies to the content,
not the delivery mechanism: a work that is not redistributable stays out
regardless of whether it arrives via HTTP, torrent, or archive.org.

### Databases (offline services)

- **Formulary**: WHO EML + DailyMed structured data, searchable, bilingual
  labels where available.
- **Drug interactions**: from an openly licensed interaction dataset;
  flagged clearly if coverage is partial.
- **Dosing**: weight-based pediatric/adult dosing references derived from
  open formularies, with calculators that run fully client-side.
- All exposed as small local web apps reachable from the hub page; no
  external calls.

### Hardware & distribution

- Reference build targets: Raspberry Pi 5 (clinic), x86 mini-PC
  (hospital). Exact sizing validated during implementation.
- Distribution artifact: a bootable SD-card/disk image per hardware
  target, plus a "content-only" update pack for sites that already run
  the appliance.

## Decided by the user

- Approach C (hybrid Kiwix + curated content + local db services).
- Full-spectrum audience coverage including training-from-zero material.
- EN + ES only for now.
- Offline on cheap hardware is a hard requirement.
- **Governance posture**: no sponsoring authority or medical review board
  yet. Ship with prominent disclaimers and conservative scope (especially
  for dosing calculators and compounding), but structure the pipeline so a
  clinical review/sign-off workflow can be bolted on later without
  rework. Every content item carries source + version metadata so a
  future review board can audit exactly what shipped.
- **Spanish via machine translation**: MT is acceptable and necessary for
  broad ES coverage. Human-translated sources (WHO, Hesperian) are always
  preferred where they exist; MT items carry a visible
  "unverified translation" label in both languages.
- **Access model**: open. No login; the hub routes by self-declared role.
  L3 material (compounding, dosing calculators) is readable by anyone on
  the LAN but carries prominent "trained personnel" warnings. No fake
  security theater.
- **First milestone**: pilot bundle — pipeline + Raspberry Pi image with
  WHO essential medicines/formulary, Hesperian guides, Wikipedia medical
  EN/ES, and the formulary database, deployable to a handful of clinics
  to validate hardware and workflow before scaling content.
- **Curriculum goal**: structured, role-based learning paths built from
  open courseware, giving an offline route from beginner to trained
  clinician/administrator.

## Builder's calls (mine, open to correction)

- Kiwix as backbone; `compendium-hub` as a small static/ASGI web app.
- Tier model L0–L4 as above.
- Compounding-first scope for the drug manufacturing section.
- Python (uv-managed) for the content pipeline.
- Core bundle ≤ ~64 GB target.

- **License gate**: every source passes a redistribution-license review
  before entering the pipeline. Free-to-read-but-not-redistributable
  sources (e.g. MSD Manuals, some NCBI Bookshelf titles) are dropped or
  replaced with openly licensed substitutes; the manifest records the
  outcome. Coverage gaps from dropped sources are documented, not hidden.
- **Field-update posture**: USB/sneakernet-first — signed, atomic images
  with rollback, designed to be updated by non-technical staff. Sites
  with intermittent connectivity may optionally pull delta updates over
  LAN/WAN, but nothing requires it.

## Future complementary projects (explicitly not this project)

Ideas raised during design, recorded so they aren't lost, each needing
its own brainstorm/spec when picked up:

- **Offline LMS "university"**: serve the schools through a LAN/WLAN
  learning platform with enrollment, progress tracking, and assessments,
  fully off-grid (no ISP uplink). Candidate platforms: Kolibri
  (purpose-built for offline learning), Moodle/MoodleBox. The compendium
  appliance is the same hardware pattern; content cross-links both ways.
- **Open-source EMR/HIS**: OpenMRS or GNU Health for patient records and
  hospital operations, integrated with (but separate from) the
  compendium. The compendium remains the library, never the record
  system.
- **Topic expansion beyond medicine**: public-health administration,
  emergency management, civil defense, community resilience resources —
  partially folded into this project's goals; deeper coverage may split
  into its own content project.
- **Medical ERP / logistics**: sourcing, distribution, and production
  planning for everything the medical system consumes (medicines,
  consumables, equipment), able to integrate with EMR/HIS deployments
  across institutional networks when connectivity exists. A massive
  system in its own right; the compendium's L4 administration school is
  where its future operators get trained.

## Left to the builder

- Exact ZIM packaging toolchain and hub page implementation.
- Hardware validation results and final sizing.
- Interaction dataset selection (must be openly licensed).
- Update cadence and delta-update mechanics.
- Order of content source onboarding (pipeline built first, sources added
  incrementally by priority).
