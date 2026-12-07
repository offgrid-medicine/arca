"""Offline tests for the update-discovery client (wave 3, Task 6) and the
``update apply`` path (wave 3, Task 7).

Fixtures in ``fixtures/updates/`` are hand-trimmed excerpts of the live
shapes recorded 2026-12-06 (ruling W3-R6): an Apache-style directory
index from ``https://download.kiwix.org/zim/wikipedia/`` and a
MirrorBrain ``.meta4`` metalink. No test touches the network.
"""

import base64
import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from compendium.manifest import Source
from compendium.pipeline import write_zims_json
from compendium.updates import (
    CatalogEntry,
    UpdateError,
    _update_kiwix_catalog,
    apply_updates,
    catalog_location,
    check_updates,
    load_state,
    main,
    parse_listing,
    parse_meta4,
    resolve_latest,
    verify_signature,
)

FIXTURES = Path(__file__).parent / "fixtures" / "updates"

WIKIPEDIA_URL = (
    "https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim"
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
    matches = parse_listing(
        fixture_bytes("listing_newer.html"), "wikipedia_en_medicine_maxi"
    )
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


def write_manifest(tmp_path, zims_dir, command="check", extra=()):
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
        command,
        "--manifest",
        str(manifest),
        "--licenses",
        str(licenses),
        "--zims-dir",
        str(zims_dir),
        *extra,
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


# --- Task 7: update apply ---

OLD_NAME = "wikipedia_en_medicine_maxi_2026-10.zim"
NEW_NAME = "wikipedia_en_medicine_maxi_2027-01.zim"
NEW_URL = f"{LISTING_URL}{NEW_NAME}"
NEW_BYTES = b"fake-zim-payload-" * 64
NEW_SHA256 = hashlib.sha256(NEW_BYTES).hexdigest()


def make_meta4(sha256, size):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<metalink xmlns="urn:ietf:params:xml:ns:metalink-4.0">\n'
        f'  <file name="{NEW_NAME}">\n'
        f"    <size>{size}</size>\n"
        f'    <hash type="sha-256">{sha256}</hash>\n'
        "  </file>\n"
        "</metalink>\n"
    ).encode()


def make_apply_client(calls=None, *, content=NEW_BYTES, sha256=None, size=None):
    """MockTransport serving the 2027-01 update end to end."""
    digest = sha256 if sha256 is not None else hashlib.sha256(content).hexdigest()
    return make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: make_meta4(digest, size if size is not None else len(content)),
            NEW_URL: content,
        },
        calls,
    )


def make_zims_dir(tmp_path):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / OLD_NAME).write_bytes(b"previous-zim-bytes")
    return zims_dir


def ok_smoke(calls=None):
    def smoke(zims_dir):
        if calls is not None:
            calls.append(zims_dir)

    return smoke


def noop_catalog(zims_dir, entry, superseded):
    """Injected catalog updater: tests never shell out to kiwix-manage."""


