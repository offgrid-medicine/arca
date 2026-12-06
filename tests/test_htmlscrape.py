"""Offline tests for the CDC HTML scrape lane (wave 2, Task 4).

The fixtures mirror the real CDC TemplatePackage 5.0 layout verified live
2026-12-06: an index page whose chapter links live under
``/yellow-book/hcp/<section>/<chapter>.html`` (section ``index.html``
landing pages excluded by the link_regex), and chapter pages carrying the
content in a single ``div#content`` with the ``<h1>`` title OUTSIDE it.
"""

import re
from pathlib import Path

import httpx
import pytest

from compendium.htmlscrape import (
    HtmlScrapeError,
    load_staged_pages,
    scrape_manual,
    stage_pages,
)

FIXTURES = Path(__file__).parent / "fixtures"

INDEX_URL = "https://www.cdc.gov/yellow-book/hcp/contents/index.html"
LINK_REGEX = r"^/yellow-book/hcp/[^/]+/(?!index\.html$)[^/]+\.html$"
SOURCE_LABEL = "CDC Yellow Book 2026 (travel medicine), cdc.gov"
FETCH_DATE = "2026-12-06"

PAGE_FILES = {
    INDEX_URL: "cdc_manual_index.html",
    "https://www.cdc.gov/yellow-book/hcp/alpha/chapter-one.html": (
        "cdc_manual_chapter_one.html"
    ),
    "https://www.cdc.gov/yellow-book/hcp/alpha/chapter-two.html": (
        "cdc_manual_chapter_two.html"
    ),
    "https://www.cdc.gov/yellow-book/hcp/beta/chapter-three.html": (
        "cdc_manual_chapter_three.html"
    ),
}


def make_transport(overrides=None):
    """Serve the fixture pages; ``overrides`` swaps in other bodies/status."""
    mapping = dict(PAGE_FILES)
    mapping.update(overrides or {})

    def handler(request):
        url = str(request.url)
        body = mapping.get(url)
        if body is None:
            return httpx.Response(404)
        if isinstance(body, int):
            return httpx.Response(body)
        return httpx.Response(200, text=(FIXTURES / body).read_text())

    return httpx.MockTransport(handler)


def scrape(transport=None, **kwargs):
    kwargs.setdefault("source_label", SOURCE_LABEL)
    kwargs.setdefault("fetch_date", FETCH_DATE)
    return scrape_manual(
        INDEX_URL,
        LINK_REGEX,
        transport=transport or make_transport(),
        **kwargs,
    )


def page_by_path(pages, path):
    return next(page for page in pages if page.path == path)


# --- enumeration + extraction -----------------------------------------------


def test_scrape_returns_one_page_per_matching_link():
    # Fixture index: 3 chapter links + section-landing/self links that the
    # regex excludes -> exactly 3 pages, local paths relative to the
    # common /yellow-book/hcp base.
    pages = scrape()
    assert sorted(p.path for p in pages) == [
        "alpha/chapter-one.html",
        "alpha/chapter-two.html",
        "beta/chapter-three.html",
    ]
    assert {p.title for p in pages} == {"Chapter One", "Chapter Two", "Chapter Three"}


def test_scrape_extracts_content_dropping_chrome():
    pages = scrape()
    html = page_by_path(pages, "alpha/chapter-one.html").html
    assert "Purpose text for chapter one." in html
    # scripts/nav/buttons are stripped (inside AND outside div#content)
    assert "<script" not in html
    assert "<nav" not in html
    assert "<button" not in html
    assert "Show Text Description" not in html
    assert "site footer chrome" not in html
    # the page <h1> lives OUTSIDE div#content on real CDC pages; the
    # rendered page carries it exactly once, as our own heading
    assert html.count("<h1>") == 1
    assert "<h1>Chapter One</h1>" in html
    # images are dropped (no media is staged) but alt text and in-content
    # third-party figure credits survive as text (attribution, not links)
    assert "<img" not in html
    assert "Map of endemic areas" in html
    assert "Map adapted from Smith et al., used with permission." in html


def test_scrape_rewrites_same_manual_links_local():
    pages = scrape()
    one = page_by_path(pages, "alpha/chapter-one.html").html
    # root-relative link with fragment -> sibling-relative local link
    assert 'href="chapter-two.html#vaccines"' in one
    # bare relative link stays a working local link
    assert 'href="chapter-two.html"' in one
    # absolute same-manual link -> cross-section relative local link
    assert 'href="../beta/chapter-three.html"' in one
    # inbound directions
    two = page_by_path(pages, "alpha/chapter-two.html").html
    assert 'href="chapter-one.html"' in two
    three = page_by_path(pages, "beta/chapter-three.html").html
    assert 'href="../alpha/chapter-one.html"' in three


