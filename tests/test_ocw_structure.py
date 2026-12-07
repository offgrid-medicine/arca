"""OCW course-structure parser tests (content-quality wave, Task 1).

``parse_course_structure`` reads an OCW course zip's ``data.json``
metadata into a :class:`CourseStructure`: course title/description from
the root ``data.json``, resources grouped into sections by
``parent_title`` and natural-sorted, PDFs/transcripts/info pages typed,
and lecture transcripts folded into their lecture PDF. Fixture zips are
built in-test with :mod:`zipfile` (the ``test_ocw.py`` pattern),
mirroring the real OCW layout: root ``data.json``,
``resources/<slug>/data.json``, and files under ``static_resources/``
with 32-hex content-hash prefixes (stray transcripts may carry a
non-hex prefix instead).
"""

import json
import logging
import zipfile
from pathlib import Path

from compendium.ocw import extract_course_files
from compendium.ocw_structure import natural_key, parse_course_structure
from compendium.zim import build_structured_zim

HASH1 = "0a6e1af21c6654caac02ec9d98edc667"
HASH2 = "1b7f2bf32d7765dbbd13fd0a09fed778"
# Real OCW stray transcripts carry a non-hex prefix, not a 32-hex hash.
TRANSCRIPT_NAME = "1uPv6pWVh68QBXK3cQ0C-lszadvX9E9Bj_transcript.webvtt"

VTT = """WEBVTT

00:00:01.000 --> 00:00:04.000
Welcome to lecture one.

00:00:04.500 --> 00:00:08.000
Today we study cells.
"""

PDF = b"%PDF-1.7\nfake\n%%EOF\n"


def make_course_zip(path, root_data, resources, static):
    with zipfile.ZipFile(path, "w") as zf:
        if root_data is not None:
            zf.writestr("data.json", json.dumps(root_data))
        for slug, data in resources.items():
            zf.writestr(f"resources/{slug}/data.json", json.dumps(data))
        for name, payload in static.items():
            zf.writestr(f"static_resources/{name}", payload)
    return path


def resource(
    title,
    parent=None,
    file=None,
    resourcetype="Lecture Notes",
    content="",
    body="",
):
    data = {
        "title": title,
        "file_type": "",
        "learning_resource_types": [],
        "resourcetype": resourcetype,
        "content": content,
        "body": body,
    }
    if parent is not None:
        data["parent_title"] = parent
    if file is not None:
        data["file"] = file
    return data


def happy_zip(tmp_path):
    return make_course_zip(
        tmp_path / "course.zip",
        {
            "course_title": "7.016 Introductory Biology",
            "course_description": "<p>Study of <b>life</b> at all scales.</p>",
        },
        {
            "lec1": resource(
                "Lecture 1: Cells", "Lectures", f"/courses/7-016/{HASH1}_lec1.pdf"
            ),
            "lec1-transcript": resource(
                "Lecture 1 Transcript",
                "Lectures",
                f"/courses/7-016/{TRANSCRIPT_NAME}",
                resourcetype="Transcript",
            ),
            "lec2": resource(
                "Lecture 2: Proteins", "Lectures", f"/courses/7-016/{HASH2}_lec2.pdf"
            ),
            "lec10": resource("Lecture 10: DNA", "Lectures", "/courses/7-016/lec10.pdf"),
            "syllabus": resource(
                "Syllabus",
                "Syllabus",
                content=(
                    '<p>See <a href="https://ocw.mit.edu/pages/about/">'
                    "the OCW site</a> for details.</p>"
                ),
                resourcetype="Course Home",
            ),
        },
        {
            f"{HASH1}_lec1.pdf": PDF,
            TRANSCRIPT_NAME: VTT,
            f"{HASH2}_lec2.pdf": PDF,
            "lec10.pdf": PDF,
        },
    )