def test_apply_happy_path_swaps_and_updates_state(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    state_path = tmp_path / "updates-state.json"
    smoke_calls = []
    applied = apply_updates(
        [make_source()],
        zims_dir,
        state_path,
        make_apply_client(),
        budget_gb=64.0,
        smoke=ok_smoke(smoke_calls),
        catalog_updater=noop_catalog,
    )
    assert applied == [NEW_NAME]
    assert smoke_calls == [zims_dir]
    # Atomic swap: the new file is in place, the superseded one is gone,
    # and no .part file survives.
    assert (zims_dir / NEW_NAME).read_bytes() == NEW_BYTES
    assert not (zims_dir / OLD_NAME).exists()
    assert list(zims_dir.glob("*.part")) == []
    state = load_state(state_path)
    record = state["installed"]["wikipedia-en-medicine"]
    assert record["filename"] == NEW_NAME
    assert record["sha256"] == NEW_SHA256
    assert len(record["updated"]) == 10  # YYYY-MM-DD


def test_apply_checksum_mismatch_keeps_previous(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    state_path = tmp_path / "updates-state.json"
    client = make_apply_client(sha256="0" * 64)
    with pytest.raises(UpdateError, match="checksum"):
        apply_updates(
            [make_source()],
            zims_dir,
            state_path,
            client,
            budget_gb=64.0,
            smoke=ok_smoke(),
        )
    # The previous file is byte-identical, the .part is deleted, no state.
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert not (zims_dir / NEW_NAME).exists()
    assert list(zims_dir.glob("*.part")) == []
    assert not state_path.exists()


def test_apply_smoke_failure_rolls_back(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    state_path = tmp_path / "updates-state.json"

    def bad_smoke(zims_dir):
        raise RuntimeError("kiwix-serve did not come back")

    with pytest.raises(UpdateError, match="smoke"):
        apply_updates(
            [make_source()],
            zims_dir,
            state_path,
            make_apply_client(),
            budget_gb=64.0,
            smoke=bad_smoke,
            catalog_updater=noop_catalog,
        )
    # Rolled back: previous file serves again, new file removed, the
    # superseded file was never deleted, state untouched.
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert not (zims_dir / NEW_NAME).exists()
    assert not state_path.exists()


def test_apply_catalog_updater_runs_between_replace_and_smoke(tmp_path):
    # W3-R8: kiwix-serve serves from library.xml, so the catalog must be
    # regenerated AFTER the file swap and BEFORE the smoke restart.
    zims_dir = make_zims_dir(tmp_path)
    events = []

    def catalog_updater(zdir, entry, superseded):
        # The swap already happened; the superseded file is not yet deleted.
        assert (zdir / NEW_NAME).is_file()
        assert (zdir / OLD_NAME).is_file()
        events.append(("catalog", entry.filename, superseded))

    def smoke(zdir):
        events.append(("smoke",))

    apply_updates(
        [make_source()],
        zims_dir,
        tmp_path / "updates-state.json",
        make_apply_client(),
        budget_gb=64.0,
        smoke=smoke,
        catalog_updater=catalog_updater,
    )
    assert events == [("catalog", NEW_NAME, OLD_NAME), ("smoke",)]


def test_apply_catalog_failure_rolls_back(tmp_path):
    # W3-R8: a catalog-updater failure is treated exactly like a smoke
    # failure — previous file intact, state unchanged, UpdateError.
    zims_dir = make_zims_dir(tmp_path)
    state_path = tmp_path / "updates-state.json"

    def bad_catalog(zdir, entry, superseded):
        raise RuntimeError("kiwix-manage exited 1")

    with pytest.raises(UpdateError, match="smoke"):
        apply_updates(
            [make_source()],
            zims_dir,
            state_path,
            make_apply_client(),
            budget_gb=64.0,
            smoke=ok_smoke(),
            catalog_updater=bad_catalog,
        )
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert not (zims_dir / NEW_NAME).exists()
    assert not state_path.exists()


def test_default_catalog_updater_skips_without_kiwix_manage(
    tmp_path, monkeypatch, capsys
):
    # Dev machines have no kiwix-manage: the default catalog updater logs
    # and skips, never failing an apply (the smoke hook is the real gate).
    monkeypatch.setattr("compendium.updates.shutil.which", lambda name: None)
    entry = CatalogEntry(
        collection="wikipedia",
        filename=NEW_NAME,
        url=NEW_URL,
        sha256=NEW_SHA256,
        size=len(NEW_BYTES),
        date="2027-01",
    )
    _update_kiwix_catalog(tmp_path, entry, OLD_NAME)  # must not raise
    assert "kiwix-manage" in capsys.readouterr().err


# --- Final-review fix wave (appliance self-modifying path) ---


def test_write_zims_json_is_atomic(tmp_path, monkeypatch):
    # zims.json is the hub's single metadata source on a device with no
    # pipeline: a power cut mid-write must never leave a torn file, so
    # the write goes temp-file + fsync + os.replace (same shape as
    # save_state).
    replace_calls = []
    real_replace = os.replace

    def spy_replace(src, dst):
        replace_calls.append((Path(src), Path(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr("compendium.pipeline.os.replace", spy_replace)
    catalog = [
        {
            "name": "a_zim",
            "title": "A",
            "lang": "en",
            "tiers": [0],
            "source": "s",
            "license_name": "L",
        }
    ]
    path = write_zims_json(tmp_path, catalog)
    assert path == tmp_path / "zims.json"
    assert json.loads(path.read_text()) == catalog
    # Exactly one os.replace, from a sibling temp file to the final path;
    # no partial file survives at either name.
    assert replace_calls == [(tmp_path / "zims.json.tmp", path)]
    assert list(tmp_path.glob("*.tmp")) == []


def test_apply_corrupt_existing_zims_json_fails_before_state_change(tmp_path):
    # A torn zims.json (power cut during a previous write) must fail the
    # apply LOUDLY, naming the path, before any download or state change
    # — never silently rewritten with only the updated sources, which
    # would vanish every pipeline-built entry from the hub.
    zims_dir = make_zims_dir(tmp_path)
    (zims_dir / "zims.json").write_text("{ torn write")
    state_path = tmp_path / "updates-state.json"
    calls = []
    with pytest.raises(UpdateError, match="zims.json"):
        apply_updates(
            [make_source()],
            zims_dir,
            state_path,
            make_apply_client(calls),
            budget_gb=64.0,
            smoke=ok_smoke(),
            catalog_updater=noop_catalog,
        )
    assert calls == []  # failed before discovery/download
    assert not state_path.exists()
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert (zims_dir / "zims.json").read_text() == "{ torn write"


def test_apply_download_oserror_cleans_part_and_raises(tmp_path):
    # Disk-full is the dominant appliance failure mode on 40 GB disks: an
    # OSError mid-stream must surface as a plain UpdateError (naming the
    # likely cause), not a raw traceback — and the .part is cleaned up.
    zims_dir = make_zims_dir(tmp_path)

    def full_disk_stream():
        yield b"partial-zim-bytes"
        raise OSError(28, "No space left on device")

    def handler(request):
        url = str(request.url)
        if url == LISTING_URL:
            return httpx.Response(200, content=fixture_bytes("listing_newer.html"))
        if url == META4_URL:
            return httpx.Response(200, content=make_meta4(NEW_SHA256, len(NEW_BYTES)))
        if url == NEW_URL:
            return httpx.Response(200, content=full_disk_stream())
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(UpdateError, match="disk"):
        apply_updates(
            [make_source()],
            zims_dir,
            tmp_path / "updates-state.json",
            client,
            budget_gb=64.0,
            smoke=ok_smoke(),
            catalog_updater=noop_catalog,
        )
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert not (zims_dir / NEW_NAME).exists()
    assert list(zims_dir.glob("*.part")) == []


def test_apply_catalog_failure_restores_previous_library_xml(tmp_path):
    # Rollback covers the kiwix catalog too: a pre-apply library.xml must
    # come back byte-identical when the post-swap checks fail.
    zims_dir = make_zims_dir(tmp_path)
    library_path = tmp_path / "library.xml"  # zims_dir.parent
    library_path.write_bytes(b"<library>pre-apply</library>")

    def bad_catalog(zdir, entry, superseded):
        (zdir.parent / "library.xml").write_bytes(b"<library>torn</library>")
        raise RuntimeError("kiwix-manage exited 1")

    with pytest.raises(UpdateError, match="smoke"):
        apply_updates(
            [make_source()],
            zims_dir,
            tmp_path / "updates-state.json",
            make_apply_client(),
            budget_gb=64.0,
            smoke=ok_smoke(),
            catalog_updater=bad_catalog,
        )
    assert library_path.read_bytes() == b"<library>pre-apply</library>"
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert not (zims_dir / NEW_NAME).exists()


def test_apply_cleans_orphan_part_files(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    orphan = zims_dir / "wikipedia_en_medicine_maxi_2026-12.zim.part"
    orphan.write_bytes(b"crashed-download")
    # No newer file in the catalog: nothing to apply, but the orphan
    # from a crashed run is still cleaned up on entry.
    client = make_client(
        {
            LISTING_URL: fixture_bytes("listing_no_newer.html"),
            f"{LISTING_URL}{OLD_NAME}.meta4": fixture_bytes("meta4_sample.xml"),
        }
    )
    applied = apply_updates(
        [make_source()],
        zims_dir,
        tmp_path / "updates-state.json",
        client,
        budget_gb=64.0,
        smoke=ok_smoke(),
    )
    assert applied == []
    assert not orphan.exists()
    assert (zims_dir / OLD_NAME).is_file()


def test_apply_refuses_without_checksum(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    calls = []
    # The meta4 carries a size but NO sha256: displayable by `check`,
    # never applyable — refused before any download starts.
    client = make_client(
        {
            LISTING_URL: fixture_bytes("listing_newer.html"),
            META4_URL: fixture_bytes("meta4_no_sha256.xml"),
        },
        calls,
    )
    with pytest.raises(UpdateError, match="sha256"):
        apply_updates(
            [make_source()],
            zims_dir,
            tmp_path / "updates-state.json",
            client,
            budget_gb=64.0,
            smoke=ok_smoke(),
        )
    assert NEW_URL not in calls  # the ZIM itself was never requested
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert list(zims_dir.glob("*.part")) == []


def test_apply_respects_budget(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    calls = []
    with pytest.raises(UpdateError, match="budget"):
        apply_updates(
            [make_source()],
            zims_dir,
            tmp_path / "updates-state.json",
            make_apply_client(calls),
            budget_gb=0.000001,  # ~1 KB: the new ZIM alone blows the cap
            smoke=ok_smoke(),
        )
    assert NEW_URL not in calls  # refused before downloading
    assert (zims_dir / OLD_NAME).read_bytes() == b"previous-zim-bytes"
    assert list(zims_dir.glob("*.part")) == []


def test_state_corrupt_json_fails_loudly(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    state_path = tmp_path / "updates-state.json"
    state_path.write_text("{ not json")
    with pytest.raises(UpdateError, match="updates-state.json"):
        load_state(state_path)
    # apply fails loudly on the corrupt state BEFORE any fetch.
    calls = []
    with pytest.raises(UpdateError, match="updates-state.json"):
        apply_updates(
            [make_source()],
            zims_dir,
            state_path,
            make_apply_client(calls),
            budget_gb=64.0,
            smoke=ok_smoke(),
        )
    assert calls == []
    assert state_path.read_text() == "{ not json"  # never silently reset


def test_zims_json_regenerated_with_schema_v3_keys(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    # A catalog entry owned by another lane must survive regeneration.
    other = {
        "name": "statpearls_en_all_2026-12",
        "title": "StatPearls",
        "lang": "en",
        "tiers": [0, 1],
        "source": "statpearls",
        "license_name": "CC BY-NC-ND 4.0",
    }
    (zims_dir / "zims.json").write_text(json.dumps([other]))
    apply_updates(
        [make_source()],
        zims_dir,
        tmp_path / "updates-state.json",
        make_apply_client(),
        budget_gb=64.0,
        smoke=ok_smoke(),
        catalog_updater=noop_catalog,
    )
    catalog = json.loads((zims_dir / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["statpearls_en_all_2026-12"] == other
    entry = by_name["wikipedia_en_medicine_maxi_2027-01"]
    assert set(entry) == {
        "name",
        "title",
        "lang",
        "tiers",
        "source",
        "license_name",
        "type",
        "kind",
    }
    assert entry["lang"] == "en"
    assert entry["tiers"] == [0, 1]
    assert entry["source"] == "wikipedia-en-medicine"
    assert entry["license_name"]


def test_apply_regenerated_entry_carries_type_and_kind(tmp_path):
    # Hub-UX wave, Task 1 (cross-wave integration): an appliance
    # `update apply` regenerates the updated source's zims.json entry from
    # the manifest — it MUST carry the v3 keys (content_type as `type`,
    # kind "zim"), or every apply would strip them and silently degrade
    # the hub's library facets for the updated source.
    zims_dir = make_zims_dir(tmp_path)
    apply_updates(
        [make_source(content_type="encyclopedia")],
        zims_dir,
        tmp_path / "updates-state.json",
        make_apply_client(),
        budget_gb=64.0,
        smoke=ok_smoke(),
        catalog_updater=noop_catalog,
    )
    catalog = json.loads((zims_dir / "zims.json").read_text())
    entry = next(e for e in catalog if e["source"] == "wikipedia-en-medicine")
    assert entry["type"] == "encyclopedia"
    assert entry["kind"] == "zim"


def test_apply_zims_json_uses_license_display_name(tmp_path):
    zims_dir = make_zims_dir(tmp_path)
    licenses = {
        "cc-by-sa-4.0": {
            "spdx_or_url": "https://creativecommons.org/licenses/by-sa/4.0/",
            "name": "CC BY-SA 4.0",
            "redistribution": True,
        }
    }
    apply_updates(
        [make_source()],
        zims_dir,
        tmp_path / "updates-state.json",
        make_apply_client(),
        budget_gb=64.0,
        smoke=ok_smoke(),
        licenses=licenses,
        catalog_updater=noop_catalog,
    )
    catalog = json.loads((zims_dir / "zims.json").read_text())
    entry = next(e for e in catalog if e["source"] == "wikipedia-en-medicine")
    assert entry["license_name"] == "CC BY-SA 4.0"


def test_apply_zims_json_license_key_fallback_without_map(tmp_path):
    # No licenses map (the default): the entry still validates against
    # schema v3, with the license key as the display-name fallback.
    zims_dir = make_zims_dir(tmp_path)
    apply_updates(
        [make_source()],
        zims_dir,
        tmp_path / "updates-state.json",
        make_apply_client(),
        budget_gb=64.0,
        smoke=ok_smoke(),
        catalog_updater=noop_catalog,
    )
    catalog = json.loads((zims_dir / "zims.json").read_text())
    entry = next(e for e in catalog if e["source"] == "wikipedia-en-medicine")
    assert entry["license_name"] == "cc-by-sa-4.0"


def test_verify_signature_roundtrip_and_tamper(tmp_path):
    private_key = Ed25519PrivateKey.generate()
    pubkey_path = tmp_path / "updates.pubkey"
    pubkey_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    payload = tmp_path / "bundle-manifest.json"
    payload.write_bytes(b'{"artifacts": [{"path": "a.zim"}]}')
    sig_path = tmp_path / "bundle-manifest.json.sig"
    sig_path.write_bytes(base64.b64encode(private_key.sign(payload.read_bytes())))

    verify_signature(payload, sig_path, pubkey_path)  # roundtrip passes

    payload.write_bytes(b'{"artifacts": [{"path": "evil.zim"}]}')
    with pytest.raises(UpdateError, match="signature"):
        verify_signature(payload, sig_path, pubkey_path)


def test_if_online_offline_exits_zero(tmp_path, monkeypatch, capsys):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    argv = write_manifest(tmp_path, zims_dir, command="apply", extra=["--if-online"])
    monkeypatch.setattr("compendium.updates._probe_online", lambda: False)
    assert main(argv) == 0
    assert "offline, nothing to do" in capsys.readouterr().out
