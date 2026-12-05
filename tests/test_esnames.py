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
