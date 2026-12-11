"""End-to-end pilot bundle orchestrator.

``python -m compendium.pipeline --content-dir data/ [--skip-fetch] [--skip-zim]``
runs the whole content build in stage order:

    manifest load (license gate) -> eEML page fetch -> Wikipedia ZIM
    downloads -> eEML parse -> Wikidata ES labels -> merge -> DailyMed
    labels (INN->USAN aliasing, ruling R5) -> zims stage (manifest-driven:
    every non-placeholder http source with ``payload: pdf`` is staged into
    its own subdirectory and built into a ZIM, ``payload: xml`` sources go
    through the MedlinePlus lane — one source, one ZIM per language,
    ``payload: html`` sources go through the CDC HTML scrape lane — one
    manual index, one ZIM, ``payload: ocw-zip`` sources go through the MIT
    OCW course-zip lane — one course zip, one ZIM, ``payload: fema-is``
    sources go through the FEMA Independent Study course-zip lane — one
    complete-course zip, one ZIM per course edition; ``payload:
    libretexts-book`` sources go through the LibreTexts Español audited
    per-book lane — the per-page license audit must pass before the
    whole-book PDF export is fetched and built into one ZIM per book;
    ``payload:
    borden-books`` sources go through the Borden book lane — the pinned
    zimit ZIM is staged as a build input (never shipped, never
    cataloged) and one ZIM is built per enumerated book;
    placeholder sources are logged-skipped, ruling R7) -> statpearls
    stage (wave 3: the manifest's ``statpearls`` entry, payload ``api``,
    is enumerated via E-utilities and fetched as Bookshelf chapter pages
    at <=3 rps into a resumable cache, then built into
    ``statpearls_en_all_<edition>.zim`` with chapter article HTML
    unaltered per CC BY-NC-ND 4.0) -> khan stage (wave 3: the manifest's
    ``khan-*`` entries, payload ``api``, select topic subtrees from the
    official Kolibri Studio channel database; ONLY nodes licensed exactly
    CC BY-NC-SA survive the compliance filter, kept lessons render into
    ``khan_academy_en_all_<edition>.zim``, and their media stage under
    ``media/khan/`` capped at an 8 GiB budget) -> khan-es stage
    (university pack, Task 3: the manifest's ``khan-es-*`` entries, same
    compliance filter against the official Khan Academy (Español) channel
    database; each topic's kept lessons render into their own
    ``khan_academy_es_<topic-slug>_<edition>.zim`` and their media stage
    under ``media/khan-es/`` capped at its own 8 GiB budget) -> university
    stage (university pack, Task 4: the appliance's Kolibri payload —
    license-filtered, integrity-verified channel dbs re-emitted from the
    khan lanes' cached Studio databases, per-language needed-checksum
    lists, the pinned Kolibri runtime (the manifest's
    ``university-kolibri`` source, payload ``tool`` — an appliance input,
    never cataloged), and the guest import manifest) -> media stage
    (every ``payload: video`` source's lecture-video collection is staged
    under ``media/<course-slug>/`` with per-file pins and a 20 GB budget —
    NO ZIM is built and zims.json is untouched: store now, serve later,
    ruling W2-R11) -> sphere stage (tranche 2, Task 6: the manifest's
    ``payload: sphere-resource`` sources are per-item licensed harvests —
    every item page classifies BEFORE its file stages, and admitted
    items build the on-demand ``humanitarian-standards`` pack under
    ``data/humanitarian-standards/`` — outside the core bundle and
    zims.json by design, spec row 15) -> formulary db
    build -> bundle manifest printout with per-file sha256 + provenance
    and a 64 GB budget check.

Every stage logs its source name, version, and artifact path; any stage
failure exits non-zero naming the stage. ``--skip-fetch`` disables all
network access (DailyMed/Wikidata then answer from their on-disk caches)
and is strict about staged content: a pdf source with missing staged
files fails the zims stage loudly instead of downloading or silently
skipping (a video source's manifest pin map is its offline file list —
missing staged media fails the media stage the same way).
``--skip-zim`` skips the multi-GB ZIM downloads and ZIM builds and the
media stage, and leaves the zims.json catalog untouched (a skipped run
only sees partial state and must never clobber the catalog a full run
wrote).
"""

import argparse
import dataclasses
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import httpx

from compendium.dailymed import fetch_labels
from compendium.db import build_formulary_db
from compendium.eml import MIN_ENTRIES, merge_eml, parse_eeml
from compendium.esnames import fetch_es_labels
from compendium.fetch import FetchResult, fetch_source
from compendium.manifest import Source, load_licenses, load_manifest
from compendium.sources import expected_staged_filenames, stage_pdf_source_results

BUDGET_GB = 64.0

# Edition stamp for pipeline-built ZIM filenames (wave-1 naming convention,
# see the manifest.yaml header): <prefix>_<slug>_<lang>_<edition>.zim.
ZIM_EDITION = "2026-12"

# Khan Academy lane (wave 3, Task 4, ruling W3-R4): total staged-media
# budget, enforced in manifest topic priority order (Biology first) —
# the download stops cleanly at the cap and never exceeds it.
KHAN_BUDGET_BYTES = 8 * 1024**3

# Borden book lane (content-quality wave, Task 4, ruling CQ-R2): total
# extracted book-bytes budget, enforced HERE in the pipeline wiring —
# borden.py stays pipeline-agnostic.
BORDEN_BUDGET_BYTES = 8_000_000_000

# The official Kolibri Studio channel ("Khan Academy (English - US
# curriculum)", v5, published 2026-01-23 — access spike 2026-12-06).
KHAN_CHANNEL_ID = "c9d7f950ab6b5a1199e3d6c10d7f0103"
KHAN_CHANNEL_DB_URL = (
    f"https://studio.learningequality.org/content/databases/{KHAN_CHANNEL_ID}.sqlite3"
)
KHAN_STORAGE_BASE_URL = "https://studio.learningequality.org/content/storage"

# Manifest source name -> channel topic_path prefix selector. Verified
# against the live channel v5 database 2026-12-06 via load_channel: the
# manifest URL tails map to these real topic titles (e.g.
# khanacademy.org/math/arithmetic is the "Math/Arithmetic" subtree; the
# "Health & Medicine" topic no longer exists — medical content lives
# under Biology, ruling W3-R4). The stage walks the khan-* sources in
# MANIFEST order, which is the media download priority (Biology first).
KHAN_TOPIC_SELECTORS = {
    "khan-biology": "Science & Engineering/Biology",
    "khan-arithmetic": "Math/Arithmetic",
    "khan-pre-algebra": "Math/Pre-algebra",
    "khan-algebra-1": "Math/Algebra 1",
}

# Khan Academy (Español) lane (university pack, Task 3): the ES twin of
# the EN lane — same compliance filter (only license_name exactly
# "CC BY-NC-SA" survives), same 8 GiB media budget, but one ZIM per
# topic. Channel verified against the live ES database 2026-12-06:
# "Khan Academy (Español)", v14; license census 16,055 CC BY-NC-SA /
# 7,933 Special Permissions / 7 CC BY-NC-ND / 6,074 topics (NULL).
KHAN_ES_CHANNEL_ID = "c1f2b7e6ac9f56a2bb44fa7a48b66dce"
KHAN_ES_CHANNEL_DB_URL = (
    f"https://studio.learningequality.org/content/databases/{KHAN_ES_CHANNEL_ID}.sqlite3"
)
KHAN_ES_BUDGET_BYTES = 8 * 1024**3

# University pack (Task 4): the pinned Kolibri runtime filename staged
# into data/university/ (the manifest's `university-kolibri` source,
# payload: tool — an appliance INPUT, never cataloged).
UNIVERSITY_PEX_NAME = "kolibri-0.19.5.pex"

# Manifest source name -> ES channel topic_path prefix selector, verified
# present in the live ES channel v14 database 2026-12-06 (note the
# capital I in "Álgebra I"). The stage walks the khan-es-* sources in
# MANIFEST order, which is the media download priority.
KHAN_ES_TOPIC_SELECTORS = {
    "khan-es-biology": "Ciencia/Lecciones de biología",
    "khan-es-arithmetic": "Matemáticas/Aritmética",
    "khan-es-pre-algebra": "Matemáticas/Preálgebra",
    "khan-es-algebra-1": "Matemáticas/Álgebra I",
}

# Human titles for pipeline-built ZIMs and the zims.json catalog; a
# manifest `title` key on the source wins, unknown sources fall back to
# the manifest source name.
ZIM_TITLES = {
    "wikipedia-en-medicine": "Wikipedia Medicine (English)",
    "wikipedia-es-medicine": "Wikipedia Medicina (español)",
    "openstax-anatomy-physiology": "OpenStax Anatomy and Physiology 2e",
    "openstax-microbiology": "OpenStax Microbiology",
    "openstax-biology-2e": "OpenStax Biology 2e",
    "who-guidelines-en": "WHO Guidelines (English)",
    "who-guidelines-es": "WHO Guidelines (Spanish)",
    "fda-emergency-reference": "FDA Bad Bug Book, 2nd edition",
    "cdc-principles-epidemiology": "CDC Principles of Epidemiology (SS1978)",
}

# ZIM creator (attribution) by source-name prefix.
_ZIM_CREATORS = (
    ("openstax-", "OpenStax (Rice University)"),
    ("ocw-", "MIT OpenCourseWare"),
    ("fema-", "Federal Emergency Management Agency (FEMA)"),
    ("libretexts-", "LibreTexts"),
    ("borden-", "Borden Institute (U.S. Army Medical Center of Excellence)"),
    ("who-", "World Health Organization"),
    ("fda-", "U.S. Food and Drug Administration"),
    ("cdc-", "U.S. Centers for Disease Control and Prevention"),
    ("hesperian-", "Hesperian Health Guides"),
)

# The manifest's who-eml-en URL cites the official WHO publication page;
# the machine-readable form of the 23rd EML is the eEML web list (ruling
# R4), and that page is what gets fetched and parsed.
EEML_PAGE_URL = "https://list.essentialmeds.org/"
EEML_PAGE_FILENAME = "who-eml-en.html"

# Curated INN -> USAN alias map (ruling R5): the well-known name
# divergences between the WHO EML (INN) and US labeling (USAN), so
# DailyMed labels are found under the name US labels actually use.
# Labels are fetched under the USAN name but recorded keyed to the EML
# (INN) name so the db join works. Keep this map small and curated —
# only true synonyms, never merely similar drugs (e.g. gliclazide is
# NOT mapped to glipizide). Prodrug/active pairs are deliberately not
# aliased either: carbimazole is NOT mapped to methimazole (it is a
# prodrug with different potency and dosing), so carbimazole honestly
# lands in labels_failed instead of borrowing the wrong label.
INN_TO_USAN = {
    "paracetamol": "acetaminophen",
    "paracetamol (acetaminophen)": "acetaminophen",
    "salbutamol": "albuterol",
    "adrenaline": "epinephrine",
    "noradrenaline": "norepinephrine",
    "frusemide": "furosemide",
    "rifampicin": "rifampin",
    "co-trimoxazole": "sulfamethoxazole and trimethoprim",
    "lignocaine": "lidocaine",
    "aciclovir": "acyclovir",
    "ciclosporin": "cyclosporine",
    "chlorphenamine": "chlorpheniramine",
    "ergometrine": "ergonovine",
    "glibenclamide": "glyburide",
    "norethisterone": "norethindrone",
    "suxamethonium": "succinylcholine",
    "phytomenadione": "phytonadione",
    "desferrioxamine": "deferoxamine",
    "hyoscine": "scopolamine",
    "amoxicillin + clavulanic acid": "amoxicillin and clavulanate potassium",
    "artemether + lumefantrine": "artemether and lumefantrine",
    "lopinavir + ritonavir": "lopinavir and ritonavir",
    "ethinylestradiol + levonorgestrel": "ethinyl estradiol and levonorgestrel",
}


