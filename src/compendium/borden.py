"""Borden Institute book lane (content-quality wave, Task 4).

Reads the pinned Kiwix zimit scrape of medcoe.army.mil as a BUILD-HOST
INPUT — the scrape's pages link externally, so shipping it raw left every
chapter link broken offline. :func:`enumerate_books` finds each book's
page in the scrape (an HTML entry linking ``pfw-images/dbimages/``
PDFs), and :func:`extract_book_files` copies the book's chapter PDFs and
whole-book EPUB out of the scrape's file entries. The pipeline then
builds one ``borden_<slug>_en_<edition>.zim`` per book via
:func:`compendium.zim.build_structured_zim`.

This module is pipeline-agnostic (ruling CQ-R2): it reads ZIMs and
writes files. Staging locations, the byte budget, ZIM naming, and
``StageError`` all live in :mod:`compendium.pipeline`.
"""

import logging
import posixpath
import re
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from libzim.reader import Archive

log = logging.getLogger(__name__)

# Borden chapter/EPUB files live under this host-relative prefix in the
# zimit scrape; a page linking at least one of these PDFs is a book page.
DB_IMAGES_PREFIX = "pfw-images/dbimages/"

_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_H1_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
_H2_RE = re.compile(r"<h2\b[^>]*>(.*?)</h2>", re.IGNORECASE | re.DOTALL)
_H3_RE = re.compile(r"<h3\b[^>]*>(.*?)</h3>", re.IGNORECASE | re.DOTALL)
# Real zimit book pages carry the book title in <h2|h3 id="bookTitle">;
# the backreference keeps a mismatched </h3> from closing an <h2>.
_BOOK_TITLE_RE = re.compile(
    r"<(h[23])\b[^>]*\bid\s*=\s*[\"']bookTitle[\"'][^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
# The zimit scrape stamps every page with this site-wide <title>; it is
# never a book title.
_SITE_TITLE_RE = re.compile(
    r"^Borden Institute\s*\|\s*U\.S\. Army Medical Center of Excellence\b",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class BookFile:
    """One of a book's downloadable files inside the source ZIM."""

    name: str  # percent-decoded basename
    entry_path: str  # path inside the source ZIM


@dataclass
class BordenBook:
    """One Borden book enumerated from its zimit page."""

    slug: str  # the book page's path slug (e.g. "borden-laser")
    title: str
    chapters: list[BookFile] = field(default_factory=list)
    epub: BookFile | None = None


def enumerate_books(zim_path: Path) -> list[BordenBook]:
    """Enumerate the zimit scrape's book pages.

    An HTML entry is a book page when it links at least one
    ``pfw-images/dbimages/`` PDF (absolute ``https://medcoe.army.mil/...``
    and relative ``../pfw-images/...`` hrefs both resolve to the same
    entry paths). The title resolves via :func:`_page_title` (the
    ``#bookTitle`` heading first; real zimit pages have no <h1> and a
    site-wide <title>). Chapter names are percent-decoded, in
    order of first appearance, duplicates removed (Review Focus 3); the
    first ``.epub`` link becomes the book's whole-book EPUB. zimit emits
    page paths with and without a trailing slash — both variants resolve
    to one book (first occurrence wins).
    """
    archive = Archive(Path(zim_path))
    books = []
    seen_slugs = set()
    for entry in _entries(archive):
        item = entry.get_item()
        if not item.mimetype.startswith("text/html"):
            continue
        html = bytes(item.content).decode("utf-8", errors="replace")
        links = _db_links(html)
        if not any(_is_pdf(link) for link in links):
            continue
        slug = _page_slug(entry.path)
        if slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        chapters = []
        seen_names = set()
        epub = None
        for link in links:
            entry_path = _resolve_entry_path(entry.path, link)
            name = posixpath.basename(entry_path)
            if _is_pdf(link):
                if name not in seen_names:
                    seen_names.add(name)
                    chapters.append(BookFile(name=name, entry_path=entry_path))
            elif link.lower().endswith(".epub") and epub is None:
                epub = BookFile(name=name, entry_path=entry_path)
        books.append(
            BordenBook(
                slug=slug,
                title=_page_title(html, slug),
                chapters=chapters,
                epub=epub,
            )
        )
    return books


def extract_book_files(zim_path: Path, book: BordenBook, dest_dir: Path) -> list[Path]:
    """Write the book's chapter/EPUB entry bytes to ``dest_dir/name``.

    An entry missing from the source ZIM is a logged warning and a skip
    (Review Focus 2) — the rest of the book still extracts; a book with
    nothing extractable yields an empty list and the caller skips it.
    """
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    archive = Archive(Path(zim_path))
    wanted = list(book.chapters)
    if book.epub is not None:
        wanted.append(book.epub)
    written = []
    for book_file in wanted:
        content = _read_entry(archive, book_file.entry_path)
        if content is None:
            log.warning(
                "%s: entry %r missing from %s; skipped",
                book.slug,
                book_file.entry_path,
                zim_path,
            )
            continue
        target = dest_dir / book_file.name
        target.write_bytes(content)
        written.append(target)
    return written


def _entries(archive: Archive):
    # The installed libzim.reader.Archive has no public entry iterator;
    # zimscraperlib's Archive subclass wraps this same accessor as the
    # public get_entry_by_id.
    for index in range(archive.entry_count):
        yield archive._get_entry_by_id(index)


def _db_links(html: str) -> list[str]:
    return [
        href.strip()
        for href in _HREF_RE.findall(html)
        if DB_IMAGES_PREFIX in href
    ]


def _is_pdf(link: str) -> bool:
    return link.split("#", 1)[0].split("?", 1)[0].lower().endswith(".pdf")


def _resolve_entry_path(page_path: str, href: str) -> str:
    """Resolve a page href to its ZIM entry path, percent-decoded.

    Absolute (``https://medcoe.army.mil/...``) and scheme-relative hrefs
    resolve from their URL host + path (zimit entries are host-prefixed);
    relative hrefs (``../pfw-images/...``) resolve against the page's
    directory — zimit book pages are directory indexes, so the page path
    is treated as one whether or not it carries the trailing slash.
    """
    href = href.split("#", 1)[0].split("?", 1)[0]
    parts = urlsplit(href)
    if parts.scheme or parts.netloc:
        # zimit stores entries host-prefixed (medcoe.army.mil/<path>).
        path = f"{parts.netloc}{parts.path}"
    else:
        base = page_path if page_path.endswith("/") else page_path + "/"
        path = posixpath.normpath(posixpath.join(base, href))
    return unquote(path).lstrip("/")


def _read_entry(archive: Archive, entry_path: str) -> bytes | None:
    # zimit stores entry paths percent-decoded; fall back to the encoded
    # form rather than assume one storage convention.
    for candidate in (entry_path, quote(entry_path)):
        if archive.has_entry_by_path(candidate):
            return bytes(archive.get_entry_by_path(candidate).get_item().content)
    return None


def _page_slug(page_path: str) -> str:
    return unquote(page_path.rstrip("/").rsplit("/", 1)[-1])


def _clean(fragment: str) -> str:
    """Tags stripped, entities unescaped, whitespace collapsed."""
    return " ".join(unescape(_TAG_RE.sub(" ", fragment)).split())


def _page_title(html: str, slug: str) -> str:
    """Resolve a book page's title.

    Real zimit book pages have NO <h1> and a site-wide <title>; the book
    title lives in ``<h2|h3 id="bookTitle">`` (sometimes present but
    empty). Resolution order: #bookTitle text, first non-empty plain
    <h2>, first non-empty plain <h3> (ruling CQ-R6 — recovers pages
    whose only title heading is an h3), <h1>, <title> (skipped when it
    is the site-wide "Borden Institute | U.S. Army Medical Center of
    Excellence" banner), and finally the humanized slug — a page never
    yields the generic site title.
    """
    match = _BOOK_TITLE_RE.search(html)
    if match:
        title = _clean(match.group(2))
        if title:
            return title
    for pattern in (_H2_RE, _H3_RE):
        for match in pattern.finditer(html):
            title = _clean(match.group(1))
            if title:
                return title
    match = _H1_RE.search(html)
    if match:
        title = _clean(match.group(1))
        if title:
            return title
    match = _TITLE_RE.search(html)
    if match:
        title = _clean(match.group(1))
        if title and not _SITE_TITLE_RE.match(title):
            return title
    return _humanize_slug(slug)


def _humanize_slug(slug: str) -> str:
    return " ".join(part.capitalize() for part in re.split(r"[-_\s]+", slug) if part)
