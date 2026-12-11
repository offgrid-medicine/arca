# Pilot Runbook — Offline Medical Compendium

How to build the pilot content bundle, assemble a flashable appliance
image, validate it, and hand a unit to a clinic. Validated end-to-end on
2026-12-05 (see "Validated pilot run" at the bottom for the recorded
numbers). No Pi hardware? §8 runs the same appliance as an x86 VM.

## 1. Build the content bundle

Prerequisites: `uv` on PATH, internet access, ~65 GB free disk (the
wave-3 bundle is ~32 GiB: ~20 GiB of ZIMs plus ~12 GiB of staged
lecture videos, plus staging caches; add ~50 GB more if you also build
the VM).

```bash
uv sync                                   # install the project + deps
uv run python -m compendium.pipeline --content-dir data/
```

The pipeline (`src/compendium/pipeline.py`) runs these stages in order
and logs each one; any stage failure exits non-zero naming the stage:

1. **manifest** — loads `manifest.yaml` through the license gate in
   `licenses.yaml`. Sources marked `placeholder: true` are skipped and
   the skip is logged (currently: `hesperian-guides`, pending written
   redistribution permission, and `openlearn-health`, license-clean but
   Cloudflare-bot-gated — both with drafted workarounds in §5 and
   findings in each source's `license_note` in `manifest.yaml`).
2. **fetch-eml** — downloads the eEML full-list page
   (`https://list.essentialmeds.org/`, the WHO's machine-readable 23rd
   EML) into `data/sources/who-eml-en.html`.
3. **fetch-zim** — downloads every `payload: zim` source (the Wikipedia
   medicine ZIMs plus the 11 wave-2 Kiwix catalog ZIMs, ~18.5 GiB total)
   into `data/zims/`; hash-pinned files are verified from cache on reruns.
4. **eml-parse** — parses ~650 medicines (fails loudly if fewer than 400
   entries parse, i.e. if the eEML layout changed).
5. **es-labels** — one Wikidata SPARQL query for Spanish INN names
   (cached in `data/cache/wikidata_es_labels.json`). Unmatched drugs are
   kept and flagged `missing-es`, never dropped.
6. **dailymed** — fetches one FDA label per drug from the DailyMed v2
   API, throttled to one request per 0.4 s (full run: tens of minutes).
   Cached per drug in `data/cache/dailymed/`; failures are recorded, the
   run always continues.
7. **zims** — manifest-driven ZIM builds: every non-placeholder
   `payload: pdf` source — the OpenStax textbooks, WHO guideline bundles,
   and FDA/CDC public-health PDFs — is staged into
   `data/staging/<source>/` and built into a ZIM under `data/zims/`
   (`zimwriterfs` required, pinned copy in `data/tools/` or on PATH);
   multi-URL sources fetch through their fallback chains (§9). The one
   `payload: xml` source (`nih-medlineplus-topics`, wave 2) goes through
   the MedlinePlus lane instead: the dated topics XML is staged to
   `data/staging/nih-medlineplus-topics/mplus_topics.xml` (when the
   manifest's pinned date 404s, the newest
   `mplus_topics_YYYY-MM-DD.xml` linked from
   `https://medlineplus.gov/xml.html` is resolved), parsed, rendered to
   offline HTML (no external hyperlinks; EN↔ES pages cross-link), and
   built into TWO ZIMs — `medlineplus_en_2026-12.zim` and
   `medlineplus_es_2026-12.zim` — via `zimscraperlib` (no zimwriterfs).
   The two `payload: html` sources (`cdc-yellow-book`,
   `cdc-field-epi-manual`, wave 2) go through the HTML scrape lane: each
   manual's index page is fetched, chapter links matching the manifest's
   `link_regex` are scraped sequentially (≥0.5 s politeness delay), each
   chapter's `div#content` is rendered offline (no external hyperlinks;
   same-manual links rewritten local; attribution footer on every page),
   and the pages are staged to `data/staging/<source>/` (so
   `--skip-fetch` rebuilds offline) and built into one ZIM per manual —
   `publichealth_cdc_yellow_book_en_2026-12.zim` and
   `publichealth_cdc_field_epi_manual_en_2026-12.zim` — via
   `zimscraperlib`. Scrape failures are loud (missing `div#content`,
   zero pages, unreachable index): never a partial or empty ZIM, and no
   Wayback fallback for multi-page scrapes. The eight `payload: ocw-zip`
   sources (MIT OpenCourseWare course zips, wave 2) are fetched per
   manifest URL, their files extracted (safe names only, 500 MB
   per-course cap, content-hash filename prefixes stripped), and built
   into one `ocw_<slug>_en_2026-12.zim` per course. Since the
   content-quality wave (§15) the build is **structured**: the lane
   parses the course zip's own metadata (`resources/*/data.json`) into
   sections with real lecture titles in course order, transcripts
   attached to their lecture and syllabus/course-info pages re-rendered
   offline; a zip without that structure degrades to the old flat PDF
   index (logged, never a failed build). The one
   `payload: borden-books` source (`borden-military-medicine`) goes
   through the Borden book lane (§15): its pinned Kiwix zimit ZIM is
   fetched under its own filename into `data/staging/` as a **build
   input — never shipped, never in zims.json** — and each book page in
   the scrape is re-packaged into its own fully-offline
   `borden_<slug>_en_<edition>.zim`. Two bespoke
   wave-3 lanes run after the generic dispatch: **statpearls** (the
   manifest's `statpearls` entry, `payload: api`) enumerates chapters via
   NCBI E-utilities, fetches each Bookshelf chapter page at ≤3 rps into a
   resumable cache (`data/cache/statpearls/`), and builds
   `statpearls_en_all_2026-12.zim` with chapter article HTML unaltered
   (CC BY-NC-ND 4.0); and **khan** (the `khan-*` entries, `payload: api`)
   downloads the official Kolibri Studio channel database, keeps ONLY
   nodes licensed exactly CC BY-NC-SA (partner "Special Permissions"
   content — all exercises — is dropped before any render), renders
   `khan_academy_en_all_2026-12.zim`, and stages verified media files
   under `data/media/khan/` capped at an 8 GiB budget.
8. **media** — stages the `payload: video` sources (wave 2: OCW lecture
   videos from official MIT OpenCourseWare Internet Archive uploads,
   license re-verified per item at fetch time) into
   `data/media/<course-slug>/` with per-file sha256 pins — **no ZIM
   build** (ruling W2-R11: store now, serve later; see §10). A 20 GB
   video budget is enforced inside the stage, in manifest priority order.
9. **db-build** — writes `data/formulary.db` (drugs, label sections,
   source versions including every ZIM's sha256, failed-label list in
   `meta`).
10. **bundle** — prints the bundle manifest (every artifact with its size
   and sha256, source versions keyed by sha256 for ZIMs) and validates
   the total against the 64 GB budget; writes
   `data/bundle-manifest.json`. Also writes the hub's
   `data/zims/zims.json` catalog (schema v3 — every entry carries the
   source's `content_type` as `type` plus `kind: zim`, and each staged
   media collection appears as a `kind: media` entry; §14). A
   `--skip-zim` run never touches the catalog.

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
top level and every ZIM under `data/zims/` (Wikipedia EN/ES plus the
wave-1 OpenStax/WHO/public-health ZIMs, the wave-2 catalog, MedlinePlus,
CDC-manual, OCW, and WHO-training ZIMs, and the wave-3 StatPearls, Khan
Academy, and WikEM (2020 edition) ZIMs — 37 ZIMs total) — exactly where
the pipeline put them, no re-arranging needed. (A `library.xml` in the
content dir is ignored: the kiwix catalog is rebuilt inside the image so
its paths point at `/opt/compendium/zims`.) Staged lecture videos under
`data/media/` are NOT copied into the image (not yet served — §10).

The script downloads Raspberry Pi OS Lite (arm64, pinned, checksum-verified),
**grows the image by 40 GB** (`IMAGE_GROW_SIZE`; stock Pi OS Lite leaves only
~1.2–1.5 GB free — the ~20 GiB of wave-2 ZIMs plus venv and apt packages
cannot fit), installs the pinned kiwix-tools release (arm64, sha256-pinned)
and the compendium wheel into a venv inside the image via qemu chroot, copies
`formulary.db` + `zims/*.zim` into `/opt/compendium/`, builds the kiwix
`library.xml`, and enables the `kiwix-serve` (:8080, localhost only —
reached through the hub's `/content/` proxy) and `compendium-hub`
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
(`/api/drugs?q=paracetamol` must actually find paracetamol), and one real
Wikipedia article fetched **through the hub's `/content/` proxy**
(`/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol` —
namespace-less path; kiwix-serve 3.x / libzim 9 stores articles without
the old `/A/` prefix), including that the injected hub top bar is present
in the response. kiwix-serve itself binds localhost on the appliance, so
the proxy is the only reading path. All checks must pass before the unit
ships.

## 4. Handing a unit to a clinic

1. Run the smoke test against the unit on your bench LAN — all checks
   must pass.
2. In a browser, open the hub and **click one hub→Wikipedia link**: it
   must land on a working article inside the wrapped reading view (hub top
   bar on top, relative assets loading). Library links are same-origin
   `/content/…` URLs served by the hub's proxy to the localhost-bound
   kiwix-serve, so they work from any client that can reach the hub — no
   per-site host override exists anymore.
3. Label the unit with its hostname (`compendium`) and the bundle build
   date (from `data/bundle-manifest.json` / the db `meta.built_at`).
4. At the clinic: plug into power and the clinic LAN (or a standalone
   router/switch for a closed network). No internet is needed, ever.
5. On any clinic computer/phone on that network, open
   `http://compendium.local/` (or `http://<unit-ip>/`). The home page is
   search-first (§14): one unified search box, the school cards, a tools
   row (formulary, faceted library browse), and the language-layered
   library list with EN/ES badges.
6. Show staff the unified search (try "paracetamol" in English and in
   Spanish: the same formulary entry is found under both names, and the
   library section below the drug hits full-text-searches every ZIM) and
   the medical disclaimer that renders on every page.
7. Leave the printed disclaimer sheet from the hub footer with the
   clinic lead.

## 5. Permission requests (required before restricted content ships)

### 5a. Hesperian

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

### 5b. MSF (Médecins Sans Frontières) guidelines

MSF's clinical guidelines (https://guidelines.msf.org/, English and
Spanish sites) are the standard field-medicine reference for exactly the
settings this appliance targets — but they are published **all rights
reserved** (no open license, no bulk download terms), so they stay out
of the bundle (§10, "Considered and excluded") until MSF grants written
permission. No manifest entry exists yet; add one only after permission
arrives.

**Action:** email the MSF guidelines team. Draft:

> Subject: Permission request — offline digital redistribution of MSF
> clinical guidelines (non-commercial humanitarian appliance)
>
> Dear MSF guidelines team,
>
> We are building ARCA, a non-commercial, fully offline medical
> reference appliance (a small computer on a local Wi-Fi/LAN, no
> internet access) intended for rural clinics and humanitarian settings
> with poor connectivity. It is distributed at cost, not sold, and
> carries no advertising.
>
> Your clinical guidelines are the reference our users would reach for
> first, but they cannot reach guidelines.msf.org from where they work.
> We would like written permission to redistribute the MSF clinical
> guidelines in digital form — packaged as Kiwix ZIM files and served
> read-only on the appliance's local network — in English and Spanish,
> byte-verbatim and unmodified.
>
> Every page would carry clear attribution to Médecins Sans Frontières,
> a reference to guidelines.msf.org, the edition/date of the content,
> and a notice that no modifications were made. We are happy to share
> the packaging code and a sample build, comply with any conditions you
> set (including update cadence or content selection), and pay any
> licensing fee that applies.
>
> Thank you for making these guidelines freely readable online — this
> project exists to carry them to the clinics that cannot reach them.
>
> [Name, project contact, address]

When permission arrives: add an MSF source to `manifest.yaml` with the
license key MSF's grant specifies (a new `licenses.yaml` entry recording
the written permission), build through the HTML scrape or PDF lane as
the granted form dictates, and update §10's exclusions table.

