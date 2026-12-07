"""MIT OCW course-zip lane tests (wave 2, Task 5).

``extract_course_pdfs`` unpacks a course zip's PDFs for the PDF ZIM lane.
Review Focus 4 (binding): extraction rejects absolute/``..`` zip entries,
keeps only ``*.pdf``, and enforces a per-course byte cap. The fixture zips
are built in-test with :mod:`zipfile` (deterministic, reviewable) mirroring
the real OCW layout: PDFs under ``static_resources/`` with 32-hex
content-hash filename prefixes.
"""

import zipfile
from pathlib import Path

import pytest

from compendium.manifest import load_manifest
from compendium.ocw import (
    OcwError,
    assign_staged_names,
    extract_course_files,
    extract_course_pdfs,
)
from compendium.sources import stage_pdf_source

REPO_ROOT = Path(__file__).resolve().parent.parent

PDF_A = b"%PDF-1.7\nlecture one\n%%EOF\n"
PDF_B = b"%PDF-1.7\nlecture two\n%%EOF\n"
PDF_C = b"%PDF-1.7\nproblem set\n%%EOF\n"
MP4 = b"\x00\x00\x00\x18ftypmp42 fake video payload"
HASH = "0a6e1af21c6654caac02ec9d98edc667"  # real OCW content-hash shape

OCW_SOURCES = {
    "ocw-intro-biology": "7.016-fall-2018.zip",
    "ocw-pharmacology": "hst.151-spring-2005.zip",
    "ocw-quantitative-physiology": "hst.542j-spring-2004.zip",
    "ocw-global-medicine": "hst.934j-spring-2010.zip",
    "ocw-pathology": "hst.035-spring-2003.zip",
    "ocw-neuroscience": "hst.131-fall-2005.zip",
    "ocw-health-info-systems": "hst.s14-spring-2012.zip",
    "ocw-biochemistry": "7.05-spring-2020.zip",
    # Content tranche 1, Task 4: the emerging-illness immunology depth course.
    "ocw-immunology": "hst.176-fall-2005.zip",
}


def make_course_zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def exploding_transport(request):
    raise AssertionError(f"unexpected network hit: {request.url}")


def test_extracts_only_pdfs_and_rejects_unsafe_entries(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {
            f"static_resources/{HASH}_lec1.pdf": PDF_A,
            "static_resources/lec2.pdf": PDF_B,
            "static_resources/lec1.mp4": MP4,
            "static_resources/notes.txt": b"plain text",
            "static_resources/": b"",
            "../evil.pdf": PDF_C,
            "/abs.pdf": PDF_C,
            "static_resources/../../escape.pdf": PDF_C,
        },
    )

    pdfs = extract_course_pdfs(zip_path, tmp_path / "out")

    # Only the two safe PDFs are staged, flattened into the dest dir with
    # the OCW content-hash prefix stripped from the filename.
    assert [p.name for p in pdfs] == ["lec1.pdf", "lec2.pdf"]
    assert (tmp_path / "out" / "lec1.pdf").read_bytes() == PDF_A
    assert (tmp_path / "out" / "lec2.pdf").read_bytes() == PDF_B
    # Nothing escaped the dest dir and nothing unsafe landed anywhere.
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "lec1.pdf",
        "lec2.pdf",
    ]
    assert not (tmp_path / "evil.pdf").exists()
    assert not (tmp_path / "escape.pdf").exists()


def test_colliding_same_basename_files_all_keep_hash_prefixed_names(tmp_path):
    # CQ-R5: when two distinct files strip to the same basename, ALL
    # colliding files keep their full hash-prefixed names. The rule is
    # order-independent so the extractor and the structure parser agree
    # no matter which order they walk the zip in.
    other_hash = "ffffffffffffffffffffffffffffffff"
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {
            f"static_resources/{HASH}_quiz.pdf": PDF_A,
            f"static_resources/{other_hash}_quiz.pdf": PDF_B,
        },
    )

    pdfs = extract_course_pdfs(zip_path, tmp_path / "out")

    assert [p.name for p in pdfs] == [f"{HASH}_quiz.pdf", f"{other_hash}_quiz.pdf"]
    assert (tmp_path / "out" / f"{HASH}_quiz.pdf").read_bytes() == PDF_A
    assert (tmp_path / "out" / f"{other_hash}_quiz.pdf").read_bytes() == PDF_B


OTHER_HASH = "ffffffffffffffffffffffffffffffff"


def test_assign_staged_names_strips_unless_distinct_files_collide():
    names = [
        f"{HASH}_midterm.pdf",
        f"{OTHER_HASH}_midterm.pdf",  # distinct file, same stripped name
        f"{HASH}_lec1.pdf",
        f"{HASH}_notes.webvtt",
        "notes.webvtt",  # unprefixed file colliding with a prefixed one
    ]

    staged = assign_staged_names(names)

    assert staged == {
        f"{HASH}_midterm.pdf": f"{HASH}_midterm.pdf",
        f"{OTHER_HASH}_midterm.pdf": f"{OTHER_HASH}_midterm.pdf",
        f"{HASH}_lec1.pdf": "lec1.pdf",  # no collision: prefix strips
        f"{HASH}_notes.webvtt": f"{HASH}_notes.webvtt",
        "notes.webvtt": "notes.webvtt",
    }
    # Order-independent (CQ-R5): extractor walks zip infolist order, the
    # parser walks a sorted name set — both must get the same mapping.
    assert assign_staged_names(list(reversed(names))) == staged


