"""Offline tests for the StatPearls lane (wave 3, Task 2).

The fixtures under ``tests/fixtures/statpearls/`` are REAL recorded
responses captured 2026-12-06:

- ``esearch_page.xml`` — a live E-utilities esearch page (the first 20 ids
  of the 8504-hit ``"statpearls"[book] AND chapter[rtype]`` query, Count
  trimmed to the recorded page size so tests page exactly once);
- ``esummary_sample.xml`` — the live esummary batch for those 20 ids;
- ``esearch_one.xml`` / ``esummary_one.xml`` — live E-utilities responses
  enumerating exactly one chapter, NBK537131;
- ``chapter_NBK537131.html`` — the real Bookshelf chapter page bytes. The
  live Bookshelf is behind a reCAPTCHA Enterprise gate from the build host
  (E-utilities is not gated), so the page was captured through a Wayback
  Machine ``id_`` snapshot (20250207080639, original bytes) of
  https://www.ncbi.nlm.nih.gov/books/NBK537131/. The article container
  selector (``div.main-content``) was verified against this capture.
"""

import logging
import re
from pathlib import Path

import httpx
import pytest

from compendium.statpearls import (
    ChapterRef,
    StatPearlsError,
    enumerate_chapters,
    extract_article,
    scrape_statpearls,
)

FIXTURES = Path(__file__).parent / "fixtures" / "statpearls"

EMAIL = "ops@offgrid-medicine.org"
FETCH_DATE = "2026-12-06"
NBK = "NBK537131"
CHAPTER_TITLE = "Dermoscopy, Trichoscopy, and Onychoscopy"


def make_transport(
    *, esearch="esearch_one.xml", esummary="esummary_one.xml", chapter=None, record=None
):
    """Serve the fixture E-utilities responses and chapter pages.

    ``chapter`` overrides the chapter page body (str) or status (int);
    ``record`` collects every request for inspection.
    """

    def handler(request):
        if record is not None:
            record.append(request)
        path = request.url.path
        if path.endswith("/esearch.fcgi"):
            return httpx.Response(200, text=(FIXTURES / esearch).read_text())
        if path.endswith("/esummary.fcgi"):
            return httpx.Response(200, text=(FIXTURES / esummary).read_text())
        if re.fullmatch(r"/books/NBK\d+/", path):
            if isinstance(chapter, int):
                return httpx.Response(chapter)
            body = chapter
            if body is None:
                body = (FIXTURES / "chapter_NBK537131.html").read_text()
            return httpx.Response(200, text=body)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def scrape(cache_dir, transport=None, **kwargs):
    kwargs.setdefault("email", EMAIL)
    kwargs.setdefault("fetch_date", FETCH_DATE)
    return scrape_statpearls(
        cache_dir, transport=transport or make_transport(), **kwargs
    )


# --- enumeration -------------------------------------------------------------


def test_enumerate_chapters_parses_nbk_and_title():
    with httpx.Client(
        transport=make_transport(
            esearch="esearch_page.xml", esummary="esummary_sample.xml"
        )
    ) as client:
        refs = enumerate_chapters(client, email=EMAIL)
    assert len(refs) == 20
    assert refs[0] == ChapterRef(
        nbk="NBK626089", title="Suture Materials Used in Gynecologic Surgery"
    )
    assert refs[1] == ChapterRef(nbk="NBK625053", title="Lupus Panniculitis")
    assert all(re.fullmatch(r"NBK\d+", ref.nbk) for ref in refs)


def test_enumerate_chapters_skips_records_without_nbk(caplog):
    esummary = (
        (FIXTURES / "esummary_sample.xml")
        .read_text()
        .replace("NBK626089", "PMC9999999", 1)
    )

    def handler(request):
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, text=(FIXTURES / "esearch_page.xml").read_text())
        return httpx.Response(200, text=esummary)

    with (
        caplog.at_level(logging.WARNING, logger="compendium.statpearls"),
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
    ):
        refs = enumerate_chapters(client, email=EMAIL)
    # The NBK-less record is skipped and counted, never fatal.
    assert len(refs) == 19
    assert "NBK626089" not in {ref.nbk for ref in refs}
    assert any("1" in record.getMessage() for record in caplog.records)