### 5c. WikEM (OpenEM Foundation)

WikEM's content is CC BY-SA (copyright page says 4.0, Terms of Use say
3.0 — the stricter reading governs and both permit redistribution), but
its Terms of Use **prohibit automated bulk harvesting without written
consent**. Kiwix removed WikEM from its catalog, so the newest
obtainable artifact is the 2020-06 Kiwix-built ZIM, which ARCA ships
via archive.org as transport, clearly labeled "2020 edition" (ruling
W3-R5). That edition is years old; a fresh scrape or official dump is
the only compliant path to current content.

**Action:** email the OpenEM Foundation (WikEM's steward,
openem.org). Draft:

> Subject: Consent request — offline redistribution and fresh dump of
> WikEM content (non-commercial medical appliance)
>
> Dear OpenEM Foundation team,
>
> We are building ARCA, a non-commercial, fully offline medical
> reference appliance (a small computer on a local Wi-Fi/LAN, no
> internet access) intended for rural clinics with poor connectivity.
> It is distributed at cost, not sold, and carries no advertising.
>
> We currently ship the pre-built Kiwix ZIM of WikEM
> (wikem_en_all_maxi_2020-06, obtained via archive.org) — the newest
> artifact we could obtain, since WikEM is no longer in the Kiwix
> catalog. A 2020 snapshot of emergency-medicine guidance is better
> than none, but our users deserve current content.
>
> We therefore request written consent, per your Terms of Use, for
> EITHER of the following, whichever you prefer:
>
> 1. A fresh scrape of wikem.org using mwoffliner (the standard Kiwix
>    MediaWiki scraper), rate-limited and scheduled at your
>    convenience; or
> 2. An official content dump or current ZIM export, if one exists.
>
> The content would be packaged as a Kiwix ZIM and served read-only on
> the appliance's local network. In full compliance with CC BY-SA we
> would provide clear attribution to WikEM and the OpenEM Foundation on
> every surface where the content appears, license our redistribution
> under the same share-alike terms, and make no claim of endorsement by
> WikEM or OpenEM. We are happy to share the packaging code and a
> sample build, and to comply with any further conditions you set.
>
> Thank you for maintaining a reference the emergency-medicine
> community relies on — this project exists to carry it to clinics
> that cannot reach it online.
>
> [Name, project contact, address]

When consent arrives: rerun the scrape/dump through the pipeline,
re-pin `expected_sha256` on the `wikem` manifest entry, update the
title's edition label, and record the grant in the entry's
`license_note`.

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
- **CDC HTML manuals** — the CDC Yellow Book and the CDC Field
  Epidemiology Manual publish current editions as HTML-only (no official
  or archived PDF exists), so they ship via the wave-2 HTML scrape lane
  (§7 step 7): the pipeline scrapes each manual's index page and builds
  one ZIM per manual. No Wayback fallback for multi-page scrapes — an
  unreachable index is a loud stage failure. (The third wave-1
  placeholder, MedlinePlus, shipped in wave 2 via the XML lane.)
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

## 8. Run the appliance as a VM (no Pi hardware)

The same appliance as an x86_64 VM, built and provisioned entirely
unprivileged on a Linux host. Where it fits: the **Pi image (§2) is the
clinic unit**; the VM is for **evaluation on a laptop and for a hospital
mini-PC** that can't take a Pi.

### Prerequisites (build host)

- Linux with `qemu-system-x86_64`, `qemu-img`, `genisoimage`,
  `ssh-keygen`, `curl`, `sha256sum`, `sed` (Debian/Ubuntu:
  `apt install qemu-system-x86 qemu-utils genisoimage`).
- **KVM**: `/dev/kvm` readable (add your user to the `kvm` group).
  `image/build-vm.sh` refuses to boot without it — there is no
  software-emulation fallback in the script.
- Resources: the guest gets **4 GiB RAM** (2 vCPU); keep **~50 GiB free
  disk** under `data/vm/` (40 GiB overlay disk + base image + tarballs).
- The content bundle from §1 and the wheel:

```bash
uv run python -m compendium.pipeline --content-dir data/   # if not already run
uv build                                                   # dist/compendium-*-py3-none-any.whl
```

**Network:** the host needs outbound internet twice — once for
`build-vm.sh` (downloads the pinned Debian 12 base image and the pinned
kiwix-tools x86_64 tarball, both sha256-verified) and once during
provisioning (the guest runs `apt-get`, downloads `uv` and a managed
CPython 3.12, and pip-installs the wheel's dependencies). **The running
appliance needs no internet at all**, same as the Pi.

### Build, provision, browse, stop

```bash
image/build-vm.sh            # build (idempotent) and boot the VM
image/provision-vm.sh        # provision over ssh (default content dir: data/)
```

`provision-vm.sh --content-dir DIR` overrides the content location; the
directory must already exist and follow the pipeline layout from §1 —
`formulary.db` at the top level and all ZIMs under `zims/`. For an image
with no baked content at all, build with `image/build-vm.sh --bare`
instead — §11 covers that shape and its update flow.

Then, from the host:

```bash
# browse the appliance
#   hub:          http://localhost:8081   (kiwix content at /content/…)
#   university:   http://localhost:8082   (Kolibri, university pack)
#   (kiwix-serve binds the guest's loopback — debug it over ssh)

# smoke test — the same checks as §3, through the localhost forward
HUB_PORT=8081 image/smoke-test.sh 127.0.0.1

# shut the VM down
image/build-vm.sh --stop
```

What `build-vm.sh` does: downloads the pinned Debian 12 genericcloud
amd64 base image and kiwix-tools (both sha256-verified), creates a qcow2
overlay at `data/vm/arca-vm.qcow2` (40 GiB — `VM_DISK_SIZE` — sized for
the ~20 GiB of wave-2 ZIMs plus packages and logs; cloud-init grows the
rootfs to fill it on first boot), generates an ed25519 ssh keypair at
`data/vm/ssh_key`, renders a cloud-init seed, and boots headless with
localhost-only forwards: `2222→22` (ssh), `8081→80` (hub), `8082→8082`
(Kolibri university). kiwix-serve
binds the guest's loopback (the hub's `/content/` proxy is the only
reading path), so there is deliberately no 8080 forward — debug kiwix by
ssh-ing in and curling `http://127.0.0.1:8080/` inside the guest. Kolibri
binds the guest LAN (the university pack's designed posture), so its 8082
forward works — the hub's University card (`/learn/`) redirects there. It
prints the exact ssh command at the end
(`arca@127.0.0.1 -p 2222` with the generated key). All artifacts live
under `data/vm/` (gitignored).

**Rebuilding the VM disk fresh (e.g. after the 8 GiB → 40 GiB sizing
change):** `image/build-vm.sh --stop`, delete the old overlay
(`rm data/vm/arca-vm.qcow2`), then `image/build-vm.sh` +
`image/provision-vm.sh`. An existing overlay can instead be grown in
place (`qemu-img resize data/vm/arca-vm.qcow2 40G`, then growpart/resize2fs
inside the guest), but a fresh rebuild is the tested path — the base
image and kiwix tarball are cached, so only provisioning re-runs.

**Re-provisioning is idempotent and fast.** `provision-vm.sh` gates on
`cloud-init status --wait`, skips re-copying content the guest already
has (the ~20 GiB of wave-2 ZIMs are compared by size), reinstalls the
wheel, restarts both services, and health-checks the hub and its
`/content/` proxy chain on 8081.
Re-running it after a wheel rebuild or unit edit takes seconds (~8 s
when nothing changed) — that is the iteration loop, no rebuild needed.

### Handing the appliance over as a VM

For an evaluation machine or a hospital mini-PC (clinics still get the
Pi), export the disk and hand over one file plus one command. The qcow2
is an overlay with a backing file, so flatten it first — do not just
copy `data/vm/arca-vm.qcow2`:

**Before exporting, revoke your own access:** the exported disk keeps the
`arca` user with passwordless sudo **and your build host's ssh key** in
`/home/arca/.ssh/authorized_keys`. If the recipient shouldn't have shell
access as you, delete that file inside the guest first (`rm
/home/arca/.ssh/authorized_keys`) — or rebuild the seed with *their*
public key instead of yours.

```bash
qemu-img convert -O qcow2 data/vm/arca-vm.qcow2 arca-appliance.qcow2
```

Save as `run-vm.sh` next to the exported disk and run it:

```bash
qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 4096 -display none -drive file=arca-appliance.qcow2,if=virtio,format=qcow2 -netdev user,id=net0,hostfwd=tcp::8081-:80 -device virtio-net-pci,netdev=net0
```

- `-enable-kvm` is strongly recommended; it runs without KVM but very
  slowly (drop `-enable-kvm -cpu host` on a target with no KVM).
- The forward binds all interfaces, so other machines on the LAN browse
  `http://<host-ip>:8081/`. Library links are same-origin `/content/…`
  URLs served by the hub's proxy, so remote clients need no extra
  configuration.
- Verify with the smoke test against the host's address:
  `HUB_PORT=8081 image/smoke-test.sh <host-ip>`.

## 9. Wave-1 library: coverage, licenses, and preserved sources

Expanded-sources wave 1 (2026-12-05) grew the bundle from the pilot's
3 artifacts (2.2 GiB) to **10 artifacts, 3.35 GiB**. The source of truth
is `data/bundle-manifest.json`, written by the bundle stage: every
artifact with its size, sha256, and provenance (for built ZIMs, the
sha256 and URL of every input PDF). All ten artifacts are served by the
appliance: the hub answers on :80 with the formulary, and the nine ZIMs
are read through the hub's `/content/` proxy (kiwix-serve itself binds
localhost — §14).

### What's in the library now

| artifact | contents | license |
| --- | --- | --- |
| `formulary.db` (10.4 MiB) | 805 drug rows from the 23rd WHO EML, 491 DailyMed FDA labels, Spanish names from Wikidata | who-free-use / public-domain-us-gov / CC0 |
| `wikipedia_en_medicine_maxi_2026-10.zim` (1.74 GiB) | Wikipedia medicine, English (kiwix build) | CC BY-SA 4.0 |
| `wikipedia_es_medicine_maxi_2026-10.zim` (447.1 MiB) | Wikipedia medicine, Spanish (kiwix build) | CC BY-SA 4.0 |
| `openstax_anatomy_physiology_en_2026-12.zim` (454.3 MiB) | OpenStax Anatomy and Physiology 2e | CC BY-NC-SA 4.0 |
| `openstax_microbiology_en_2026-12.zim` (317.5 MiB) | OpenStax Microbiology | CC BY-NC-SA 4.0 |
| `openstax_biology_2e_en_2026-12.zim` (382.8 MiB) | OpenStax Biology 2e | CC BY-NC-SA 4.0 |
| `who_guidelines_en_2026-12.zim` (20.8 MiB) | WHO Guidelines (English): core components of infection prevention and control programmes (2016); Basic Emergency Care (2018, WHO/ICRC); Managing complications in pregnancy and childbirth, 2nd ed (2017); the WHO AWaRe antibiotic book (2022) | CC BY-NC-SA 3.0 IGO |
| `who_guidelines_es_2026-12.zim` (4.6 MiB) | WHO Guidelines (Spanish): the IPC and Basic Emergency Care titles above (PAHO 2017 / PAHO-WHO·ICRC 2020 editions) | CC BY-NC-SA 3.0 IGO |
| `publichealth_fda_emergency_reference_en_2026-12.zim` (5.1 MiB) | FDA Bad Bug Book, 2nd ed (foodborne outbreak reference) | public domain (US gov) |
| `publichealth_cdc_principles_epidemiology_en_2026-12.zim` (6.1 MiB) | CDC Principles of Epidemiology (SS1978, 3rd ed) | public domain (US gov) |