def test_happy_path_sections_ordering_and_transcript_folding(tmp_path):
    structure = parse_course_structure(happy_zip(tmp_path))

    assert structure.title == "7.016 Introductory Biology"
    assert structure.description == "Study of life at all scales."
    # Sections are ordered by the natural key of their first item, and
    # items are natural-sorted within a section (Lecture 2 before 10).
    assert [section.title for section in structure.sections] == [
        "Lectures",
        "Syllabus",
    ]
    lectures = structure.sections[0].items
    assert [item.title for item in lectures] == [
        "Lecture 1: Cells",
        "Lecture 2: Proteins",
        "Lecture 10: DNA",
    ]
    # The Lecture 1 transcript is folded into its PDF, not listed alone.
    assert [item.kind for item in lectures] == ["pdf", "pdf", "pdf"]
    assert lectures[0].file == "lec1.pdf"  # 32-hex prefix stripped
    assert lectures[0].text == "Welcome to lecture one.\nToday we study cells."
    assert lectures[1].file == "lec2.pdf"
    assert lectures[1].text is None
    assert lectures[0].resource_type == "Lecture Notes"


def test_natural_key_orders_digit_runs_numerically():
    assert natural_key("Lecture 2") < natural_key("Lecture 10")
    assert natural_key("lecture 2") == natural_key("Lecture 2")


def test_zip_without_resource_entries_returns_none(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "X", "course_description": ""},
        {},
        {"lec1.pdf": PDF},
    )

    assert parse_course_structure(zip_path) is None


def test_resource_file_missing_from_zip_is_skipped_with_warning(tmp_path, caplog):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {
            "lec1": resource("Lecture 1", "Lectures", f"/courses/t/{HASH1}_lec1.pdf"),
            "lec2": resource(
                "Lecture 2", "Lectures", f"/courses/t/{HASH2}_missing.pdf"
            ),
        },
        {f"{HASH1}_lec1.pdf": PDF},
    )

    with caplog.at_level(logging.WARNING, logger="compendium.ocw_structure"):
        structure = parse_course_structure(zip_path)

    assert [item.title for item in structure.sections[0].items] == ["Lecture 1"]
    assert any("missing" in record.getMessage() for record in caplog.records)


def test_info_page_keeps_anchor_text_without_urls(tmp_path):
    structure = parse_course_structure(happy_zip(tmp_path))

    syllabus = structure.sections[1].items[0]
    assert syllabus.kind == "info"
    assert syllabus.file is None
    assert syllabus.text == "See the OCW site for details."
    assert "http" not in syllabus.text


def test_unmatched_transcript_stays_standalone_with_non_hex_name_intact(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {
            "lec1": resource(
                "Lecture 1: Cells", "Lectures", f"/courses/t/{HASH1}_lec1.pdf"
            ),
            "t99": resource(
                "Lecture 99 Transcript",
                "Lectures",
                f"/courses/t/{TRANSCRIPT_NAME}",
                resourcetype="Transcript",
            ),
        },
        {f"{HASH1}_lec1.pdf": PDF, TRANSCRIPT_NAME: VTT},
    )

    structure = parse_course_structure(zip_path)

    items = structure.sections[0].items
    assert [item.kind for item in items] == ["pdf", "transcript"]
    assert items[0].text is None
    # No lecture 99 PDF exists, so the transcript stays a standalone item
    # and its non-hex prefix is not mangled by hash-prefix stripping.
    assert items[1].title == "Lecture 99 Transcript"
    assert items[1].file == TRANSCRIPT_NAME
    assert items[1].text == "Welcome to lecture one.\nToday we study cells."


