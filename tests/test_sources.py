import re
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from compendium.fetch import FetchError
from compendium.manifest import Source, load_manifest
from compendium.sources import stage_pdf_source, stage_pdf_source_results

REPO_ROOT = Path(__file__).resolve().parent.parent
WAYBACK_PINNED = re.compile(r"^https://web\.archive\.org/web/\d{14}id_/")

PDF_A = b"%PDF-1.7\nalpha\n%%EOF\n"
PDF_B = b"%PDF-1.7\nbeta\n%%EOF\n"
PDF_C = b"%PDF-1.7\ngamma\n%%EOF\n"
HTML = b"<html><body>error page</body></html>"

IRIS = "https://iris.who.int/server/api/core/bitstreams"


def make_source(**overrides):
    defaults = {
        "name": "openstax-anatomy-physiology",
        "license": "cc-by-nc-sa-4.0",
        "url": "https://assets.example.org/anatomy-and-physiology-2e_-_WEB.pdf",
        "languages": ["en"],
        "tiers": [2, 3],
        "fetch_method": "http",
        "expected_sha256": None,
        "redistributable": True,
    }
    defaults.update(overrides)
    return Source(**defaults)


def exploding_transport(request):
    raise AssertionError(f"unexpected network hit: {request.url}")


def test_single_url_stages_one_pdf(tmp_path):
    source = make_source()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=PDF_A))

    paths = stage_pdf_source(source, tmp_path, transport=transport)

    assert paths == [tmp_path / "anatomy-and-physiology-2e_-_WEB.pdf"]
    assert paths[0].read_bytes() == PDF_A


def test_url_fragment_names_the_staged_file(tmp_path):
    source = make_source(
        url="https://assets.example.org/anatomy_-_WEB.pdf#openstax-ap-2e.pdf"
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=PDF_A))

    paths = stage_pdf_source(source, tmp_path, transport=transport)

    assert paths == [tmp_path / "openstax-ap-2e.pdf"]
    assert paths[0].read_bytes() == PDF_A


def test_multi_url_bundle_stages_each_pdf(tmp_path):
    source = make_source(
        name="who-guidelines-en",
        license="who-free-use",
        url=None,
        urls=[
            f"{IRIS}/uuid-1/content#who-ipc-en.pdf",
            f"{IRIS}/uuid-2/content#who-bec-en.pdf",
        ],
    )

    def transport(request):
        # The #fragment names the staged file; it must never reach the wire.
        assert b"#" not in request.url.raw_path
        if "uuid-1" in str(request.url):
            return httpx.Response(200, content=PDF_A)
        return httpx.Response(200, content=PDF_B)

    paths = stage_pdf_source(source, tmp_path, transport=httpx.MockTransport(transport))

    assert paths == [tmp_path / "who-ipc-en.pdf", tmp_path / "who-bec-en.pdf"]
    assert paths[0].read_bytes() == PDF_A
    assert paths[1].read_bytes() == PDF_B


def test_same_basename_urls_are_fallback_candidates(tmp_path):
    source = make_source(
        name="cdc-guideline",
        license="public-domain-us-gov",
        url=None,
        urls=[
            "https://official.example.gov/guide.pdf",
            "https://web.archive.org/web/20260101000000id_/https://official.example.gov/guide.pdf",
        ],
    )

    def transport(request):
        if "web.archive.org" not in str(request.url):
            return httpx.Response(404, content=b"gone")
        return httpx.Response(200, content=PDF_C)

    paths = stage_pdf_source(source, tmp_path, transport=httpx.MockTransport(transport))

    assert paths == [tmp_path / "guide.pdf"]
    assert paths[0].read_bytes() == PDF_C


def test_non_pdf_basename_falls_back_to_derived_name(tmp_path):
    source = make_source(
        name="who-guidelines-es",
        license="who-free-use",
        url=None,
        urls=[f"{IRIS}/uuid-9/content"],
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=PDF_A))

    paths = stage_pdf_source(source, tmp_path, transport=transport)

    assert paths == [tmp_path / "who-guidelines-es-01.pdf"]


