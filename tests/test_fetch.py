import hashlib

import httpx
import pytest

from compendium.fetch import FetchError, FetchResult, fetch_source
from compendium.manifest import Source

CONTENT = b"the quick brown fox jumps over the lazy dog" * 1000
CONTENT_SHA256 = hashlib.sha256(CONTENT).hexdigest()
PDF_CONTENT = b"%PDF-1.7\nfake pdf body\n%%EOF\n"
OFFICIAL_URL = "https://official.example.gov/guide.pdf"
MIRROR_URL = (
    "https://web.archive.org/web/20260101000000/https://official.example.gov/guide.pdf"
)


def make_source(**overrides):
    defaults = {
        "name": "wikipedia-en-medicine",
        "license": "cc-by-sa-4.0",
        "url": "https://example.org/wikipedia_en_medicine_maxi_2026-10.zim",
        "languages": ["en"],
        "tiers": [0, 1, 2, 3, 4],
        "fetch_method": "http",
        "expected_sha256": None,
        "redistributable": True,
    }
    defaults.update(overrides)
    return Source(**defaults)


def ok_transport(request):
    return httpx.Response(200, content=CONTENT)


def exploding_transport(request):
    raise AssertionError(f"network hit for cached fetch: {request.url}")


def test_fetch_downloads_and_hashes(tmp_path):
    source = make_source(expected_sha256=CONTENT_SHA256)
    result = fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))

    assert isinstance(result, FetchResult)
    assert result.path == tmp_path / source.name
    assert result.path.read_bytes() == CONTENT
    assert result.sha256 == CONTENT_SHA256
    assert result.bytes == len(CONTENT)
    assert result.from_cache is False
    assert not (tmp_path / f"{source.name}.part").exists()


def test_second_fetch_uses_cache(tmp_path):
    source = make_source(expected_sha256=CONTENT_SHA256)
    first = fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))
    assert first.from_cache is False

    second = fetch_source(
        source, tmp_path, transport=httpx.MockTransport(exploding_transport)
    )
    assert second.from_cache is True
    assert second.path == first.path
    assert second.sha256 == CONTENT_SHA256
    assert second.bytes == len(CONTENT)


def test_cached_file_with_stale_hash_raises(tmp_path):
    (tmp_path / "wikipedia-en-medicine").write_bytes(b"stale content")
    source = make_source(expected_sha256=CONTENT_SHA256)
    with pytest.raises(FetchError):
        fetch_source(
            source, tmp_path, transport=httpx.MockTransport(exploding_transport)
        )


def test_hash_mismatch_raises(tmp_path):
    source = make_source(expected_sha256="0" * 64)
    with pytest.raises(FetchError):
        fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))
    assert not (tmp_path / source.name).exists()
    assert not (tmp_path / f"{source.name}.part").exists()


def test_interrupted_download_resumes_or_restarts_cleanly(tmp_path):
    def flaky_transport(request):
        raise httpx.ConnectError("connection dropped", request=request)

    source = make_source(expected_sha256=CONTENT_SHA256)
    with pytest.raises(FetchError):
        fetch_source(source, tmp_path, transport=httpx.MockTransport(flaky_transport))
    assert not (tmp_path / source.name).exists()

    # A stale .part from a previous attempt must not corrupt the retry.
    (tmp_path / f"{source.name}.part").write_bytes(b"partial garbage")

    result = fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))
    assert result.path.read_bytes() == CONTENT
    assert result.sha256 == CONTENT_SHA256
    assert result.from_cache is False
    assert not (tmp_path / f"{source.name}.part").exists()


def test_fetch_result_records_served_url(tmp_path):
    source = make_source(expected_sha256=CONTENT_SHA256)
    result = fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))
    assert result.served_url == source.url


def test_candidate_walk_falls_through_to_mirror(tmp_path):
    def transport(request):
        if str(request.url) == OFFICIAL_URL:
            return httpx.Response(404, content=b"gone")
        return httpx.Response(200, content=CONTENT)

    source = make_source(
        url=OFFICIAL_URL,
        urls=[OFFICIAL_URL, MIRROR_URL],
        expected_sha256=CONTENT_SHA256,
    )
    result = fetch_source(source, tmp_path, transport=httpx.MockTransport(transport))
    assert result.served_url == MIRROR_URL
    assert result.from_cache is False
    assert result.path.read_bytes() == CONTENT
    assert not (tmp_path / f"{source.name}.part").exists()


def test_sniff_pdf_rejects_html_and_falls_through(tmp_path):
    def transport(request):
        if str(request.url) == OFFICIAL_URL:
            return httpx.Response(200, content=b"<html><body>error page</body></html>")
        return httpx.Response(200, content=PDF_CONTENT)

    source = make_source(url=OFFICIAL_URL, urls=[OFFICIAL_URL, MIRROR_URL])
    result = fetch_source(
        source,
        tmp_path,
        transport=httpx.MockTransport(transport),
        sniff="pdf",
    )
    assert result.served_url == MIRROR_URL
    assert result.path.read_bytes() == PDF_CONTENT