def test_per_course_cap_is_enforced(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"static_resources/a.pdf": PDF_A, "static_resources/b.pdf": PDF_B},
    )

    with pytest.raises(OcwError, match="cap"):
        extract_course_pdfs(
            zip_path, tmp_path / "out", cap_bytes=len(PDF_A) + len(PDF_B) - 1
        )


def test_zip_without_pdfs_fails_loudly(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip", {"static_resources/lec1.mp4": MP4}
    )

    with pytest.raises(OcwError, match="no PDF"):
        extract_course_pdfs(zip_path, tmp_path / "out")


VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello.\n"
TXT = b"Plain text transcript.\n"


def test_extract_course_files_keeps_pdfs_transcripts_and_text(tmp_path):
    # The structured lane stages everything build_structured_zim may need:
    # PDFs, WebVTT/VTT transcripts, and .txt pages — with the same guards
    # and the same 32-hex prefix stripping as the PDF-only extractor.
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {
            f"static_resources/{HASH}_lec1.pdf": PDF_A,
            f"static_resources/{HASH}_lec1.vtt": VTT,
            "static_resources/lec2.webvtt": VTT,
            "static_resources/notes.txt": TXT,
            "static_resources/lec1.mp4": MP4,
            "static_resources/site.css": b"body { margin: 0; }",
            "../evil.pdf": PDF_C,
            "static_resources/../../escape.txt": TXT,
        },
    )

    files = extract_course_files(zip_path, tmp_path / "out")

    assert [p.name for p in files] == [
        "lec1.pdf",
        "lec1.vtt",
        "lec2.webvtt",
        "notes.txt",
    ]
    assert (tmp_path / "out" / "lec1.vtt").read_bytes() == VTT
    assert (tmp_path / "out" / "notes.txt").read_bytes() == TXT
    # Nothing escaped the dest dir and nothing unsafe landed anywhere.
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "lec1.pdf",
        "lec1.vtt",
        "lec2.webvtt",
        "notes.txt",
    ]
    assert not (tmp_path / "evil.pdf").exists()
    assert not (tmp_path / "escape.txt").exists()


def test_extract_course_files_enforces_the_cap(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"static_resources/a.pdf": PDF_A, "static_resources/b.webvtt": VTT},
    )

    with pytest.raises(OcwError, match="cap"):
        extract_course_files(
            zip_path, tmp_path / "out", cap_bytes=len(PDF_A) + len(VTT) - 1
        )


def _load_repo_sources():
    return {
        source.name: source
        for source in load_manifest(
            REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml"
        )
    }


def test_repo_manifest_has_the_vetted_ocw_courses():
    by_name = _load_repo_sources()
    for name, zip_name in OCW_SOURCES.items():
        source = by_name[name]
        assert source.payload == "ocw-zip", name
        assert source.fetch_method == "http", name
        assert source.license == "cc-by-nc-sa-4.0", name
        assert source.redistributable is True, name
        assert not source.placeholder, name
        assert source.url.startswith("https://ocw.mit.edu/courses/"), name
        assert source.url.endswith(f"/{zip_name}"), name
        assert source.languages == ["en"], name
        assert source.tiers, name


def test_ocw_license_notes_record_terms_credits_and_video_policy():
    by_name = _load_repo_sources()
    for name in OCW_SOURCES:
        note = by_name[name].license_note or ""
        assert "CC BY-NC-SA 4.0" in note, name
        assert "copy and redistribute the material in any medium or format" in note, (
            name
        )
        assert "based on the use, not the user" in note, name
        assert "https://ocw.mit.edu/pages/privacy-and-terms-of-use/" in note, name
        # Per-course audit trail (controller ruling W2-R7): the course
        # page's citation/credits block was checked and the finding recorded.
        assert "citation" in note.lower(), name
        # Videos are never in OCW zips (upstream policy) — noted per course.
        assert "video" in note.lower(), name


def test_ocw_zips_are_sha256_pinned():
    by_name = _load_repo_sources()
    for name, zip_name in OCW_SOURCES.items():
        pins = by_name[name].sha256 or {}
        assert zip_name in pins, f"{name}: no sha256 pin for {zip_name}"


def test_ocw_sources_stage_nothing_via_pdf_staging(tmp_path):
    # payload: ocw-zip sources are consumed by the OCW zip lane, never by
    # the pdf staging path — stage_pdf_source must return nothing for them.
    by_name = _load_repo_sources()
    for name in OCW_SOURCES:
        assert (
            stage_pdf_source(
                by_name[name], tmp_path / name, transport=exploding_transport
            )
            == []
        )
        assert not (tmp_path / name).exists()


def test_openlearn_placeholder_records_blocked_transport():
    source = _load_repo_sources()["openlearn-health"]
    assert source.placeholder is True
    note = source.license_note or ""
    assert "CC BY-NC-SA 4.0" in note  # license vetted SHIP
    assert "Cloudflare" in note  # transport blocked
    assert "manual" in note.lower()  # manual-download workaround noted