def test_eutilities_requests_carry_tool_and_email():
    requests = []
    with httpx.Client(transport=make_transport(record=requests)) as client:
        enumerate_chapters(client, email=EMAIL, tool="arca")
    assert len(requests) == 2  # one esearch page + one esummary batch
    for request in requests:
        assert request.url.params["tool"] == "arca"
        assert request.url.params["email"] == EMAIL


def test_scrape_identifies_itself_on_every_request(tmp_path):
    requests = []
    scrape(tmp_path, transport=make_transport(record=requests))
    assert len(requests) == 3  # esearch + esummary + chapter page
    for request in requests:
        assert request.headers["User-Agent"].startswith("arca/1.0")
        assert EMAIL in request.headers["User-Agent"]
    for request in requests[:2]:  # the E-utilities calls
        assert request.url.params["tool"] == "arca"
        assert request.url.params["email"] == EMAIL


# --- scraping + verbatim rendering --------------------------------------------


def test_scrape_extracts_article_verbatim(tmp_path):
    pages = scrape(tmp_path)
    assert len(pages) == 1
    page = pages[0]
    assert page.path == f"chapters/{NBK}.html"
    assert page.title == CHAPTER_TITLE
    # Hash-guard: the emitted page embeds the fixture's article inner-HTML
    # with ONLY the permitted transformations applied (chrome strip +
    # href/src neutralization) — the same extract_article function is
    # applied to both sides, so any other alteration fails this test.
    fixture_html = (FIXTURES / "chapter_NBK537131.html").read_text()
    expected = extract_article(fixture_html, NBK).decode_contents()
    assert expected in page.html


def test_scrape_strips_chrome_and_external_links(tmp_path):
    (page,) = scrape(tmp_path)
    html = page.html
    for tag in ("script", "style", "nav", "form", "iframe"):
        assert f"<{tag}" not in html, tag
    # Offline rule: every surviving href is an in-page anchor; no src/srcset
    # survives at all (no media is staged).
    hrefs = re.findall(r'href="([^"]*)"', html)
    assert hrefs, "expected in-page anchors to survive"
    assert all(href.startswith("#") for href in hrefs)
    assert 'src="' not in html
    assert "srcset=" not in html
    assert 'href="http' not in html
    assert "ncbi.nlm.nih.gov" not in html


def test_extract_article_strips_chrome_inside_container():
    page = (
        "<html><body><div class='document'><div class='main-content'>"
        "<h1>Chapter</h1><script>evil()</script><nav>menu</nav>"
        "<form><input></form><iframe src='https://x.example'></iframe>"
        "<p>Body text with an <a href='https://example.org/x'>external "
        "link</a> and an <a href='#local'>anchor</a>.</p>"
        "<img src='fig1.jpg' alt='A figure'>"
        "</div></div></body></html>"
    )
    html = extract_article(page, "NBK1").decode_contents()
    for tag in ("script", "nav", "form", "iframe"):
        assert f"<{tag}" not in html, tag
    assert "evil()" not in html
    assert "Body text" in html
    assert "external link" in html  # anchor text survives neutralization
    assert 'href="#local"' in html
    assert 'href="http' not in html
    assert "A figure" in html  # alt text survives src removal
    assert "fig1.jpg" not in html


def test_extract_article_neutralizes_urlish_attributes():
    # Offline-rule enforcement beyond href/src/srcset: xlink:href (inline
    # SVG), poster, URL-valued data-* attributes, and inline styles
    # containing url(...) must not survive extraction.
    page = (
        "<html><body><div class='main-content'>"
        "<svg><a xlink:href='https://evil.example/x'><text>svg link</text></a></svg>"
        "<video poster='https://evil.example/p.jpg'></video>"
        "<div data-src='https://evil.example/lazy.jpg' data-note='keep me'>lazy</div>"
        "<p style='background: url(https://evil.example/bg.png)'>styled</p>"
        "<p style='color: red'>kept style</p>"
        "</div></body></html>"
    )
    html = extract_article(page, "NBK1").decode_contents()
    assert "xlink:href" not in html
    assert "poster" not in html
    assert "evil.example" not in html
    assert "url(" not in html
    assert "data-note" in html  # non-URL data-* attributes survive
    assert "color: red" in html  # non-url() styles survive
    assert "svg link" in html
    assert "lazy" in html
    assert "styled" in html