def test_placeholder_source_is_skipped_without_network(tmp_path):
    source = make_source(placeholder=True)
    assert stage_pdf_source(source, tmp_path, transport=exploding_transport) == []
    assert list(tmp_path.iterdir()) == []


def test_html_response_fails_pdf_sniff(tmp_path):
    source = make_source()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=HTML))
    with pytest.raises(FetchError):
        stage_pdf_source(source, tmp_path, transport=transport)


def test_second_staging_uses_cache(tmp_path):
    source = make_source()
    ok = httpx.MockTransport(lambda request: httpx.Response(200, content=PDF_A))
    first = stage_pdf_source(source, tmp_path, transport=ok)
    second = stage_pdf_source(source, tmp_path, transport=exploding_transport)
    assert second == first
    assert second[0].read_bytes() == PDF_A


def test_multi_file_source_per_file_pins(tmp_path):
    import hashlib

    pin_a = hashlib.sha256(PDF_A).hexdigest()
    pin_b = hashlib.sha256(PDF_B).hexdigest()
    source = make_source(
        name="who-guidelines-en",
        license="who-free-use",
        url=None,
        urls=[
            f"{IRIS}/uuid-1/content#who-ipc-en.pdf",
            f"{IRIS}/uuid-2/content#who-bec-en.pdf",
        ],
        sha256={"who-ipc-en.pdf": pin_a, "who-bec-en.pdf": pin_b},
    )

    def transport(request):
        if "uuid-1" in str(request.url):
            return httpx.Response(200, content=PDF_A)
        return httpx.Response(200, content=PDF_B)

    results = stage_pdf_source_results(
        source, tmp_path, transport=httpx.MockTransport(transport)
    )
    assert [r.sha256 for r in results] == [pin_a, pin_b]

    # A wrong pin on ONE file of the bundle hard-fails naming that file.
    bad = make_source(
        name="who-guidelines-en",
        license="who-free-use",
        url=None,
        urls=[
            f"{IRIS}/uuid-1/content#who-ipc-en.pdf",
            f"{IRIS}/uuid-2/content#who-bec-en.pdf",
        ],
        sha256={"who-ipc-en.pdf": pin_a, "who-bec-en.pdf": "f" * 64},
    )
    with pytest.raises(FetchError) as excinfo:
        stage_pdf_source_results(
            bad, tmp_path / "bad", transport=httpx.MockTransport(transport)
        )
    message = str(excinfo.value)
    assert "who-bec-en.pdf" in message
    assert "f" * 64 in message
    assert f"{IRIS}/uuid-2/content" in message  # serving candidate


# --- Wave 1, Task 3: public health via preservation mirrors ---

TASK3_REAL = {"fda-emergency-reference", "cdc-principles-epidemiology"}
# Wave 2, Task 4: the two wave-1 HTML-only placeholders shipped via the
# HTML scrape lane (no Wayback fallback — a scrape has no byte-identical
# preservation transport; index failure is a loud stage failure).
TASK4_HTML = {
    "cdc-yellow-book",
    "cdc-field-epi-manual",
}


def load_real_sources():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    return {source.name: source for source in sources}


def test_task3_public_health_entries_present():
    by_name = load_real_sources()
    assert TASK3_REAL | TASK4_HTML <= set(by_name)
    for name in TASK3_REAL | TASK4_HTML:
        assert by_name[name].placeholder is False, name


def test_medlineplus_flipped_from_placeholder_to_real_xml_source():
    # Wave 2, Task 3: the MedlinePlus XML lane shipped — the wave-1
    # placeholder is now a real payload: xml source (one source, two ZIMs).
    source = load_real_sources()["nih-medlineplus-topics"]
    assert source.placeholder is False
    assert source.payload == "xml"
    assert source.fetch_method == "http"
    assert source.languages == ["en", "es"]


