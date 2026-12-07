"""Content-quality Task 4: Borden book lane (re-source from the zimit ZIM).

The fixture is a tiny zimit-style ZIM built in-test with
``zimscraperlib.zim.Creator`` (no network): two real book pages (one with
two chapter PDFs + EPUB, one with a chapter whose entry is missing), a
ghost book whose only chapter entry is missing, the trailing-slash and
bare page-path variants zimit emits, and the linked file entries.
"""

import logging
from datetime import UTC, datetime
from pathlib import Path

from zimscraperlib.zim import Creator, StaticItem
from zimscraperlib.zim.metadata import (
    CreatorMetadata,
    DateMetadata,
    DefaultIllustrationMetadata,
    DescriptionMetadata,
    LanguageMetadata,
    NameMetadata,
    PublisherMetadata,
    StandardMetadataList,
    TitleMetadata,
)

from compendium.borden import _page_title, enumerate_books, extract_book_files
from compendium.zim import _favicon_png

ZIM_NAME = "medcoe.army.mil_en_borden_2026-12c.zim"

LASER_PAGE = """<!DOCTYPE html>
<html><head><title>Borden Laser</title></head>
<body>
<h1>Textbook of Military Medicine: Laser</h1>
<ul>
<li><a href="../pfw-images/dbimages/Laser%20Ch%201.pdf">Chapter 1</a></li>
<li><a href="https://medcoe.army.mil/pfw-images/dbimages/Laser%20Ch%202.pdf">Chapter 2</a></li>
<li><a href="https://medcoe.army.mil/pfw-images/dbimages/Laser%20Ch%201.pdf">Chapter 1 again</a></li>
<li><a href="../pfw-images/dbimages/Laser%20Book.epub">Whole book (EPUB)</a></li>
<li><a href="../pfw-images/dbimages/Laser%20Book.mobi">Whole book (MOBI)</a></li>
</ul>
</body></html>
"""

# No <h1>: the title falls back to the page's <title>.
EMS_PAGE = """<!DOCTYPE html>
<html><head><title>Emergency Medical Services</title></head>
<body>
<ul>
<li><a href="../pfw-images/dbimages/EMS%20Ch%201.pdf">Chapter 1</a></li>
<li><a href="../pfw-images/dbimages/EMS%20Ch%209.pdf">Chapter 9</a></li>
</ul>
</body></html>
"""

GHOST_PAGE = """<!DOCTYPE html>
<html><head><title>Ghost</title></head>
<body>
<h1>Ghost Book</h1>
<a href="../pfw-images/dbimages/Ghost%20Ch%201.pdf">Chapter 1</a>
</body></html>
"""

INDEX_PAGE = "<html><body><h1>medcoe.army.mil</h1><p>Scrape index.</p></body></html>"

LASER_CH1 = b"%PDF-1.4 laser chapter one"
LASER_CH2 = b"%PDF-1.4 laser chapter two"
LASER_EPUB = b"PK\x03\x04 fake laser epub"
EMS_CH1 = b"%PDF-1.4 ems chapter one"

DB = "medcoe.army.mil/pfw-images/dbimages"