def test_scrape_missing_article_container_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr("compendium.statpearls.time.sleep", lambda _: None)
    transport = make_transport(chapter="<html><body><p>gated</p></body></html>")
    with pytest.raises(StatPearlsError, match=NBK):
        scrape(tmp_path, transport=transport)


def test_scrape_retries_past_an_intermittent_gate(tmp_path, monkeypatch):
    # NCBI's edge gate is intermittent: a gated response (200, no article
    # container) is retried with backoff and the real page is cached.
    monkeypatch.setattr("compendium.statpearls.time.sleep", lambda _: None)
    attempts = {"chapter": 0}
    fixture = make_transport()

    def handler(request):
        if re.fullmatch(r"/books/NBK\d+/", request.url.path):
            attempts["chapter"] += 1
            if attempts["chapter"] < 3:
                return httpx.Response(
                    200, text="<html><title>Checking your browser</title></html>"
                )
        return fixture.handler(request)

    pages = scrape(tmp_path, transport=httpx.MockTransport(handler))
    assert len(pages) == 1
    assert attempts["chapter"] == 3
    assert (tmp_path / "NBK537131.html").is_file()
    assert "Checking your browser" not in (tmp_path / "NBK537131.html").read_text()


def test_scrape_chapter_fetch_failure_names_nbk(tmp_path, monkeypatch):
    monkeypatch.setattr("compendium.statpearls.time.sleep", lambda _: None)
    with pytest.raises(StatPearlsError, match=NBK):
        scrape(tmp_path, transport=make_transport(chapter=500))


def test_scrape_uses_cache_no_second_request(tmp_path):
    requests = []
    transport = make_transport(record=requests)
    first = scrape(tmp_path, transport=transport)
    assert (tmp_path / "NBK537131.html").is_file()
    chapter_requests = [
        r for r in requests if re.fullmatch(r"/books/NBK\d+/", r.url.path)
    ]
    assert len(chapter_requests) == 1
    second = scrape(tmp_path, transport=transport)
    chapter_requests = [
        r for r in requests if re.fullmatch(r"/books/NBK\d+/", r.url.path)
    ]
    # Cache hit = no request: the chapter endpoint was hit exactly once
    # across both runs.
    assert len(chapter_requests) == 1
    assert [p.html for p in second] == [p.html for p in first]


def test_truncated_cache_entry_is_refetched_online(tmp_path):
    # A mid-write kill leaves a truncated <NBK>.html; the next online run
    # must heal it (delete + re-fetch), never fail on it forever.
    fixture = (FIXTURES / "chapter_NBK537131.html").read_text()
    (tmp_path / "NBK537131.html").write_text(fixture[:500])  # head only, no container
    requests = []
    pages = scrape(tmp_path, transport=make_transport(record=requests))
    assert len(pages) == 1
    chapter_requests = [
        r for r in requests if re.fullmatch(r"/books/NBK\d+/", r.url.path)
    ]
    assert len(chapter_requests) == 1  # the truncated entry was re-fetched
    healed = (tmp_path / "NBK537131.html").read_text()
    assert healed == fixture
    assert "Dermoscopy" in pages[0].html


def test_cache_writes_are_atomic(tmp_path, monkeypatch):
    # Cache entries land via temp-file + rename: the final path is never
    # written directly, and no .part file survives a successful run.
    writes = []
    real_write_text = Path.write_text

    def spy(self, *args, **kwargs):
        writes.append(self.name)
        return real_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", spy)
    scrape(tmp_path)
    assert "NBK537131.html.part" in writes
    assert "NBK537131.html" not in writes  # final path only via os.replace
    assert not list(tmp_path.glob("*.part"))
    assert "main-content" in (tmp_path / "NBK537131.html").read_text()