def test_all_candidates_fail_names_each(tmp_path):
    def transport(request):
        return httpx.Response(404, content=b"gone")

    source = make_source(url=OFFICIAL_URL, urls=[OFFICIAL_URL, MIRROR_URL])
    with pytest.raises(FetchError) as excinfo:
        fetch_source(source, tmp_path, transport=httpx.MockTransport(transport))
    message = str(excinfo.value)
    assert OFFICIAL_URL in message
    assert MIRROR_URL in message
    assert not (tmp_path / source.name).exists()
    assert not (tmp_path / f"{source.name}.part").exists()


def test_cached_fetch_reports_first_candidate_without_network(tmp_path):
    (tmp_path / "wikipedia-en-medicine").write_bytes(CONTENT)
    source = make_source(
        url=OFFICIAL_URL,
        urls=[OFFICIAL_URL, MIRROR_URL],
        expected_sha256=CONTENT_SHA256,
    )
    result = fetch_source(
        source, tmp_path, transport=httpx.MockTransport(exploding_transport)
    )
    assert result.from_cache is True
    # No provenance is persisted, so cache hits report the first candidate.
    assert result.served_url == OFFICIAL_URL


def test_unknown_sniff_kind_raises(tmp_path):
    source = make_source()
    with pytest.raises(ValueError, match="sniff"):
        fetch_source(
            source,
            tmp_path,
            transport=httpx.MockTransport(ok_transport),
            sniff="exe",
        )


# --- Per-file sha256 pins (manifest `sha256:` map, keyed by staged name) -----


def test_pin_match_passes_on_download(tmp_path):
    source = make_source(sha256={"wikipedia-en-medicine": CONTENT_SHA256})
    result = fetch_source(source, tmp_path, transport=httpx.MockTransport(ok_transport))
    assert result.sha256 == CONTENT_SHA256
    assert result.from_cache is False


def test_pin_mismatch_hard_fails_naming_file_and_candidate(tmp_path):
    def transport(request):
        if str(request.url) == OFFICIAL_URL:
            return httpx.Response(200, content=b"tampered bytes")
        raise AssertionError(f"pin mismatch must not fall through: {request.url}")

    source = make_source(
        url=OFFICIAL_URL,
        urls=[OFFICIAL_URL, MIRROR_URL],
        sha256={"wikipedia-en-medicine": CONTENT_SHA256},
    )
    with pytest.raises(FetchError) as excinfo:
        fetch_source(source, tmp_path, transport=httpx.MockTransport(transport))
    message = str(excinfo.value)
    assert "wikipedia-en-medicine" in message
    assert CONTENT_SHA256 in message  # expected
    assert hashlib.sha256(b"tampered bytes").hexdigest() in message  # got
    assert OFFICIAL_URL in message  # serving candidate
    assert not (tmp_path / source.name).exists()
    assert not (tmp_path / f"{source.name}.part").exists()


def test_cache_reuse_verifies_pin_without_network(tmp_path):
    (tmp_path / "wikipedia-en-medicine").write_bytes(CONTENT)
    pinned = make_source(sha256={"wikipedia-en-medicine": CONTENT_SHA256})
    result = fetch_source(
        pinned, tmp_path, transport=httpx.MockTransport(exploding_transport)
    )
    assert result.from_cache is True

    tampered = make_source(sha256={"wikipedia-en-medicine": "0" * 64})
    with pytest.raises(FetchError) as excinfo:
        fetch_source(
            tampered, tmp_path, transport=httpx.MockTransport(exploding_transport)
        )
    message = str(excinfo.value)
    assert "wikipedia-en-medicine" in message
    assert "0" * 64 in message
    assert CONTENT_SHA256 in message


def test_dead_zim_download_error_names_the_url(tmp_path):
    # A dated Kiwix filename that 404s (rotated off the mirror) must fail
    # with a FetchError naming the dead URL, so the operator can resolve
    # the current dated file from the OPDS catalog.
    zim_url = (
        "https://download.kiwix.org/zim/zimit/medcoe.army.mil_en_borden_2026-12c.zim"
    )
    source = make_source(
        name="medcoe.army.mil_en_borden_2026-12c.zim",
        url=zim_url,
        fetch_method="zim-download",
    )

    def transport(request):
        return httpx.Response(404, content=b"not found")

    with pytest.raises(FetchError) as excinfo:
        fetch_source(source, tmp_path, transport=httpx.MockTransport(transport))
    assert zim_url in str(excinfo.value)
    assert not (tmp_path / source.name).exists()
    assert not (tmp_path / f"{source.name}.part").exists()