def test_scrape_drops_external_hrefs_keeping_text():
    pages = scrape()
    one = page_by_path(pages, "alpha/chapter-one.html").html
    # external, mailto, and unscrapeable same-host links unwrap to text
    assert "who.int" not in one
    assert "mailto:" not in one
    assert "WHO news" in one
    assert "alpha landing" in one
    assert "alpha/index.html" not in one
    # in-page anchors survive (they work offline)
    assert 'href="#summary"' in one


def test_scrape_no_external_references_anywhere():
    # Review Focus 3 / offline rule: no rendered page contains an external
    # hyperlink or remote resource reference.
    for page in scrape():
        assert 'href="http' not in page.html, page.path
        assert 'src="http' not in page.html, page.path
        assert "://www.cdc.gov" not in page.html, page.path
        assert "://www.who.int" not in page.html, page.path


def test_scrape_attribution_footer_on_every_page():
    # Plain attribution, never the CDC Yellow Book™ trademark as brand.
    for page in scrape():
        assert (
            f"Source: {SOURCE_LABEL}, fetched {FETCH_DATE} — "
            "US government work, public domain" in page.html
        ), page.path
        assert "™" not in page.html, page.path


def test_scrape_politeness_delay_between_page_fetches(monkeypatch):
    calls = []
    monkeypatch.setattr("compendium.htmlscrape.time.sleep", calls.append)
    scrape()
    # one sleep per chapter fetch (never before the index fetch), each at
    # the politeness floor
    assert len(calls) == 3
    assert all(delay >= 0.5 for delay in calls)


# --- loud failures (Review Focus 3) ------------------------------------------


def test_page_missing_content_div_errors_naming_slug():
    transport = make_transport(
        {
            "https://www.cdc.gov/yellow-book/hcp/beta/chapter-three.html": (
                "cdc_manual_chapter_bad.html"
            )
        }
    )
    with pytest.raises(HtmlScrapeError, match="beta/chapter-three"):
        scrape(transport=transport)


def test_zero_matching_links_is_a_hard_error():
    def handler(request):
        return httpx.Response(200, text="<html><body><p>no links</p></body></html>")

    with pytest.raises(HtmlScrapeError, match="no chapter links"):
        scrape(transport=httpx.MockTransport(handler))


def test_index_fetch_failure_is_loud():
    with pytest.raises(HtmlScrapeError, match="index"):
        scrape(transport=make_transport({INDEX_URL: 404}))


def test_chapter_fetch_failure_is_loud_and_never_partial():
    transport = make_transport(
        {"https://www.cdc.gov/yellow-book/hcp/alpha/chapter-two.html": 500}
    )
    with pytest.raises(HtmlScrapeError, match="chapter-two"):
        scrape(transport=transport)


# --- staging round-trip (offline rebuilds) ------------------------------------


def test_staged_pages_roundtrip(tmp_path):
    pages = scrape()
    staged = tmp_path / "cdc-yellow-book"
    stage_pages(pages, staged)
    loaded = load_staged_pages(staged)
    assert loaded == pages


def test_load_staged_pages_missing_dir_is_loud(tmp_path):
    with pytest.raises(HtmlScrapeError, match="staged"):
        load_staged_pages(tmp_path / "nope")


def test_load_staged_pages_empty_dir_is_loud(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(HtmlScrapeError, match="zero pages"):
        load_staged_pages(empty)


def test_stage_pages_replaces_stale_content(tmp_path):
    pages = scrape()
    staged = tmp_path / "cdc-yellow-book"
    stale = staged / "alpha"
    stale.mkdir(parents=True)
    (stale / "removed-chapter.html").write_text("<html></html>")
    stage_pages(pages, staged)
    assert not (stale / "removed-chapter.html").exists()
    assert load_staged_pages(staged) == pages


# --- link_regex handling ------------------------------------------------------


def test_link_regex_matches_against_url_path_only():
    # The regex anchors on the URL path, so absolute and root-relative
    # hrefs to the same chapter dedupe to one page (the fixture index
    # links chapter three absolutely).
    pages = scrape()
    assert [p.path for p in pages].count("beta/chapter-three.html") == 1


def test_invalid_link_regex_is_loud():
    with pytest.raises(HtmlScrapeError, match="link_regex"):
        scrape_manual(
            INDEX_URL,
            r"([unclosed",
            source_label=SOURCE_LABEL,
            transport=make_transport(),
        )


def test_scrape_defaults_fetch_date_to_today():
    pages = scrape_manual(
        INDEX_URL, LINK_REGEX, source_label=SOURCE_LABEL, transport=make_transport()
    )
    assert re.search(r"fetched \d{4}-\d{2}-\d{2}", pages[0].html)
