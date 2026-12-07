# ARCA — Autonomous Resilient Care Appliance

ARCA is a fully offline medical reference appliance for clinics with poor
or no connectivity: a Raspberry Pi (or a small x86 mini-PC) that serves a
curated medical library over the local network — a searchable WHO
essential-medicines formulary with FDA labels and Spanish names, plus
Kiwix-served encyclopedias, textbooks, and clinical guidelines — to any
browser on the clinic LAN. No internet is needed, ever, after the image
is built; every page carries a medical disclaimer, and the whole bundle
is rebuilt from pinned, hash-verified sources.

The wave-2 library is 34 ZIMs plus the formulary db (~28 GiB with staged
lecture videos): the wave-1 core (formulary, Wikipedia medicine EN/ES,
OpenStax textbooks, WHO guidelines, FDA/CDC references) plus the Kiwix
catalog wave (Borden military medicine, NHS medicines, MDWiki, Wikibooks,
WikiVet, TED, and more), bilingual MedlinePlus, the CDC Yellow Book and
Field Epidemiology Manual, eight MIT OCW courses, WHO/PAHO training
PDFs, and four bilingual schools curricula. Wave 3 grew the catalog to
37 ZIMs — StatPearls, Khan Academy (lessons + staged videos), and WikEM
(2020 edition) — and added the automatic update machinery (daily
`arca-update.timer`, atomic apply with rollback). The content-quality
wave then rebuilt the eight MIT OCW courses as structured course pages
(real lecture titles in course order) and re-sourced the Borden
Institute scrape as fully-offline per-book ZIMs, guarded by a build-time
link audit. The university wave added a Kolibri LMS (Khan Academy EN +
ES, license-filtered) on the appliance LAN — the hub's University card
links to it — see `docs/pilot-runbook.md` §9–§12, §15, and §16 for the
full coverage report, per-source provenance, license conditions, and the
considered-and-excluded list.

## Quickstart

Everything is driven by the runbook — **[`docs/pilot-runbook.md`](docs/pilot-runbook.md)**:

- **Build the content bundle** (the pipeline): runbook §1 —
  `uv run python -m compendium.pipeline --content-dir data/`
- **Run it as a VM** (no Pi hardware; evaluation laptop or hospital
  mini-PC): runbook §8 — `image/build-vm.sh` + `image/provision-vm.sh`,
  then browse `http://localhost:8081`
- **Build and flash the Pi appliance image** (the clinic unit): runbook
  §2–§4 — `image/build-image.sh data/ compendium-pilot.img`, smoke test,
  clinic handoff

## License-gate philosophy

No content enters the bundle unless its license is on the allowlist in
`licenses.yaml` with redistribution permitted **and** the source declares
`redistributable: true` in `manifest.yaml`; anything else fails the build,
and sources whose permission is still pending stay `placeholder: true`
and are refused at both the pipeline and the image build. Government
sources that vanish from their official URLs are preserved through
timestamp-pinned, hash-verified mirrors (runbook §9, "Preserved
government sources"), so a dead link never silently changes what ships.

## Repository layout

```
manifest.yaml       content sources: URLs, licenses, fallback chains, vetting notes
licenses.yaml       the license allowlist the manifest is gated against
src/compendium/     the pipeline, formulary db builder, and the web hub
tests/              pytest suite (unit + layout/docs contract tests)
docs/               pilot-runbook.md — the operator's manual (build/flash/run/handoff)
image/              appliance builders: build-image.sh (Pi), build-vm.sh (x86 VM),
                    systemd units, smoke test, cloud-init guest installer
data/               pipeline output: formulary.db, zims/, caches (gitignored)
dist/               built compendium wheel (uv build)
```

`docs/pilot-runbook.md` is the single source of truth for operating the
appliance; `image/README.md` covers the on-appliance layout and the
boot-partition host override.
