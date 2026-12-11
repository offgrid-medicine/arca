"""Stage manifest PDF sources to disk for ZIM packaging (Task 4 consumes).

:func:`stage_pdf_source` downloads every PDF a manifest source declares and
returns the staged paths, ready for :func:`compendium.zim.build_pdf_zim`.
Every download goes through :func:`compendium.fetch.fetch_source` with
``sniff="pdf"``, so HTML error pages never reach the staging dir.

``Source.urls`` carries two roles, told apart by target filename:

- URLs that resolve to *different* filenames are *distinct files* of a
  bundle (e.g. ``who-guidelines-en``: four WHO guidelines in one source).
- URLs that resolve to the *same* filename are *fallback candidates* for
  one file (official host first, preservation mirror after — the Wayback
  form ``.../web/<ts>id_/<original-url>`` keeps the original basename), and
  are walked in order by the fetcher.

The target filename comes from, in order: a ``#name.pdf`` URL fragment
(httpx never sends fragments to the server — verified against iris.who.int),
the URL path basename when it ends in ``.pdf``, else
``<source-name>-<NN>.pdf``. Fragments are how bundle members get meaningful
staged names when the host serves opaque URLs such as iris bitstream
``/content`` endpoints.

Sources marked ``placeholder: true`` (license vetting unresolved, ruling
R7) stage nothing and return an empty list without touching the network.

:func:`stage_pdf_source_results` returns the full :class:`FetchResult`
list instead of bare paths, exposing ``served_url`` provenance (which
candidate — official host or preservation mirror — actually served each
file) for the pipeline's per-source provenance lines.
"""

from dataclasses import replace
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import httpx

from compendium.fetch import FetchResult, fetch_source
from compendium.manifest import Source


def stage_pdf_source(
    source: Source,
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> list[Path]:
    """Fetch all PDFs declared by ``source`` into ``dest_dir``.

    Returns the staged paths in manifest order. Placeholder sources and
    sources belonging to the zim/xml/html lanes are skipped (empty list,
    no network).
    """
    return [
        result.path
        for result in stage_pdf_source_results(source, dest_dir, transport=transport)
    ]


def stage_pdf_source_results(
    source: Source,
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> list[FetchResult]:
    """Like :func:`stage_pdf_source` but returns ``FetchResult`` objects.

    Each result carries ``served_url`` provenance: on a fresh download it
    names the candidate that actually served (official host or fallback
    mirror); on a cache hit it reports the first candidate (documented
    approximation — no provenance is persisted for cached files).
    """
    if source.placeholder or source.payload in (
        "zim",
        "xml",
        "html",
        "ocw-zip",
        "fema-is",
        "libretexts-book",
        "sphere-resource",
        "video",
    ):
        # Placeholders are skipped (ruling R7); sources belonging to the
        # other build lanes (zim downloads, the MedlinePlus XML lane, the
        # CDC HTML scrape lane, the MIT OCW course-zip lane, the FEMA
        # Independent Study course-zip lane, the LibreTexts per-book
        # audited lane, the Sphere per-item licensed harvest lane, the OCW
        # lecture-video media lane) must never be staged through the pdf
        # path.
        return []
    results = []
    for target, candidates in _group_candidates(source).items():
        file_source = replace(source, name=target, url=candidates[0], urls=candidates)
        results.append(
            fetch_source(file_source, Path(dest_dir), transport=transport, sniff="pdf")
        )
    return results


def expected_staged_filenames(source: Source) -> list[str]:
    """The staged filename each URL group of ``source`` resolves to."""
    return list(_group_candidates(source))


def _group_candidates(source: Source) -> dict[str, list[str]]:
    """Map each staged filename to its ordered fallback URL candidates."""
    groups: dict[str, list[str]] = {}
    for index, url in enumerate(source.urls):
        groups.setdefault(_target_filename(source, url, index), []).append(url)
    return groups


def _target_filename(source: Source, url: str, index: int) -> str:
    parts = urlsplit(url)
    name = parts.fragment or PurePosixPath(parts.path).name
    name = PurePosixPath(name).name  # strip any directory components
    if not name.lower().endswith(".pdf"):
        name = f"{source.name}-{index + 1:02d}.pdf"
    return name