Per-source provenance — the exact URLs, edition stamps, byte sizes, and
the license text verified from each document's copyright page — lives in
`manifest.yaml` (`license_note` on each source) and, for the built ZIMs,
in the `inputs` of each artifact in `data/bundle-manifest.json`.

### Licenses and the non-commercial condition

Most of the bundle is permissive: Wikipedia is CC BY-SA 4.0 (commercial
use allowed with share-alike), and the FDA/CDC/NLM material is US federal
public domain. Two families are **non-commercial**:

- the three OpenStax textbooks are **CC BY-NC-SA 4.0**, and
- the WHO guideline PDFs are **CC BY-NC-SA 3.0 IGO**.

Both licenses permit redistribution with **attribution** and
**share-alike** (derivative bundles carry the same license) **for
non-commercial purposes only**. For deployers this means: public
hospitals, clinics, ministries, NGOs, and universities can run, copy,
and hand out the appliance and its images freely — that is exactly the
use these licenses exist for, and each ZIM's front page already carries
the attribution. A **commercial reseller could not sell** the bundle or
bake it into a paid product without separate permission from OpenStax
and WHO. If your deployment is commercial, strip the OpenStax and WHO
sources from `manifest.yaml` before building (the license gate makes
each source independently removable) and the remaining bundle is
commercially redistributable.

### Preserved government sources

Government sources rot: agencies reorganize their sites and URLs die.
The public-health lane therefore uses a **fallback chain** per source
(the `urls:` list in `manifest.yaml`):

1. the **official URL first**;
2. failing that, a **timestamp-pinned Wayback Machine capture** of the
   official URL in `id_` form (`web.archive.org/web/<timestamp>id_/...`),
   which serves the original bytes rather than Wayback's rewritten HTML;
3. every candidate is verified live before pinning (HTTP 200/206 plus
   `%PDF` magic), and the fetched bytes are **hash-pinned**: each staged
   file has a per-file `sha256:` pin (staged filename → digest) in its
   `manifest.yaml` entry. The fetcher verifies the pin on every fresh
   download **and** on every cache reuse — a mirror that silently serves
   different bytes is a hard `FetchError` naming the file, the expected
   and actual digests, and the URL that served them. The first-ever fetch
   of a file that has no pin yet is not blocked: its digest is recorded
   in the stage log and in `data/bundle-manifest.json`, and is then
   backfilled into `manifest.yaml` (which is exactly how the current pins
   were produced).

This is license-clean because US federal government works are public
domain (17 U.S.C. §105) no matter who hosts the bytes: a mirror is a
transport, not a licensor.

**The SS1978 story** is the concrete example. CDC's *Principles of
Epidemiology in Public Health Practice* (SS1978, 3rd ed) lived at
`www.cdc.gov/csels/dsepd/ss1978/SS1978.pdf` — that official URL now
**404s** (verified 2026-12-05). The manifest's first candidate is CDC's
own archive host, `archive.cdc.gov`; the second is a timestamp-pinned
Wayback capture of the removed original. Full downloads from both were
compared and are **byte-identical** (sha256
`30256d4fa0d56481e6b55ae91eb2b45452ccca0c035ebdecc6ede3b7c7d8ee8b`), so
the mirror provably carries the original bytes.

**Mirrors used in this build** (all pins live-verified 2026-12-05):

| source | bytes fetched from | pinned fallback |
| --- | --- | --- |
| FDA Bad Bug Book 2e | official `fda.gov` URL (live) | Wayback pin `20251223221914` |
| CDC Principles of Epidemiology (SS1978) | `archive.cdc.gov` (CDC's own archive) | Wayback pin `20230519060949` of the 404'd original |

### Placeholders and coverage gaps (wave-1 additions)

- **Hesperian** — written redistribution permission still pending;
  drafted request email in §5.
- **CDC Yellow Book** and **CDC Field Epidemiology Manual** — SHIPPED in
  wave 2 via the HTML scrape lane (§7 step 7): both are real `payload:
  html` sources building `publichealth_cdc_yellow_book_en_2026-12.zim`
  (105 chapters) and `publichealth_cdc_field_epi_manual_en_2026-12.zim`
  (25 chapters), with US-government-work attribution in every page
  footer and ZIM index.
- **MedlinePlus** — SHIPPED in wave 2 via the XML lane (§7 step 7):
  `nih-medlineplus-topics` is a real `payload: xml` source building
  `medlineplus_en_2026-12.zim` and `medlineplus_es_2026-12.zim` with the
  required "Information from MedlinePlus.gov" attribution in every page
  footer and ZIM index.
- **DailyMed label coverage** — 159 of 650 drugs still unlabeled
  (§6 has the breakdown and the db query).
- **Spanish names** — 248 of 805 drug rows flagged `missing-es` (§6).

## 10. Wave-2 library: coverage, licenses, exclusions, and refresh

Expanded-sources wave 2 (2026-12-05 → 2026-12-06) grew the bundle from
wave-1's 10 artifacts / 3.35 GiB to **147 artifacts, 27.92 GiB** (34 ZIMs
totaling 19.97 GiB, 112 staged lecture-video files totaling 7.94 GiB, and
formulary.db), validated against the 64 GB budget by the full pipeline
run on 2026-12-06. The source of truth stays `data/bundle-manifest.json`;
per-source provenance and license evidence live in each source's
`license_note` in `manifest.yaml`.

### What's new in the library

| group | contents | license |
| --- | --- | --- |
| Kiwix catalog ZIMs (11, ~16.9 GiB) | Borden Institute Textbooks of Military Medicine (re-sourced as per-book ZIMs in the content-quality wave — §15); FAS military-medicine collection; NHS Medicines A to Z; CDC Travelers' Health; MDWiki medical encyclopedia; Wikibooks EN + ES; WikiVet (veterinary); Medical Sciences Stack Exchange; TED Talks medicine + surgery (multilingual) | mixed — see the license groups below |
| MedlinePlus (XML lane) | `medlineplus_en_2026-12.zim` + `medlineplus_es_2026-12.zim` — 2033 health-topic pages (1017 English + 1016 Spanish) rendered offline from NLM's official topics XML, with EN↔ES cross-links and the required "Information from MedlinePlus.gov" attribution | public domain (US gov, attribution requested) |
| CDC HTML manuals (scrape lane) | `publichealth_cdc_yellow_book_en_2026-12.zim` (105 chapters) and `publichealth_cdc_field_epi_manual_en_2026-12.zim` (25 chapters), scraped from cdc.gov with per-page attribution footers | public domain (US gov, attribution required by CDC and carried on every page) |
| MIT OCW courses (8, 277 PDFs) | Introductory Biology 7.016, Pharmacology HST.151, Quantitative Physiology HST.542J, Global Medicine HST.934J, Human Pathology HST.035, Neuroscience HST.131, Health Information Systems HST.S14, General Biochemistry 7.05 — course-zip PDFs, one ZIM per course | CC BY-NC-SA 4.0 |
| WHO/PAHO training PDFs (EN + ES) | `who_training_en_2026-12.zim` (WHO PEN package, IMCI sick-young-infant chart booklet) and `who_training_es_2026-12.zim` (PEN, antenatal care recommendations — PAHO Spanish editions). The BEC workbook stays in the wave-1 `who_guidelines` bundle (W2-R12: no duplicates) | CC BY-NC-SA 3.0 IGO |
| OCW lecture videos (media lane) | 112 files, 7.94 GiB across 3 courses (7.016: 35 lectures + subtitles; HST.S14: 12 lectures; 7.05: 15 lectures + subtitles), staged under `data/media/<course>/` from official MIT OpenCourseWare Internet Archive uploads, per-item license re-verified at fetch time | CC BY-NC-SA 4.0 / 3.0 |
| Schools layer | 4 bilingual sequenced learning paths on the hub (`/schools`): Community Health Worker, Nurse & Technician, Clinical, Administration & Operations — each module sequences ZIM references with an EN/ES competency checklist; English-only items are marked "(solo en inglés)" on Spanish pages | n/a (curriculum.yaml is ours) |

### License conditions, stated plainly

- **Non-commercial families.** The OpenStax textbooks and MIT OCW
  material are **CC BY-NC-SA 4.0**; the WHO/PAHO PDFs are **CC BY-NC-SA
  3.0 IGO**. Both permit copy/redistribute (and adapt) with attribution
  and share-alike **for non-commercial purposes only** — hospitals,
  clinics, ministries, NGOs, and universities are the intended users; a
  commercial reseller cannot sell the bundle. The IGO flavor adds a
  **re-license condition**: verbatim copies keep the CC BY-NC-SA 3.0 IGO
  notice, but any adapted or translated derivative must be re-licensed
  plain CC BY-NC-SA (non-IGO) and carry the WHO/PAHO non-endorsement
  disclaimer (their logos are never permitted). ARCA ships all of these
  byte-verbatim or as unmodified renders, so the condition does not bite
  here — it matters if you remix. **OpenLearn** would join this family
  if shipped (license vetted SHIP, CC BY-NC-SA 4.0; transport blocked —
  see exclusions).
- **ND-verbatim family.** TED Talks (**CC BY-NC-ND 4.0**) and WikiVet
  (**CC BY-NC-ND 3.0**) permit redistribution of *unmodified* copies
  only: their ZIMs ship **byte-verbatim** — no re-packaging, no
  derivatives, ever.
- **OGL attribution family.** NHS Medicines A to Z is released under the
  **Open Government Licence (OGL) v3.0**: reuse is free including
  commercially, with attribution to NHS England.
- **CC BY-SA share-alike family.** Wikipedia EN/ES, Wikibooks EN/ES,
  MDWiki, and Medical Sciences Stack Exchange are **CC BY-SA 4.0**:
  attribution plus share-alike on derivatives; commercial use allowed.
- **Public domain family.** CDC (Travelers' Health, Yellow Book, Field
  Epidemiology Manual, SS1978), FDA, Borden Institute, FAS-mirrored
  military publications, and MedlinePlus are US federal government works
  (17 U.S.C. §105) or equivalently public-domain — no conditions; CDC
  and NLM *request* attribution, which the rendered pages carry.

### Considered and excluded (with reasons)