class StageError(Exception):
    """A pipeline stage failure; the message names the stage."""

    def __init__(self, stage: str, cause: object):
        self.stage = stage
        super().__init__(str(cause))


def _stage(stage, fn):
    try:
        return fn()
    except StageError:
        raise
    except Exception as exc:
        raise StageError(stage, exc) from exc


def _log(stage: str, message: str):
    print(f"==> [{stage}] {message}", flush=True)


def _human(nbytes: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if nbytes < 1024 or unit == "TiB":
            return f"{nbytes:.1f} {unit}" if unit != "B" else f"{int(nbytes)} B"
        nbytes /= 1024
    return f"{nbytes:.1f} TiB"


def _offline_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"network disabled (--skip-fetch): {request.url}", request=request
        )

    return httpx.MockTransport(handler)


def dailymed_query_name(inn_name: str) -> str:
    """Map an eEML (INN) name to the name DailyMed is queried with (R5)."""
    return INN_TO_USAN.get(" ".join(inn_name.lower().split()), inn_name)


def fetch_dailymed_labels(inn_names, cache_dir, transport=None):
    """Fetch labels under USAN aliases, keyed back to the INN names.

    Returns ``(labels, failed)`` where both are expressed in INN names:
    each label's ``drug_name`` is rewritten to the INN name so the db
    join in :mod:`compendium.db` works unchanged.
    """
    query_of = {inn: dailymed_query_name(inn) for inn in dict.fromkeys(inn_names)}
    report = fetch_labels(list(query_of.values()), cache_dir, transport=transport)
    by_query = {label.drug_name: label for label in report.labels}
    labels, failed = [], []
    for inn, query in query_of.items():
        doc = by_query.get(query)
        if doc is None:
            failed.append(inn)
        else:
            labels.append(dataclasses.replace(doc, drug_name=inn))
    return labels, failed


def _fetch_eml_page(gate: Source, sources_dir: Path, skip_fetch: bool) -> Path:
    fetch_src = dataclasses.replace(
        gate, name=EEML_PAGE_FILENAME, url=EEML_PAGE_URL, placeholder=False
    )
    if skip_fetch:
        path = sources_dir / EEML_PAGE_FILENAME
        if not path.is_file():
            raise StageError(
                "fetch-eml",
                f"cached eEML page missing at {path}; run once without --skip-fetch",
            )
        _log("fetch-eml", f"who-eml-en (cached, --skip-fetch): {path}")
        return path
    result = fetch_source(fetch_src, sources_dir)
    _log(
        "fetch-eml",
        f"who-eml-en sha256:{result.sha256[:12]} -> {result.path} "
        f"({_human(result.bytes)})",
    )
    return result.path


def _download_zims(
    sources,
    zims_dir: Path,
    skip: bool,
    staging_root: Path,
    transport=None,
) -> list[tuple[Source, FetchResult]]:
    zim_sources = [
        s for s in sources if s.fetch_method == "zim-download" and not s.placeholder
    ]
    results = []
    for source in zim_sources:
        filename = source.url.rsplit("/", 1)[-1]
        # A zim-download whose payload is not "zim" (today: borden-books)
        # is a build INPUT, not a shipped artifact: it stages under
        # staging/<source>/ for its bespoke lane and never enters
        # data/zims/, the results list, or the zims.json catalog.
        build_input = source.payload != "zim"
        target_dir = staging_root / source.name if build_input else zims_dir
        target = target_dir / filename
        # Fetch under the ZIM's own filename so the cache check in
        # fetch_source finds it on reruns.
        fetch_src = dataclasses.replace(source, name=filename)
        pins = source.sha256 or {}
        pin_status = (
            "pin verified"
            if filename in pins
            else "UNPINNED (digest recorded; backfill into the manifest's "
            "'sha256:' map)"
        )
        suffix = " — build input, not shipped" if build_input else ""
        if skip:
            if target.is_file():
                # fetch_source's cache path only hashes the existing file;
                # no network happens under --skip-fetch/--skip-zim.
                result = fetch_source(fetch_src, target_dir, transport=transport)
                _log(
                    "fetch-zim",
                    f"{source.name}: using existing {result.path} "
                    f"(sha256:{result.sha256[:12]}, {pin_status}, "
                    f"{_human(result.bytes)}){suffix}",
                )
                if not build_input:
                    results.append((source, result))
            else:
                _log("fetch-zim", f"{source.name}: skipped (--skip-fetch/--skip-zim)")
            continue
        result = fetch_source(fetch_src, target_dir, transport=transport)
        _log(
            "fetch-zim",
            f"{source.name} sha256:{result.sha256[:12]} {pin_status} "
            f"-> {result.path} ({_human(result.bytes)}){suffix}",
        )
        if not build_input:
            results.append((source, result))
    return results


def _build_hesperian_zims(manifest_path, licenses_path, zims_dir) -> list[Path]:
    """Build Hesperian ZIMs — only reached when the manifest entry is no
    longer a placeholder (ruling R7 keeps it out of pilot bundles)."""
    from compendium.hesperian import fetch_hesperian
    from compendium.zim import build_pdf_zim

    pdfs = fetch_hesperian(zims_dir / "hesperian-pdfs", manifest_path, licenses_path)
    built = []
    groups: dict[tuple[str, str], list[Path]] = {}
    for pdf in pdfs:
        _, anchor, lang, _ = pdf.name.split("-", 3)
        groups.setdefault((anchor, lang), []).append(pdf)
    for (anchor, lang), group in groups.items():
        title = f"Hesperian: {anchor} ({lang})"
        built.append(
            build_pdf_zim(
                group, title, lang, zims_dir / f"hesperian_{anchor}_{lang}.zim"
            )
        )
        _log("zims", f"{title} -> {built[-1]}")
    return built


def zim_filename(source: Source) -> str:
    """Wave-1 ZIM naming: ``<prefix>_<slug>_<lang>_<edition>.zim``.

    Public-health mirror sources (fda-*/cdc-*) get the ``publichealth_``
    prefix; a source whose name already ends in its language code (e.g.
    ``who-guidelines-en``) does not repeat it.
    """
    lang = source.languages[0]
    slug = source.name.replace("-", "_")
    if slug.startswith(("fda_", "cdc_")):
        slug = f"publichealth_{slug}"
    if not slug.endswith(f"_{lang}"):
        slug = f"{slug}_{lang}"
    return f"{slug}_{ZIM_EDITION}.zim"


def _zim_creator(source_name: str) -> str:
    for prefix, creator in _ZIM_CREATORS:
        if source_name.startswith(prefix):
            return creator
    return source_name


def source_title(source: Source) -> str:
    """Display title: manifest ``title`` key, then the wave-1 table, then
    the source name (the derived slug)."""
    return source.title or ZIM_TITLES.get(source.name, source.name)


def license_display_name(source: Source, licenses: dict[str, dict]) -> str:
    """Human-readable license name for the zims.json catalog."""
    entry = licenses.get(source.license) or {}
    return entry.get("name") or source.license


# Call sites predate the public names (wave 3, Task 7); keep the aliases.
_source_title = source_title
_license_name = license_display_name


