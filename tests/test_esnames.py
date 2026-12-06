import json
from pathlib import Path

import httpx

from compendium.esnames import fetch_es_labels

FIXTURE = Path(__file__).parent / "fixtures" / "wikidata_es_sample.json"

DRUG_NAMES = [
    "abacavir",
    "amikacin",
    "amlodipine",
    "amoxicillin + clavulanic acid",
    "oral rehydration salts",
]

EXPECTED = {
    "amoxicillin": "amoxicilina",
    "paracetamol": "paracetamol",
    "amlodipine": "amlodipina",
    "abacavir": "abacavir",
    "amikacin": "Amikacina",
}


def fixture_transport(request):
    return httpx.Response(200, content=FIXTURE.read_bytes())


def failing_transport(request):
    raise httpx.ConnectError("network unreachable", request=request)


def test_es_labels_from_fixture(tmp_path):
    mapping = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(fixture_transport)
    )

    assert mapping == EXPECTED
    # Names with no exact en-label match (or no es label) are absent.
    assert "amoxicillin + clavulanic acid" not in mapping
    assert "oral rehydration salts" not in mapping

    # A query was sent with the names as a VALUES clause, and the
    # result was cached as one JSON file in cache_dir.
    cache_files = list(tmp_path.glob("*.json"))
    assert len(cache_files) == 1
    assert json.loads(cache_files[0].read_text()) == EXPECTED


def test_es_labels_network_failure_falls_back(tmp_path):
    # Seed the cache from a successful run.
    seeded = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(fixture_transport)
    )
    assert seeded == EXPECTED

    # Network failure afterwards falls back to the cached mapping.
    fallback = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(failing_transport)
    )
    assert fallback == EXPECTED

    # With no cache at all, failure degrades to an empty dict — never raises.
    empty = fetch_es_labels(
        DRUG_NAMES,
        tmp_path / "cold",
        transport=httpx.MockTransport(failing_transport),
    )
    assert empty == {}


def test_large_name_list_is_chunked(tmp_path):
    # Wikidata drops connections on oversized query strings (observed
    # live: 650 names in one VALUES clause); names are queried in chunks.
    requests = []

    def counting_transport(request):
        requests.append(request)
        return httpx.Response(200, content=FIXTURE.read_bytes())

    names = [f"drug{i}" for i in range(250)]
    fetch_es_labels(names, tmp_path, transport=httpx.MockTransport(counting_transport))

    assert len(requests) > 1
    for request in requests:
        assert len(request.url.query) < 8000


def test_chunk_delay_between_requests(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("compendium.esnames._CHUNK_DELAY_SECONDS", 7.0)
    monkeypatch.setattr("compendium.esnames.time.sleep", sleeps.append)

    names = [f"drug{i}" for i in range(150)]  # two chunks
    fetch_es_labels(names, tmp_path, transport=httpx.MockTransport(fixture_transport))
    assert sleeps == [7.0]


def empty_transport(request):
    # A "successful" SPARQL response with zero bindings (observed from
    # Wikidata under load): must not clobber a good cache.
    return httpx.Response(200, json={"results": {"bindings": []}})


def test_empty_successful_response_keeps_cache(tmp_path):
    seeded = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(fixture_transport)
    )
    assert seeded == EXPECTED

    # An empty-but-successful fresh response falls back to the cache...
    mapping = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(empty_transport)
    )
    assert mapping == EXPECTED
    # ...and the cache file is NOT overwritten with the empty mapping.
    cache_file = tmp_path / "wikidata_es_labels.json"
    assert json.loads(cache_file.read_text()) == EXPECTED


def test_smaller_fresh_response_merges_with_cache(tmp_path):
    # Cache holds a full earlier run...
    seeded = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(fixture_transport)
    )
    assert seeded == EXPECTED

    # ...a later run answers with only one name (fresh wins per key, the
    # rest of the cache is kept).
    def partial_transport(request):
        return httpx.Response(
            200,
            json={
                "results": {
                    "bindings": [
                        {
                            "enLabel": {"value": "abacavir"},
                            "esLabel": {"value": "abacavir (nuevo)"},
                        }
                    ]
                }
            },
        )

    mapping = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(partial_transport)
    )
    assert mapping["abacavir"] == "abacavir (nuevo)"
    for name, es in EXPECTED.items():
        if name != "abacavir":
            assert mapping[name] == es
    assert json.loads((tmp_path / "wikidata_es_labels.json").read_text()) == mapping


def test_429_is_retried_with_retry_after(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("compendium.esnames.time.sleep", sleeps.append)
    calls = []

    def rate_limited_transport(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, content=FIXTURE.read_bytes())

    mapping = fetch_es_labels(
        DRUG_NAMES, tmp_path, transport=httpx.MockTransport(rate_limited_transport)
    )
    assert mapping == EXPECTED
    assert len(calls) == 2
    assert 3.0 in sleeps