| source | verdict |
| --- | --- |
| MSF clinical guidelines | **Excluded** — all rights reserved (EN+ES sites); permission email drafted in §5b |
| Saylor course bundles | **Excluded** — CC BY-NC-ND courseware with per-course third-party content; no clean bulk transport |
| Khan Academy exercises | **Excluded** — exercises are NC-licensed and tied to the Khan platform; videos deferred (below) |
| OpenWHO | **Excluded** — course content is account-gated with per-course licenses; no redistribution grant |
| Global Health Media | **Excluded** — bespoke license; written permission needed (wave-3 track alongside MSF/Hesperian) |
| Medical Aid Films | **Excluded** — bespoke license; written permission needed (wave-3 track) |
| zimgit-medicine / quickguidesformedicine / Urban Prepper (ZIMs) | **Excluded** — no license declared; nothing to gate against |
| MedlinePlus full-site scrape (official Kiwix ZIMs) | **Excluded** — contaminated with A.D.A.M. copyrighted content; the XML lane ships the NLM-owned topics instead |
| Pre-2016 WHO/PAHO canon: IMCI 2014, Pocket Book of Hospital Care for Children 2013, mhGAP 2016, AIEPI 2002–2009 | **Excluded** — all rights reserved (pre-open-access editions; permission required) |
| OpenLearn (Open University) | **Excluded for now** — license vetted SHIP (CC BY-NC-SA 4.0) but the site is Cloudflare bot-gated (HTTP 403 challenge, 2026-12-06); manual browser-download workaround in the manifest `license_note` |

Deferred with verdicts (wave-3 candidates, researched, not shipped):

- **StatPearls** — content is CC BY-NC-ND (clean for verbatim shipping)
  but there is no bulk transport; ingest would be hand-rolled via
  NCBI E-utilities after a ToS re-check.
- **wikivoyage** — license-clean (CC BY-SA) but poor value per GB for a
  medical appliance.
- **LibreTexts** — per-book license audit needed; some books are
  NC/ND-contaminated, so no blanket ingest.
- **Khan Academy videos** — retrievable via Kolibri's ricecooker /
  sushi-chef tooling; wave 3.

### Refreshing tracked ZIMs (update discovery, wave 3)

Dated Kiwix URLs rot — Kiwix re-scrapes on a rolling schedule, so a 404
on re-fetch means the file rotated, not that the source died. Wave 3
replaced the manual OPDS lookup with automatic discovery (ruling W3-R6),
built into `compendium/updates.py` and wired to the appliance's daily
`arca-update.timer` (§11 has the ops view):

1. For every manifest source with `update_policy: track` whose URL lives
   under `download.kiwix.org/zim/<collection>/`, the updater fetches the
   collection's **Apache-style directory listing** and picks the newest
   `<stem>_YYYY-MM.zim` for that source's stem — no OPDS lookup, no
   hand-edited URLs.
2. It then reads the file's **`.meta4` metalink** (MirrorBrain) for the
   sha256 and size; a listing without a sha-256 is refused, never
   installed unverified.
3. `python -m compendium.updates check` prints what's newer without
   changing anything; `apply` downloads to a `.part` file, verifies the
   sha256, atomically swaps, regenerates the kiwix catalog, and rolls
   back on any failure (§11 "Rollback story"). On the appliance the
   timer runs `apply --if-online` daily, so offline days skip quietly.

**Pinned sources stay manual.** A source with `update_policy: pinned`
(e.g. WikEM, below) is never rotated or auto-updated: there is no
upstream to track. Refreshing one is the old manual flow — fetch fresh
bytes yourself, verify them, update the manifest URL, and re-pin the
sha256 from the new bytes (the old pin will and should fail first).

**Historical note (wave 2).** Before W3-R6 the refresh path was the OPDS
catalog (`https://opds.library.kiwix.org/catalog/v2/entries?q=<name>` —
look up the entry, take its current acquisition link, update the
manifest URL). Wave 2 hit **three collection-prefix rotations** through
that flow — the filename was current but the collection directory in the
URL had moved — and the directory-listing discovery above resolves the
same way:

- `mdwiki/…` → `other/mdwiki_en_all_maxi_2025-11.zim`
- `zimit/wikivet…` → `other/wikivet.net_en_all_maxi_2026-07a.zim`
- `nhs.uk…` (no collection) → `zimit/nhs.uk_en_medicines_2026-09b.zim`

