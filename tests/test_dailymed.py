import json
from pathlib import Path

import httpx
import pytest

from compendium import dailymed
from compendium.dailymed import SECTIONS, fetch_labels

FIXTURES = Path(__file__).parent / "fixtures"
SPLS_FIXTURE = FIXTURES / "dailymed_spls.json"
LABEL_FIXTURE = FIXTURES / "dailymed_label.xml"
SETID = "2700df91-c5ef-4931-9ad7-a3c1c146ccac"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(dailymed, "RATE_LIMIT_SECONDS", 0)


def make_transport(calls):
    def handler(request):
        calls.append(str(request.url))
        if request.url.path.endswith("/spls.json"):
            if request.url.params.get("drug_name") == "missingdrug":
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, content=SPLS_FIXTURE.read_bytes())
        if request.url.path.endswith(f"/spls/{SETID}.xml"):
            return httpx.Response(200, content=LABEL_FIXTURE.read_bytes())
        return httpx.Response(404, json={"message": "unknown path"})

    return httpx.MockTransport(handler)


def exploding_transport(request):
    raise AssertionError(f"unexpected network call: {request.url}")


def test_fetches_and_parses_sections(tmp_path):
    calls = []
    report = fetch_labels(["amoxicillin"], tmp_path, transport=make_transport(calls))

    assert report.failed == []
    assert len(report.labels) == 1
    doc = report.labels[0]
    assert doc.drug_name == "amoxicillin"
    assert doc.setid == SETID
    assert doc.source_url.endswith(f"/spls/{SETID}.xml")

    # One search request plus one label request.
    assert len(calls) == 2
    assert "drug_name=amoxicillin" in calls[0]
    assert calls[1].endswith(f"/spls/{SETID}.xml")

    # Section text is extracted, including text held in nested
    # subsections (the dosage section's own <text> is empty).
    assert "gastrointestinal intolerance" in doc.sections["dosage_and_administration"]
    assert "Pregnancy Category B" in doc.sections["pregnancy"]
    assert "safety and effectiveness" in doc.sections["pediatric_use"]
    assert "elderly" in doc.sections["geriatric_use"]
    assert "hypersensitivity" in doc.sections["contraindications"].lower()

    # Only SECTIONS keys appear; ADVERSE REACTIONS (in the fixture) is not
    # a target section and must not leak in.
    assert set(doc.sections) <= set(SECTIONS)
    assert all(doc.sections[key] for key in doc.sections)

    # Result was cached per drug.
    cache_file = tmp_path / "amoxicillin.json"
    cached = json.loads(cache_file.read_text())
    assert cached["setid"] == SETID
    assert cached["sections"] == doc.sections


def test_cached_drug_skips_network(tmp_path):
    first = fetch_labels(["amoxicillin"], tmp_path, transport=make_transport([]))

    # Second run: the transport raises on any call, so a cache hit is the
    # only way this can succeed.
    second = fetch_labels(
        ["amoxicillin"], tmp_path, transport=httpx.MockTransport(exploding_transport)
    )

    assert second.failed == []
    assert second.labels == first.labels


def test_failed_drug_recorded_not_fatal(tmp_path):
    report = fetch_labels(
        ["amoxicillin", "missingdrug", "paracetamol"],
        tmp_path,
        transport=make_transport([]),
    )

    assert report.failed == ["missingdrug"]
    assert [doc.drug_name for doc in report.labels] == ["amoxicillin", "paracetamol"]
    # Failures are not cached, so a later run can retry them.
    assert not (tmp_path / "missingdrug.json").exists()


def test_duplicate_names_fetch_once(tmp_path):
    calls = []
    report = fetch_labels(
        ["amoxicillin", "amoxicillin"], tmp_path, transport=make_transport(calls)
    )

    assert len(report.labels) == 1
    assert len(calls) == 2  # one search + one label fetch, not two of each


def test_rate_limit_between_live_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(dailymed, "RATE_LIMIT_SECONDS", 0.4)
    sleeps = []
    monkeypatch.setattr(dailymed.time, "sleep", sleeps.append)

    fetch_labels(["amoxicillin"], tmp_path, transport=make_transport([]))

    # Two live requests (search + label): the first is unthrottled, the
    # second waits out the remainder of the 0.4 s interval.
    assert len(sleeps) == 1
    assert 0.3 < sleeps[0] <= 0.4