def make_borden_fixture_zim(path: Path) -> Path:
    """A tiny zimit-style ZIM: book pages + linked file entries."""
    with Creator(Path(path), main_path="index.html").config_metadata(
        StandardMetadataList(
            Name=NameMetadata("fixture-borden"),
            Language=LanguageMetadata("eng"),
            Title=TitleMetadata("Borden fixture"),
            Creator=CreatorMetadata("test"),
            Publisher=PublisherMetadata("test"),
            Date=DateMetadata(datetime.now(UTC).date()),
            Illustration_48x48_at_1=DefaultIllustrationMetadata(_favicon_png()),
            Description=DescriptionMetadata("Borden lane test fixture"),
        )
    ) as zim:
        pages = [
            ("index.html", INDEX_PAGE, "Index"),
            ("medcoe.army.mil/borden-laser/", LASER_PAGE, "Borden Laser"),
            # zimit emits the bare path variant too; it is the SAME book.
            ("medcoe.army.mil/borden-laser", LASER_PAGE, "Borden Laser"),
            ("medcoe.army.mil/borden-ems/", EMS_PAGE, "EMS"),
            ("medcoe.army.mil/borden-ghost/", GHOST_PAGE, "Ghost"),
        ]
        for page_path, html, title in pages:
            zim.add_item(
                StaticItem(
                    content=html, path=page_path, title=title, mimetype="text/html"
                )
            )
        files = [
            (f"{DB}/Laser Ch 1.pdf", LASER_CH1, "application/pdf"),
            (f"{DB}/Laser Ch 2.pdf", LASER_CH2, "application/pdf"),
            (f"{DB}/Laser Book.epub", LASER_EPUB, "application/epub+zip"),
            (f"{DB}/EMS Ch 1.pdf", EMS_CH1, "application/pdf"),
        ]
        for file_path, content, mimetype in files:
            zim.add_item(
                StaticItem(
                    content=content,
                    path=file_path,
                    title=Path(file_path).name,
                    mimetype=mimetype,
                    auto_index=False,
                )
            )
    return Path(path)


def books_by_slug(zim_path):
    return {book.slug: book for book in enumerate_books(zim_path)}


def test_enumerate_books_finds_book_pages_with_titles(tmp_path):
    zim_path = make_borden_fixture_zim(tmp_path / ZIM_NAME)
    books = books_by_slug(zim_path)

    # Exactly the three book pages: the index page has no dbimages PDF
    # links, and the bare-path variant dedupes into the trailing-slash one.
    assert sorted(books) == ["borden-ems", "borden-ghost", "borden-laser"]

    laser = books["borden-laser"]
    assert laser.title == "Textbook of Military Medicine: Laser"  # <h1>
    ems = books["borden-ems"]
    assert ems.title == "Emergency Medical Services"  # <title> fallback
    assert books["borden-ghost"].title == "Ghost Book"


def test_enumerate_books_chapter_order_dedupe_and_epub(tmp_path):
    zim_path = make_borden_fixture_zim(tmp_path / ZIM_NAME)
    books = books_by_slug(zim_path)

    laser = books["borden-laser"]
    # Order = first appearance in the page; the repeated Chapter 1 link
    # (absolute form of the relative first link) is removed; the .mobi
    # link is not a chapter.
    assert [chapter.name for chapter in laser.chapters] == [
        "Laser Ch 1.pdf",
        "Laser Ch 2.pdf",
    ]
    # Entry paths resolve both the relative ../ and the absolute
    # https://medcoe.army.mil/ link forms to the same ZIM entries, with
    # percent-decoded names.
    assert [chapter.entry_path for chapter in laser.chapters] == [
        f"{DB}/Laser Ch 1.pdf",
        f"{DB}/Laser Ch 2.pdf",
    ]
    assert laser.epub is not None
    assert laser.epub.name == "Laser Book.epub"
    assert laser.epub.entry_path == f"{DB}/Laser Book.epub"

    ems = books["borden-ems"]
    assert [chapter.name for chapter in ems.chapters] == [
        "EMS Ch 1.pdf",
        "EMS Ch 9.pdf",
    ]
    assert ems.epub is None


def test_extract_book_files_writes_entry_bytes(tmp_path):
    zim_path = make_borden_fixture_zim(tmp_path / ZIM_NAME)
    laser = books_by_slug(zim_path)["borden-laser"]
    dest_dir = tmp_path / "files" / "borden-laser"

    written = extract_book_files(zim_path, laser, dest_dir)

    assert [path.name for path in written] == [
        "Laser Ch 1.pdf",
        "Laser Ch 2.pdf",
        "Laser Book.epub",
    ]
    assert (dest_dir / "Laser Ch 1.pdf").read_bytes() == LASER_CH1
    assert (dest_dir / "Laser Ch 2.pdf").read_bytes() == LASER_CH2
    assert (dest_dir / "Laser Book.epub").read_bytes() == LASER_EPUB