**Pinned posture (WikEM).** Not every ZIM tracks its upstream: the
`wikem` entry (wave 3, ruling W3-R5) carries `update_policy: pinned`
because there is no upstream left to track — Kiwix removed WikEM from
its catalog, so the bundle ships the last Kiwix-built artifact
(`wikem_en_all_maxi_2020-06.zim`, fetched via archive.org as transport)
with its sha256 pinned in the manifest and the edition date ("2020
edition") in the title, so staleness is a user-facing safety label
rather than a silent property. Pinned entries are never rotated or
auto-updated; the path to fresher WikEM content is written consent
for a new scrape/dump (§5c), not a URL refresh.

### Disk sizing (60G VM / 40G image)

The wave-2 payload (~20 GiB of ZIMs + ~8 GiB of staged media) forced
`IMAGE_GROW_SIZE="40G"` in `image/build-image.sh` (Pi image); the
university pack (Khan EN+ES media + Kolibri's content storage) then
outgrew the 40G VM overlay, so `VM_DISK_SIZE="60G"` in
`image/build-vm.sh`. Both are pinned by tests. qcow2 is sparse — the
host pays only for bytes actually written. An existing smaller VM
overlay is grown in place by `image/build-vm.sh` (non-destructive
`qemu-img resize`; the guest rootfs then follows on the next boot via
cloud-init's growpart) — a fresh 60G rebuild is live-verified; the
in-place grow path is expected to work but is not yet live-verified. For
a clean rebuild instead (fresh first-boot import), stop the VM, delete
`data/vm/`, and rebuild + re-provision — §8 has the exact commands.

### Media: stored now, served later

The OCW lecture videos (112 files, 7.94 GiB) are **stored, not yet
served** — no ZIM is built from them and neither kiwix-serve nor the hub
exposes them (ruling W2-R11; the serving lane is a later milestone).
They are NOT copied into the Pi image or the VM. In the meantime you can
browse them manually on the build host: each course is a directory of
plain mp4 + srt files, e.g.

```bash
ls data/media/ocw-intro-biology/          # MIT7_016F18_lec01_300k.mp4 + .srt …
mpv data/media/ocw-biochemistry/MIT7_05S20_lec12_300k.mp4   # any player works
```

Per-file sha256 pins and served-URL provenance for every media file are
in `manifest.yaml` and `data/bundle-manifest.json` (`kind: media`).

## 11. Distribution shapes: pre-sourced vs bare appliance

Every appliance ships in one of two shapes, chosen at image-build time.
Both shapes carry the same app, the same systemd units, and the same
update machinery; they differ only in whether the content payload is
baked in.

- **Pre-sourced (the default).** The full content bundle — `formulary.db`
  plus every ZIM — is baked into the image. The appliance works the
  moment it boots, with zero internet, forever. This is the clinic unit.
- **Bare (`--bare`).** The image carries the app, `manifest.yaml`,
  `licenses.yaml`, the schools curriculum, an empty kiwix catalog, and
  the daily `arca-update.timer` — but **no content**. A `/etc/arca/bare`
  marker file records the shape inside the appliance. Once the appliance
  has internet, `compendium.updates apply` (or the timer) downloads and
  installs the tracked ZIMs.

Build commands:

```bash
# Pi image
image/build-image.sh data/ compendium-pilot.img          # pre-sourced
image/build-image.sh --bare compendium-bare.img          # bare (no content dir)

# x86 VM
image/build-vm.sh && image/provision-vm.sh               # pre-sourced
image/build-vm.sh --bare && image/provision-vm.sh        # bare
```

(`build-vm.sh --bare` records the shape at `data/vm/bare`;
`provision-vm.sh` reads it and ships no content. Re-running `build-vm.sh`
without `--bare` clears the marker — the most recent build wins.)

**When to choose which.** Pre-sourced when the site is offline-only or
the unit must work out of the box: clinics, field kits, anything you
hand over and walk away from. Bare when the appliance has internet at
setup time (a hospital mini-PC on the LAN, an evaluation machine): the
artifact is small, the content is the freshest the catalog offers rather
than whatever was current at image-build time, and the first `apply`
doubles as a live test of the update path. A bare appliance that never
gets internet stays an empty shell — do not ship one to an offline site.

### Operating a bare appliance: first fill and updates

Give the appliance internet (any LAN with outbound HTTPS), then either
wait for the daily `arca-update.timer` (runs `apply --if-online`, so
offline days are skipped quietly and a missed schedule catches up at the
next boot) or fill it immediately:

```bash
sudo systemctl start arca-update.service     # exactly what the timer runs
```

To see what an update run would install, without changing anything:

```bash
/opt/compendium/venv/bin/python -m compendium.updates check \
    --manifest /opt/compendium/manifest.yaml \
    --licenses /opt/compendium/licenses.yaml \
    --zims-dir /opt/compendium/zims
```

Both the timer and the manual command only install **strictly newer**
ZIMs for sources whose manifest entry says `update_policy: track`;
pinned sources (e.g. WikEM, §10) are never touched. Everything is
license-gated through the same `manifest.yaml` + `licenses.yaml` the
pipeline uses.

**Bare appliances serve the kiwix ZIM library only.** `apply` installs
ZIMs; `formulary.db` never arrives via apply, so the hub's
formulary/drug pages and the §3 content smoke stay down on a bare
appliance — they require a pre-sourced image (or the future own-lane
update wave that ships the formulary). The hub *process* itself stays
up (database connections are per-request), so `systemctl is-active`
health checks pass; kiwix-serve serves an empty catalog until the first
apply lands ZIMs. None of this is a fault — it is the shape.

### Rollback story

There is no operator-facing downgrade command; the safety property is
that a failed update **never lands**. Each `apply` is atomic per ZIM:
the download streams to `<name>.zim.part`, is sha256-verified against
the catalog's `.meta4` checksum (mismatch → the `.part` is deleted and
the previous file is untouched), fsynced, and only then `os.replace`d
into place. The kiwix `library.xml` catalog is snapshotted before the
swap and regenerated after it, then a smoke check (kiwix-serve restart)
runs. If the catalog rebuild or the smoke check fails, the new file is
removed, the previous catalog is restored, and the superseded ZIM — not
deleted until every check has passed — keeps serving; the state file
(`updates-state.json`) is only written after success. A run that dies
mid-download leaves an orphan `.part`, which the next run cleans up on
entry. An update that passes every check but is bad in a way the smoke
check cannot see is superseded by the next catalog release; re-running
`apply` installs it the same way.

### The dormant signature layer (future ARCA update server)

Today update trust is **layer 1**: TLS to `download.kiwix.org` plus the
sha256 from that host's own `.meta4` metalink — the same host and trust
anchor as the original downloads, so updates introduce no new party.

**Layer 2** is built but dormant: if a file named `updates.pubkey`
exists next to `manifest.yaml` (`/opt/compendium/updates.pubkey`), every
`apply` first fetches `bundle-manifest.json` and its detached signature
from the ARCA update server and verifies them (ed25519, via
`verify_signature` in `compendium/updates.py`) before anything is
downloaded. No pubkey → layer 1 only. A pubkey with nothing served at
the rendezvous URL **fails closed** (the apply aborts) rather than
applying unverified bytes, so shipping the pubkey before the server
exists bricks updates — deliberately.

When ARCA runs its own update server: generate an ed25519 keypair, keep
the private key offline, bake the public key into the image as
`/opt/compendium/updates.pubkey`, and publish a signed
`bundle-manifest.json` at the rendezvous URL (the constant
`_BUNDLE_MANIFEST_URL` in `compendium/updates.py` — moved to operator
config at that point). From then on, appliances verify ARCA's signature
on top of TLS and upstream checksums.

## 12. Wave-3 library: StatPearls, Khan Academy, WikEM, and live updates

Expanded-sources wave 3 (2026-12-06) grew the bundle from wave-2's 147
artifacts / 27.92 GiB to **15,098 artifacts, 32.11 GiB** (37 ZIMs in the
catalog plus 14,948 staged Khan media files and formulary.db), validated
against the 64 GB budget by the full pipeline run on 2026-12-06. The
source of truth stays `data/bundle-manifest.json`; per-source provenance
and license evidence live in each source's `license_note` in
`manifest.yaml`.

### What's new in the library

| artifact | contents | size | sha256 (prefix) | license |
| --- | --- | --- | --- | --- |
| `statpearls_en_all_2026-12.zim` | StatPearls — 8,396 Bookshelf chapters fetched via NCBI E-utilities (≤3 rps, tool+email params) and shipped with article HTML **unaltered** (CC BY-NC-ND) | 115.5 MiB | `18472470b50e` | CC BY-NC-ND 4.0 |
| `khan_academy_en_all_2026-12.zim` | Khan Academy — 1,182 offline lesson pages (Biology, Arithmetic, Pre-algebra, Algebra 1) from the official Kolibri Studio channel; ONLY nodes licensed exactly CC BY-NC-SA survive the compliance filter (partner "Special Permissions" content, including all exercises, is dropped before render) | 2.6 MiB | `4ac70175a502` | CC BY-NC-SA 4.0 |
| `data/media/khan/` (staged media) | 14,948 Khan video/subtitle/image files, md5-verified against the channel's storage checksums, capped by the 8 GiB media budget (4.02 GiB staged — the cap was not hit) | 4.02 GiB | per-file pins in `bundle-manifest.json` (`kind: media`) | CC BY-NC-SA 4.0 |
| `wikem_en_all_maxi_2020-06.zim` | WikEM — Emergency Medicine Wiki, **2020 edition** (7,415 entries) — the last Kiwix-built WikEM ZIM, fetched via archive.org as transport and pinned (ruling W3-R5; see §10 "Pinned posture" and §5c) | 60.0 MiB | `dc3062a6b785` | CC BY-SA (stricter of 3.0/4.0 governs) |

License notes: StatPearls joins the **ND-verbatim family** (§10) — no
re-packaging, no derivatives, ever. Khan pages carry the mandatory "All
Khan Academy content is available for free at www.khanacademy.org"
notice verbatim, and Khan is **non-commercial** (NC), same family as
OpenStax/OCW. The WikEM title carries its edition label everywhere it
appears — staleness is a user-facing safety label, not a silent
property. Khan's staged videos share the OCW media posture (§10):
**stored now, served later** — no ZIM is built from them and they are
not copied into the Pi image or the VM.

The schools layer (§10) gained wave-3 references: StatPearls and WikEM
(2020 edition) join the Clinical School's clinical-reference-tools
module; Khan Academy's Biology lessons support the Nurse & Technician
School's anatomy-and-physiology module, and its Arithmetic/Pre-algebra
lessons support safe-medication-administration (dose-calculation
numeracy).

### Update ops quick reference

Full operator detail is in §11 (distribution shapes, first fill,
rollback, signature layer); the day-to-day commands:

```bash
# What would an update install? (read-only; works on the build host too)
uv run python -m compendium.updates check

# On the appliance: install strictly-newer tracked ZIMs now
sudo systemctl start arca-update.service        # exactly what the timer runs

# The daily schedule (apply --if-online; offline days skip quietly)
systemctl list-timers arca-update.timer
```

Discovery is automatic for `update_policy: track` sources (directory
listing + `.meta4` sha256 on download.kiwix.org — §10 "Refreshing
tracked ZIMs"); `pinned` sources (StatPearls, Khan, WikEM) are never
auto-updated. Every apply is atomic with rollback (§11); the kiwix
catalog is regenerated after each swap so the new ZIM is actually
served.

**Bare appliances** (§11) are the update-first shape: no content baked
in, the timer (or a manual `arca-update.service` start) fills the
appliance over the internet on first boot. Note the bare-appliance
caveat in §11: apply installs ZIMs only — `formulary.db` requires a
pre-sourced image.

## 13. Hub UX development: live-reload dev server

For iterating on the hub's templates and CSS against real content, run
the dev server with `--reload` (or just `just dev`, which is the same
command):

```bash
ARCA_DB=data/formulary.db uv run python -m compendium.web --reload \
    --port 8090 --zims-dir data/zims \
    --kiwix-base-url http://127.0.0.1:8080
```

This serves the hub on `http://127.0.0.1:8090` against the worktree's
built content (`data/formulary.db`, `data/zims/`, and `./curriculum.yaml`
when present) with the preview VM's kiwix (§8) as the encyclopedia
upstream, so every hub link lands on real articles.

`--reload` runs uvicorn against the `compendium.web.dev:app` import
string instead of an in-process app: uvicorn's reloader spawns a fresh
interpreter per reload, so `__main__` first exports the CLI args as
`ARCA_DB` / `ARCA_ZIMS_DIR` / `ARCA_KIWIX_URL` / `ARCA_CURRICULUM`
(`ARCA_DB` is required — the factory refuses to import without it) and
`compendium.web.dev` rebuilds the app from those variables each time.
The reloader watches the whole web package directory, templates and CSS
included, so editing a template string or a stylesheet restarts the
server sub-second — save, refresh, see the change. Without `--reload`
the behavior is unchanged: the app is built in-process, exactly as on
the appliance.

## 14. Hub UX wave: search-first interface, wrapped reading, per-device progress

The hub-UX wave (2026-12-06) rebuilt the hub's interface around search
and reading. Everything below is served by the same `compendium-hub`
unit on :80 — no new services, no new ports.

### What changed for users

- **Search-first home (`/`).** One unified search box, the four school
  cards, a tools row (formulary, library browse), and the
  language-layered library list with EN/ES badges. A persistent top nav
  (Search / Schools / Library / Formulary plus the EN|ES toggle) renders
  on every hub page, and again inside the reading view.
- **Unified search (`/search`).** One box queries two corpora: the
  formulary first — SQLite FTS5 over drug names (EN + ES) and the FDA
  label sections — then the whole ZIM library full-text via kiwix's
  root-level `/search` (one request per language group, repeated
  `books.name` params), grouped per book under the catalog titles. The
  kiwix call is bounded at 5 s: an unreachable encyclopedia degrades to
  the formulary hits plus a plain-language notice, never an error page.
- **Library browse (`/library`).** Every source as a card, with
  content-type facets (encyclopedia / textbook / guideline / course /
  talks / reference / formulary — only types present in the visible set
  are offered) and the hub's language layer. Facets are plain links, no
  JS; entries from an old (v2) catalog facet under "Other". Staged media
  collections render badged and unlinked (stored, not yet served — §10).
- **Wrapped reading view (`/content/<book>/<article>`).** The hub
  reverse-proxies the localhost-bound kiwix-serve and injects the hub
  top bar plus the shared design-token styles after `<body>`, so every
  article carries hub navigation and hub styling with no external
  references. kiwix-serve's own UI is never exposed to clients.
- **Per-device progress.** School module checkboxes and the per-school
  "% complete" bars live in the browser's localStorage
  (`arca.progress.v1`), with a "continue where you left off" strip on
  the home page. There is no server state and no accounts: clearing
  browser data resets progress, and two devices do not sync — by design.
- **Design tokens and print.** A single `tokens.css` palette/type/space
  scale drives both the hub stylesheet and the injected reading-view
  styles (WCAG AA contrast), and the hub stylesheet carries a print
  stylesheet (drug pages print cleanly for paper handouts).

### What changed for operators

- **kiwix-serve is loopback-only; there is no 8080 forward.** The hub's
  `/content/` reverse proxy is the only reading path. The VM's old
  `8080→8080` host forward was removed in this wave; debug kiwix by
  ssh-ing in and curling `http://127.0.0.1:8080/` inside the guest (§8).
  On the Pi the binding was always loopback — nothing to change there.
- **Smoke goes through the hub proxy.** `image/smoke-test.sh` checks the
  hub home page, the drug search API, and one Wikipedia article fetched
  through `/content/`, including that the injected top bar
  (`id="arca-topbar"`) is present — proof the appliance serves the
  wrapped reading view, not bare kiwix HTML. No direct-kiwix check
  remains in the script.
- **zims.json is schema v3.** Every catalog entry carries `type` (the
  manifest source's `content_type`) and `kind` (`zim` or `media`); the
  library facets and the search grouping key on these fields. An
  appliance provisioned before this wave still serves a v2 catalog —
  everything works, but every library card facets under "Other".
  Regenerate with a full pipeline run (§1; caches make re-runs cheap —
  the catalog is rewritten by the bundle stage) and re-provision or
  rebuild the image so the new catalog lands.
- **Dev workflow.** §13's `just dev` live-reload server (port 8090) is
  the iteration loop for hub templates and CSS; the reloader watches the
  web package, so a template or stylesheet save restarts sub-second.


## 15. Content-quality wave: structured OCW courses, Borden re-source, link-audit guard

The content-quality wave (2026-12-06) fixed two shipped content defects
found by clicking through the preview VM — flat, slug-titled OCW course
indexes, and a Borden Institute ZIM whose chapter links escaped to the
dead internet — and added a guard so the bug class cannot silently
return. Design and rulings:
`docs/superpowers/specs/2026-12-06-content-quality-design.md`.

### What changed in the bundle

- **OCW course ZIMs are structured courses now.** Each of the 8
  `ocw_<slug>_en_2026-12.zim` files opens on a course page built from
  the course zip's own metadata: real lecture titles in course order,
  grouped into the course's own units/sections, with each lecture's
  transcript attached and syllabus/course-info pages re-rendered as
  clean offline pages. A course zip without parseable structure still
  builds (flat index, logged) — structure is an upgrade, never a build
  requirement. ZIM names are unchanged, so updates stay compatible.
- **Borden Institute content is re-sourced as per-book ZIMs.** The
  wave-2 monolith `medcoe.army.mil_en_borden_2026-12c.zim` (6.1 GB of
  Gatsby HTML linking absolute `https://medcoe.army.mil/…` URLs) no
  longer ships. In its place the bundle carries 39 fully-offline
  `borden_<slug>_en_<edition>.zim` book ZIMs — one per book enumerated
  from the scrape — each with a chapter index whose links resolve
  inside the ZIM, plus the whole-book EPUB as a download.
- **Link-audit guard.** The pipeline hard-fails the build if any
  *generated* index/navigation page (PDF/HTML lane indexes, the OCW and
  Borden structured indexes) contains an absolute external `href`/`src`.
  Rendered content pages are report-only (StatPearls/MedlinePlus may
  lawfully carry upstream outbound links). The smoke test gained crawl
  checks (§3): it resolves one `ocw_*` and one `borden_*` ZIM from
  zims.json, fetches each index through the hub proxy, asserts zero
  external links, and follows one chapter link; scraped third-party
  ZIMs (Wikipedia, WikEM) are sampled report-only.

### The Borden lane: zim-input posture

The pinned Kiwix zimit scrape of medcoe.army.mil stays in
`manifest.yaml` as the `borden-military-medicine` source with
`payload: borden-books` and `update_policy: pinned`, but it is a
**build-host input, not a shipped artifact**:

- The pipeline fetches it under its own filename into
  `data/staging/borden-military-medicine/` (sha256-pinned like any
  fetch) — never into `data/zims/`, never into the zims.json catalog.
- The lane enumerates the scrape's book pages (an HTML page linking
  `pfw-images/dbimages/` chapter PDFs), extracts each book's chapter
  PDFs and whole-book EPUB from the ZIM's entries, and builds one
  structured `borden_<slug>_en_<edition>.zim` per book. A book with no
  extractable files is skipped with a logged warning, never shipped
  empty.
- The lane's total extracted bytes are capped at 8 GB
  (`BORDEN_BUDGET_BYTES`); exceeding it is a loud stage failure.
- `--skip-fetch` rebuilds the books from the staged ZIM and fails
  loudly when it is missing. Refreshing the scrape is the manual
  pinned-source flow (§10): fetch fresh bytes, verify, update the
  manifest URL, re-pin the sha256.

### One-time stale-ZIM deletion on build hosts

When rebuilding a worktree that still carries the **pre-rebuild**
bundle, delete the stale artifacts before rerunning the pipeline:

```bash
rm data/zims/ocw_*.zim data/zims/medcoe.army.mil_en_borden_*.zim
```

The OCW lane's mtime guard leaves a ZIM that is newer than its staged
course zip untouched, so without the deletion the old flat-index ZIMs
survive the rebuild; the retired zimit monolith would simply linger on
disk (nothing ships it anymore). Fresh checkouts and `--skip-fetch`
rebuilds after this one-time cleanup need nothing special — the staged
zimit ZIM and course zips make reruns offline and cheap.

### ZIM garbage collection on appliances (managed-set rule)

Deployed appliances shed retired ZIMs through the update applier's GC
(`compendium/updates.py`, content-quality Task 6):

- The updater state file (`updates-state.json`) carries a `managed`
  list — the ZIM filenames the bundle/updater owns — seeded at
  provision time (`seed-managed`) and grown by every apply.
- After the update loop, every *managed* file whose stem no longer
  matches any manifest-shipped ZIM source (e.g. the retired Borden
  zimit monolith; the `borden-books` build input does not vouch for it)
  is staged into `zims/.gc/`, the kiwix catalog is regenerated, and the
  smoke check reruns — with the same rollback discipline as an apply:
  any failure restores the `.gc/` files and the previous catalog.
  GC collects only ZIMs that were seeded into `managed` while they were
  still shipped: the pre-wave Borden monolith predates seeding on
  appliances deployed before this wave, so there it is removed manually
  (as the validated flow below did) or by re-provisioning.
- Only after smoke passes is `.gc/` deleted and `managed` rewritten to
  the surviving set.
- **A file NOT in `managed` is never touched**, whatever its name, and
  a pre-GC state file (no `managed` key) makes GC a no-op — ownership
  is never guessed.

### Validated rebuild (2026-12-06)

Full pipeline run on the build host (caches warm; the one-time 5.7 GiB
zimit staging fetch happened on the first attempt and is reused from
cache): 75 ZIMs in the catalog — the 8 structured OCW courses
and 39 Borden book ZIMs among them — plus formulary.db and
staged media, totaling 28.6 GiB (15,136 artifacts) against the 64 GB budget. zims.json
carries `ocw_*` and `borden_*` entries and no `medcoe.army.mil_en_borden`
entry. VM validation: `just vm-stop && just vm-up` +
`image/provision-vm.sh` (re-provisioned, stale monolith removed from the
guest, updater managed set seeded),
`HUB_PORT=8081 image/smoke-test.sh 127.0.0.1` all green including the
link-audit crawl checks; an OCW course index shows real lecture titles
in order, a Borden book's chapter PDF and whole-book EPUB return 200
through the proxy, and `/library` lists the 39 books under 39 distinct
real titles.

## 16. University pack (Kolibri): operations

The university pack adds Khan Academy as a structured LMS: Kolibri
0.19.5 (pinned pex, sha256-verified at provision time like the
kiwix-tools tarball) serving the license-filtered EN + ES channels on
the appliance's LAN at **`:8082`**. The hub's University card and
`/learn/` 302 clients there (a subpath proxy is structurally impossible
— Kolibri serves zip lesson content from an alternate-origin port).
The library itself (`/`, `/content/…`, `/formulary`, `/library`) stays
open — no login anywhere on the hub.

**Hub enablement.** The hub's University card/nav follow the installed
pack: the installer drops `/etc/arca/university-enabled` (an optional
`EnvironmentFile` whose `ARCA_UNIVERSITY_ARGS` appends `--university-url`
to the hub's `ExecStart`); bare appliances lack the file, so the card is
absent and `/learn/` 404s. Re-provisioned/rebuilt appliances get the
marker through the normal pack-install path — no migration.

**First boot.** `arca-university-import.service` (oneshot, root)
hardlinks the staged media into Kolibri's content storage, imports both
filtered channels, creates the `ARCA` facility + `arca_admin`
superuser, and enables learner self-signup. It is idempotent: a re-run
with the completion marker present and both channels verified in
Kolibri's db is a no-op; a power cut mid-import re-runs the whole
import safely. `kolibri.service` `Requires=` the import — Kolibri never
starts against an empty home (its first-run wizard would let the first
LAN comer claim superuser). Watch the import:

```bash
journalctl -u arca-university-import.service -f
```

**Admin credential.** The generated `arca_admin` password lives ONLY in
`/etc/arca/university-admin` (root-only, 0600) — it is never logged and
never in the units' output. Read it over ssh:

```bash
sudo cat /etc/arca/university-admin
```

To rotate: log into Kolibri as `arca_admin` and change the password in
the account settings, then update the file to match (or delete the
file's password line only if you also change it in Kolibri — the import
script reuses a stored credential and refuses to rotate it silently).

**Adding learners.** Learner self-signup is enabled on the ARCA
facility: a learner opens `http://<appliance>:8082/`, picks "Create an
account", and joins the facility — no admin action needed. Coaches/
admins can also create accounts from Kolibri's Facility page.

**Importing more content (WAN escape hatch).** The appliance ships the
two curated, license-filtered channels. When the appliance is
temporarily online, Kolibri's own import works too: sign in as
`arca_admin` → Device → Channels → Import, and pull further channels
from Kolibri Studio. That path bypasses ARCA's license filter — the
operator is responsible for what they import (Khan partner content is
"Special Permissions", not CC; see §12's license notes).

**Re-running the import manually.** `systemctl restart
arca-university-import.service` is safe (idempotent — with the marker
present it verifies the channels and exits as a no-op in seconds) and,
verified live, leaves a running Kolibri alone. But `Requires=` cuts both
ways on STOP: `systemctl stop arca-university-import.service` also stops
Kolibri, and starting the import unit again does NOT bring Kolibri back.
After any stop/start dance with the import unit:
`sudo systemctl restart kolibri.service`.

**Learner records are NOT backed up yet.** Kolibri keeps learner
progress, accounts, and quiz data in `/var/lib/kolibri` — the pack
declares `state: [learner-records]` but the platform's backup service
does not exist yet (spec decision, university pack wave). Until it
lands, learner data survives reboots but NOT an appliance reflash or
`data/vm/` deletion. If a clinic's learner records matter, copy
`/var/lib/kolibri` off the appliance before any destructive operation.

**Guest-side operator checks** (over ssh; the LAN smoke test in
`image/smoke-test.sh` covers the HTTP side):

```bash
systemctl is-active kolibri.service arca-university-import.service
# both channels registered:
sudo runuser -u kolibri -- env HOME=/var/lib/kolibri KOLIBRI_HOME=/var/lib/kolibri \
  python3 /opt/compendium/university/kolibri-0.19.5.pex manage shell -c \
  "from kolibri.core.content.models import ChannelMetadata; \
   print([str(c.id) for c in ChannelMetadata.objects.all()])"
```

**Validated run (2026-12-07, x86 VM, Task 6).** Fresh 60G overlay,
full provision, first-boot import: 17,125 media files hardlinked, both
filtered channels imported (EN 1,658 + ES 1,776 nodes; partner/"Special
Permissions" content never ships), facility + `arca_admin` superuser
provisioned, device provisioned (no setup wizard), learner self-signup
on. The generated credential logs in (default-password guesses 401);
a sampled lesson mp4 serves 206 partial-content through `:8082`; a
manual oneshot re-run no-ops in seconds ("marker + channels verified").
The filtered channels carry no zip content (mp4/perseus/png/vtt only),
so Kolibri's alternate-origin zip-content port is never needed by these
lessons — no extra VM forward. Kolibri marked ~16,372 of the 17,125
hardlinked files as available (~4.4% delta) — expected, not corruption:
the channel db's `file_size` doesn't always match the staged bytes, and
the ES media budget cut left some referenced files unstaged; affected
lessons simply render without that file. Bundle: 33.5 GiB total against
the 64 GB budget (Khan ES media 4.7 GiB of its 8 GiB cap).

**OIDC federation with kanidm (identity pack, Task 6 spike: PASS —
wired).** When `appliance.yaml` declares `site_domain` (identity pack
enabled) AND the OIDC wheel payload (`data/university/oidc/`, pinned in
`manifest.yaml` under `university-kolibri-oidc*`) is staged,
`install-university.sh` wires Kolibri to use kanidm as its login
provider, fully offline:

- The official **`kolibri-oidc-client-plugin` 0.3.2** (+ its pinned
  `mozilla-django-oidc` 1.2.4 / `josepy` 2.3.0 wheels) is sha256-verified
  in the guest and zipfile-extracted to
  `/opt/compendium/university/kolibri-plugins`; `kolibri.service` puts
  that dir on `PYTHONPATH` with `PEX_INHERIT_PATH=prefer` (the pinned
  pex ships no pip, and a pex hides plain PYTHONPATH dirs without the
  override).
- `/var/lib/kolibri/options.ini` is rendered from `site_domain` with
  kanidm's exact endpoints (they are NOT the plugin's assumed
  `PROVIDER_URL`-relative paths).
- The **`kolibri` OAuth2 client** is created and configured in kanidm at
  install (idempotent): exact callback redirect
  `http://<site_domain>:8082/oidccallback/` (strict redirect URIs are
  the kanidm 1.12.2 default), scope map `idm_all_persons → openid
  profile email`, PKCE disabled (mozilla-django-oidc 1.2.4 cannot do
  PKCE), legacy RS256 crypto (the plugin hardcodes RS256; kanidm defaults
  to ES256), consent prompt off, short usernames. The client secret
  lands in `/etc/arca/kolibri-oidc-env` (0640 root:kolibri), read by
  the service as an optional `EnvironmentFile`.
- **The ARCA claim shim** (`image/university/arca_oidc_shim`) subclasses
  the plugin's authentication backend to also accept kanidm's
  `preferred_username` claim — the official backend reads only
  `nickname`/`username` and user creation fails with "The given username
  must be set" without it. The shim uses the subclass hook
  mozilla-django-oidc provides for exactly this; the official plugin
  module is otherwise unmodified.

**Validated spike evidence (2026-12-07/10, x86 VM):** (a) a kanidm
person logging in at `http://<site_domain>:8082/oidcauthenticate/` for
the first time is auto-created in Kolibri (clean-room: user deleted,
full curl-driven flow, user reappeared); (b) progress continuity — a
person whose Kolibri account already exists locally logs in via OIDC
into the SAME row (id-preserving, no duplicate), repeat OIDC logins
never duplicate, and a recorded content session log survives re-login;
(c) fully offline by construction — every flow endpoint is
appliance-local (kolibri on the guest, kanidm resolved via the guest's
`/etc/hosts`); local username/password login is unaffected
(`AUTHENTICATION_BACKENDS` appends; `FacilityUserBackend` stays first).
**Operator URLs:** SSO entry is
`http://<appliance>:8082/oidcauthenticate/` — the plugin's PyPI wheel
ships no built frontend bundle, so Kolibri's login page shows no SSO
button; bookmark/link the URL (e.g. from the hub or the clinic runbook).

**Browse Kolibri under the site domain.** The kanidm OAuth2 client's
registered origin and callback are `http://<site_domain>:8082` — so
clients must open Kolibri AS `http://<site_domain>:8082/…` (deployer DNS
resolving the site domain to the appliance). Reaching Kolibri by bare IP
or any other name logs in fine locally, but the OIDC round trip then
dies at kanidm with `invalid_origin`/redirect-mismatch (strict redirect
URIs are the kanidm 1.12.2 default). Put the site-domain URL in the
hub's University card target and the clinic runbook.

**TLS verification caveat.** The plugin sets `OIDC_VERIFY_SSL = False`
(its own default): Kolibri's server-side userinfo/JWKS fetches skip
certificate verification. On the appliance this is loopback/LAN traffic
to kanidm's per-site CA, so the exposure is limited — but it is a
hardcoded plugin default, not an ARCA choice, and is recorded as a
threat-model follow-up (see the identity+notify ledger); revisit if the
plugin gains a config knob or the shim needs to pin the site CA itself.

**Two live-only pitfalls, both pinned in the installers:** (1) any
kolibri CLI invocation that loads plugins WITHOUT the plugin env
(`PEX_INHERIT_PATH=prefer PYTHONPATH=.../kolibri-plugins`) silently
PURGES the enabled shim from `plugins.json` (pex hides the dir; the
registry clears unimportable plugins, output discarded) — the import
script's per-boot `channels_present` was exactly such a caller and
killed federation on every restart until the env was added there. When
driving `kolibri manage ...` by hand on an OIDC-wired appliance, export
those two vars first. (2) The kanidm CLI exits 0 even when a call fails
(404/403 on stderr) and its password prompt requires a TTY — pack
installers drive it through `kanidm-login-pty.py` and assert on output.

Without `site_domain` (or without the staged wheels) the installer
logs the skip and the pack runs as the plain local-account Kolibri —
content-only appliances are unchanged.


## 17. Content tranche 1 (2026-12-07): FEMA, WHO iris, CDC, OCW immunology

### What's new in the library

Thirteen new sources ship as 18 ZIMs, all sha256-pinned at first live
fetch and license-gated (`public-domain-us-gov`, `cc-by-nc-sa-3.0-igo`,
`cc-by-nc-sa-4.0`):

| ZIM | Source | Size |
| --- | --- | --- |
| `fema_is_100c_en_2026-12` | FEMA IS-100.c Incident Command System (EN) | 4.8 MiB |
| `fema_is_100c_es_2026-12` | FEMA IS-100.c Sistema de Comando de Incidentes (ES) | 4.5 MiB |
| `fema_is_200c_en_2026-12` | FEMA IS-200.c Basic ICS for Initial Response (EN) | 10.0 MiB |
| `fema_is_200c_es_2026-12` | FEMA IS-200.c SCI Básico para la Respuesta Inicial (ES) | 7.1 MiB |
| `fema_is_700b_en_2026-12` | FEMA IS-700.b National Incident Management System (EN) | 9.8 MiB |
| `fema_is_907_en_2026-12` | FEMA IS-907 Active Shooter: What You Can Do (EN) | 9.2 MiB |
| `fema_is_240b_en_2026-12` | FEMA IS-240.b Leadership and Influence (EN) | 29.6 MiB |
| `fema_is_242b_en_2026-12` | FEMA IS-242.b Effective Communication (EN) | 36.2 MiB |
| `who_managing_epidemics_en_2026-12` | WHO Managing Epidemics: Key Facts about Major Deadly Diseases (2018) | 15.7 MiB |
| `who_emt_blue_book_en_2026-12` | WHO EMT Blue Book, 2nd ed (2021) | 3.6 MiB |
| `who_quality_health_services_en_2026-12` | WHO Quality Health Services: A Planning Guide (2020) | 2.3 MiB |
| `who_quality_health_services_es_2026-12` | OPS Servicios de Salud de Calidad (PAHO ES edition) | 2.7 MiB |
| `who_chw_curriculum_en_2026-12` | WHO Global Curriculum Guide for Community Health Workers (2025) | 1.0 MiB |
| `who_chw_curriculum_es_2026-12` | OMS Guía Curricular Mundial para Agentes de Salud Comunitarios (2025) | 2.3 MiB |
| `publichealth_cdc_emergency_response_guide_en_2026-12` | CDC Public Health Emergency Response Guide v2.0 (2011) | 2.5 MiB |
| `publichealth_cdc_emergency_response_guide_es_2026-12` | CDC Guía de Respuesta a Emergencias de Salud Pública v2.0 (ES, 2011) | 357 KiB |
| `publichealth_cdc_bmbl_6e_en_2026-12` | CDC/NIH Biosafety in Microbiological and Biomedical Laboratories (BMBL), 6th ed (2020) | 4.8 MiB |
| `ocw_immunology_en_2026-12` | MIT OCW Cellular and Molecular Immunology (HST.176, Fall 2005) | 5.6 MiB |

The FEMA lane (`payload: fema-is`) downloads each course's
complete-course zip (~330 MiB total across the eight courses) and keeps
the PDFs only — the zips carry non-PDF media that never ships; extraction
kept 2–16 PDFs per course. The WHO iris batch fetches per-PDF with
`#name.pdf` staging fragments; the EMT Blue Book ships from
`extranet.who.int` because the iris item for it mis-serves a different
document (documented in the manifest note). The OCW immunology course
joined the existing `ocw-zip` lane (52 files extracted from the course
zip).

### Considered and dropped (with reasons)

- **OpenStax Anatomy & Physiology / Microbiology ES editions** — dropped:
  the research citation claiming live Spanish editions was confabulated;
  no live source exists. The research file carries the correction and a
  verification-status section (`docs/research/2026-12-07-source-expansion.md`).
- **NIH Biosafety manual** — dropped at probe time: no live official PDF
  (`www.ors.od.nih.gov` is dead). A 2015 NIH Biosafety Monograph
  substitution (94 MB) is an open owner question; until it is answered
  the BMBL 6th edition is the biosafety reference on the appliance.

### Validated rebuild (2026-12-07)

Full live `just pipeline` run: every new fetch sha256-verified against
the manifest pins (a mismatch fails the build loudly), all 18 ZIMs
built, bundle manifest at **33.6 GiB total (17,342 artifacts)** against
the 64 GB budget — the tranche added 152 MiB shipped. (The pre-wave
estimate of ≈34.7 GiB counted zip download bytes; shipped artifacts are
the extracted-PDF ZIMs.) VM validation: `just vm-stop && just vm-up` +
`image/provision-vm.sh`, then `HUB_PORT=8081 image/smoke-test.sh
127.0.0.1` all green. Tranche spot-checks through the hub's `/content/`
proxy: the FEMA IS-100.c EN index lists its lesson PDFs (ICS variants +
IS0100c instructor/student materials), the ES IS-200.c index renders in
Spanish, the WHO Managing Epidemics ZIM opens with its 15.7 MiB PDF
fetching 200, and the CDC ES emergency-response guide renders under its
Spanish title.

## 18. Identity + notify packs (kanidm, arca-people, arca-notify): operations

The identity pack makes kanidm 1.12.2 the appliance's IdP (OIDC + LDAPS,
TLS pinned to a **per-site CA**), with the `arca-people` admin service
on `:8084` in front of it; the notify pack adds the `arca-notify`
`send()` API on `:8085` with a durable SQLite dispatch queue and
OpenSMTPD as the single MTA (port 25 LAN ingress, 587 localhost
submission). Live-verified end to end on the preview VM
2026-12-11 (Task 7). The x86 VM forwards: kanidm https `127.0.0.1:8443`
(`curl --resolve <site-domain>:8443:127.0.0.1 --cacert <ca.pem>`),
ldaps `127.0.0.1:3636`, arca-people `127.0.0.1:8084`, arca-notify
`127.0.0.1:8085`, guest SMTP `127.0.0.1:8025`.

**Enabling identity — read first.** `appliance.yaml` needs a
`site_domain` the deploying organization **owns or controls** (a
subdomain per site). The validator refuses domains nobody controls, in
plain language, at install. A `.local` fallback is accepted only with
`passkeys: false` and is PASSKEY-LIMITED (Chromium's RP-ID check —
password + TOTP only; ruling IN-R1). Enabling identity or notify also
prints a non-blocking warning: the packs **declare** `encryption-at-rest`
and `backup` guarantees the platform does not enforce yet (the
data-guarantees wave is the tracked follow-up). Browse Kolibri and the
people page **under the site domain**, not a bare IP — kanidm binds
strict OAuth2 redirect URIs to `http://<site-domain>:8082/…` and
`http://<site-domain>:8084/…`.

**CA trust ceremony (every client, once).** Kanidm's certificate
chains to a per-site CA the installer creates; it is in no system trust
store. The ops payload is `/etc/arca/kanidm/ca.pem` +
`ca.fingerprint` (colon-hex SHA-256). Verify before trusting: compare
the fingerprint out of band (it also displays as a QR at install), then
either trust the CA per-client or pass `--cacert ca.pem` (curl) /
configure the app. arca-people and the identity installer pin this CA
for every kanidm call.

**Kanidm.** Web UI + OIDC at `https://<site-domain>:8443`, LDAPS
`:3636`. Kanidm is the **only** credential store — ARCA services never
see passwords. The installer recovers the built-in `idm_admin`
(root-only `/etc/arca/kanidm-admin`, 0600) and creates the
`svc_arca_people` service account (`/etc/arca/kanidm-service-account`,
0600), granted `idm_people_admins` + `idm_group_admins` (a bare service
account sees nothing over the v1 API). A weekly offline
`kanidmd database backup` timer writes `/var/backups/kanidm/`
(rotation is the tracked TODO). Observed floor: ~141 MB RSS under
repeated OIDC load — well inside the provisional 1 GB floor.

**arca-people (people administration).** Unauthenticated visitors are
302'd to kanidm and never see admin HTML. Sign in as the first admin
person **`arca_admin`** (the installer creates it; root-only
`/etc/arca/people-admin` holds the generated credential — 0600, never
logged). `arca_admin` is a member of the **`admins`** group, which
gates every admin route (membership records are SPNs server-side; the
service matches bare names). From the people page: create/edit persons
(display name, email, phone), toggle group membership (groups must
exist — create them with `kanidm group create <name>`), and mint a
**credential-reset link/QR** per person — the person enrols their own
password/TOTP/passkey at the kanidm reset page; credentials never
travel through arca-people. Saving an email/phone also records the
person's **notification channels** in notify's channel table (channel
capture), so `send()` can address people by name. An expired account
(`kanidm person validity expire-at`) fails closed: the person can sign
in at kanidm but arca-people refuses them.

**Notify semantics.** `POST /send {to, message, urgency}` on `:8085`:
`to` may be a **person name** (resolved through the channel table;
unknown person → 422 naming them) or a **free-form address** (always
accepted; channel inferred). Rows land in the SQLite queue
(`/var/lib/arca-notify/queue.db`) and the dispatcher relays smtp rows
through localhost:587 into OpenSMTPD, which owns real delivery and its
spool. **WAN relay is off by default**: a recipient domain not in
`/etc/arca/notify.toml`'s `local_domains` becomes a `rejected` queue
row + log line, never a relay attempt; enabling outbound mail is a
two-place deployer gate (the commented relay block in `/etc/smtpd.conf`
+ `wan_relay = true`, and prefer an authenticated smarthost).
`local_domains` lists ONLY domains served by other LAN hosts — the
appliance hosts no mailboxes, and a listed domain whose DNS resolves
back to the appliance self-delivers into its own port 25 and spins
(remove the site domain from the list if it points at the appliance).
Note for LAN mail: **OpenSMTPD resolves via DNS only** — `/etc/hosts`
entries do not count; LAN mail domains need real DNS (or an internal
resolver). LAN-originated mail arriving on port 25 (EMR systems,
monitors) is piped to `arca-notify-mda`, which enqueues it
(store-and-forward: EMR mail is first-class queue traffic); malformed
mail becomes a `rejected` row and the pipe always exits 0, so one bad
message never stalls ingress. The dispatcher's envelope sender is null
(`MAIL FROM:<>`) so failed deliveries cannot bounce into a loop. The
inert gsm-sms/meshtastic channels requeue with backoff (routing policy
surface until the hardware lands).

**Bundle export/import (sneakernet federation).** Site keys:
`python -m compendium.identity keygen --dir <site>`. Destination creates
an invite (`invite create --dir <site> --site <name> --out invite.json`)
and communicates its **fingerprint** out of band (QR-displayable); the
source verifies it (`invite verify --invite … --fingerprint …
--store …` — a never-verified or mismatched fingerprint refuses
export). Export from a live directory: dump the persons fixture with
the kanidm service account, then `export --persons … --signing-key …
--invite … --fingerprint … --store … --out bundle.json` (data-only:
name/displayname/mail + groups; credentials never travel; any other
attribute refuses the export loudly). The destination diffs before
applying (`diff --bundle … --state-from … --decrypt-key …
--signer-key …` — per-person create/update with per-attribute LWW and
additive group merge, printed for admin confirmation) and imports with
`import --yes` or an interactive prompt; tampered ciphertext or an
untrusted signer fails closed in plain language. Imported people
re-enrol their credentials at the destination (reset-link ceremony).

**Kolibri OIDC (university pack).** Learners sign in at
`http://<site-domain>:8082/oidcauthenticate/` (kanidm → auto-created
Kolibri account; repeat logins never duplicate; progress survives
across login methods). No SSO button renders — the official plugin
wheel ships no built frontend for it (a login-button hook 500'd the
auth page and was removed; the URL is the operator link). Local
username/password login is unaffected and remains the fallback.

**Smoke.** `HUB_PORT=8081 image/smoke-test.sh 127.0.0.1` covers the
new surfaces when the identity pack is enabled: the hub Administration
card + `/admin/` redirect, the kanidm JWKS endpoint, the arca-people
unauthenticated-302 (never admin HTML), the notify `/healthz`, and the
Kolibri SSO entry redirect. All green on the preview VM 2026-12-11.


## 19. Content tranche 2 (2026-12-11): facility resilience, ES science lane, L0 civil defense

Content tranche 2 (2026-12-10/11) grew the bundle from tranche-1's 33.6 GiB
to **33.8 GiB total (17,363 artifacts)** against the 64 GB budget — 21 new
core ZIMs (208 MiB shipped) plus the Sphere **on-demand pack**
`humanitarian-standards` (112.6 MiB, outside the core bundle by design).
Validated by the full live pipeline run + fresh VM rebuild on 2026-12-11.
Design + rulings:
`docs/superpowers/specs/2026-12-10-content-tranche2-design.md`; per-source
provenance + license evidence in each source's `license_note` in
`manifest.yaml`.

### What's new in the library (21 core ZIMs)

| ZIM | contents | size | sha256 (prefix) |
| --- | --- | --- | --- |
| `who_ipc_outbreak_toolkit_en` | WHO Framework and Toolkit for IPC in Outbreak Preparedness, Readiness and Response (2021) — the tranche-1 spec item that never shipped | 0.8 MiB | `1d29175ae811` |
| `who_ipc_outbreak_toolkit_es` | OMS Marco y herramientas para las IPC (2023 ES translation) | 2.2 MiB | `bf74a660bf37` |
| `paho_es_admin_es` | PAHO ES administration curation (8 titles in one ZIM): integrated health-networks framework 2025, health-information-systems evaluation 2022, national immunization strategy 2023, COVID-19 vaccination deployment plan 2021, Immunization Plan of Action 2030 (2025), facility outbreak pathogens 2026, dengue early alert 2021, community event-based surveillance 2026 | 45.9 MiB | `4a3136029d43` |
| `who_wash_fit_2e_en` | WHO/UNICEF WASH FIT 2e (2022) — facility water/sanitation/hygiene improvement | 5.6 MiB | `16899a0b5b09` |
| `who_wash_fit_2e_es` | OMS/UNICEF WASH FIT 2e (ES) | 4.4 MiB | `268facdcff65` |
| `who_quality_immunization_2022_en` | WHO Quality immunization services: a planning guide (2022) | 0.5 MiB | `f7ed85da704e` |
| `who_quality_immunization_2022_es` | OMS Servicios de inmunización de calidad (2022 ES) | 0.7 MiB | `640fd03772bd` |
| `who_laboratory_biosafety_manual_4e_en` | WHO Laboratory Biosafety Manual 4e (2020) — first-hand license-verified at probe (dc.rights + copyright page, both CC) | 3.1 MiB | `971ed82492aa` |
| `who_laboratory_biosafety_manual_4e_es` | OMS Manual de bioseguridad en el laboratorio 4e (ES) | 1.8 MiB | `38358450ffc9` |
| `fema_is_288a_en` | FEMA IS-288.a Role of Voluntary Organizations (PDS completion, current-edition per-file PDF) | 0.8 MiB | `44e2b6d88a2e` |
| `fema_is_703b_en` | FEMA IS-703.b NIMS Resource Management (complete-course zip; 8 PDFs) | 12.0 MiB | `4276770983a6` |
| `fema_is_75_en` | FEMA IS-75 Military Resources in Emergency Management (DSCA playbook) | 9.7 MiB | `c5f4142a6357` |
| `fema_is_505_en` | FEMA IS-505 Religious Literacy and Competency in Crises | 2.0 MiB | `368aab885e19` |
| `fema_is_909_en` | FEMA IS-909 Community Preparedness (L0) | 4.9 MiB | `00163c8d3d64` |
| `fema_is_909_es` | FEMA IS-909 Community Preparedness, official Spanish edition | 4.9 MiB | `b7bb7d7467f6` |
| `fema_nrf_en` | FEMA National Response Framework, 4th ed (2019) — resolves the dropped IS-800.d (its materials page is empty; the NRF document is the framework) | 1.5 MiB | `9d6f28c2e7cd` |
| `nih_biosafety_monograph_2015_en` | NIH Safety by Design: 2015 Biosafety Monograph (219 pp; owner gate Q1 defaulted include-if-license-clean, no veto on record) | 89.9 MiB | `95424ed9d1cd` |
| `ready_gov_household_en` | Ready.gov household preparedness: Are You Ready? + supply-kit checklist, family comms plan, document safeguarding | 5.6 MiB | `1c14ff13becf` |
| `ready_gov_household_es` | listo.gov/ready.gov/es counterparts: ¿Está listo? + kit checklist, family comms form ES, 12-maneras postcard | 5.0 MiB | `57264b968dbf` |
| `ready_gov_hazards_en` | 10 hazard info sheets 2024–2025 (earthquake, flood, hurricane, wildfire, tornado, winter storm, extreme heat, power outage, tsunami, volcano) | 3.8 MiB | `5922b075a53e` |
| `ready_gov_hazards_es` | 9 ES hazard sheets | 2.9 MiB | `dbb7f313e14a` |

All WHO/PAHO titles are CC BY-NC-SA 3.0 IGO (non-commercial family, §10);
all US-gov titles public domain §105 (attribution carried per source).

### Considered and dropped (with reasons)

- **WHO Hospital Safety Index** — DROPPED at probe: the current edition's
  copyright pages print "All rights reserved", no dc.rights CC — never
  assumed (tranche-1 OpenStax-ES lesson).
- **FEMA IS-800.d / IS-3 / IS-360** — DROPPED: IS-800.d's materials page
  lists no files (delivery is sign-in-gated; the NRF document ships instead
  as `fema_nrf_en`); IS-3 is retired (302 to a DHS course); IS-360 has no
  course-files (content behind emilms sign-in).
- **LibreTexts Español Microbiología ("Sin límites")** — REJECTED by the
  new audited lane's per-page license audit: 15 of 782 pages carry no
  declared allowlisted license (live census 2026-12-11). No manifest entry,
  no artifact — the ES micro/immuno gap stays open (recorded follow-up);
  the lane stands ready for the next hand-picked candidate. Per-book
  license audit results in the manifest Task-5 header.
- **Sphere Handbook itself + third-party Sphere-catalog items** — excluded
  (Handbook all-rights-reserved, permission letter drafted; HSP standards
  all third-party CC BY-NC-ND 4.0, default-drop).
- **AHRQ** — still owner-gated (Q2 US-only public-domain ruling; unfilled,
  re-flagged, not re-litigated).

### On-demand pack: humanitarian-standards (Sphere resources)

The Sphere harvest (spec row 15) ships as the on-demand pack
`packs/humanitarian-standards`, NOT in the core bundle: no zims.json entry
(123 core entries), no bundle-manifest artifact, no 64 GB budget count.
17 Sphere-authored resources admitted (11 EN + 6 ES, CC BY 4.0 per the
site's "Unless otherwise stated…" grant; per-item license filter at
fetch), 112.6 MiB of the ~150 MB cap; one item (sphere-microlearning-assets,
39.4 MB) cap-cut. Pack payload + per-item census at
`data/humanitarian-standards/` (index.json with the verbatim grant,
admissions with sha256, drops with reasons). The pack lands dark until an
operator enables it AND the guest-side installer ships (platform
follow-up, same class as the hub media route). The `/library` page shows
the pack only as a source-version note, not a card.

### Validated rebuild (2026-12-11)

Full live `just pipeline` run: every tranche-2 fetch sha256-verified
against the manifest pins (iris.who.int / iris.paho.org bitstreams,
training.fema.gov, ors.od.nih.gov live; ready.gov official URLs unblocked
since the task-4 probe, self-healing as designed; Sphere wp-content pins
via timestamped Wayback `id_` replays). All 21 core ZIMs built, bundle at
**33.8 GiB (17,363 artifacts)** — the spec's ≈34 GiB arithmetic holds.
Suite 1132 passed / ruff clean. VM validation: fresh 60G overlay,
`image/provision-vm.sh` from this branch, `HUB_PORT=8081
image/smoke-test.sh 127.0.0.1` all green (hub, formulary, Wikipedia
through the proxy, OCW + Borden link-audit crawls, university, identity,
notify). Tranche spot-checks through the hub's `/content/` proxy: WASH FIT
2e ES and LBM4 ES open under their Spanish titles, the IPC toolkit and
NRF open EN, `ready_gov_household_es` renders in Spanish, IS-909 EN/ES
resolve, the NIH Monograph opens, and a WASH FIT chapter PDF serves
byte-exact (4,563,540 B) through the raw path — the embedded PDF.js
reader wraps PDFs by default (the reader-viewer wave), raw download stays
reachable.
