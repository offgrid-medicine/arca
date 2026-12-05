# Pilot Runbook — Offline Medical Compendium

How to build the pilot content bundle, assemble a flashable appliance
image, validate it, and hand a unit to a clinic. Validated end-to-end on
2026-12-05 (see "Validated pilot run" at the bottom for the recorded
numbers).

## 1. Build the content bundle

Prerequisites: `uv` on PATH, internet access, ~10 GB free disk.

```bash
uv sync                                   # install the project + deps
uv run python -m compendium.pipeline --content-dir data/
```

The pipeline (`src/compendium/pipeline.py`) runs these stages in order
and logs each one; any stage failure exits non-zero naming the stage:

1. **manifest** — loads `manifest.yaml` through the license gate in
   `licenses.yaml`. Sources marked `placeholder: true` are skipped and
   the skip is logged (currently: `hesperian-guides`, pending written
   redistribution permission — see §5).
2. **fetch-eml** — downloads the eEML full-list page
   (`https://list.essentialmeds.org/`, the WHO's machine-readable 23rd
   EML) into `data/sources/who-eml-en.html`.
3. **fetch-zim** — downloads the Wikipedia medicine ZIMs (~2.3 GB total)
   into `data/zims/`.
4. **eml-parse** — parses ~650 medicines (fails loudly if fewer than 400
   entries parse, i.e. if the eEML layout changed).
5. **es-labels** — one Wikidata SPARQL query for Spanish INN names
   (cached in `data/cache/wikidata_es_labels.json`). Unmatched drugs are
   kept and flagged `missing-es`, never dropped.
6. **dailymed** — fetches one FDA label per drug from the DailyMed v2
   API, throttled to one request per 0.4 s (full run: tens of minutes).
   Cached per drug in `data/cache/dailymed/`; failures are recorded, the
   run always continues.
7. **db-build** — writes `data/formulary.db` (drugs, label sections,
   source versions, failed-label list in `meta`).
8. **zim-build** — Hesperian ZIMs; skipped in the pilot (placeholder).
9. **bundle** — prints the bundle manifest (every artifact with its size
   and sha256, source versions keyed by sha256 for ZIMs) and validates
   the total against the 64 GB budget; writes
   `data/bundle-manifest.json`.

Useful flags:

- `--skip-fetch` — no network at all: reuses the cached eEML page,
  DailyMed/Wikidata caches, and any ZIMs already on disk. Use to rebuild
  the db quickly after code changes.
- `--skip-zim` — skip the multi-GB ZIM downloads/builds.
- `--budget-gb N` — bundle size budget (default 64).

**Resumability:** everything is cached. If a download or the DailyMed
crawl fails partway, just rerun the same command — completed downloads
and per-drug label caches are reused and only the remainder is fetched.

## 2. Flash the appliance image

Prerequisites (build host, x86_64 or arm64 Linux): `sudo`, `curl`,
`xz`, `uv`, `parted`, `e2fsprogs` (`e2fsck`/`resize2fs`), `zimwriterfs`,
`qemu-user-static` + `binfmt-support`.

```bash
image/build-image.sh data/ compendium-pilot.img
```

`data/` is the pipeline's output directory from §1: `formulary.db` at the
top level and the Wikipedia ZIMs under `data/zims/` — exactly where the
pipeline put them, no re-arranging needed. (A `library.xml` in the content
dir is ignored: the kiwix catalog is rebuilt inside the image so its paths
point at `/opt/compendium/zims`.)

The script downloads Raspberry Pi OS Lite (arm64, pinned, checksum-verified),
**grows the image by 8 GB** (`IMAGE_GROW_SIZE`; stock Pi OS Lite leaves only
~1.2–1.5 GB free — the ~2.2 GiB of ZIMs plus venv and apt packages cannot
fit), installs the pinned kiwix-tools release (arm64, sha256-pinned) and the
compendium wheel into a venv inside the image via qemu chroot, copies
`formulary.db` + `zims/*.zim` into `/opt/compendium/`, builds the kiwix
`library.xml`, and enables the `kiwix-serve` (:8080) and `compendium-hub`
(:80) systemd units. It refuses to ship Hesperian content (license gate) and
verifies `kiwix-serve --version` inside the image before finishing.

Flash the image to an SD card (Raspberry Pi Imager, or):