def test_extract_book_files_missing_entry_warns_and_skips(tmp_path, caplog):
    # Review Focus 2: a chapter whose entry is absent from the ZIM is a
    # logged skip — the rest of the book still extracts.
    zim_path = make_borden_fixture_zim(tmp_path / ZIM_NAME)
    ems = books_by_slug(zim_path)["borden-ems"]
    dest_dir = tmp_path / "files" / "borden-ems"

    with caplog.at_level(logging.WARNING, logger="compendium.borden"):
        written = extract_book_files(zim_path, ems, dest_dir)

    assert [path.name for path in written] == ["EMS Ch 1.pdf"]
    assert (dest_dir / "EMS Ch 1.pdf").read_bytes() == EMS_CH1
    assert not (dest_dir / "EMS Ch 9.pdf").exists()
    assert any("EMS Ch 9.pdf" in record.message for record in caplog.records)


def test_extract_book_files_zero_extractable_returns_empty(tmp_path, caplog):
    zim_path = make_borden_fixture_zim(tmp_path / ZIM_NAME)
    ghost = books_by_slug(zim_path)["borden-ghost"]

    with caplog.at_level(logging.WARNING, logger="compendium.borden"):
        written = extract_book_files(zim_path, ghost, tmp_path / "files" / "ghost")

    assert written == []
    assert any("Ghost Ch 1.pdf" in record.message for record in caplog.records)


# --- Book-page title resolution (real zimit pages have no <h1> and a ---
# --- site-wide <title>; the title lives in <h2|h3 id="bookTitle">) -----

SITE_TITLE = "Borden Institute | U.S. Army Medical Center of Excellence"


def test_page_title_book_title_h2_wins_over_site_title():
    html = (
        f"<html><head><title>{SITE_TITLE}</title></head><body>"
        '<h2 id="bookTitle">Prolonged <b>Care</b></h2>'
        "<h2>Later Section</h2></body></html>"
    )
    assert _page_title(html, "borden-prolonged-care") == "Prolonged Care"


def test_page_title_book_title_h3_entities_and_whitespace():
    html = '<h3 id="bookTitle">Combat &amp; Operational\n   Behavioral   Health</h3>'
    assert _page_title(html, "borden-tb-cobh") == "Combat & Operational Behavioral Health"


def test_page_title_first_nonempty_plain_h2():
    # The empty #bookTitle heading (and any other empty h2) is skipped;
    # the first NON-EMPTY plain h2 supplies the title.
    html = (
        '<h2 id="bookTitle"></h2><h2>  </h2>'
        "<h2>Combat Medic Specialist Fieldcraft</h2><h2>Later</h2>"
    )
    assert _page_title(html, "borden-combat-medic-field-craft") == (
        "Combat Medic Specialist Fieldcraft"
    )


def test_page_title_h1_then_non_site_title():
    assert _page_title("<h1>Real Title</h1>", "borden-x") == "Real Title"
    assert (
        _page_title("<title>Some Other Page</title>", "borden-x") == "Some Other Page"
    )


def test_page_title_plain_h3_when_no_h2():
    # Ruling CQ-R6: a page whose only title heading is a plain <h3>
    # (empty #bookTitle, no h2) resolves to that h3, not the slug.
    html = (
        f"<html><head><title>{SITE_TITLE}</title></head><body>"
        '<h2 id="bookTitle"></h2><h3>Promoting Successful Integration</h3>'
        "</body></html>"
    )
    assert _page_title(html, "borden-psi") == "Promoting Successful Integration"


def test_page_title_site_title_and_missing_headings_fall_back_to_slug():
    html = f"<html><head><title>{SITE_TITLE}</title></head><body><p>x</p></body></html>"
    assert _page_title(html, "borden-8-information-for-authors") == (
        "Borden 8 Information For Authors"
    )
    assert _page_title("<html><body>no headings</body></html>", "borden-laser") == (
        "Borden Laser"
    )