def test_attribution_footer_present(tmp_path):
    (page,) = scrape(tmp_path)
    assert (
        "From StatPearls (StatPearls Publishing LLC), CC BY-NC-ND 4.0, "
        f"fetched {FETCH_DATE}. Chapter reproduced unaltered." in page.html
    )


def test_rate_limit_caps_requests_per_second(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("compendium.statpearls.time.sleep", sleeps.append)
    scrape(tmp_path)
    # 3 requests (esearch, esummary, chapter): the first goes immediately,
    # each later one waits out the 3 rps interval (1/3 s).
    assert len(sleeps) == 2
    assert all(0.3 <= delay <= 1 / 3 for delay in sleeps)


def test_max_chapters_limits_fetch(tmp_path):
    requests = []
    transport = make_transport(
        esearch="esearch_page.xml", esummary="esummary_sample.xml", record=requests
    )
    pages = scrape(tmp_path, transport=transport, max_chapters=3)
    assert len(pages) == 3
    chapter_requests = [
        r for r in requests if re.fullmatch(r"/books/NBK\d+/", r.url.path)
    ]
    assert len(chapter_requests) == 3


def test_transient_429_is_retried_with_backoff(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr("compendium.statpearls.time.sleep", sleeps.append)
    attempts = {"chapter": 0}
    fixture = make_transport()

    def handler(request):
        if re.fullmatch(r"/books/NBK\d+/", request.url.path):
            attempts["chapter"] += 1
            if attempts["chapter"] < 3:
                return httpx.Response(429, headers={"Retry-After": "5"})
        return fixture.handler(request)

    pages = scrape(tmp_path, transport=httpx.MockTransport(handler))
    assert len(pages) == 1
    assert attempts["chapter"] == 3
    assert 5.0 in sleeps  # Retry-After honored
    # And a permanently failing endpoint still fails loudly.
    with pytest.raises(StatPearlsError, match=NBK):
        scrape(
            tmp_path / "second",
            transport=make_transport(chapter=429),
        )


def test_transport_errors_are_retried(tmp_path, monkeypatch):
    monkeypatch.setattr("compendium.statpearls.time.sleep", lambda _: None)
    attempts = {"chapter": 0}
    fixture = make_transport()

    def handler(request):
        if re.fullmatch(r"/books/NBK\d+/", request.url.path):
            attempts["chapter"] += 1
            if attempts["chapter"] < 3:
                raise httpx.ConnectError("server disconnected", request=request)
        return fixture.handler(request)

    pages = scrape(tmp_path, transport=httpx.MockTransport(handler))
    assert len(pages) == 1
    assert attempts["chapter"] == 3


def test_zero_enumerated_chapters_is_loud(tmp_path):
    empty = (
        '<?xml version="1.0"?><eSearchResult><Count>0</Count><IdList/></eSearchResult>'
    )
    fixture_transport = make_transport()

    def handler(request):
        if request.url.path.endswith("/esearch.fcgi"):
            return httpx.Response(200, text=empty)
        return fixture_transport.handler(request)

    with pytest.raises(StatPearlsError, match="zero chapters"):
        scrape(tmp_path, transport=httpx.MockTransport(handler))


# --- offline (--skip-fetch) posture --------------------------------------------


def test_offline_rebuilds_from_cache_without_requests(tmp_path):
    live = scrape(tmp_path)
    # Offline mode: no transport at all — chapters.json + cached pages only.
    offline = scrape_statpearls(
        tmp_path, email=EMAIL, offline=True, fetch_date=FETCH_DATE
    )
    assert [p.html for p in offline] == [p.html for p in live]


def test_offline_without_cache_is_loud(tmp_path):
    with pytest.raises(StatPearlsError, match="chapters.json"):
        scrape_statpearls(tmp_path / "empty", email=EMAIL, offline=True)


def test_offline_with_missing_cached_chapter_is_loud(tmp_path):
    scrape(tmp_path)
    (tmp_path / "NBK537131.html").unlink()
    with pytest.raises(StatPearlsError, match=NBK):
        scrape_statpearls(tmp_path, email=EMAIL, offline=True)