def test_task4_cdc_entries_flipped_to_html_scrape_sources():
    # Wave 2, Task 4: both CDC HTML-only placeholders are real payload:
    # html sources — official index URL plus the link_regex that
    # enumerates the manual's chapter pages, EN only.
    by_name = load_real_sources()
    for name in TASK4_HTML:
        source = by_name[name]
        assert source.payload == "html", name
        assert source.fetch_method == "http", name
        assert source.languages == ["en"], name
        assert source.link_regex and "index" in source.link_regex, name
        # No Wayback fallback for multi-page scrapes (documented
        # decision): a single official cdc.gov URL, never an archive pin.
        assert len(source.urls) == 1, name
        assert httpx.URL(source.urls[0]).host == "www.cdc.gov", name


def test_task3_real_sources_official_first_then_pinned_wayback():
    by_name = load_real_sources()
    for name in TASK3_REAL:
        urls = by_name[name].urls
        assert len(urls) >= 2, name
        official_host = httpx.URL(urls[0]).host
        assert official_host.endswith(".gov"), (name, urls[0])
        assert "web.archive.org" not in official_host, name
        assert WAYBACK_PINNED.match(urls[1]), (name, urls[1])


def test_no_unpinned_wayback_links_anywhere_in_manifest():
    for source in load_real_sources().values():
        for url in source.urls:
            if "web.archive.org" in url:
                assert WAYBACK_PINNED.match(url), (source.name, url)


def test_task3_entries_record_vetting_evidence():
    by_name = load_real_sources()
    for name in TASK3_REAL | TASK4_HTML:
        note = by_name[name].license_note
        assert note and "2026-12-05" in note, name


def test_repo_sources_pin_every_stageable_file():
    from compendium.sources import expected_staged_filenames

    for source in load_real_sources().values():
        if source.placeholder or source.payload not in {"pdf", "zim"}:
            continue
        pins = source.sha256 or {}
        if source.payload == "zim":
            expected = [source.url.rsplit("/", 1)[-1]]
        else:
            expected = expected_staged_filenames(source)
        for filename in expected:
            assert filename in pins, (
                f"{source.name}: no sha256 pin for staged file {filename}"
            )


def test_task4_html_sources_stage_nothing_via_pdf_staging(tmp_path):
    # payload: html sources are consumed by the html scrape lane, never by
    # the pdf staging path — stage_pdf_source must return nothing for them.
    by_name = load_real_sources()
    for name in TASK4_HTML:
        assert (
            stage_pdf_source(
                by_name[name], tmp_path / name, transport=exploding_transport
            )
            == []
        )
        assert not (tmp_path / name).exists()


def test_task3_official_candidate_serves_first(tmp_path):
    # Pin stripped: this exercises fallback transport with fake bytes, not
    # integrity verification (covered by the pin tests above).
    source = replace(load_real_sources()["fda-emergency-reference"], sha256=None)

    def transport(request):
        assert "web.archive.org" not in str(request.url)
        return httpx.Response(200, content=PDF_A)

    results = stage_pdf_source_results(
        source, tmp_path, transport=httpx.MockTransport(transport)
    )

    assert [r.served_url for r in results] == [source.urls[0]]
    assert [r.path.name for r in results] == ["fda-bad-bug-book-2e.pdf"]
    assert results[0].path.read_bytes() == PDF_A


def test_task3_wayback_fallback_serves_and_provenance_recorded(tmp_path):
    source = replace(load_real_sources()["fda-emergency-reference"], sha256=None)

    def transport(request):
        if "web.archive.org" not in str(request.url):
            return httpx.Response(404, content=b"gone")
        return httpx.Response(200, content=PDF_B)

    results = stage_pdf_source_results(
        source, tmp_path, transport=httpx.MockTransport(transport)
    )

    assert [r.served_url for r in results] == [source.urls[1]]
    assert results[0].path.name == "fda-bad-bug-book-2e.pdf"
    assert results[0].path.read_bytes() == PDF_B


# --- Wave 2, Task 6: WHO/PAHO training PDFs (EN + ES) ---

TASK6_SOURCES = {
    "who-training-en": (
        ["en"],
        [1, 2, 3],
        # W2-R12: no BEC workbook here — it ships once, in who-guidelines-en.
        {
            "who-pen-en.pdf",
            "who-imci-young-infant-en.pdf",
        },
    ),
    "who-training-es": (
        ["es"],
        [1, 2, 3],
        {"who-pen-es.pdf", "who-anc-es.pdf"},
    ),
}

