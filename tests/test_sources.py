import httpx
import pytest

from compendium.fetch import FetchError
from compendium.manifest import Source
from compendium.sources import stage_pdf_source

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
