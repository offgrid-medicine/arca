"""Spanish INN labels from Wikidata (CC0) for eEML medicines.

No official Spanish 23rd WHO EML exists (plan ruling R4), so Spanish
names come from a single Wikidata SPARQL query: a VALUES clause over the
English INN labels with exact matching. Results are cached as one JSON
file in ``cache_dir``; a failed run falls back to the cache, then to an
empty dict. Fetching Spanish names is never fatal — unmatched drugs are
flagged ``missing-es`` downstream instead.
"""

import json
from pathlib import Path

import httpx

SPARQL_URL = "https://query.wikidata.org/sparql"
CACHE_FILENAME = "wikidata_es_labels.json"
_TIMEOUT = httpx.Timeout(60.0)
_HEADERS = {
    "Accept": "application/sparql-results+json",
    "User-Agent": "medical-compendium/0.1 (offline medical compendium pipeline)",
}


def fetch_es_labels(
    drug_names: list[str],
    cache_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, str]:
    """Map English INN names to Spanish labels via one SPARQL query.

    Never raises: on any failure the cached mapping is returned if
    present, otherwise an empty dict.
    """
    cache_dir = Path(cache_dir)
    cache_path = cache_dir / CACHE_FILENAME
    try:
        mapping = _query_wikidata(drug_names, transport)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        return _read_cache(cache_path)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(mapping, indent=2, sort_keys=True) + "\n")
    except OSError:
        pass
    return mapping


def _query_wikidata(
    drug_names: list[str], transport: httpx.BaseTransport | None
) -> dict[str, str]:
    values = " ".join(f'"{_escape(name)}"@en' for name in drug_names)
    query = (
        "SELECT ?enLabel ?esLabel WHERE { "
        f"VALUES ?enLabel {{ {values} }} "
        "?item rdfs:label ?enLabel . "
        'OPTIONAL { ?item rdfs:label ?esLabel . FILTER(LANG(?esLabel) = "es") } '
        "}"
    )
    with httpx.Client(transport=transport, timeout=_TIMEOUT) as client:
        response = client.get(
            SPARQL_URL, params={"query": query, "format": "json"}, headers=_HEADERS
        )
    response.raise_for_status()
    bindings = response.json()["results"]["bindings"]

    mapping: dict[str, str] = {}
    for binding in bindings:
        en = binding.get("enLabel", {}).get("value")
        es = binding.get("esLabel", {}).get("value")
        if en and es and en not in mapping:
            mapping[en] = es
    return mapping


def _read_cache(cache_path: Path) -> dict[str, str]:
    try:
        data = json.loads(cache_path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def _escape(name: str) -> str:
    return name.replace("\\", "\\\\").replace('"', '\\"')