# Pre-2016 WHO/PAHO canon vetted "All rights reserved" on its copyright
# pages (IMCI 2014, Pocket Book of hospital care for children 2013,
# mhGAP intervention guide 2016, AIEPI 2002-2009) — excluded, never in
# the manifest (documented for Task 8's docs).
TASK6_REJECTED_MARKERS = ("pocket-book", "mhgap", "aiepi", "imci-2014")

TASK6_HANDLES = {
    "who-training-en": ("10665/334186", "10665/326448"),
    "who-training-es": ("10665.2/52998", "10665.2/49550"),
}


def test_task6_training_sources_present_and_gated():
    by_name = load_real_sources()
    for name, (languages, tiers, staged) in TASK6_SOURCES.items():
        source = by_name[name]
        assert source.payload == "pdf", name
        assert source.fetch_method == "http", name
        assert source.license == "cc-by-nc-sa-3.0-igo", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.title, f"{name}: wave-2 entries must carry a display title"
        fragments = {url.rsplit("#", 1)[-1] for url in source.urls}
        assert fragments == staged, name
        for url in source.urls:
            # Wave-1 iris transport: the DSpace 7 REST bitstream content
            # endpoint (legacy /bitstream/handle/ URLs serve HTML stubs).
            assert "/server/api/core/bitstreams/" in url, (name, url)
            assert url.endswith(".pdf"), (name, url)
            assert httpx.URL(url).host in {"iris.who.int", "iris.paho.org"}, (
                name,
                url,
            )


def test_task6_entries_stage_through_pdf_lane(tmp_path):
    by_name = load_real_sources()
    for name, (_, _, staged) in TASK6_SOURCES.items():
        # Pins stripped: fake bytes exercise the staging path, not
        # integrity verification (covered by the repo-wide pin test).
        source = replace(by_name[name], sha256=None)

        def transport(request):
            assert b"#" not in request.url.raw_path
            return httpx.Response(200, content=PDF_A)

        results = stage_pdf_source_results(
            source, tmp_path / name, transport=httpx.MockTransport(transport)
        )
        assert {r.path.name for r in results} == staged, name
        assert all(r.path.read_bytes() == PDF_A for r in results), name
        assert [r.served_url for r in results] == source.urls, name


def test_task6_rejected_pre2016_titles_absent():
    for source in load_real_sources().values():
        haystacks = [source.name, *source.urls]
        for haystack in haystacks:
            for marker in TASK6_REJECTED_MARKERS:
                assert marker not in haystack.lower(), (source.name, haystack)


def test_task6_license_notes_carry_igo_evidence_and_relicense_condition():
    by_name = load_real_sources()
    for name, handles in TASK6_HANDLES.items():
        note = by_name[name].license_note or ""
        assert "CC BY-NC-SA 3.0 IGO" in note, name
        assert "2026-12-06" in note, (
            f"{name}: license_note must record the verification date"
        )
        for handle in handles:
            assert handle in note, (
                f"{name}: license_note must cite iris handle {handle}"
            )
        # IGO re-license condition: verbatim copies keep the IGO notice;
        # adapted/translated derivatives must be re-licensed CC BY-NC-SA
        # (plain) with the WHO/PAHO non-endorsement disclaimer.
        assert "re-licensed" in note, name
        assert "non-endorsement" in note, name


BEC_WORKBOOK_SHA256 = "51e5000a8f268d67f28a8206e7b8a35ba7877bec0b45e28084970b074e00043e"


def test_bec_workbook_ships_in_exactly_one_source():
    # W2-R12: the BEC participant workbook (10665/275635) is a
    # byte-duplicate of wave-1's who-guidelines-en entry — we do not ship
    # duplicates. Its digest must appear in exactly one manifest source,
    # and that source is who-guidelines-en (it shipped there first).
    owners = [
        source.name
        for source in load_real_sources().values()
        if BEC_WORKBOOK_SHA256 in (source.sha256 or {}).values()
    ]
    assert owners == ["who-guidelines-en"]
