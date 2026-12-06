"""Spanish INN labels from Wikidata (CC0) for eEML medicines.

No official Spanish 23rd WHO EML exists (plan ruling R4), so Spanish
names come from Wikidata SPARQL queries: VALUES clauses over the English
INN labels with exact matching. Names are queried in chunks — Wikidata
drops the connection on oversized query strings (observed live: the full
~650-name eEML list in one query). Results are cached as one JSON file
in ``cache_dir``; a failed run falls back to the cache, then to an empty
dict. Fetching Spanish names is never fatal — unmatched drugs are
flagged ``missing-es`` downstream instead.
"""

import json
import time
from pathlib import Path

import httpx

SPARQL_URL = "https://query.wikidata.org/sparql"
CACHE_FILENAME = "wikidata_es_labels.json"
# Names per SPARQL query; keeps query strings well under the size where
# Wikidata drops the connection.
_CHUNK_SIZE = 100
# Polite pacing between chunk queries — Wikidata answers request bursts
# with 429. 429s are additionally retried, honoring Retry-After.
_CHUNK_DELAY_SECONDS = 1.0
_MAX_429_RETRIES = 3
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
    """Map English INN names to Spanish labels via chunked SPARQL queries.

    Never raises: on any failure the cached mapping is returned if
    present, otherwise an empty dict.
    """
    cache_dir = Path(cache_dir)
    cache_path = cache_dir / CACHE_FILENAME
    try:
        fresh = _query_wikidata(drug_names, transport)
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        return _read_cache(cache_path)
    cached = _read_cache(cache_path)
    # An empty-but-successful response (Wikidata hiccup) must not clobber
    # a good cache: fall back to the cached mapping instead.
    if drug_names and not fresh:
        return cached
    # A fresh mapping smaller than the cache (partial answer, truncated
    # result) is merged over the cache rather than replacing it; fresh
    # values win per key.
    mapping = {**cached, **fresh} if len(fresh) < len(cached) else fresh
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(mapping, indent=2, sort_keys=True) + "\n")
    except OSError:
        pass
    return mapping


def _query_wikidata(
    drug_names: list[str], transport: httpx.BaseTransport | None
) -> dict[str, str]:
    mapping: dict[str, str] = {}
    with httpx.Client(transport=transport, timeout=_TIMEOUT) as client:
        for index, start in enumerate(range(0, len(drug_names), _CHUNK_SIZE)):
            if index:
                time.sleep(_CHUNK_DELAY_SECONDS)
            chunk = drug_names[start : start + _CHUNK_SIZE]
            for en, es in _query_chunk(client, chunk).items():
                mapping.setdefault(en, es)
    return mapping


def _query_chunk(client: httpx.Client, drug_names: list[str]) -> dict[str, str]:
    values = " ".join(f'"{_escape(name)}"@en' for name in drug_names)
    query = (
        "SELECT ?enLabel ?esLabel WHERE { "
        f"VALUES ?enLabel {{ {values} }} "
        "?item rdfs:label ?enLabel . "
        'OPTIONAL { ?item rdfs:label ?esLabel . FILTER(LANG(?esLabel) = "es") } '
        "}"
    )
    for attempt in range(_MAX_429_RETRIES + 1):
        response = client.get(
            SPARQL_URL, params={"query": query, "format": "json"}, headers=_HEADERS
        )
        if response.status_code != 429 or attempt == _MAX_429_RETRIES:
            break
        time.sleep(_retry_delay(response, attempt))
    response.raise_for_status()
    bindings = response.json()["results"]["bindings"]

    mapping: dict[str, str] = {}
    for binding in bindings:
        en = binding.get("enLabel", {}).get("value")
        es = binding.get("esLabel", {}).get("value")
        if en and es and en not in mapping:
            mapping[en] = es
    return mapping


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    try:
        return max(float(response.headers.get("retry-after", "")), 1.0)
    except ValueError:  # missing or non-numeric (HTTP-date) header
        return float(5 * (attempt + 1))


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
