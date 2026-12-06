import hashlib

import httpx
import pytest

from compendium.fetch import FetchError, FetchResult, fetch_source
from compendium.manifest import Source

CONTENT = b"the quick brown fox jumps over the lazy dog" * 1000
CONTENT_SHA256 = hashlib.sha256(CONTENT).hexdigest()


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
