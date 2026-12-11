# User Direction Log

A running, dated record of direction from the project owner (rikki) that
isn't already captured in a spec or plan. Specs and SDD ledgers remain the
authority for decisions inside a wave; this file is the cross-wave memory.
Newest first.

## 2026-12-07 — Wraparound vision (why the platform exists)

"The reason I wanted a university hospital in a box model originally was
because of the resiliency of the wraparound model — it produces the next
generations of talent, it heals the sick, and researches emerging ailments
and issues, and the cycle continues and the system is self improving."
Recorded into the platform design's Intent section. Design tie-breaker:
strengthen the cycle over adding a feature.

## 2026-12-07 — Hub chrome consistency + mobile (queued: next hub wave)

- The hub header and the top bar injected into kiwix content pages are
  visually divergent (dark-blue hub chrome vs light content chrome, same
  menu items). They must be **one component** — same tokens, same look,
  same behavior everywhere, including inside /content/.
- The menu must be **mobile responsive** (collapsible/usable at phone
  widths). Nothing in the hub is designed for small screens yet.
- General: keep pushing style/UX consistency across every surface the
  user can land on.

## 2026-12-07 — Identity research must be upstream-driven

The IdP choice is informed by what the OSS platforms we integrate
(Kolibri, the EMR candidates, OpenBoxes, ERPNext) can or will support —
their actual auth surfaces (local-only / LDAP / OIDC client / proxy auth)
are the deciding evidence, not IdP feature lists in the abstract. Applies
to the identity+notify vetting (docs/research/) and the step-4 design
wave: build the upstream-auth matrix first, choose the IdP against it.

## 2026-12-07 — Process: keep memory across sessions

"Take notes of what I ask for and re-use memories from this workspace."
This file + AGENTS.md + specs/ledgers are that memory. Every agent session
reads AGENTS.md first; user asks that outlive a wave land here.

## Standing direction (settled earlier, pointers)

- 64 GB bounds the never-connected core image; on-demand content packs
  beyond it (platform design, user decisions).
- Core vs on-demand assignment is per-source curation: criticality, bytes,
  language coverage, update cadence (platform design).
- No pirated content, ever; license gate with evidence quotes is binding;
  ND content byte-verbatim; IA/torrents fine as transport for open content
  (library spec + session rulings).
- Merge wave PRs and keep iterating (2026-12-06): the controller may merge
  reviewed wave PRs and proceed to the next milestone without check-ins.
- Bilingual EN/ES everywhere user-visible; ES-first where content exists.
- Serve staged videos later (hub media route) — recorded fast-follow.
- Future complementary projects (parked by user): offline LMS beyond
  Kolibri (done via university pack), EMR/HMR with FHIR between sites,
  ERP, transcription, comms (Meshtastic/SDR), telephony/email.

## 2026-12-10 — Reader: embedded PDF.js/EPUB viewer with bundle navigation

Clicking a document inside a content bundle must open an embedded reader,
not a raw file download: PDF via PDF.js, EPUB via epub.js, both with
dark-mode theming and the bundle's own file navigation available beside
the document (sidebar or overlay toggle). Example in the wild:
`/content/<bundle>/<path>/index.html` linking chapter PDFs. Server-side
configurability (default theme, sidebar state) plus per-user override
(localStorage). Assumption recorded (auto mode, no check-in): raw download
stays reachable from the reader chrome; non-PDF/EPUP requests pass through
untouched; vendor assets are fetched once at build time with sha256 pins
(license gate: pdf.js Apache-2.0, epub.js BSD — vet lines required).