def write_zims_json(zims_dir: Path, catalog: list[dict]) -> Path:
    """Write the hub's zims.json catalog (schema v3) into ``zims_dir``.

    Single writer for the catalog: the pipeline's bundle stage and the
    update applier both compose their entry lists and hand them here, so
    the on-disk shape (indent, trailing newline) never diverges. The
    write is atomic (temp file + fsync + ``os.replace``): zims.json is
    the hub's single metadata source on an appliance with no pipeline to
    regenerate it, so a power cut mid-write must never leave a torn file.
    """
    path = Path(zims_dir) / "zims.json"
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w") as f:
        f.write(json.dumps(catalog, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)
    return path


def _zim_attribution(source: Source, licenses: dict[str, dict]) -> str:
    """ZIM index-footer attribution: the source's license NAME and URL.

    The license key alone ("cc-by-nc-sa-3.0-igo") is not attribution —
    the footer must state the license a reader can look up.
    """
    entry = licenses.get(source.license) or {}
    name = entry.get("name") or source.license
    ref = entry.get("spdx_or_url", "")
    ref_text = ref if ref.startswith("http") else f"SPDX {ref}"
    return (
        f"License: {name} ({ref_text}) — see the bundle manifest and the "
        f"manifest.yaml entry '{source.name}' for terms."
    )


def _build_source_zims(
    sources,
    staging_root: Path,
    zims_dir: Path,
    manifest_path,
    licenses_path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
) -> list[dict]:
    """Manifest-driven zims stage: stage pdf-payload http sources and build
    one ZIM per source into ``zims_dir``; xml-payload sources go through
    the MedlinePlus lane (one source -> one ZIM per language); html-payload
    sources go through the CDC HTML scrape lane (one manual -> one ZIM);
    ocw-zip-payload sources go through the MIT OCW course-zip lane (one
    course zip -> one ZIM); borden-books-payload sources go through the
    Borden book lane (the pinned zimit ZIM is a build input -> one ZIM
    per enumerated book).

    Each staged source gets its OWN subdirectory of ``staging_root`` (the
    fetch cache keys on filename within a directory, so a shared dir would
    alias files across sources). Placeholder sources are logged-skipped
    (ruling R7). Returns one record per built ZIM: path, source name,
    display title, audience tiers, license name, sha256, and the staging
    FetchResults (per-file provenance).
    """
    built = []
    license_map = load_licenses(licenses_path)
    for source in sources:
        if source.payload == "borden-books":
            # Borden book lane (content-quality Task 4): the pinned zimit
            # ZIM is a build input (staged by the fetch-zim stage, never
            # shipped); one ZIM is built per enumerated book.
            if source.placeholder:
                _log(
                    "zims",
                    f"{source.name}: skipped (placeholder — license pending, "
                    "ruling R7)",
                )
                continue
            if skip_zim:
                _log("zims", f"{source.name}: ZIM build skipped (--skip-zim)")
                continue
            built.extend(
                _build_borden_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        if source.fetch_method != "http" or source.payload not in (
            "pdf",
            "xml",
            "html",
            "ocw-zip",
            "fema-is",
            "libretexts-book",
        ):
            continue
        if source.placeholder:
            _log(
                "zims",
                f"{source.name}: skipped (placeholder — license pending, ruling R7)",
            )
            continue
        if skip_zim:
            _log("zims", f"{source.name}: ZIM build skipped (--skip-zim)")
            continue
        if source.payload == "xml":
            built.extend(
                _build_xml_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        if source.payload == "html":
            built.append(
                _build_html_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        if source.payload == "ocw-zip":
            built.append(
                _build_ocw_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        if source.payload == "fema-is":
            built.append(
                _build_fema_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        if source.payload == "libretexts-book":
            built.append(
                _build_libretexts_source_zims(
                    source,
                    staging_root=staging_root,
                    zims_dir=zims_dir,
                    license_map=license_map,
                    skip_fetch=skip_fetch,
                    transport=transport,
                )
            )
            continue
        record_meta = {
            "source": source.name,
            "title": _source_title(source),
            "tiers": source.tiers,
            "license_name": _license_name(source, license_map),
            "type": source.content_type,
        }
        if source.name == "hesperian-guides":
            # Hesperian's per-chapter index pages need a bespoke scraper,
            # not URL staging. Only reachable once the R7 placeholder lifts.
            for zim_path in _build_hesperian_zims(
                manifest_path, licenses_path, zims_dir
            ):
                built.append(
                    {
                        "path": zim_path,
                        **record_meta,
                        "sha256": _sha256_file(zim_path),
                        # hesperian_<anchor>_<lang>.zim
                        "lang": zim_path.stem.rsplit("_", 1)[-1],
                        "inputs": [],
                    }
                )
            continue
        staged_dir = staging_root / source.name
        if skip_fetch:
            # Offline mode is strict: never touch the network, and never
            # silently drop a source — a missing staged file fails the stage.
            missing = [
                name
                for name in expected_staged_filenames(source)
                if not (staged_dir / name).is_file()
            ]
            if missing:
                raise StageError(
                    "zims",
                    f"{source.name}: --skip-fetch but staged file(s) missing: "
                    f"{', '.join(missing)} (expected in {staged_dir}); "
                    "run once without --skip-fetch",
                )
        results = stage_pdf_source_results(source, staged_dir, transport=transport)
        pins = source.sha256 or {}
        for result in results:
            # Cached files report urls[0] from fetch_source; no provenance
            # is persisted for them, so say "cached" rather than assert a URL.
            provenance = "cached" if result.from_cache else result.served_url
            if result.path.name in pins:
                pin_status = "pin verified"
            else:
                pin_status = (
                    "UNPINNED (digest recorded; backfill into the manifest's "
                    "'sha256:' map)"
                )
            _log(
                "zims",
                f"{source.name}: {result.path.name} sha256:{result.sha256} "
                f"{pin_status} provenance:{provenance} ({_human(result.bytes)})",
            )
        out_path = zims_dir / zim_filename(source)
        pdfs = [result.path for result in results]
        if out_path.exists() and out_path.stat().st_mtime >= max(
            pdf.stat().st_mtime for pdf in pdfs
        ):
            _log(
                "zims",
                f"{source.name}: {out_path.name} up to date "
                f"({_human(out_path.stat().st_size)})",
            )
        else:
            from compendium.zim import build_pdf_zim

            build_pdf_zim(
                pdfs,
                record_meta["title"],
                source.languages[0],
                out_path,
                creator=_zim_creator(source.name),
                attribution=_zim_attribution(source, license_map),
            )
            _log(
                "zims",
                f"{source.name}: built {out_path.name} "
                f"({_human(out_path.stat().st_size)})",
            )
        built.append(
            {
                "path": out_path,
                **record_meta,
                "sha256": _sha256_file(out_path),
                "lang": source.languages[0],
                "inputs": results,
            }
        )
    return built


def _build_xml_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> list[dict]:
    """XML lane: one MedlinePlus topics source -> one ZIM per language.

    The staged XML lives at ``staging/<source>/mplus_topics.xml`` under a
    stable name (the upstream dated filename rotates). Each language's
    topics render to offline pages and build into
    ``medlineplus_<lang>_<edition>.zim``; EN<->ES pages cross-link via
    the sibling ZIM's stem. Returns one record per built ZIM (same shape
    as the pdf lane's records, so the zims.json catalog and the bundle
    manifest pick them up unchanged).
    """
    from compendium.medlineplus import (
        STAGED_FILENAME,
        ZIM_TITLES,
        fetch_topics_xml,
        parse_topics,
        render_pages,
    )
    from compendium.zim import build_html_zim

    if source.name != "nih-medlineplus-topics":
        raise StageError(
            "zims", f"{source.name}: no xml lane registered for this source"
        )
    staged_dir = staging_root / source.name
    if skip_fetch and not (staged_dir / STAGED_FILENAME).is_file():
        raise StageError(
            "zims",
            f"{source.name}: --skip-fetch but staged file missing: "
            f"{staged_dir / STAGED_FILENAME}; run once without --skip-fetch",
        )
    result = fetch_topics_xml(source, staged_dir, transport=transport)
    provenance = "cached" if result.from_cache else result.served_url
    _log(
        "zims",
        f"{source.name}: {result.path.name} sha256:{result.sha256} "
        f"provenance:{provenance} ({_human(result.bytes)})",
    )
    topics = parse_topics(result.path)
    # The staged file's mtime is the fetch date: it dates the content even
    # when a later --skip-fetch run rebuilds from cache.
    fetch_date = (
        datetime.fromtimestamp(result.path.stat().st_mtime, UTC).date().isoformat()
    )
    license_name = _license_name(source, license_map)
    attribution = (
        f"Information from MedlinePlus.gov — fetched {fetch_date}. "
        f"{_zim_attribution(source, license_map)}"
    )
    zim_names = {lang: f"medlineplus_{lang}_{ZIM_EDITION}" for lang in source.languages}
    records = []
    for lang in source.languages:
        pages = render_pages(
            topics,
            only_lang=lang,
            fetch_date=fetch_date,
            license_name=license_name,
            cross_zim=zim_names,
        )
        out_path = build_html_zim(
            name=zim_names[lang],
            title=ZIM_TITLES[lang],
            lang=lang,
            pages=pages,
            attribution=attribution,
            license_name=license_name,
            out_dir=zims_dir,
        )
        _log(
            "zims",
            f"{source.name}: built {out_path.name} "
            f"({len(pages)} pages, {_human(out_path.stat().st_size)})",
        )
        records.append(
            {
                "path": out_path,
                "source": source.name,
                "title": ZIM_TITLES[lang],
                "tiers": source.tiers,
                "license_name": license_name,
                "type": source.content_type,
                "sha256": _sha256_file(out_path),
                "lang": lang,
                "inputs": [result],
            }
        )
    return records


def _build_html_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> dict:
    """HTML scrape lane: one manual index page -> one ZIM of chapters.

    A live run scrapes the manual (index -> chapter links matching the
    manifest's ``link_regex`` -> one offline page per chapter, politeness
    delay, loud failures — never a partial or empty ZIM) and stages the
    rendered pages under ``staging/<source>/``; ``--skip-fetch`` rebuilds
    from those staged pages and fails loudly when they are missing. There
    is no Wayback fallback for multi-page scrapes: an unreachable index
    is a loud stage failure. Returns one record (same shape as the pdf
    lane's), so the zims.json catalog and bundle manifest pick it up
    unchanged.
    """
    from compendium.htmlscrape import (
        load_staged_pages,
        scrape_manual,
        stage_pages,
    )
    from compendium.zim import build_html_zim

    staged_dir = staging_root / source.name
    title = _source_title(source)
    if skip_fetch:
        pages = load_staged_pages(staged_dir)
        _log(
            "zims",
            f"{source.name}: {len(pages)} staged pages (cached, --skip-fetch)",
        )
    else:
        host = urlsplit(source.url).hostname or ""
        source_label = f"{title}, {host.removeprefix('www.')}"
        pages = scrape_manual(
            source.url,
            source.link_regex,
            source_label=source_label,
            transport=transport,
        )
        stage_pages(pages, staged_dir)
        _log(
            "zims",
            f"{source.name}: scraped {len(pages)} pages -> {staged_dir}",
        )
    license_name = _license_name(source, license_map)
    out_path = build_html_zim(
        name=zim_filename(source).removesuffix(".zim"),
        title=title,
        lang=source.languages[0],
        pages=pages,
        attribution=_zim_attribution(source, license_map),
        license_name=license_name,
        out_dir=zims_dir,
        creator=_zim_creator(source.name),
    )
    _log(
        "zims",
        f"{source.name}: built {out_path.name} "
        f"({len(pages)} pages, {_human(out_path.stat().st_size)})",
    )
    return {
        "path": out_path,
        "source": source.name,
        "title": title,
        "tiers": source.tiers,
        "license_name": license_name,
        "type": source.content_type,
        "sha256": _sha256_file(out_path),
        "lang": source.languages[0],
        "inputs": [],
    }


def _build_statpearls_zim(
    sources,
    *,
    cache_root: Path,
    zims_dir: Path,
    licenses_path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
) -> dict | None:
    """StatPearls lane (wave 3, Task 2): verbatim chapters -> one ZIM.

    The manifest's ``statpearls`` entry (payload ``api`` — a bespoke lane
    the zims stage's generic dispatch does not consume) is enumerated via
    E-utilities and each chapter fetched as a Bookshelf HTML page at
    <=3 rps (see :mod:`compendium.statpearls`); raw pages cache under
    ``cache_root/statpearls/`` so an interrupted full fetch resumes and
    ``--skip-fetch`` rebuilds offline from the cache (skipped with a loud
    log when there is no cache yet). Chapter article HTML ships UNALTERED
    (CC BY-NC-ND 4.0). The ZIM is named on the date-stem convention
    (``statpearls_en_all_<edition>.zim``) and the record has the same
    shape as the other lanes', so zims.json and the bundle manifest pick
    it up unchanged.
    """
    from compendium.statpearls import CONTACT_EMAIL, scrape_statpearls
    from compendium.zim import build_html_zim

    source = next(
        (s for s in sources if s.name == "statpearls" and not s.placeholder), None
    )
    if source is None:
        _log("statpearls", "no active 'statpearls' source in the manifest; skipped")
        return None
    if skip_zim:
        _log("statpearls", "ZIM build skipped (--skip-zim)")
        return None
    lane_cache = cache_root / "statpearls"
    if skip_fetch and not (lane_cache / "chapters.json").is_file():
        _log(
            "statpearls",
            "skipped (--skip-fetch with no chapter cache); "
            "run once without --skip-fetch",
        )
        return None
    pages = scrape_statpearls(
        lane_cache,
        email=CONTACT_EMAIL,
        transport=transport,
        offline=skip_fetch,
    )
    license_map = load_licenses(licenses_path)
    license_name = _license_name(source, license_map)
    title = _source_title(source)
    out_path = build_html_zim(
        name=f"statpearls_en_all_{ZIM_EDITION}",
        title=title,
        lang=source.languages[0],
        pages=pages,
        attribution=(
            f"From StatPearls (StatPearls Publishing LLC). "
            f"{_zim_attribution(source, license_map)}"
        ),
        license_name=license_name,
        out_dir=zims_dir,
        creator="StatPearls Publishing LLC",
        publisher="compendium",
    )
    _log(
        "statpearls",
        f"built {out_path.name} ({len(pages)} pages, "
        f"{_human(out_path.stat().st_size)})",
    )
    return {
        "path": out_path,
        "source": source.name,
        "title": title,
        "tiers": source.tiers,
        "license_name": license_name,
        "type": source.content_type,
        "sha256": _sha256_file(out_path),
        "lang": source.languages[0],
        "inputs": [],
    }


def _stage_khan(
    sources,
    *,
    cache_root: Path,
    media_root: Path,
    zims_dir: Path,
    licenses_path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
    budget_bytes: int | None = None,
) -> tuple[dict | None, list[dict]]:
    """Khan Academy lane (wave 3, Task 4, ruling W3-R4): one ZIM + media.

    The EN wrapper over :func:`_stage_khan_lane`: the manifest's
    ``khan-*`` entries select topic subtrees of the official Kolibri
    Studio channel database (:data:`KHAN_TOPIC_SELECTORS`, channel
    :data:`KHAN_CHANNEL_ID`); every kept lesson renders into the single
    ``khan_academy_en_all_<edition>.zim`` and media stages under
    ``media_root/khan/`` capped at ``budget_bytes`` (default
    :data:`KHAN_BUDGET_BYTES` = 8 GiB). Returns ``(zim_record,
    media_records)`` — the pre-generalization contract, unchanged.
    """
    zim_records, media_records = _stage_khan_lane(
        sources,
        stage="khan",
        channel_id=KHAN_CHANNEL_ID,
        channel_db_url=KHAN_CHANNEL_DB_URL,
        channel_label="Khan Academy English - US curriculum",
        selectors=KHAN_TOPIC_SELECTORS,
        source_prefix="khan-",
        media_subdir="khan",
        zim_prefix="khan_academy_en",
        lane_title="Khan Academy",
        source_label="khan-academy",
        per_topic=False,
        cache_root=cache_root,
        media_root=media_root,
        zims_dir=zims_dir,
        licenses_path=licenses_path,
        skip_fetch=skip_fetch,
        skip_zim=skip_zim,
        transport=transport,
        budget_bytes=budget_bytes if budget_bytes is not None else KHAN_BUDGET_BYTES,
    )
    return (zim_records[0] if zim_records else None), media_records


def _stage_khan_es(
    sources,
    *,
    cache_root: Path,
    media_root: Path,
    zims_dir: Path,
    licenses_path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
    budget_bytes: int | None = None,
) -> tuple[list[dict], list[dict]]:
    """Khan Academy (Español) lane (university pack, Task 3): ZIMs + media.

    The ES wrapper over :func:`_stage_khan_lane`: the manifest's
    ``khan-es-*`` entries select topic subtrees of the official ES
    Kolibri Studio channel database (:data:`KHAN_ES_TOPIC_SELECTORS`,
    channel :data:`KHAN_ES_CHANNEL_ID`); each topic's kept lessons build
    their own ``khan_academy_es_<topic-slug>_<edition>.zim`` and media
    stages under ``media_root/khan-es/`` capped at ``budget_bytes``
    (default :data:`KHAN_ES_BUDGET_BYTES` = 8 GiB). Returns
    ``(zim_records, media_records)``.
    """
    return _stage_khan_lane(
        sources,
        stage="khan-es",
        channel_id=KHAN_ES_CHANNEL_ID,
        channel_db_url=KHAN_ES_CHANNEL_DB_URL,
        channel_label="Khan Academy Español",
        selectors=KHAN_ES_TOPIC_SELECTORS,
        source_prefix="khan-es-",
        media_subdir="khan-es",
        zim_prefix="khan_academy_es",
        lane_title="Khan Academy (Español)",
        source_label="khan-academy-es",
        per_topic=True,
        cache_root=cache_root,
        media_root=media_root,
        zims_dir=zims_dir,
        licenses_path=licenses_path,
        skip_fetch=skip_fetch,
        skip_zim=skip_zim,
        transport=transport,
        budget_bytes=budget_bytes if budget_bytes is not None else KHAN_ES_BUDGET_BYTES,
    )


def _stage_khan_lane(
    sources,
    *,
    stage: str,
    channel_id: str,
    channel_db_url: str,
    channel_label: str,
    selectors: dict[str, str],
    source_prefix: str,
    media_subdir: str,
    zim_prefix: str,
    lane_title: str,
    source_label: str,
    per_topic: bool,
    cache_root: Path,
    media_root: Path,
    zims_dir: Path,
    licenses_path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
    budget_bytes: int,
) -> tuple[list[dict], list[dict]]:
    """Khan Academy channel lane (ruling W3-R4): ZIM(s) + staged media.

    The manifest's lane sources (payload ``api`` — a bespoke lane
    the zims stage's generic dispatch does not consume) select topic
    subtrees of the lane's official Kolibri Studio channel database
    (``selectors``, fetched through the pipeline cache).
    THE compliance mechanism is :func:`compendium.khan.filter_redistributable`:
    only nodes whose channel ``license_name`` is exactly ``CC BY-NC-SA``
    are kept — partner "Special Permissions" content (ALL exercises) and
    no-derivatives nodes are dropped BEFORE any render or staging, and
    the kept/dropped counts are logged. A selector matching zero nodes is
    a loud :class:`StageError` naming the selector (Review Focus 2) —
    never a silently empty ZIM. Kept lessons render to offline
    pages (mandatory Khan notice verbatim on every page); with
    ``per_topic=False`` they build into one
    ``<zim_prefix>_all_<edition>.zim``, with ``per_topic=True`` each
    topic builds its own ``<zim_prefix>_<topic-slug>_<edition>.zim``
    (date-stem convention);
    kept nodes' media files (verified against their md5 storage
    checksums by :func:`compendium.khan.download_files`) stage under
    ``media_root/<media_subdir>/`` in manifest topic priority order,
    stopping cleanly when the next node would push the staged total past
    ``budget_bytes`` — the
    cutoff is logged and the cap is never exceeded. The budget caps
    MEDIA only: every kept lesson page renders regardless.

    ``--skip-fetch`` is strict, as in the other lanes: the channel
    database must already sit in the pipeline cache and every selected
    media file must already be staged (a miss surfaces as a loud
    :class:`compendium.khan.KhanError` from the offline transport).
    ``--skip-zim`` skips the lane entirely. Returns ``(zim_records,
    media_records)``: each ZIM record has the same shape as the other
    lanes' (so zims.json and the bundle manifest pick it up unchanged);
    the single media record has the media stage's shape (``status:
    "staged"``, FetchResult files) so the bundle manifest covers the
    staged files as ``kind: media``.
    """
    from compendium.khan import (
        download_files,
        filter_redistributable,
        load_channel,
        render_lessons,
        select_topics,
    )
    from compendium.zim import build_html_zim

    khan_sources = [
        source
        for source in sources
        if source.name in selectors and not source.placeholder
    ]
    if not khan_sources:
        _log(stage, f"no active {source_prefix}* sources in the manifest; skipped")
        return [], []
    if skip_zim:
        _log(stage, "ZIM build + media staging skipped (--skip-zim)")
        return [], []

    # The channel database is the lane's single input; it downloads
    # through the pipeline cache like any other fetched artifact.
    db_name = f"{channel_id}.sqlite3"
    khan_cache = cache_root / media_subdir
    if skip_fetch and not (khan_cache / db_name).is_file():
        raise StageError(
            stage,
            f"--skip-fetch but cached channel database missing: "
            f"{khan_cache / db_name}; run once without --skip-fetch",
        )
    db_result = fetch_source(
        dataclasses.replace(
            khan_sources[0],
            name=db_name,
            url=channel_db_url,
            urls=[channel_db_url],
        ),
        khan_cache,
        transport=transport,
    )
    _log(
        stage,
        f"channel db sha256:{db_result.sha256[:12]} "
        f"provenance:{'cached' if db_result.from_cache else db_result.served_url} "
        f"({_human(db_result.bytes)})",
    )
    nodes = load_channel(db_result.path)

    # Topic subtrees in manifest (priority) order; the license filter
    # runs BEFORE any render or staging (the compliance gate).
    kept = []
    kept_by_source = []
    for source in khan_sources:
        selector = selectors[source.name]
        subtree = select_topics(nodes, [selector])
        if not subtree:
            raise StageError(
                stage,
                f"{source.name}: topic selector {selector!r} matched zero "
                f"nodes in channel {channel_id} — the channel layout "
                "changed; re-verify the selector before shipping",
            )
        seen_checksums = set()
        subtree_bytes = 0
        for node in subtree:
            for file in node.files:
                if file.checksum not in seen_checksums:
                    seen_checksums.add(file.checksum)
                    subtree_bytes += file.size
        topic_kept, dropped = filter_redistributable(subtree)
        _log(
            stage,
            f"{source.name}: topic {selector!r} — {len(subtree)} nodes, "
            f"{_human(subtree_bytes)} distinct files; kept {len(topic_kept)} "
            f"CC BY-NC-SA, dropped {dropped} (partner/Special Permissions "
            "never rendered or staged)",
        )
        kept.extend(topic_kept)
        kept_by_source.append((source, topic_kept))

    # Media budget: stage kept nodes' files whole-node in topic priority
    # order; stop cleanly before the node that would exceed the cap.
    download_nodes = []
    seen_checksums = set()
    planned = 0
    cutoff = False
    for node in kept:
        new_bytes = sum(
            file.size for file in node.files if file.checksum not in seen_checksums
        )
        if planned + new_bytes > budget_bytes:
            cutoff = True
            _log(
                stage,
                f"budget cutoff: {_human(planned)} of {_human(budget_bytes)} "
                f"planned; stopping before node {node.node_id} "
                f"({node.title!r}) — lower-priority media not staged",
            )
            break
        seen_checksums.update(file.checksum for file in node.files)
        planned += new_bytes
        download_nodes.append(node)

    staged_paths = download_files(
        download_nodes,
        KHAN_STORAGE_BASE_URL,
        media_root,
        transport=transport,
        media_subdir=media_subdir,
    )
    staged_results = []
    staged_bytes = 0
    for path in staged_paths:
        size = path.stat().st_size
        staged_bytes += size
        staged_results.append(
            FetchResult(
                path=path,
                sha256=_sha256_file(path),
                bytes=size,
                # Cache hits inside download_files are digest-verified
                # against the storage checksum, so the storage URL is the
                # honest provenance on live runs either way.
                from_cache=skip_fetch,
                served_url=(
                    f"{KHAN_STORAGE_BASE_URL}/{path.name[0]}/{path.name[1]}/{path.name}"
                ),
            )
        )
    if staged_bytes > budget_bytes:
        raise StageError(
            stage,
            f"staged media total {_human(staged_bytes)} exceeds the "
            f"{_human(budget_bytes)} budget (channel db sizes understated "
            "the downloads)",
        )
    _log(
        stage,
        f"staged {len(staged_results)} media files -> "
        f"{media_root / media_subdir} "
        f"({_human(staged_bytes)} of {_human(budget_bytes)} budget"
        f"{'; cutoff hit' if cutoff else ''})",
    )
    license_map = load_licenses(licenses_path)
    license_name = _license_name(khan_sources[0], license_map)
    tiers = sorted({tier for source in khan_sources for tier in source.tiers})
    media_record = {
        "source": source_label,
        "slug": media_subdir,
        "status": "staged",
        "files": staged_results,
        "bytes": staged_bytes,
        "detail": (
            f"Kolibri Studio channel {channel_id} ({channel_label})"
            + ("; media budget cutoff hit" if cutoff else "")
        ),
        # zims.json (schema v3) catalog fields for the media/<slug> entry.
        "title": lane_title,
        "lang": khan_sources[0].languages[0],
        "tiers": tiers,
        "license_name": license_name,
        "type": khan_sources[0].content_type,
    }

    # Every kept lesson renders, budget or no budget; staged subtitles
    # are picked up as transcripts. The channel db's mtime dates the
    # content even when a later --skip-fetch run rebuilds from cache.
    fetch_date = (
        datetime.fromtimestamp(db_result.path.stat().st_mtime, UTC).date().isoformat()
    )

    def build_zim(name, title, pages, record_source, record_tiers, lang):
        out_path = build_html_zim(
            name=name,
            title=title,
            lang=lang,
            pages=pages,
            attribution=(
                "All Khan Academy content is available for free at "
                f"www.khanacademy.org. "
                f"{_zim_attribution(khan_sources[0], license_map)}"
            ),
            license_name=license_name,
            out_dir=zims_dir,
            creator="Khan Academy",
        )
        _log(
            stage,
            f"built {out_path.name} ({len(pages)} pages, "
            f"{_human(out_path.stat().st_size)})",
        )
        return {
            "path": out_path,
            "source": record_source,
            "title": title,
            "tiers": record_tiers,
            "license_name": license_name,
            "type": khan_sources[0].content_type,
            "sha256": _sha256_file(out_path),
            "lang": lang,
            "inputs": [db_result],
        }

    if per_topic:
        # One ZIM per topic source (university pack, Task 3): the topic
        # slug is the source name minus its lane prefix
        # (khan-es-pre-algebra -> khan_academy_es_pre_algebra_<edition>).
        zim_records = []
        for source, topic_kept in kept_by_source:
            pages = render_lessons(
                topic_kept,
                fetch_date=fetch_date,
                media_dir=media_root,
                media_subdir=media_subdir,
            )
            topic_slug = source.name.removeprefix(source_prefix).replace("-", "_")
            zim_records.append(
                build_zim(
                    f"{zim_prefix}_{topic_slug}_{ZIM_EDITION}",
                    source_title(source),
                    pages,
                    source.name,
                    source.tiers,
                    source.languages[0],
                )
            )
        return zim_records, [media_record]

    pages = render_lessons(
        kept,
        fetch_date=fetch_date,
        media_dir=media_root,
        media_subdir=media_subdir,
    )
    zim_record = build_zim(
        f"{zim_prefix}_all_{ZIM_EDITION}",
        lane_title,
        pages,
        source_label,
        tiers,
        khan_sources[0].languages[0],
    )
    return [zim_record], [media_record]


def _stage_university(
    sources,
    *,
    cache_root: Path,
    content_dir: Path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
) -> list[dict]:
    """University pack stage (Task 4): the appliance's Kolibri payload.

    Emits ``data/university/`` for provisioning to push:

    - ``channels/<channel_id>.sqlite3`` — one license-filtered,
      integrity-verified channel db per khan lane, emitted by
      :func:`compendium.channel_emit.emit_filtered_channel` from the SAME
      cached Studio database the khan lanes used (never re-downloaded)
      and the SAME selectors the lanes used (:data:`KHAN_TOPIC_SELECTORS`
      / :data:`KHAN_ES_TOPIC_SELECTORS` — the single source of truth),
      one channel per lane with active khan sources. The selector values,
      not pack.yaml's public topic names, drive the emit. A missing
      cached db is a loud :class:`StageError` (the khan lanes populate
      the cache earlier in the run).
    - ``needed-<lang>.txt`` — the filtered channel's remaining checksums,
      sorted, one per line (the guest hardlinks exactly these files).
    - ``kolibri-0.19.5.pex`` — the pinned runtime (the manifest's
      ``university-kolibri`` source, payload ``tool``), fetched once
      through the pipeline cache; the sha256 pin is backfilled into the
      manifest at first live fetch (Task 6), same discipline as the
      channel dbs. ``--skip-fetch`` without a staged pex fails loudly.
    - ``import-manifest.tsv`` + ``media-sources.txt`` — the guest-side
      import plan (:mod:`compendium.university`). Needed files the khan
      lanes never staged (budget cutoffs, stale-checksum 404s) are
      logged and omitted — the import proceeds without them, the same
      posture as the khan lane's 404 skips.

    Without an active ``university-kolibri`` source the stage is inert.
    ``--skip-zim`` skips the whole stage (its inputs are the khan lanes'
    caches, which skip too). Nothing here touches zims.json — the tool
    payload and the channel dbs are appliance INPUTS, like the borden
    build input. Returns one record per emitted artifact: ``path``,
    ``provenance``, and ``sha256`` where already computed.
    """
    from compendium.channel_emit import emit_filtered_channel
    from compendium.university import build_import_plan, write_import_script

    tool = next(
        (s for s in sources if s.name == "university-kolibri" and not s.placeholder),
        None,
    )
    if tool is None:
        _log(
            "university",
            "no active 'university-kolibri' source in the manifest; skipped",
        )
        return []
    if skip_zim:
        _log("university", "channel emit + runtime staging skipped (--skip-zim)")
        return []

    content_dir = Path(content_dir)
    university_dir = content_dir / "university"
    channels_dir = university_dir / "channels"
    channels_dir.mkdir(parents=True, exist_ok=True)

    artifacts = []
    media_dirs = {}
    lanes = (
        ("en", KHAN_CHANNEL_ID, KHAN_TOPIC_SELECTORS, "khan"),
        ("es", KHAN_ES_CHANNEL_ID, KHAN_ES_TOPIC_SELECTORS, "khan-es"),
    )
    for lang, channel_id, selectors, media_subdir in lanes:
        # The same selectors the khan lane used: the selector of every
        # active lane source, in manifest (priority) order.
        lane_selectors = [
            selectors[source.name]
            for source in sources
            if source.name in selectors and not source.placeholder
        ]
        if not lane_selectors:
            _log(
                "university",
                f"{lang}: no active khan lane sources in the manifest; "
                "channel skipped",
            )
            continue
        db_name = f"{channel_id}.sqlite3"
        cached_db = cache_root / media_subdir / db_name
        if not cached_db.is_file():
            raise StageError(
                "university",
                f"{lang}: cached channel database missing: {cached_db}; "
                "the khan lanes populate it — run once without "
                "--skip-fetch/--skip-zim",
            )
        dest_db = channels_dir / db_name
        report = emit_filtered_channel(cached_db, lane_selectors, dest_db)
        _log(
            "university",
            f"{lang}: filtered channel {channel_id} — kept {report.kept_nodes} "
            f"nodes, dropped {report.dropped_nodes} (partner/Special "
            f"Permissions never ship), {len(report.needed_checksums)} "
            f"checksum(s) needed -> {dest_db}",
        )
        needed_path = university_dir / f"needed-{lang}.txt"
        needed_path.write_text("\n".join(report.needed_checksums) + "\n")
        media_dirs[lang] = content_dir / "media" / media_subdir
        artifacts.append(
            {
                "path": dest_db,
                "provenance": (
                    f"license-filtered emit of Kolibri Studio channel "
                    f"{channel_id} (CC BY-NC-SA only, ruling W3-R4)"
                ),
            }
        )
        artifacts.append(
            {
                "path": needed_path,
                "provenance": "built by the university stage",
            }
        )

    # The pinned Kolibri runtime (payload: tool), through the fetch cache
    # like any other artifact.
    pex_path = university_dir / UNIVERSITY_PEX_NAME
    if skip_fetch and not pex_path.is_file():
        raise StageError(
            "university",
            f"--skip-fetch but the Kolibri runtime is not staged: {pex_path}; "
            "run once without --skip-fetch",
        )
    pex_result = fetch_source(
        dataclasses.replace(tool, name=UNIVERSITY_PEX_NAME),
        university_dir,
        transport=transport,
    )
    pin_status = (
        "pin verified"
        if tool.sha256 and UNIVERSITY_PEX_NAME in tool.sha256
        else "UNPINNED (digest recorded; backfill into the manifest's "
        "'sha256:' map)"
    )
    _log(
        "university",
        f"{UNIVERSITY_PEX_NAME} sha256:{pex_result.sha256[:12]} {pin_status} "
        f"provenance:{'cached' if pex_result.from_cache else pex_result.served_url} "
        f"({_human(pex_result.bytes)})",
    )
    artifacts.append(
        {
            "path": pex_result.path,
            "provenance": "cached" if pex_result.from_cache else pex_result.served_url,
            "sha256": pex_result.sha256,
        }
    )

    plan = build_import_plan(university_dir, media_dirs)
    if plan.missing:
        _log(
            "university",
            f"{len(plan.missing)} needed file(s) missing from the staged media "
            "trees (logged above) — the import proceeds without them "
            "(Kolibri shows the lesson without that file)",
        )
    manifest_path = write_import_script(plan, university_dir / "import-manifest.tsv")
    _log(
        "university",
        f"import manifest: {len(plan.entries)} file(s), "
        f"{len(plan.missing)} missing -> {manifest_path}",
    )
    artifacts.append(
        {"path": manifest_path, "provenance": "built by the university stage"}
    )
    # Provisioning's generic pack hook reads this list to know which media
    # trees (content-dir-relative) the appliance needs.
    media_sources = university_dir / "media-sources.txt"
    media_sources.write_text(
        "".join(f"media/{media_dir.name}\n" for media_dir in media_dirs.values())
    )
    artifacts.append(
        {"path": media_sources, "provenance": "built by the university stage"}
    )
    return artifacts


def _build_ocw_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> dict:
    """MIT OCW course-zip lane: one course zip -> one ZIM per course.

    The zip is fetched through the generic fetcher under its own filename
    (so the manifest's ``sha256:`` map pins it per file) into
    ``staging/<source>/`` and its files are extracted with the Review
    Focus 4 guards (safe names only, per-course cap). When the zip carries
    OCW course metadata (``resources/*/data.json``) the parsed course
    structure builds a sectioned ZIM via ``build_structured_zim``; a zip
    without structure degrades to the flat PDF lane (``build_pdf_zim``,
    logged). Both build into ``ocw_<slug>_<lang>_<edition>.zim``.
    ``--skip-fetch`` rebuilds from the staged zip and fails loudly when it
    is missing. A ZIM newer than its staged zip is left untouched. Returns
    one record (same shape as the pdf lane's), so the zims.json catalog
    and the bundle manifest pick it up unchanged.
    """
    from compendium.ocw import OcwError, extract_course_files
    from compendium.ocw_structure import parse_course_structure
    from compendium.zim import build_pdf_zim, build_structured_zim

    staged_dir = staging_root / source.name
    zip_name = PurePosixPath(urlsplit(source.url).path).name
    zip_path = staged_dir / zip_name
    if skip_fetch and not zip_path.is_file():
        raise StageError(
            "zims",
            f"{source.name}: --skip-fetch but staged zip missing: {zip_path}; "
            "run once without --skip-fetch",
        )
    out_path = zims_dir / zim_filename(source)
    result = None
    if (
        out_path.exists()
        and zip_path.is_file()
        and out_path.stat().st_mtime >= zip_path.stat().st_mtime
    ):
        _log(
            "zims",
            f"{source.name}: {out_path.name} up to date "
            f"({_human(out_path.stat().st_size)})",
        )
    else:
        file_source = dataclasses.replace(source, name=zip_name)
        result = fetch_source(file_source, staged_dir, transport=transport)
        provenance = "cached" if result.from_cache else result.served_url
        pin_status = (
            "pin verified"
            if source.sha256 and zip_name in source.sha256
            else "UNPINNED (digest recorded; backfill into the manifest's "
            "'sha256:' map)"
        )
        _log(
            "zims",
            f"{source.name}: {zip_name} sha256:{result.sha256} {pin_status} "
            f"provenance:{provenance} ({_human(result.bytes)})",
        )
        files_dir = staged_dir / "files"
        if files_dir.exists():
            shutil.rmtree(files_dir)  # rebuild from the zip, never stale files
        staged = extract_course_files(result.path, files_dir)
        _log("zims", f"{source.name}: extracted {len(staged)} files from {zip_name}")
        structure = parse_course_structure(result.path)
        if structure is not None:
            build_structured_zim(
                structure,
                files_dir,
                _source_title(source),
                source.languages[0],
                out_path,
                creator=_zim_creator(source.name),
                attribution=_zim_attribution(source, license_map),
            )
        else:
            _log("zims", f"{source.name}: no course structure; flat index")
            pdfs = [p for p in staged if p.suffix.lower() == ".pdf"]
            if not pdfs:
                raise OcwError(f"{zip_name}: no PDF entries found in course zip")
            build_pdf_zim(
                pdfs,
                _source_title(source),
                source.languages[0],
                out_path,
                creator=_zim_creator(source.name),
                attribution=_zim_attribution(source, license_map),
            )
        _log(
            "zims",
            f"{source.name}: built {out_path.name} ({_human(out_path.stat().st_size)})",
        )
    # The zip is the lane's single input; on the up-to-date path re-read
    # it from cache so the record reports the same provenance shape.
    if result is None:
        result = fetch_source(
            dataclasses.replace(source, name=zip_name), staged_dir, transport=transport
        )
    return {
        "path": out_path,
        "source": source.name,
        "title": _source_title(source),
        "tiers": source.tiers,
        "license_name": _license_name(source, license_map),
        "type": source.content_type,
        "sha256": _sha256_file(out_path),
        "lang": source.languages[0],
        "inputs": [result],
    }


def _build_libretexts_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> dict:
    """LibreTexts Español audited lane (tranche 2, Task 5): one book -> one ZIM.

    The license filter runs BEFORE any consumer (ruling T2-R3): the
    book's page set is enumerated breadth-first and staged under
    ``staging/<source>/pages/`` (URL-hash cache, resumable); the
    per-page license audit (:func:`compendium.libretexts.audit_book_license`)
    must pass — EVERY page footer resolving to an admitted license —
    or the whole book is rejected loudly and NO ZIM is built. Only then
    is the whole-book PDF export fetched through the downloads service
    job API into ``staging/<source>/<source.name>.pdf`` (sha256-pinned
    per staged filename) and built into ONE PDF ZIM via
    ``build_pdf_zim`` (the pdf lane's record shape, so zims.json and the
    bundle manifest pick it up unchanged). The audit census is logged
    and stamped into the ZIM index attribution.
    ``--skip-fetch`` rebuilds offline from the staged page set and
    re-audits it; a missing staged set is a loud stage failure, never a
    download and never a silent skip.
    """
    from compendium.libretexts import (
        audit_book_license,
        fetch_book_export_pdf,
        load_staged_pages,
        stage_book_pages,
    )
    from compendium.zim import build_pdf_zim

    staged_dir = staging_root / source.name
    pages_dir = staged_dir / "pages"
    if skip_fetch:
        pages = load_staged_pages(pages_dir)
        _log(
            "zims",
            f"{source.name}: {len(pages)} staged pages (cached, --skip-fetch)",
        )
    else:
        pages = stage_book_pages(
            source.urls[0], pages_dir, transport=transport
        )
        _log(
            "zims",
            f"{source.name}: staged {len(pages)} book pages -> {pages_dir}",
        )

    # The compliance gate: no audit pass -> no export fetch -> no ZIM.
    audit = audit_book_license(pages)
    _log(
        "zims",
        f"{source.name}: per-page license audit PASS — {audit.summary()}",
    )

    pdf_name = f"{source.name}.pdf"
    pdf_result = fetch_book_export_pdf(
        dataclasses.replace(source, name=pdf_name),
        staged_dir,
        transport=transport,
    )
    provenance = "cached" if pdf_result.from_cache else pdf_result.served_url
    pins = source.sha256 or {}
    pin_status = (
        "pin verified"
        if pdf_name in pins
        else "UNPINNED (digest recorded; backfill into the manifest's "
        "'sha256:' map)"
    )
    _log(
        "zims",
        f"{source.name}: {pdf_name} sha256:{pdf_result.sha256} {pin_status} "
        f"provenance:{provenance} ({_human(pdf_result.bytes)})",
    )

    out_path = zims_dir / zim_filename(source)
    build_pdf_zim(
        [pdf_result.path],
        _source_title(source),
        source.languages[0],
        out_path,
        creator=_zim_creator(source.name),
        attribution=(
            f"Per-page license audit passed ({audit.summary()}). "
            f"{_zim_attribution(source, license_map)}"
        ),
    )
    _log(
        "zims",
        f"{source.name}: built {out_path.name} ({_human(out_path.stat().st_size)})",
    )
    return {
        "path": out_path,
        "source": source.name,
        "title": _source_title(source),
        "tiers": source.tiers,
        "license_name": _license_name(source, license_map),
        "type": source.content_type,
        "sha256": _sha256_file(out_path),
        "lang": source.languages[0],
        "inputs": [pdf_result],
    }


def _build_fema_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> dict:
    """FEMA Independent Study course-zip lane: one course zip -> one ZIM.

    The zip is fetched through the generic fetcher under its own filename
    (so the manifest's ``sha256:`` map pins it per file) into
    ``staging/<source>/`` and its PDFs extracted with the Review Focus 4
    guards (safe names only, per-course cap, loud-empty) into
    ``staging/<source>/pdfs/``. A flat PDF ZIM is built via
    ``build_pdf_zim`` into ``fema_is_<code>_<lang>_<edition>.zim`` (the
    wave-1 date-stem edition).
    ``--skip-fetch`` rebuilds from the staged zip and fails loudly when it
    is missing. A ZIM newer than its staged zip is left untouched. Returns
    one record (same shape as the pdf lane's, ruling CT1), so the zims.json
    catalog and the bundle manifest pick it up unchanged.
    """
    from compendium.fema import extract_course_pdfs
    from compendium.zim import build_pdf_zim

    staged_dir = staging_root / source.name
    zip_name = PurePosixPath(urlsplit(source.url).path).name
    zip_path = staged_dir / zip_name
    if skip_fetch and not zip_path.is_file():
        raise StageError(
            "zims",
            f"{source.name}: --skip-fetch but staged zip missing: {zip_path}; "
            "run once without --skip-fetch",
        )
    out_path = zims_dir / zim_filename(source)
    result = None
    if (
        out_path.exists()
        and zip_path.is_file()
        and out_path.stat().st_mtime >= zip_path.stat().st_mtime
    ):
        _log(
            "zims",
            f"{source.name}: {out_path.name} up to date "
            f"({_human(out_path.stat().st_size)})",
        )
    else:
        file_source = dataclasses.replace(source, name=zip_name)
        result = fetch_source(file_source, staged_dir, transport=transport)
        provenance = "cached" if result.from_cache else result.served_url
        pin_status = (
            "pin verified"
            if source.sha256 and zip_name in source.sha256
            else "UNPINNED (digest recorded; backfill into the manifest's "
            "'sha256:' map)"
        )
        _log(
            "zims",
            f"{source.name}: {zip_name} sha256:{result.sha256} {pin_status} "
            f"provenance:{provenance} ({_human(result.bytes)})",
        )
        pdfs_dir = staged_dir / "pdfs"
        if pdfs_dir.exists():
            shutil.rmtree(pdfs_dir)  # rebuild from the zip, never stale files
        pdfs = extract_course_pdfs(result.path, pdfs_dir)
        _log("zims", f"{source.name}: extracted {len(pdfs)} PDFs from {zip_name}")
        build_pdf_zim(
            pdfs,
            _source_title(source),
            source.languages[0],
            out_path,
            creator=_zim_creator(source.name),
            attribution=_zim_attribution(source, license_map),
        )
        _log(
            "zims",
            f"{source.name}: built {out_path.name} ({_human(out_path.stat().st_size)})",
        )
    # The zip is the lane's single input; on the up-to-date path re-read
    # it from cache so the record reports the same provenance shape.
    if result is None:
        result = fetch_source(
            dataclasses.replace(source, name=zip_name), staged_dir, transport=transport
        )
    return {
        "path": out_path,
        "source": source.name,
        "title": _source_title(source),
        "tiers": source.tiers,
        "license_name": _license_name(source, license_map),
        "type": source.content_type,
        "sha256": _sha256_file(out_path),
        "lang": source.languages[0],
        "inputs": [result],
    }


# The zimit filename's date suffix (e.g. medcoe.army.mil_en_borden_
# 2026-12c.zim -> "2026-12") is the per-book ZIMs' edition stamp.
_BORDEN_EDITION_RE = re.compile(r"_(\d{4}-\d{2})[a-z]?\.zim$")


def _borden_edition(zim_name: str) -> str:
    match = _BORDEN_EDITION_RE.search(zim_name)
    return match.group(1) if match else ZIM_EDITION


def _build_borden_source_zims(
    source: Source,
    *,
    staging_root: Path,
    zims_dir: Path,
    license_map: dict[str, dict],
    skip_fetch: bool,
    transport=None,
) -> list[dict]:
    """Borden book lane (content-quality wave, Task 4): one book -> one ZIM.

    The pinned zimit ZIM is a build-host INPUT: fetched under its own
    filename into ``staging/<source>/`` (never ``data/zims/``, never in
    zims.json), its book pages enumerated and each book's chapter PDFs +
    whole-book EPUB extracted from its entries (:mod:`compendium.borden`),
    then built into ``borden_<slug>_<lang>_<edition>.zim`` via
    ``build_structured_zim`` — a single "Chapters" section with the EPUB
    first (kind "pdf" means "staged file link"; the builder is
    kind-agnostic about extensions). A book with zero extracted files is
    skipped with a warning (Review Focus 2). The lane's extracted-bytes
    total is capped at :data:`BORDEN_BUDGET_BYTES` (ruling CQ-R2 —
    enforced here; borden.py stays pipeline-agnostic).
    ``--skip-fetch`` rebuilds from the staged ZIM and fails loudly when
    it is missing. Returns one record per built book ZIM (same shape as
    the other lanes'), so the zims.json catalog and the bundle manifest
    pick them up unchanged.
    """
    from compendium.borden import enumerate_books, extract_book_files
    from compendium.ocw_structure import CourseItem, CourseSection, CourseStructure
    from compendium.zim import build_structured_zim

    staged_dir = staging_root / source.name
    zim_name = PurePosixPath(urlsplit(source.url).path).name
    zim_path = staged_dir / zim_name
    if skip_fetch and not zim_path.is_file():
        raise StageError(
            "zims",
            f"{source.name}: --skip-fetch but staged zimit ZIM missing: "
            f"{zim_path}; run once without --skip-fetch",
        )
    result = fetch_source(
        dataclasses.replace(source, name=zim_name), staged_dir, transport=transport
    )
    provenance = "cached" if result.from_cache else result.served_url
    pin_status = (
        "pin verified"
        if source.sha256 and zim_name in source.sha256
        else "UNPINNED (digest recorded; backfill into the manifest's "
        "'sha256:' map)"
    )
    _log(
        "zims",
        f"{source.name}: {zim_name} sha256:{result.sha256} {pin_status} "
        f"provenance:{provenance} ({_human(result.bytes)}) — build input, "
        "not shipped",
    )
    edition = _borden_edition(zim_name)
    books = enumerate_books(result.path)
    _log(
        "zims",
        f"{source.name}: {len(books)} book pages enumerated in {zim_name}",
    )
    license_name = _license_name(source, license_map)
    attribution = _zim_attribution(source, license_map)
    creator = _zim_creator(source.name)
    lang = source.languages[0]
    files_root = staged_dir / "files"
    if files_root.exists():
        shutil.rmtree(files_root)  # rebuild from the ZIM, never stale files
    records = []
    extracted_total = 0
    for book in books:
        dest_dir = files_root / book.slug
        extracted = extract_book_files(result.path, book, dest_dir)
        extracted_total += sum(path.stat().st_size for path in extracted)
        if extracted_total > BORDEN_BUDGET_BYTES:
            raise StageError(
                "zims",
                f"{source.name}: extracted book bytes exceed the "
                f"{_human(BORDEN_BUDGET_BYTES)} lane budget "
                f"(BORDEN_BUDGET_BYTES) at book {book.slug!r}",
            )
        if not extracted:
            _log(
                "zims",
                f"{source.name}: WARNING {book.slug}: no extractable files "
                "in the zimit ZIM; book skipped",
            )
            continue
        items = []
        if book.epub is not None and (dest_dir / book.epub.name).is_file():
            items.append(
                CourseItem(title="Whole book (EPUB)", kind="pdf", file=book.epub.name)
            )
        items.extend(
            CourseItem(title=Path(chapter.name).stem, kind="pdf", file=chapter.name)
            for chapter in book.chapters
            if (dest_dir / chapter.name).is_file()
        )
        structure = CourseStructure(
            title=book.title,
            description="",
            sections=[CourseSection(title="Chapters", items=items)],
        )
        out_path = (
            zims_dir / f"borden_{book.slug.replace('-', '_')}_{lang}_{edition}.zim"
        )
        build_structured_zim(
            structure,
            dest_dir,
            book.title,
            lang,
            out_path,
            creator=creator,
            attribution=attribution,
        )
        _log(
            "zims",
            f"{source.name}: built {out_path.name} "
            f"({len(items)} files, {_human(out_path.stat().st_size)})",
        )
        records.append(
            {
                "path": out_path,
                "source": source.name,
                "title": book.title,
                "tiers": source.tiers,
                "license_name": license_name,
                "type": source.content_type,
                "sha256": _sha256_file(out_path),
                "lang": lang,
                "inputs": [result],
            }
        )
    return records


def _stage_sphere(
    sources,
    *,
    staging_root: Path,
    content_dir: Path,
    skip_fetch: bool,
    skip_zim: bool,
    transport=None,
) -> list[dict]:
    """Sphere resources harvest (tranche 2, Task 6, spec row 15): pack only.

    Every non-placeholder ``payload: sphere-resource`` source is a
    per-item licensed harvest (see :mod:`compendium.sphere`): each
    manifest-listed item page is fetched through the cache (official URL
    first, Wayback ``id_`` pin second), CLASSIFIED before its file is
    staged (CC BY 4.0 per the site's grant admits; third-party CC
    BY-NC-ND defaults drop; ambiguous never admits), and admitted items
    stage into the on-demand pack payload directory
    ``content_dir / "humanitarian-standards"`` (the data/<pack>/
    convention provisioning's generic pack hook pushes). The harvest is
    capped at ~20 items / ~150 MB (spec B4; clean cutoff, loud overrun).

    The pack is OUTSIDE the core bundle by design (spec: it never enters
    the core ZIM set or zims.json): its files are not bundle-manifest
    artifacts and do not count against the 64 GB budget. One record per
    source is returned for the log + source-versions only.
    """
    from compendium.sphere import PACK_NAME, harvest_items

    records = []
    for source in sources:
        if source.payload != "sphere-resource":
            continue
        if source.placeholder:
            _log(
                "sphere",
                f"{source.name}: skipped (placeholder — license pending, ruling R7)",
            )
            continue
        if skip_zim:
            _log("sphere", f"{source.name}: pack build skipped (--skip-zim)")
            continue
        pack_dir = Path(content_dir) / PACK_NAME
        result = harvest_items(
            source,
            pack_dir=pack_dir,
            pages_dir=Path(staging_root) / source.name / "pages",
            transport=transport,
            skip_fetch=skip_fetch,
        )
        for outcome in result.outcomes:
            _log(
                "sphere",
                f"{source.name}: {outcome.slug}: {outcome.verdict} — "
                f"{outcome.reason}",
            )
        for staged in result.staged:
            provenance = "cached" if staged.from_cache else staged.served_url
            _log(
                "sphere",
                f"{source.name}: {staged.path.name} sha256:{staged.sha256} "
                f"provenance:{provenance} ({_human(staged.bytes)})",
            )
        _log(
            "sphere",
            f"{source.name}: pack '{PACK_NAME}' — {len(result.admitted())} "
            f"admitted, {len(result.dropped())} dropped, "
            f"{_human(result.bytes)} -> {pack_dir} (on-demand pack; outside "
            "the core bundle and zims.json)",
        )
        records.append(
            {
                "source": source.name,
                "slug": PACK_NAME,
                "status": "staged",
                "files": result.staged,
                "bytes": result.bytes,
                "detail": (
                    f"on-demand pack '{PACK_NAME}': {len(result.admitted())} "
                    f"admitted / {len(result.dropped())} dropped "
                    f"(per-item license filter; pack index at "
                    f"{pack_dir / 'index.json'})"
                ),
            }
        )
    return records


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _stage_media(
    sources,
    *,
    media_root: Path,
    licenses_path=None,
    skip_fetch: bool = False,
    skip_zim: bool = False,
    transport=None,
    budget_bytes: int | None = None,
) -> list[dict]:
    """Media stage (wave 2, Task 6b): stage OCW lecture videos, build NO ZIM.

    Every non-placeholder ``payload: video`` source is one vetted course's
    lecture-video collection on Internet Archive (see
    :mod:`compendium.media`). Files stage under
    ``media_root/<course-slug>/`` through the generic fetcher (per-file
    sha256 pins, cache, provenance). This stage never calls a ZIM builder;
    its staged records feed the zims.json catalog (schema v3,
    ``kind: "media"`` entries) at the bundle stage (hub-UX wave, Task 1).

    The total video budget (``budget_bytes``, default
    :data:`compendium.media.VIDEO_BUDGET_BYTES` = 20 GB) is enforced in
    manifest priority order: a course whose selected files would push the
    running total over the cap is DEFERRED (loud log, ``status:
    "deferred"`` record) and later, smaller courses are still considered;
    the staged actuals are re-checked against the cap afterwards and any
    overrun is a loud stage failure. An IA item whose license is not
    verified CC BY-NC-SA is EXCLUDED (loud log, ``status: "excluded"``)
    — the license gate applies to transport selection.

    ``--skip-fetch`` is strict, as in the other lanes: the course's file
    list is its manifest ``sha256:`` pin map (no metadata API offline),
    every pinned file must already be staged, and pins are re-verified
    against the staged bytes. ``--skip-zim`` skips media staging like the
    multi-GB ZIM downloads. Returns one record per video source:
    source, slug, status ("staged" | "deferred" | "excluded"), files
    (FetchResults), bytes, detail, and the zims.json catalog fields
    (title, lang, tiers, license_name, type).
    """
    from compendium.media import (
        VIDEO_BUDGET_BYTES,
        LicenseExcluded,
        MediaError,
        VideoFile,
        course_slug,
        download_url,
        fetch_video_index,
        item_id,
        stage_course_videos,
    )

    if budget_bytes is None:
        budget_bytes = VIDEO_BUDGET_BYTES
    license_map = load_licenses(licenses_path) if licenses_path is not None else {}
    records = []
    spent = 0
    for source in sources:
        if source.payload != "video":
            continue
        if source.placeholder:
            _log(
                "media",
                f"{source.name}: skipped (placeholder — license pending, ruling R7)",
            )
            continue
        if skip_zim:
            _log("media", f"{source.name}: media staging skipped (--skip-zim)")
            continue
        # zims.json (schema v3) catalog fields, shared by every record
        # status so the record shape stays uniform.
        catalog_fields = {
            "title": _source_title(source),
            "lang": source.languages[0],
            "tiers": source.tiers,
            "license_name": _license_name(source, license_map),
            "type": source.content_type,
        }
        try:
            slug = course_slug(source)
            item = item_id(source)
        except MediaError as exc:
            raise StageError("media", str(exc)) from exc
        dest_dir = media_root / slug
        try:
            if skip_fetch:
                # Offline mode is strict: the manifest pin map is the file
                # list; every pinned file must already be staged.
                pins = source.sha256 or {}
                if not pins:
                    raise StageError(
                        "media",
                        f"{source.name}: --skip-fetch but the manifest has no "
                        "sha256 pins (nothing staged yet); run once without "
                        "--skip-fetch",
                    )
                missing = [name for name in pins if not (dest_dir / name).is_file()]
                if missing:
                    raise StageError(
                        "media",
                        f"{source.name}: --skip-fetch but staged file(s) "
                        f"missing: {', '.join(sorted(missing))} (expected in "
                        f"{dest_dir}); run once without --skip-fetch",
                    )
                files = [
                    VideoFile(
                        name=name,
                        size=(dest_dir / name).stat().st_size,
                        url=download_url(item, name),
                    )
                    for name in sorted(pins)
                ]
            else:
                files = fetch_video_index(source, transport=transport)
        except LicenseExcluded as exc:
            _log("media", f"{source.name}: EXCLUDED — {exc}")
            records.append(
                {
                    "source": source.name,
                    "slug": slug,
                    "status": "excluded",
                    "files": [],
                    "bytes": 0,
                    "detail": str(exc),
                    **catalog_fields,
                }
            )
            continue
        course_bytes = sum(video.size for video in files)
        if spent + course_bytes > budget_bytes:
            _log(
                "media",
                f"{source.name}: DEFERRED — {_human(course_bytes)} would push "
                f"the video total past the {_human(budget_bytes)} budget "
                f"({_human(spent)} staged so far); documented in the report",
            )
            records.append(
                {
                    "source": source.name,
                    "slug": slug,
                    "status": "deferred",
                    "files": [],
                    "bytes": course_bytes,
                    "detail": "deferred: video budget cap",
                    **catalog_fields,
                }
            )
            continue
        results = stage_course_videos(source, files, dest_dir, transport=transport)
        pins = source.sha256 or {}
        for result in results:
            provenance = "cached" if result.from_cache else result.served_url
            pin_status = (
                "pin verified"
                if result.path.name in pins
                else "UNPINNED (digest recorded; backfill into the manifest's "
                "'sha256:' map)"
            )
            _log(
                "media",
                f"{source.name}: {result.path.name} sha256:{result.sha256} "
                f"{pin_status} provenance:{provenance} ({_human(result.bytes)})",
            )
        spent += sum(result.bytes for result in results)
        _log(
            "media",
            f"{source.name}: staged {len(results)} files -> {dest_dir} "
            f"({_human(sum(r.bytes for r in results))}; video total "
            f"{_human(spent)} of {_human(budget_bytes)})",
        )
        records.append(
            {
                "source": source.name,
                "slug": slug,
                "status": "staged",
                "files": results,
                "bytes": sum(result.bytes for result in results),
                "detail": f"archive.org item {item}",
                **catalog_fields,
            }
        )
    if spent > budget_bytes:
        raise StageError(
            "media",
            f"staged video total {_human(spent)} exceeds the "
            f"{_human(budget_bytes)} budget (item metadata sizes understated "
            "the downloads)",
        )
    return records


def _write_bundle_manifest(
    content_dir: Path,
    artifacts: list[Path],
    source_versions: dict[str, str],
    budget_gb: float,
    digests: dict[Path, str] | None = None,
    extras: dict[Path, dict] | None = None,
) -> bool:
    entries = []
    total = 0
    for path in artifacts:
        size = path.stat().st_size
        total += size
        digest = (digests or {}).get(path) or _sha256_file(path)
        entry = {"path": str(path), "bytes": size, "sha256": digest}
        entry.update((extras or {}).get(path, {}))
        entries.append(entry)

    budget_bytes = int(budget_gb * 1024**3)
    within = total <= budget_bytes

    print("==> bundle manifest:")
    for entry in entries:
        print(f"    {_human(entry['bytes']):>10}  {entry['path']}")
    print(f"    {_human(total):>10}  TOTAL ({len(entries)} artifacts)")
    status = "within" if within else "OVER"
    print(f"    budget: {status} {budget_gb:g} GB ({_human(budget_bytes)})")
    print("    source versions:")
    for name, version in source_versions.items():
        print(f"      {name}: {version}")

    manifest = {
        "built_at": datetime.now(UTC).isoformat(),
        "artifacts": entries,
        "total_bytes": total,
        "budget_bytes": budget_bytes,
        "within_budget": within,
        "source_versions": source_versions,
    }
    out_path = content_dir / "bundle-manifest.json"
    out_path.write_text(json.dumps(manifest, indent=2) + "\n")
    _log("bundle", f"bundle manifest written to {out_path}")
    return within


def run_pipeline(args) -> int:
    content_dir = Path(args.content_dir)
    sources_dir = content_dir / "sources"
    zims_dir = content_dir / "zims"
    cache_dir = content_dir / "cache"
    dailymed_cache = cache_dir / "dailymed"
    for directory in (sources_dir, zims_dir, dailymed_cache):
        directory.mkdir(parents=True, exist_ok=True)

    # --- manifest: license gate + placeholder skip (R7) ---
    sources = _stage("manifest", lambda: load_manifest(args.manifest, args.licenses))
    active = []
    for source in sources:
        if source.placeholder:
            _log(
                "manifest",
                f"skipping placeholder source '{source.name}' "
                "(license pending — ruling R7)",
            )
        else:
            active.append(source)
            _log("manifest", f"source '{source.name}' ok (license {source.license})")
    gate = {s.name: s for s in sources}

    transport = None if not args.skip_fetch else _offline_transport()

    # --- fetch-eml ---
    eml_page = _stage(
        "fetch-eml",
        lambda: _fetch_eml_page(gate["who-eml-en"], sources_dir, args.skip_fetch),
    )

    # --- fetch-zim (Wikipedia ZIMs) ---
    zim_results = _stage(
        "fetch-zim",
        lambda: _download_zims(
            active,
            zims_dir,
            skip=args.skip_fetch or args.skip_zim,
            staging_root=content_dir / "staging",
            transport=transport,
        ),
    )

    # --- eml-parse ---
    entries = _stage(
        "eml-parse",
        lambda: parse_eeml(eml_page, min_entries=args.min_eml_entries),
    )
    inn_names = list(dict.fromkeys(entry.name for entry in entries))
    _log(
        "eml-parse",
        f"who-eml-en: {len(entries)} entries, {len(inn_names)} unique medicines "
        f"from {eml_page}",
    )

    # --- es-labels ---
    es_map = _stage(
        "es-labels",
        lambda: fetch_es_labels(inn_names, cache_dir, transport=transport),
    )
    _log(
        "es-labels",
        f"wikidata-inn-es: {len(es_map)} Spanish labels "
        f"({len(inn_names) - len(es_map)} unmatched, flagged missing-es)",
    )

    drugs = merge_eml(entries, es_map)

    # --- dailymed ---
    labels, labels_failed = _stage(
        "dailymed",
        lambda: fetch_dailymed_labels(inn_names, dailymed_cache, transport=transport),
    )
    _log(
        "dailymed",
        f"dailymed-labels: {len(labels)} labels, {len(labels_failed)} failed "
        f"(cache: {dailymed_cache})",
    )

    # --- zims (manifest-driven: pdf-payload http sources -> built ZIMs) ---
    built_zims = _stage(
        "zims",
        lambda: _build_source_zims(
            sources,
            staging_root=content_dir / "staging",
            zims_dir=zims_dir,
            manifest_path=args.manifest,
            licenses_path=args.licenses,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )

    # --- statpearls (wave 3: verbatim-chapter lane, after MedlinePlus) ---
    statpearls_record = _stage(
        "statpearls",
        lambda: _build_statpearls_zim(
            sources,
            cache_root=cache_dir,
            zims_dir=zims_dir,
            licenses_path=args.licenses,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )
    if statpearls_record is not None:
        built_zims.append(statpearls_record)

    # --- khan (wave 3: CC BY-NC-SA-only channel slice -> ZIM + media) ---
    khan_record, khan_media_records = _stage(
        "khan",
        lambda: _stage_khan(
            sources,
            cache_root=cache_dir,
            media_root=content_dir / "media",
            zims_dir=zims_dir,
            licenses_path=args.licenses,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )
    if khan_record is not None:
        built_zims.append(khan_record)

    # --- khan-es (university pack, Task 3: ES channel slice -> per-topic ZIMs) ---
    khan_es_records, khan_es_media_records = _stage(
        "khan-es",
        lambda: _stage_khan_es(
            sources,
            cache_root=cache_dir,
            media_root=content_dir / "media",
            zims_dir=zims_dir,
            licenses_path=args.licenses,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )
    built_zims.extend(khan_es_records)

    # --- university (university pack, Task 4: appliance Kolibri payload) ---
    university_artifacts = _stage(
        "university",
        lambda: _stage_university(
            sources,
            cache_root=cache_dir,
            content_dir=content_dir,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )

    # --- media (OCW lecture videos: staged files, NO ZIM — ruling W2-R11) ---
    media_records = _stage(
        "media",
        lambda: _stage_media(
            sources,
            media_root=content_dir / "media",
            licenses_path=args.licenses,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )
    # Khan media rides the same records list so the bundle manifest
    # covers the staged files as kind: media.
    media_records.extend(khan_media_records)
    media_records.extend(khan_es_media_records)

    # --- sphere (tranche 2, Task 6: per-item licensed harvest -> pack) ---
    # On-demand pack ONLY: the staged files never enter the bundle
    # manifest or the 64 GB core budget (spec row 15: outside core
    # zims.json by design).
    sphere_records = _stage(
        "sphere",
        lambda: _stage_sphere(
            sources,
            staging_root=content_dir / "staging",
            content_dir=content_dir,
            skip_fetch=args.skip_fetch,
            skip_zim=args.skip_zim,
            transport=transport,
        ),
    )

    # --- db-build ---
    today = datetime.now(UTC).date().isoformat()
    source_versions = {
        "who-eml-en": f"23rd WHO EML (2023), eEML page fetched {today}",
        "wikidata-inn-es": f"Wikidata SPARQL {today}, {len(es_map)} labels",
        "dailymed-labels": (
            f"DailyMed v2 {today}, {len(labels)} labels, {len(labels_failed)} failed"
        ),
    }
    cached_suffix = " (cached)" if args.skip_fetch or args.skip_zim else ""
    for _, result in zim_results:
        source_versions[result.path.stem] = f"sha256:{result.sha256}{cached_suffix}"
    for record in built_zims:
        source_versions[record["path"].stem] = f"sha256:{record['sha256']}"
    for record in media_records:
        if record["status"] == "staged":
            source_versions[record["source"]] = (
                f"{record['detail']}, {len(record['files'])} files, "
                f"{_human(record['bytes'])}{cached_suffix}"
            )
        else:
            source_versions[record["source"]] = record["detail"]
    for record in sphere_records:
        # The pack is outside the core budget; its record contributes
        # visibility (source versions) only, never bundle artifacts.
        source_versions[record["source"]] = record["detail"]
    for artifact in university_artifacts:
        if "sha256" in artifact:
            source_versions[artifact["path"].stem] = (
                f"sha256:{artifact['sha256']}{cached_suffix}"
            )
    db_path = content_dir / "formulary.db"
    db_path.unlink(missing_ok=True)  # rebuild from scratch
    _stage(
        "db-build",
        lambda: build_formulary_db(
            drugs, labels, db_path, source_versions, labels_failed=labels_failed
        ),
    )
    _log(
        "db-build",
        f"formulary.db -> {db_path} ({_human(db_path.stat().st_size)}), "
        f"{len(drugs)} drug rows",
    )

    # --- zim catalog (hub titles + tiers + language badges) ---
    # zims.json schema v3 is the hub's single metadata source: every zim
    # entry carries the source's content_type as `type` plus
    # `kind: "zim"`, and each staged media collection appears as a
    # `media/<slug>` entry with `kind: "media"` (hub-UX wave, Task 1 —
    # the library facets and search grouping key on these). The catalog
    # is written ONLY when the zims stage actually ran: a --skip-zim run
    # sees partial state (no downloads, no builds) and must never clobber
    # the catalog a full run wrote.
    zims_json_path = zims_dir / "zims.json"
    if args.skip_zim:
        _log("bundle", f"zim catalog left untouched (--skip-zim): {zims_json_path}")
    else:
        license_map = load_licenses(args.licenses)
        zim_catalog = (
            [
                {
                    "name": result.path.stem,
                    "title": _source_title(source),
                    "lang": source.languages[0],
                    "tiers": source.tiers,
                    "source": source.name,
                    "license_name": _license_name(source, license_map),
                    "type": source.content_type,
                    "kind": "zim",
                }
                for source, result in zim_results
            ]
            + [
                {
                    "name": record["path"].stem,
                    "title": record["title"],
                    "lang": record["lang"],
                    "tiers": record["tiers"],
                    "source": record["source"],
                    "license_name": record["license_name"],
                    "type": record["type"],
                    "kind": "zim",
                }
                for record in built_zims
            ]
            + [
                {
                    "name": f"media/{record['slug']}",
                    "title": record["title"],
                    "lang": record["lang"],
                    "tiers": record["tiers"],
                    "source": record["source"],
                    "license_name": record["license_name"],
                    "type": record["type"],
                    "kind": "media",
                }
                for record in media_records
                if record["status"] == "staged"
            ]
        )
        zims_json_path = write_zims_json(zims_dir, zim_catalog)
        _log(
            "bundle",
            f"zim catalog ({len(zim_catalog)} entries) -> {zims_json_path}",
        )

    # --- bundle manifest ---
    artifacts = [
        db_path,
        *[result.path for _, result in zim_results],
        *[record["path"] for record in built_zims],
        *[result.path for record in media_records for result in record["files"]],
        *[artifact["path"] for artifact in university_artifacts],
    ]
    digests = {result.path: result.sha256 for _, result in zim_results}
    digests.update({record["path"]: record["sha256"] for record in built_zims})
    # Media files were hashed at fetch/stage time; reusing those digests
    # spares the bundle stage re-hashing GiB of staged video.
    digests.update(
        {
            result.path: result.sha256
            for record in media_records
            for result in record["files"]
        }
    )
    extras: dict[Path, dict] = {}
    for _, result in zim_results:
        extras[result.path] = {
            "provenance": "cached" if result.from_cache else result.served_url
        }
    for record in built_zims:
        extras[record["path"]] = {
            "provenance": f"built from source '{record['source']}'",
            "inputs": [
                {
                    "path": str(ir.path),
                    "sha256": ir.sha256,
                    "provenance": "cached" if ir.from_cache else ir.served_url,
                }
                for ir in record["inputs"]
            ],
        }
    for record in media_records:
        # kind: media — staged video files, no ZIM (ruling W2-R11).
        for result in record["files"]:
            extras[result.path] = {
                "kind": "media",
                "source": record["source"],
                "provenance": "cached" if result.from_cache else result.served_url,
            }
    # University payload (Task 4): appliance inputs — filtered channel
    # dbs, needed lists, import manifest, pinned runtime. No `kind`: they
    # are neither zims nor media, and zims.json never sees them.
    digests.update(
        {
            artifact["path"]: artifact["sha256"]
            for artifact in university_artifacts
            if "sha256" in artifact
        }
    )
    for artifact in university_artifacts:
        extras[artifact["path"]] = {
            "provenance": artifact["provenance"],
            "kind": "university",
        }
    within = _stage(
        "bundle",
        lambda: _write_bundle_manifest(
            content_dir, artifacts, source_versions, args.budget_gb, digests, extras
        ),
    )
    if not within:
        raise StageError(
            "bundle",
            f"bundle total exceeds the {args.budget_gb:g} GB budget",
        )
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="compendium.pipeline")
    parser.add_argument(
        "--content-dir",
        type=Path,
        default=Path("data"),
        help="content output directory (default: data/)",
    )
    parser.add_argument("--manifest", type=Path, default=Path("manifest.yaml"))
    parser.add_argument("--licenses", type=Path, default=Path("licenses.yaml"))
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="no network: reuse cached eEML page, DailyMed/Wikidata caches, "
        "and any ZIMs already on disk",
    )
    parser.add_argument(
        "--skip-zim",
        action="store_true",
        help="skip ZIM downloads and ZIM builds",
    )
    parser.add_argument(
        "--min-eml-entries",
        type=int,
        default=MIN_ENTRIES,
        help="eEML parse floor (default: %(default)s)",
    )
    parser.add_argument(
        "--budget-gb",
        type=float,
        default=BUDGET_GB,
        help="bundle size budget in GB (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    try:
        return run_pipeline(args)
    except StageError as exc:
        print(f"error: stage '{exc.stage}' failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