def test_second_transcript_for_same_pdf_stays_standalone_with_warning(
    tmp_path, caplog
):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {
            "lec1": resource(
                "Lecture 1 Cells", "Lectures", f"/courses/t/{HASH1}_lec1.pdf"
            ),
            "t1": resource(
                "Lecture 1 Transcript",
                "Lectures",
                "/courses/t/lec1_transcript.webvtt",
                resourcetype="Transcript",
            ),
            "t1r": resource(
                "Lecture 1 Transcript (Revised)",
                "Lectures",
                "/courses/t/lec1_transcript_revised.webvtt",
                resourcetype="Transcript",
            ),
        },
        {
            f"{HASH1}_lec1.pdf": PDF,
            "lec1_transcript.webvtt": VTT,
            "lec1_transcript_revised.webvtt": VTT.replace("lecture one", "revised one"),
        },
    )

    with caplog.at_level(logging.WARNING, logger="compendium.ocw_structure"):
        structure = parse_course_structure(zip_path)

    items = structure.sections[0].items
    # The PDF keeps the first transcript's text; the duplicate transcript is
    # kept as a standalone item instead of silently overwriting it.
    assert [item.kind for item in items] == ["pdf", "transcript"]
    assert items[0].text == "Welcome to lecture one.\nToday we study cells."
    assert items[1].title == "Lecture 1 Transcript (Revised)"
    assert items[1].text == "Welcome to revised one.\nToday we study cells."
    assert any(
        "Lecture 1 Transcript (Revised)" in record.getMessage()
        for record in caplog.records
    )


def test_txt_transcript_keeps_raw_text(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {
            "talk": resource(
                "Guest Talk Transcript",
                "Extras",
                "/courses/t/talk.txt",
                resourcetype="Transcript",
            ),
        },
        {"talk.txt": "Raw transcript text.\nSecond line.\n"},
    )

    structure = parse_course_structure(zip_path)

    item = structure.sections[0].items[0]
    assert item.kind == "transcript"
    assert item.file == "talk.txt"
    assert item.text == "Raw transcript text.\nSecond line.\n"


def test_missing_parent_title_groups_under_course_materials(tmp_path):
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {"notes": resource("Lecture Notes", file=f"/courses/t/{HASH1}_notes.pdf")},
        {f"{HASH1}_notes.pdf": PDF},
    )

    structure = parse_course_structure(zip_path)

    assert [section.title for section in structure.sections] == ["Course Materials"]
    assert structure.sections[0].items[0].title == "Lecture Notes"


# --- CQ-R5: shared staged-name assignment (HST.151 collision regression) ---

# Real HST.151 shape: two DISTINCT PDFs whose names strip to one basename.
EXAMS_HASH = "146a098e28c025b3a3b102eab8ce6a06"
STUDY_HASH = "0b487dfd95cebb14efd23db40be34b04"
MIDTERM_EXAMS = b"%PDF-1.7\n2005 midterm, exams copy\n%%EOF\n"
MIDTERM_STUDY = b"%PDF-1.7\n2005 midterm, study-materials copy\n%%EOF\n"


def collision_zip(tmp_path):
    return make_course_zip(
        tmp_path / "hst151.zip",
        {
            "course_title": "HST.151 Principles of Pharmacology",
            "course_description": "",
        },
        {
            "midterm-exams": resource(
                "2005_midterm.pdf",
                "Exams",
                f"/courses/hst-151/{EXAMS_HASH}_2005_midterm.pdf",
                resourcetype="Exam",
            ),
            "midterm-study": resource(
                "2005_midterm.pdf",
                "Study Materials",
                f"/courses/hst-151/{STUDY_HASH}_2005_midterm.pdf",
                resourcetype="Exam",
            ),
            "lec1": resource(
                "Lecture 1: Intro", "Lectures", f"/courses/hst-151/{HASH1}_lec1.pdf"
            ),
            "lec1-t": resource(
                "Lecture 1 Transcript",
                "Lectures",
                f"/courses/hst-151/{HASH1}_lec1.webvtt",
                resourcetype="Transcript",
            ),
        },
        {
            f"{EXAMS_HASH}_2005_midterm.pdf": MIDTERM_EXAMS,
            f"{STUDY_HASH}_2005_midterm.pdf": MIDTERM_STUDY,
            f"{HASH1}_lec1.pdf": PDF,
            f"{HASH1}_lec1.webvtt": VTT,
        },
    )


def structure_files(structure):
    return {
        item.file
        for section in structure.sections
        for item in section.items
        if item.file is not None
    }


