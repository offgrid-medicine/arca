"""OCW lecture-video staging lane tests (wave 2, Task 6b, ruling W2-R11).

The media lane retrieves per-course lecture videos (Internet Archive
transport, MIT OpenCourseWare uploads only) into ``data/media/<course
slug>/`` — store now, serve later: it stages files and builds NO ZIM.
The fake IA metadata fixtures are built in-test (deterministic,
reviewable) mirroring the real item layout: per-lecture low-res
``*_300k.mp4`` MPEG4 derivatives, their ``.ia.mp4`` duplicates, SubRip
subtitles, thumbnails, and Ogg alternates.
"""

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from compendium.manifest import Source, load_manifest
from compendium.pipeline import StageError, _stage_media

REPO_ROOT = Path(__file__).resolve().parent.parent

MP4_1 = b"\x00\x00\x00\x18ftypmp42 lecture one low-res"
MP4_2 = b"\x00\x00\x00\x18ftypmp42 lecture two low-res"
SRT_1 = b"1\n00:00:01,000 --> 00:00:04,000\nWelcome to the course.\n"

ITEM_ID = "MITX.000F20"
COURSE_SLUG = "ocw-test-course"
SOURCE_NAME = f"{COURSE_SLUG}-videos"


def fake_metadata(
    files, licenseurl="https://creativecommons.org/licenses/by-nc-sa/4.0/"
):
    return {
        "metadata": {
            "identifier": ITEM_ID,
            "title": "MIT X.000 Test Course, Fall 2020",
            "creator": "MIT OpenCourseWare",
            "licenseurl": licenseurl,
            "collection": ["mit_ocw", "culturalandacademicfilms"],
        },
        "files": [
            {"name": name, "format": fmt, "size": str(len(content))}
            for name, fmt, content in files
        ],
    }


DEFAULT_FILES = [
    ("MITX_000F20_lec01_300k.mp4", "MPEG4", MP4_1),
    ("MITX_000F20_lec01_300k.ia.mp4", "h.264 IA", MP4_1),  # IA duplicate
    ("MITX_000F20_lec01_300k.srt", "SubRip", SRT_1),
    ("MITX_000F20_lec02_300k.mp4", "MPEG4", MP4_2),
    ("MITX_000F20_lec02_300k.ogv", "Ogg Video", b"ogg alternate"),
    ("MITX_000F20_lec01_300k.thumb.jpg", "Thumbnail", b"jpeg"),
]


def make_source(**overrides):
    fields = {
        "name": SOURCE_NAME,
        "title": "MIT OCW: Test Course — lecture videos",
        "license": "cc-by-nc-sa-4.0",
        "url": f"https://archive.org/details/{ITEM_ID}",
        "languages": ["en"],
        "tiers": [2, 3],
        "fetch_method": "http",
        "expected_sha256": None,
        "redistributable": True,
        "payload": "video",
        "license_note": "vetted fixture",
    }
    fields.update(overrides)
    return Source(**fields)


