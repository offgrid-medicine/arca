"""Offline tests for the update-discovery client (wave 3, Task 6).

Fixtures in ``fixtures/updates/`` are hand-trimmed excerpts of the live
shapes recorded 2026-12-06 (ruling W3-R6): an Apache-style directory
index from ``https://download.kiwix.org/zim/wikipedia/`` and a
MirrorBrain ``.meta4`` metalink. No test touches the network.
"""

from pathlib import Path

import httpx
import pytest

from compendium.manifest import Source
from compendium.updates import (
    UpdateError,
    catalog_location,
    check_updates,
    main,
    parse_listing,
    parse_meta4,
    resolve_latest,
)

FIXTURES = Path(__file__).parent / "fixtures" / "updates"

WIKIPEDIA_URL = (
    "https://download.kiwix.org/zim/wikipedia/"
    "wikipedia_en_medicine_maxi_2026-10.zim"
)
LISTING_URL = "https://download.kiwix.org/zim/wikipedia/"
META4_URL = f"{LISTING_URL}wikipedia_en_medicine_maxi_2027-01.zim.meta4"
WIKEM_URL = (
    "https://archive.org/download/wikem_en_all_maxi_2020-06.zim/"
    "wikem_en_all_maxi_2020-06.zim"
)


def make_source(**overrides):
    fields = {
        "name": "wikipedia-en-medicine",
        "license": "cc-by-sa-4.0",
        "url": WIKIPEDIA_URL,
        "languages": ["en"],
        "tiers": [0, 1],
        "fetch_method": "zim-download",
        "expected_sha256": None,
        "redistributable": True,
        "payload": "zim",
        "update_policy": "track",
    }
    fields.update(overrides)
    return Source(**fields)


def make_wikem_source():
    return make_source(
        name="wikem",
        url=WIKEM_URL,
        update_policy="pinned",
    )


def fixture_bytes(name):
    return (FIXTURES / name).read_bytes()


def make_client(pages, calls=None):
    """MockTransport serving ``pages`` (url -> fixture bytes or status int)."""

    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        body = pages.get(str(request.url))
        if body is None:
            return httpx.Response(404)
        if isinstance(body, int):
            return httpx.Response(body)
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_catalog_location_parses_kiwix_url():
    location = catalog_location(make_source())
    assert location == (LISTING_URL, "wikipedia_en_medicine_maxi")


def test_catalog_location_none_for_archive_org():
    assert catalog_location(make_wikem_source()) is None


def test_parse_listing_extracts_dated_files():
    matches = parse_listing(fixture_bytes("listing_newer.html"), "wikipedia_en_medicine_maxi")
    assert matches == [
        ("wikipedia_en_medicine_maxi_2026-04.zim", "2026-04"),
        ("wikipedia_en_medicine_maxi_2026-10.zim", "2026-10"),
        ("wikipedia_en_medicine_maxi_2027-01.zim", "2027-01"),
    ]


def test_parse_meta4_extracts_sha256_and_size():
    sha256, size = parse_meta4(fixture_bytes("meta4_sample.xml"))
    assert sha256 == "9a1570f2f346aa18694ee520e0483f19b7447f69e0970e2f727c53ccf0dcc7d6"
    assert size == 1864210320


def test_parse_meta4_missing_hash_is_none():
    sha256, size = parse_meta4(fixture_bytes("meta4_no_sha256.xml"))
    assert sha256 is None
    assert size == 1864210320


def test_resolve_latest_picks_newest():
    client = make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: fixture_bytes("meta4_sample.xml"),
        }
    )
    entry = resolve_latest(client, make_source())
    assert entry is not None
    assert entry.collection == "wikipedia"
    assert entry.filename == "wikipedia_en_medicine_maxi_2027-01.zim"
    assert entry.url == f"{LISTING_URL}wikipedia_en_medicine_maxi_2027-01.zim"
    assert entry.date == "2027-01"
    assert entry.sha256 == (
        "9a1570f2f346aa18694ee520e0483f19b7447f69e0970e2f727c53ccf0dcc7d6"
    )
    assert entry.size == 1864210320


