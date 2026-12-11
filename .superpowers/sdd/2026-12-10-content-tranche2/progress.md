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

(not started — controller reviews spec + plan first)