def make_transport(metadata, downloads=None):
    """Mock IA: metadata API + per-file download endpoints."""
    downloads = downloads or {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/metadata/"):
            return httpx.Response(200, content=json.dumps(metadata).encode())
        if path.startswith(f"/download/{ITEM_ID}/"):
            name = path.rsplit("/", 1)[-1]
            if name in downloads:
                return httpx.Response(200, content=downloads[name])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def default_transport():
    return make_transport(
        fake_metadata(DEFAULT_FILES),
        {
            "MITX_000F20_lec01_300k.mp4": MP4_1,
            "MITX_000F20_lec02_300k.mp4": MP4_2,
            "MITX_000F20_lec01_300k.srt": SRT_1,
        },
    )


def exploding_transport(request):
    raise AssertionError(f"unexpected network hit: {request.url}")


# --- variant selection -------------------------------------------------------


def test_index_selects_low_res_mp4_and_subtitles_only():
    from compendium.media import fetch_video_index

    files = fetch_video_index(make_source(), transport=default_transport())

    # The low-res MPEG4 derivative and its subtitles are staged; the
    # .ia.mp4 duplicates, Ogg alternates, and thumbnails are not.
    assert [f.name for f in files] == [
        "MITX_000F20_lec01_300k.mp4",
        "MITX_000F20_lec01_300k.srt",
        "MITX_000F20_lec02_300k.mp4",
    ]
    assert [f.size for f in files] == [len(MP4_1), len(SRT_1), len(MP4_2)]
    assert files[0].url == (
        f"https://archive.org/download/{ITEM_ID}/MITX_000F20_lec01_300k.mp4"
    )


def test_index_rejects_item_without_cc_by_nc_sa_license():
    from compendium.media import LicenseExcluded, fetch_video_index

    transport = make_transport(
        fake_metadata(
            DEFAULT_FILES, licenseurl="https://creativecommons.org/licenses/by/4.0/"
        )
    )
    with pytest.raises(LicenseExcluded, match="CC BY-NC-SA"):
        fetch_video_index(make_source(), transport=transport)


def test_index_accepts_cc_by_nc_sa_3_0_mit_upload():
    # Older official MIT OCW uploads carry the 3.0 deed (mit_ocw
    # collection, ocw-prod@mit.edu uploader) — accepted per W2-R11.
    from compendium.media import fetch_video_index

    transport = make_transport(
        fake_metadata(
            DEFAULT_FILES,
            licenseurl="http://creativecommons.org/licenses/by-nc-sa/3.0/",
        )
    )
    files = fetch_video_index(make_source(), transport=transport)
    assert files


def test_index_with_no_video_files_fails_loudly():
    from compendium.media import MediaError, fetch_video_index

    transport = make_transport(
        fake_metadata([("MITX_000F20_lec01_300k.thumb.jpg", "Thumbnail", b"jpeg")])
    )
    with pytest.raises(MediaError, match="no video files"):
        fetch_video_index(make_source(), transport=transport)


@pytest.mark.parametrize(
    "bad_name",
    [
        "../evil.mp4",  # traversal: escapes the staging directory
        "..",
        "/abs/evil.mp4",  # absolute path
        "dir/evil.mp4",  # directory components
        "a\\evil.mp4",  # backslash separator (Windows traversal)
        "..\\evil.mp4",
    ],
)
def test_index_rejects_file_names_that_are_not_plain_basenames(bad_name):
    # IA file names flow into filesystem paths under data/media/<slug>/.
    # A name that is not a plain basename would let a hostile or malformed
    # item write outside the course directory — reject it loudly, naming
    # the offending entry.
    from compendium.media import MediaError, fetch_video_index

    transport = make_transport(
        fake_metadata([(bad_name, "MPEG4", MP4_1), *DEFAULT_FILES])
    )
    with pytest.raises(MediaError, match="plain basename") as excinfo:
        fetch_video_index(make_source(), transport=transport)
    # The error names the offending entry.
    assert repr(bad_name) in str(excinfo.value)


def test_index_ignores_directory_entries_in_unselected_formats():
    # IA auto-generates thumbnail derivatives under a .thumbs/ directory
    # (format "Thumbnail"). They carry directory parts but are never
    # staged, so the plain-basename path-safety check must not fire on
    # them — only on entries in the selected formats.
    from compendium.media import fetch_video_index

    transport = make_transport(
        fake_metadata(
            [
                ("MITX.thumbs/MITX_lec01_300k_000001.jpg", "Thumbnail", b"jpeg"),
                *DEFAULT_FILES,
            ]
        )
    )
    files = fetch_video_index(make_source(), transport=transport)
    expected = sorted(
        name
        for name, _, _ in DEFAULT_FILES
        if name.lower().endswith((".mp4", ".srt")) and not name.endswith(".ia.mp4")
    )
    assert [f.name for f in files] == expected


def test_index_accepts_plain_basename_names_with_spaces_and_dots():
    from compendium.media import fetch_video_index

    transport = make_transport(
        fake_metadata(
            [
                ("MITX 7.016 lec 01 (300k).mp4", "MPEG4", MP4_1),
                ("MITX 7.016 lec 01 (300k).srt", "SubRip", SRT_1),
            ]
        )
    )
    files = fetch_video_index(make_source(), transport=transport)
    assert [f.name for f in files] == [
        "MITX 7.016 lec 01 (300k).mp4",
        "MITX 7.016 lec 01 (300k).srt",
    ]


# --- course slug --------------------------------------------------------------


def test_course_slug_strips_the_videos_suffix():
    from compendium.media import course_slug

    assert course_slug(make_source()) == COURSE_SLUG


def test_video_source_names_must_carry_the_suffix():
    from compendium.media import MediaError, course_slug

    with pytest.raises(MediaError, match="-videos"):
        course_slug(make_source(name="ocw-test-course"))


# --- staging: pins, cache, provenance -----------------------------------------


def test_staging_respects_pins_and_cache(tmp_path):
    from compendium.media import fetch_video_index, stage_course_videos

    source = make_source(
        sha256={
            "MITX_000F20_lec01_300k.mp4": hashlib.sha256(MP4_1).hexdigest(),
            "MITX_000F20_lec01_300k.srt": hashlib.sha256(SRT_1).hexdigest(),
            "MITX_000F20_lec02_300k.mp4": hashlib.sha256(MP4_2).hexdigest(),
        }
    )
    dest = tmp_path / "media" / COURSE_SLUG
    files = fetch_video_index(source, transport=default_transport())

    results = stage_course_videos(source, files, dest, transport=default_transport())

    assert [r.path.name for r in results] == [f.name for f in files]
    assert (dest / "MITX_000F20_lec01_300k.mp4").read_bytes() == MP4_1
    assert all(not r.from_cache for r in results)
    assert results[0].served_url.endswith("MITX_000F20_lec01_300k.mp4")

    # Cache reuse: pins are re-verified against the staged files and no
    # network is touched.
    cached = stage_course_videos(source, files, dest, transport=exploding_transport)
    assert all(r.from_cache for r in cached)


def test_staging_fails_on_pin_mismatch(tmp_path):
    from compendium.fetch import FetchError
    from compendium.media import fetch_video_index, stage_course_videos

    source = make_source(sha256={"MITX_000F20_lec01_300k.mp4": "0" * 64})
    files = fetch_video_index(make_source(), transport=default_transport())

    with pytest.raises(FetchError, match="pin mismatch"):
        stage_course_videos(
            source,
            files,
            tmp_path / "media" / COURSE_SLUG,
            transport=default_transport(),
        )


# --- the pipeline media stage --------------------------------------------------


def run_stage(sources, tmp_path, transport, **kwargs):
    return _stage_media(
        sources,
        media_root=tmp_path / "media",
        transport=transport,
        **kwargs,
    )


def test_media_stage_stages_files_and_builds_no_zim(tmp_path, monkeypatch, capsys):
    import compendium.zim

    def explode(*args, **kwargs):
        raise AssertionError("media stage reached a ZIM builder")

    monkeypatch.setattr(compendium.zim, "build_pdf_zim", explode)
    monkeypatch.setattr(compendium.zim, "build_html_zim", explode)

    records = run_stage([make_source()], tmp_path, default_transport())

    (record,) = records
    assert record["status"] == "staged"
    assert record["source"] == SOURCE_NAME
    assert record["slug"] == COURSE_SLUG
    assert record["bytes"] == len(MP4_1) + len(SRT_1) + len(MP4_2)
    assert [r.path.name for r in record["files"]] == [
        "MITX_000F20_lec01_300k.mp4",
        "MITX_000F20_lec01_300k.srt",
        "MITX_000F20_lec02_300k.mp4",
    ]
    staged = tmp_path / "media" / COURSE_SLUG
    assert (staged / "MITX_000F20_lec01_300k.mp4").read_bytes() == MP4_1
    # Nothing ZIM-shaped is produced anywhere under the media root.
    assert not list((tmp_path / "media").rglob("*.zim"))
    out = capsys.readouterr().out
    assert "pin" in out or "UNPINNED" in out


def test_media_stage_never_calls_zims_stage_helpers(tmp_path, monkeypatch):
    # The no-ZIM invariant at the pipeline boundary: even with zimscraperlib
    # absent entirely, the media stage must run clean.
    import sys

    monkeypatch.setitem(sys.modules, "zimscraperlib", None)
    records = run_stage([make_source()], tmp_path, default_transport())
    assert records[0]["status"] == "staged"


def test_budget_cap_defers_courses_loudly(tmp_path, capsys):
    small = make_source()
    big_total = len(MP4_1) + len(SRT_1) + len(MP4_2)
    records = run_stage(
        [small], tmp_path, default_transport(), budget_bytes=big_total - 1
    )

    (record,) = records
    assert record["status"] == "deferred"
    assert record["files"] == []
    assert not (
        tmp_path / "media" / COURSE_SLUG / "MITX_000F20_lec01_300k.mp4"
    ).exists()
    out = capsys.readouterr().out
    assert "DEFERRED" in out and "budget" in out


def test_budget_cap_fetches_in_priority_order(tmp_path):
    # Two courses, budget for one: the first in manifest (priority) order
    # is staged, the second deferred.
    first = make_source()
    second = make_source(name="ocw-second-course-videos")
    course_bytes = len(MP4_1) + len(SRT_1) + len(MP4_2)
    records = run_stage(
        [first, second], tmp_path, default_transport(), budget_bytes=course_bytes
    )

    assert [r["status"] for r in records] == ["staged", "deferred"]
    assert (tmp_path / "media" / COURSE_SLUG / "MITX_000F20_lec01_300k.mp4").is_file()


def test_license_exclusion_is_skipped_with_log_line(tmp_path, capsys):
    transport = make_transport(
        fake_metadata(
            DEFAULT_FILES, licenseurl="https://creativecommons.org/licenses/by/4.0/"
        )
    )
    records = run_stage([make_source()], tmp_path, transport)

    (record,) = records
    assert record["status"] == "excluded"
    assert record["files"] == []
    assert "license" in capsys.readouterr().out.lower()


def test_skip_fetch_verifies_pinned_files_offline(tmp_path):
    pins = {
        "MITX_000F20_lec01_300k.mp4": hashlib.sha256(MP4_1).hexdigest(),
        "MITX_000F20_lec01_300k.srt": hashlib.sha256(SRT_1).hexdigest(),
        "MITX_000F20_lec02_300k.mp4": hashlib.sha256(MP4_2).hexdigest(),
    }
    staged = tmp_path / "media" / COURSE_SLUG
    staged.mkdir(parents=True)
    (staged / "MITX_000F20_lec01_300k.mp4").write_bytes(MP4_1)
    (staged / "MITX_000F20_lec01_300k.srt").write_bytes(SRT_1)
    (staged / "MITX_000F20_lec02_300k.mp4").write_bytes(MP4_2)

    records = run_stage(
        [make_source(sha256=pins)],
        tmp_path,
        exploding_transport,
        skip_fetch=True,
    )
    assert records[0]["status"] == "staged"
    assert all(r.from_cache for r in records[0]["files"])


def test_skip_fetch_with_missing_staged_file_fails(tmp_path):
    pins = {"MITX_000F20_lec01_300k.mp4": hashlib.sha256(MP4_1).hexdigest()}
    with pytest.raises(StageError, match="skip-fetch"):
        run_stage(
            [make_source(sha256=pins)],
            tmp_path,
            exploding_transport,
            skip_fetch=True,
        )


def test_skip_fetch_with_no_pins_fails(tmp_path):
    # Nothing staged yet and no network: the stage cannot know the file
    # list, so it fails loudly instead of silently staging nothing.
    with pytest.raises(StageError, match="skip-fetch"):
        run_stage([make_source()], tmp_path, exploding_transport, skip_fetch=True)


# --- manifest schema ------------------------------------------------------------


def test_payload_video_requires_http_fetch_method(tmp_path):
    from compendium.manifest import ManifestError

    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        """\
sources:
  - name: bad-video
    payload: video
    license: cc-by-nc-sa-4.0
    url: https://archive.org/details/MIT7.016F18
    languages: [en]
    tiers: [2]
    fetch_method: zim-download
    expected_sha256: null
    redistributable: true
"""
    )
    with pytest.raises(ManifestError, match="payload: video"):
        load_manifest(manifest, REPO_ROOT / "licenses.yaml")