def test_check_updates_skips_pinned_sources(tmp_path):
    calls = []
    client = make_client({}, calls)
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "wikem_en_all_maxi_2020-06.zim").touch()
    # Even a pinned source whose URL IS on download.kiwix.org stays invisible.
    pinned_kiwix = make_source(name="pinned-kiwix", update_policy="pinned")
    updates = check_updates([make_wikem_source(), pinned_kiwix], zims_dir, client)
    assert updates == []
    assert calls == []


def test_check_updates_reports_only_strictly_newer(tmp_path):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "wikipedia_en_medicine_maxi_2026-10.zim").touch()

    same = make_client(
        {
            LISTING_URL: fixture_bytes("listing_no_newer.html"),
            f"{LISTING_URL}wikipedia_en_medicine_maxi_2026-10.zim.meta4": (
                fixture_bytes("meta4_sample.xml")
            ),
        }
    )
    assert check_updates([make_source()], zims_dir, same) == []

    newer = make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: fixture_bytes("meta4_sample.xml"),
        }
    )
    updates = check_updates([make_source()], zims_dir, newer)
    assert len(updates) == 1
    update = updates[0]
    assert update.source_name == "wikipedia-en-medicine"
    assert update.installed == "2026-10"
    assert update.available.date == "2027-01"


def test_check_updates_ignores_non_catalog_sources(tmp_path):
    calls = []
    client = make_client({}, calls)
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "wikem_en_all_maxi_2020-06.zim").touch()
    sources = [
        make_source(
            name="statpearls",
            url="https://www.statpearls.com/api/books",
            fetch_method="http",
            payload="api",
            update_policy="pinned",
        ),
        # zim-download + track but NOT on download.kiwix.org: no catalog
        # location, so it is skipped rather than crashing.
        make_source(name="ia-zim", url=WIKEM_URL, update_policy="track"),
    ]
    assert check_updates(sources, zims_dir, client) == []
    assert calls == []


def write_manifest(tmp_path, zims_dir):
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "sources:\n"
        "  - name: wikipedia-en-medicine\n"
        "    license: cc-by-sa-4.0\n"
        f"    url: {WIKIPEDIA_URL}\n"
        "    languages: [en]\n"
        "    tiers: [0, 1]\n"
        "    fetch_method: zim-download\n"
        "    redistributable: true\n"
    )
    licenses = tmp_path / "licenses.yaml"
    licenses.write_text(
        "cc-by-sa-4.0:\n"
        "  spdx_or_url: https://creativecommons.org/licenses/by-sa/4.0/\n"
        "  redistribution: true\n"
    )
    return [
        "check",
        "--manifest",
        str(manifest),
        "--licenses",
        str(licenses),
        "--zims-dir",
        str(zims_dir),
    ]


def test_main_check_reports_updates_and_exits_zero(tmp_path, monkeypatch, capsys):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "wikipedia_en_medicine_maxi_2026-10.zim").touch()
    argv = write_manifest(tmp_path, zims_dir)
    client = make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: fixture_bytes("meta4_sample.xml"),
        }
    )
    monkeypatch.setattr("compendium.updates._open_client", lambda: client)
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "wikipedia-en-medicine" in out
    assert "2026-10" in out
    assert "2027-01" in out


def test_main_check_failure_names_source(tmp_path, monkeypatch, capsys):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "wikipedia_en_medicine_maxi_2026-10.zim").touch()
    argv = write_manifest(tmp_path, zims_dir)
    client = make_client({LISTING_URL: 500})
    monkeypatch.setattr("compendium.updates._open_client", lambda: client)
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "wikipedia-en-medicine" in err


def test_resolve_latest_wraps_parse_failure_with_source_name():
    client = make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: b"not xml at all <",
        }
    )
    with pytest.raises(UpdateError, match="wikipedia-en-medicine"):
        resolve_latest(client, make_source())