```bash
sudo dd if=compendium-pilot.img of=/dev/sdX bs=4M status=progress
```

## 3. First boot and smoke test

Boot the Pi on the clinic LAN. It comes up as hostname `compendium`
(avahi: `compendium.local`). From any machine on the LAN:

```bash
image/smoke-test.sh compendium.local     # or the unit's IP
```

Checks: hub home page (port 80), hub drug search API
(`/api/drugs?q=paracetamol` must actually find paracetamol), kiwix home
page (port 8080), the kiwix viewer page (`:8080/viewer` — the target of
the hub's encyclopedia links), and one real Wikipedia article
(`/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol` —
namespace-less path; kiwix-serve 3.x / libzim 9 stores articles without
the old `/A/` prefix). All five must pass before the unit ships.

## 4. Handing a unit to a clinic

1. Run the smoke test against the unit on your bench LAN — all checks
   must pass.
2. In a browser, open the hub and **click one hub→Wikipedia link** (any
   tier card's "Open the medical encyclopedia"): it must land on a working
   kiwix viewer. This exercises the `COMPENDIUM_HOST` base URL the way a
   clinic user will; if it fails, set the host override (see
   `image/README.md`: create `compendium-host.conf` on the SD card's boot
   partition — no shell access needed).
3. Label the unit with its hostname (`compendium`) and the bundle build
   date (from `data/bundle-manifest.json` / the db `meta.built_at`).
4. At the clinic: plug into power and the clinic LAN (or a standalone
   router/switch for a closed network). No internet is needed, ever.
5. On any clinic computer/phone on that network, open
   `http://compendium.local/` (or `http://<unit-ip>/`). The hub's five
   tier cards (L0–L4) link to the formulary and the encyclopedias.
6. Show staff the drug search (try "paracetamol" and "paracetamol" in
   Spanish: the same entry is found under both names) and the medical
   disclaimer that renders on every page.
7. Leave the printed disclaimer sheet from the hub footer with the
   clinic lead.

## 5. Hesperian permission action (required before Hesperian content ships)

Hesperian's Open Copyright Policy
(https://hesperian.org/open-copyright-policy/) permits free
non-commercial use but requires **written permission for digital
redistribution**. Until that arrives, `hesperian-guides` stays
`placeholder: true` in `manifest.yaml` and the pipeline and image build
both refuse to ship its content.

**Action:** email `permissions@hesperian.org`. Draft:

> Subject: Permission request — offline digital redistribution of
> Hesperian Health Guides (non-commercial medical appliance)
>
> Dear Hesperian permissions team,
>
> We are building a non-commercial, fully offline medical reference
> appliance (Raspberry Pi on a local Wi-Fi/LAN, no internet access)
> intended for rural clinics with poor connectivity. It is distributed
> at cost, not sold, and carries no advertising.
>
> We would like written permission, per your Open Copyright Policy, to
> redistribute the following titles in digital form (per-chapter PDFs
> packaged as Kiwix ZIM files, served read-only on the appliance's local
> network), in English and Spanish:
>
> - Where There Is No Doctor / Donde no hay doctor
> - Where Women Have No Doctor / Donde no hay doctor para mujeres
> - A Book for Midwives / Un libro para parteras
>
> Each title will carry clear attribution to Hesperian Health Guides, a
> link/reference to hesperian.org, and a notice that no modifications
> were made to the content. We are happy to share the packaging code and
> a sample build, comply with any conditions you set, and pay any
> licensing fee that applies.
>
> Thank you for the work you make freely available — this project exists
> to carry it to clinics that cannot reach it online.
>
> [Name, project contact, address]

When permission arrives: set `placeholder: false` on `hesperian-guides`
in `manifest.yaml` (or delete the flag), rerun the pipeline (the
zim-build stage then fetches the chapter PDFs and builds the ZIMs), and
rebuild the image. Also remove the license-gate refusal in
`image/build-image.sh` (`refusing to ship Hesperian content`) and update
`tests/test_image_layout.py::test_no_hesperian_references_in_image_assets`.

## 6. Known coverage gaps (pilot)

- **DailyMed label coverage.** US labels exist under USAN names; EML
  names are INN. The pipeline applies a small curated INN→USAN alias map
  (`INN_TO_USAN` in `src/compendium/pipeline.py`, ruling R5: paracetamol→
  acetaminophen, salbutamol→albuterol, frusemide→furosemide, etc.;
  fetched under the USAN name, recorded under the INN name so the db
  join works). Drugs still without a label are listed in the db:
  `SELECT value FROM meta WHERE key = 'labels_failed'` (JSON list of INN
  names) — in the validated run 159 of 650: mostly vaccines,
  immunoglobulins, fixed-dose combination products, and drugs not
  marketed in the US. Prodrug/active pairs are deliberately not aliased
  either: carbimazole is NOT mapped to methimazole (a prodrug with
  different potency and dosing), so carbimazole appears in
  `labels_failed` rather than carrying the wrong label. Also note: the
  label is DailyMed's *first* search
  hit for the name, which can be a combination product (e.g. the
  "acetaminophen" hit is a codeine-combination label); treat label text
  as reference, not gospel — the per-page disclaimer says the same.
- **Spanish names.** No official Spanish 23rd EML exists; Spanish names
  come from Wikidata exact en-label matches (ruling R4), queried in
  chunks of 100 with 429 backoff (Wikidata drops oversized queries —
  found and fixed during the validated run). Unmatched drugs are flagged
  `missing-es` in the db (`SELECT COUNT(*) FROM drugs WHERE
  translation_status='missing-es'` — 248 of 805 rows in the validated
  run) and still searchable by English name. EML names with
  parenthetical qualifiers (e.g. "paracetamol (acetaminophen)") often
  miss the exact Wikidata match.
- **Hesperian** excluded until permission (§5).
- **Label sections** cover indications, dosage, warnings,
  contraindications, pregnancy, pediatric/geriatric use only; labels
  whose SPL is image-only store no section rows.

## 7. Validated pilot run (2026-12-05, x86_64 Linux build host)

First end-to-end run of this runbook, verbatim logs in
`.superpowers/sdd/2026-12-05-pilot-bundle/task-9-report.md`.

**Content build** — `uv run python -m compendium.pipeline --content-dir data/`
(~10 min for the DailyMed crawl on first run; reruns reuse caches):

| stage | result |
| --- | --- |
| eEML page | fetched, sha256:241b76dedb0d, 1.2 MiB |
| eEML parse | 805 entries, 650 unique medicines |
| Wikidata ES labels | 430 of 650 unique names matched (557 of 805 drug rows `source-es`, 248 `missing-es`) |
| DailyMed labels | 491 of 650 drugs labeled, 159 failed (list in db `meta.labels_failed`) |
| formulary.db | 10.4 MiB, 805 drug rows, 3661 label-section rows |
| Wikipedia EN ZIM | `wikipedia_en_medicine_maxi_2026-10.zim`, 1.7 GiB (sha256:9a1570f2f346) |
| Wikipedia ES ZIM | `wikipedia_es_medicine_maxi_2026-10.zim`, 447.1 MiB (sha256:692e606f9173) |
| bundle total | 2.2 GiB — within the 64 GB budget |
| Hesperian | skipped (placeholder, ruling R7) |

**Local serving validation** (no sudo on the build host, so the hub ran
on :8081 instead of the appliance's :80):

- kiwix-tools 3.8.2 (linux-x86_64, same pin as `image/build-image.sh`)
  untarred into `data/tools/`; `library.xml` built with `kiwix-manage`.
- `kiwix-serve --port 8080 --library data/library.xml` and
  `python -m compendium.web --db data/formulary.db --port 8081
  --kiwix-base-url http://localhost:8080`.
- The four smoke-test checks were invoked manually against 8081/8080
  (same URLs as `image/smoke-test.sh`, hub port substituted): hub home,
  kiwix home, Wikipedia article, drug search API — **all four ok**.
- Article path verified against the real kiwix-serve:
  `/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol` → **200**,
  `<title>Paracetamol</title>`; the old `/A/Paracetamol` form 302-redirects
  to the namespace-less path. `image/smoke-test.sh` needed no change.

**Bugs found by this run and fixed:** the Task 3 Wikidata fetch sent all
~650 names in one SPARQL query; Wikidata silently drops such oversized
queries (and 429s bursts), so the first run got 0 Spanish labels.
`esnames.py` now chunks at 100 names with pacing and 429/Retry-After
retries — rerun yielded 430 labels.