# --- repo manifest entries -------------------------------------------------------

EXPECTED_VIDEO_SOURCES = {
    "ocw-intro-biology-videos": ("ocw-intro-biology", "MIT7.016F18"),
    "ocw-health-info-systems-videos": ("ocw-health-info-systems", "MITHST.S14S12"),
    "ocw-biochemistry-videos": ("ocw-biochemistry", "MIT7.05S20"),
}


def _load_repo_sources():
    return {
        source.name: source
        for source in load_manifest(
            REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml"
        )
    }


def test_repo_manifest_has_the_vetted_video_sources():
    by_name = _load_repo_sources()
    for name, (course, item_id) in EXPECTED_VIDEO_SOURCES.items():
        source = by_name[name]
        assert source.payload == "video", name
        assert source.fetch_method == "http", name
        assert source.license in ("cc-by-nc-sa-4.0", "cc-by-nc-sa-3.0"), name
        assert source.redistributable is True, name
        assert not source.placeholder, name
        assert source.url == f"https://archive.org/details/{item_id}", name
        assert source.languages == ["en"], name
        # Every video source maps to a real vetted OCW course entry.
        assert by_name[course].payload == "ocw-zip", name


def test_video_license_notes_record_ia_evidence():
    by_name = _load_repo_sources()
    for name in EXPECTED_VIDEO_SOURCES:
        note = by_name[name].license_note or ""
        assert "CC BY-NC-SA" in note, name
        assert "archive.org" in note, name
        # The official-channel evidence (mit_ocw collection / MIT uploader).
        assert "mit_ocw" in note, name
        # The derivative policy (low-res 300k mp4) is documented.
        assert "300k" in note, name


def test_repo_manifest_priority_order():
    # Budget priority (W2-R11): among courses with video, intro-biology
    # first, then the remaining courses in school-relevance order.
    by_name = _load_repo_sources()
    order = [name for name in by_name if name in EXPECTED_VIDEO_SOURCES]
    assert order == [
        "ocw-intro-biology-videos",
        "ocw-health-info-systems-videos",
        "ocw-biochemistry-videos",
    ]


def test_repo_video_sources_are_sha256_pinned():
    by_name = _load_repo_sources()
    for name in EXPECTED_VIDEO_SOURCES:
        pins = by_name[name].sha256 or {}
        assert pins, f"{name}: no sha256 pins (backfill from the live fetch)"
        for filename, digest in pins.items():
            assert filename.endswith((".mp4", ".srt")), f"{name}: {filename}"
            assert len(digest) == 64, f"{name}: {filename}"
