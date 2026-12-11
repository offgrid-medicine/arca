"""FEMA Independent Study course-zip lane tests (content tranche 1, Task 1).

``extract_course_pdfs`` unpacks a FEMA/NDEMU complete-course zip's PDFs for
the PDF ZIM lane. The guards mirror the OCW lane (Review Focus 4, binding):
absolute and ``..`` zip entries are rejected (never written), the extracted
total is capped, and a zip with no PDFs fails loudly. FEMA names carry no
content-hash prefix (unlike OCW's ``static_resources/`` files), so names are
preserved verbatim; the real complete-course zips nest their PDFs one level
deep in per-unit folders (``03 SM/IS0100c_SM.pdf``), so entries flatten to
their basename. The fixture zips are built in-test with :mod:`zipfile`
(deterministic, reviewable).
"""

import re
import zipfile
from pathlib import Path

import pytest

from compendium.fema import FemaError, extract_course_pdfs
from compendium.manifest import load_manifest
from compendium.sources import stage_pdf_source

REPO_ROOT = Path(__file__).resolve().parent.parent

PDF_A = b"%PDF-1.7\nstudent manual\n%%EOF\n"
PDF_B = b"%PDF-1.7\nhandout one\n%%EOF\n"
PDF_C = b"%PDF-1.7\ninstructor guide\n%%EOF\n"
DOCX = b"PK\x03\x04 fake word payload"

# The vetted course set: the brief's confirmed floor plus the two curated
# additions with live-confirmed complete-course zips (content tranche 1,
# Task 1 curation probe, 2026-12-07). IS-200c ES is seen on the live
# materials page without the dot (IS0200c_curso-completo.zip).
FEMA_SOURCES = {
    "fema-is-100c-en": "IS-0100c_complete-course.zip",
    "fema-is-100c-es": "IS-0100c_curso-completo.zip",
    "fema-is-200c-en": "IS-200c-complete-course.zip",
    "fema-is-200c-es": "IS0200c_curso-completo.zip",
    "fema-is-700b-en": "IS-700b_Complete.zip",
    "fema-is-907-en": "IS-907-Complete.zip",
    "fema-is-240b-en": "IS-0240_Complete.zip",
    "fema-is-242b-en": "IS-242.b_Complete.zip",
    # Tranche 2, Task 2 (probe 2026-12-10): the catalog extras whose live
    # materials pages list a complete-course-style zip. IS-75's upstream
    # filename carries spaces, percent-encoded in the pinned URL.
    "fema-is-703b-en": "IS-703b_Complete.zip",
    "fema-is-75-en": "All%20Files%20Zipped.zip",
}


def make_course_zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def exploding_transport(request):
    raise AssertionError(f"unexpected network hit: {request.url}")


def test_extracts_pdfs_from_nested_course_zip(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {
            "03 SM/IS0100c_SM.pdf": PDF_A,
            "06 Handouts/ICS_for_Schools.pdf": PDF_B,
            "01 Course Introduction/welcome.mp4": b"\x00\x00\x00\x18ftypmp42",
            "03 SM/lesson_plan.docx": DOCX,
            "05 Visuals/": b"",
        },
    )

    pdfs = extract_course_pdfs(zip_path, tmp_path / "out")

    # PDFs flatten into the dest dir under their own (unprefixed) names;
    # everything else is dropped.
    assert [p.name for p in pdfs] == ["ICS_for_Schools.pdf", "IS0100c_SM.pdf"]
    assert (tmp_path / "out" / "IS0100c_SM.pdf").read_bytes() == PDF_A
    assert (tmp_path / "out" / "ICS_for_Schools.pdf").read_bytes() == PDF_B


def test_zip_slip_and_absolute_entries_rejected_never_written(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {
            "03 SM/IS0100c_SM.pdf": PDF_A,
            "../evil.pdf": PDF_C,
            "/abs.pdf": PDF_C,
            "03 SM/../../escape.pdf": PDF_C,
        },
    )

    pdfs = extract_course_pdfs(zip_path, tmp_path / "out")

    assert [p.name for p in pdfs] == ["IS0100c_SM.pdf"]
    assert not (tmp_path / "evil.pdf").exists()
    assert not (tmp_path / "abs.pdf").exists()
    assert not (tmp_path / "escape.pdf").exists()
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["IS0100c_SM.pdf"]


def test_duplicate_pdf_basename_fails_loudly(tmp_path):
    # Two distinct PDFs flattening to the same basename would silently
    # overwrite each other — a loud error, never a silently dropped file.
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"03 SM/handout.pdf": PDF_A, "06 Handouts/handout.pdf": PDF_B},
    )

    with pytest.raises(FemaError, match="duplicate"):
        extract_course_pdfs(zip_path, tmp_path / "out")


def test_per_course_cap_is_enforced_and_names_the_limit(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"03 SM/a.pdf": PDF_A, "06 Handouts/b.pdf": PDF_B},
    )

    with pytest.raises(FemaError, match="cap") as excinfo:
        extract_course_pdfs(
            zip_path, tmp_path / "out", cap_bytes=len(PDF_A) + len(PDF_B) - 1
        )
    assert str(len(PDF_A) + len(PDF_B) - 1) in str(excinfo.value)


def test_zip_without_pdfs_fails_loudly(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip", {"03 SM/lesson_plan.docx": DOCX}
    )

    with pytest.raises(FemaError, match="no PDF"):
        extract_course_pdfs(zip_path, tmp_path / "out")


def _load_repo_sources():
    return {
        source.name: source
        for source in load_manifest(
            REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml"
        )
    }


def test_repo_manifest_has_the_vetted_fema_courses():
    by_name = _load_repo_sources()
    for name, zip_name in FEMA_SOURCES.items():
        source = by_name[name]
        assert source.payload == "fema-is", name
        assert source.fetch_method == "http", name
        assert source.license == "public-domain-us-gov", name
        assert source.redistributable is True, name
        assert not source.placeholder, name
        assert source.url.startswith(
            "https://training.fema.gov/programs/independent-study/_course-files/"
        ), name
        assert source.url.endswith(f"/{zip_name}"), name
        assert source.languages in (["en"], ["es"]), name
        assert source.tiers, name
        pins = source.sha256 or {}
        assert pins.get(zip_name), name
        assert re.fullmatch(r"[0-9a-f]{64}", pins[zip_name]), name


def test_fema_manifest_languages_match_editions():
    by_name = _load_repo_sources()
    for name in FEMA_SOURCES:
        lang = by_name[name].languages
        assert name.endswith(f"-{lang[0]}"), name


def test_fema_license_notes_record_public_domain_evidence():
    # License gate: per-entry evidence quote naming the EMI §105 public-domain
    # statement, NDEMU attribution, the "unless otherwise indicated"
    # third-party caveat, and the materials-page provenance.
    by_name = _load_repo_sources()
    for name in FEMA_SOURCES:
        note = by_name[name].license_note or ""
        assert "17 USC" in note and "105" in note, name
        assert "public domain" in note, name
        assert "unless otherwise indicated" in note.lower(), name
        assert "NDEMU" in note, name
        assert "courseMaterials.aspx?code=" in note, name


def test_fema_sources_stage_nothing_via_pdf_staging(tmp_path):
    # payload: fema-is sources are consumed by the FEMA zip lane, never by
    # the pdf staging path — stage_pdf_source must return nothing for them.
    by_name = _load_repo_sources()
    for name in FEMA_SOURCES:
        assert (
            stage_pdf_source(
                by_name[name], tmp_path / name, transport=exploding_transport
            )
            == []
        )
        assert not (tmp_path / name).exists()