def test_colliding_basenames_keep_prefixed_names_matching_the_extractor(tmp_path):
    zip_path = collision_zip(tmp_path)

    structure = parse_course_structure(zip_path)

    # Both colliding PDFs keep their full hash-prefixed names; the
    # non-colliding lecture PDF still strips (CQ-R5).
    assert structure_files(structure) == {
        f"{EXAMS_HASH}_2005_midterm.pdf",
        f"{STUDY_HASH}_2005_midterm.pdf",
        "lec1.pdf",
    }
    # CourseItem.file values are exactly the extractor's staged names:
    # every item file exists in the staged directory, and nothing staged
    # is unreferenced (the folded lecture-1 transcript staged as lec1.webvtt
    # is consumed into the PDF item's text, so it is staged but unlisted).
    staged = extract_course_files(zip_path, tmp_path / "files")
    staged_names = {path.name for path in staged}
    assert structure_files(structure) <= staged_names
    for name in structure_files(structure):
        assert (tmp_path / "files" / name).is_file(), name
    assert (tmp_path / "files" / f"{EXAMS_HASH}_2005_midterm.pdf").read_bytes() == (
        MIDTERM_EXAMS
    )
    assert (tmp_path / "files" / f"{STUDY_HASH}_2005_midterm.pdf").read_bytes() == (
        MIDTERM_STUDY
    )


def test_structured_build_succeeds_with_colliding_basenames(monkeypatch, tmp_path):
    # End-to-end over the real HST.151 failure: parse + extract + build
    # no longer dies on "duplicate item basename in ZIM".
    zip_path = collision_zip(tmp_path)
    structure = parse_course_structure(zip_path)
    files_dir = tmp_path / "files"
    extract_course_files(zip_path, files_dir)

    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    monkeypatch.setattr("compendium.zim.DEFAULT_TOOLS_DIR", tmp_path / "no-tools")
    captured = {}

    def fake_run(cmd, check):
        content_dir = Path(cmd[-2])
        captured["files"] = {
            str(p.relative_to(content_dir)): p.read_bytes()
            for p in content_dir.rglob("*")
            if p.is_file()
        }

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    out_path = tmp_path / "ocw_pharmacology_en_2026-12.zim"

    result = build_structured_zim(
        structure,
        files_dir,
        "HST.151 Principles of Pharmacology",
        "en",
        out_path,
        creator="MIT OpenCourseWare",
        attribution="Source: MIT OpenCourseWare, CC BY-NC-SA.",
    )

    assert result == out_path
    assert captured["files"][f"{EXAMS_HASH}_2005_midterm.pdf"] == MIDTERM_EXAMS
    assert captured["files"][f"{STUDY_HASH}_2005_midterm.pdf"] == MIDTERM_STUDY
    index = captured["files"]["index.html"].decode()
    assert '<a href="' in index and "2005_midterm.pdf" in index


def test_outside_static_resources_files_do_not_shift_staged_names(tmp_path):
    # CQ-R5 review fix: the extractor's name universe is static_resources/
    # only — the same set the parser sees. A same-basename course-suffix
    # file elsewhere in the zip must be ignored entirely, not flip the
    # inside file to its hash-prefixed name.
    decoy = b"%PDF-1.7\ndecoy outside static_resources\n%%EOF\n"
    zip_path = make_course_zip(
        tmp_path / "course.zip",
        {"course_title": "T", "course_description": ""},
        {"foo": resource("Foo Handout", "Handouts", f"/courses/t/{HASH1}_foo.pdf")},
        {f"{HASH1}_foo.pdf": PDF},
    )
    with zipfile.ZipFile(zip_path, "a") as zf:
        zf.writestr("foo.pdf", decoy)  # outside static_resources/: ignored

    structure = parse_course_structure(zip_path)
    staged = extract_course_files(zip_path, tmp_path / "files")

    # The inside file stages stripped (no phantom collision), the outside
    # decoy is never extracted, and parser and extractor agree exactly.
    assert [path.name for path in staged] == ["foo.pdf"]
    assert (tmp_path / "files" / "foo.pdf").read_bytes() == PDF
    assert structure_files(structure) == {"foo.pdf"}
