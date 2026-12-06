"""End-to-end pilot bundle orchestrator.

``python -m compendium.pipeline --content-dir data/ [--skip-fetch] [--skip-zim]``
runs the whole content build in stage order:

    manifest load (license gate) -> eEML page fetch -> Wikipedia ZIM
    downloads -> eEML parse -> Wikidata ES labels -> merge -> DailyMed
    labels (INN->USAN aliasing, ruling R5) -> formulary db build ->
    Hesperian ZIM (only when the manifest entry is not a placeholder —
    ruling R7 excludes it from the pilot) -> bundle manifest printout with
    a 64 GB budget check.

Every stage logs its source name, version, and artifact path; any stage
failure exits non-zero naming the stage. ``--skip-fetch`` disables all
network access (DailyMed/Wikidata then answer from their on-disk caches)
and ``--skip-zim`` skips the multi-GB ZIM downloads and ZIM builds.
"""

import argparse
import dataclasses
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

from compendium.dailymed import fetch_labels
from compendium.db import build_formulary_db
from compendium.eml import MIN_ENTRIES, merge_eml, parse_eeml
from compendium.esnames import fetch_es_labels
from compendium.fetch import FetchResult, fetch_source
from compendium.manifest import Source, load_manifest

BUDGET_GB = 64.0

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


def _download_zims(sources, zims_dir: Path, skip: bool) -> list[FetchResult]:
    zim_sources = [
        s for s in sources if s.fetch_method == "zim-download" and not s.placeholder
    ]
    results = []
    for source in zim_sources:
        filename = source.url.rsplit("/", 1)[-1]
        target = zims_dir / filename
        # Fetch under the ZIM's own filename so the cache check in
        # fetch_source finds it on reruns.
        fetch_src = dataclasses.replace(source, name=filename)
        if skip:
            if target.is_file():
                # fetch_source's cache path only hashes the existing file;
                # no network happens under --skip-fetch/--skip-zim.
                result = fetch_source(fetch_src, zims_dir)
                _log(
                    "fetch-zim",
                    f"{source.name}: using existing {result.path} "
                    f"(sha256:{result.sha256[:12]}, {_human(result.bytes)})",
                )
                results.append(result)
            else:
                _log("fetch-zim", f"{source.name}: skipped (--skip-fetch/--skip-zim)")
            continue
        result = fetch_source(fetch_src, zims_dir)
        _log(
            "fetch-zim",
            f"{source.name} sha256:{result.sha256[:12]} -> {result.path} "
            f"({_human(result.bytes)})",
        )
        results.append(result)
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
        _log("zim-build", f"{title} -> {built[-1]}")
    return built


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _write_bundle_manifest(
    content_dir: Path,
    artifacts: list[Path],
    source_versions: dict[str, str],
    budget_gb: float,
    digests: dict[Path, str] | None = None,
) -> bool:
    entries = []
    total = 0
    for path in artifacts:
        size = path.stat().st_size
        total += size
        digest = (digests or {}).get(path) or _sha256_file(path)
        entries.append({"path": str(path), "bytes": size, "sha256": digest})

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
        lambda: _download_zims(active, zims_dir, skip=args.skip_fetch or args.skip_zim),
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
    for result in zim_results:
        source_versions[result.path.stem] = f"sha256:{result.sha256}{cached_suffix}"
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

    # --- zim-build (Hesperian; excluded from the pilot by ruling R7) ---
    hesperian = gate.get("hesperian-guides")
    if hesperian is not None and not hesperian.placeholder and not args.skip_zim:
        hesperian_zims = _stage(
            "zim-build",
            lambda: _build_hesperian_zims(args.manifest, args.licenses, zims_dir),
        )
    else:
        hesperian_zims = []
        _log("zim-build", "Hesperian ZIM build skipped (placeholder or --skip-zim)")

    # --- bundle manifest ---
    artifacts = [db_path, *[r.path for r in zim_results], *hesperian_zims]
    digests = {r.path: r.sha256 for r in zim_results}
    within = _stage(
        "bundle",
        lambda: _write_bundle_manifest(
            content_dir, artifacts, source_versions, args.budget_gb, digests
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
