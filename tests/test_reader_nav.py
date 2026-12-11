"""Bundle navigation model (reader wave Task 3).

``parse_index_nav`` is pure; ``load_book_nav`` talks to the kiwix upstream
through httpx.MockTransport (the conftest kill-switch forbids real
connections). App-level tests exercise the interception branch end to
end with a stubbed upstream.
"""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from compendium import reader
from compendium.web.app import create_app

BASE = "http://localhost:8080"

BORDEN_INDEX = """
<!DOCTYPE html>
<html><head><title>Borden index</title></head><body>
<h1>Borden's Clinical Examination 10e (2026)</h1>
<h2>Whole book</h2>
<ul>
  <li><a href="A/whole_book.epub">Whole book (EPUB)</a></li>
</ul>
<h2>Section I: The History</h2>
<ul>
  <li><a href="A/bordens_ch01_history.pdf">Chapter 1 — Interviewing &amp; History</a></li>
  <li><a href="A/bordens_ch02_symptoms.pdf"><b>Chapter 2:</b> <span>Symptoms</span></a></li>
</ul>
<h2>Section II: The Examination</h2>
<ul>
  <li><a href="A/bordens_ch03_general.pdf">Chapter 3 — General Examination</a></li>
  <li><a href="A/bordens_ch04_skin.pdf">Chapter 4 — Skin</a></li>
</ul>
</body></html>
"""

# OCW-style: table layout, "./"-relative and absolute /content hrefs,
# noise links (external site, fragment-only, empty href, mailto) that the
# nav must drop.
OCW_INDEX = """
<!DOCTYPE html>
<html><head><title>OCW index</title></head><body>
<table>
  <tr><td><a href="./courses/18-01/index.html">Course home</a></td></tr>
  <tr><td><a href="./resources/mit18_01_ch01_complete.pdf">Chapter 1 (complete)</a></td></tr>
  <tr><td><a href="resources/mit18_01_ch02_notes.pdf">Chapter 2 notes</a></td></tr>
  <tr><td><a href="/content/ocw_18.01/resources/mit18_01_ch03.pdf">Chapter 3</a></td></tr>
  <tr><td><a href="https://ocw.mit.edu/terms">MIT terms (external)</a></td></tr>
  <tr><td><a href="#top">Back to top</a></td></tr>
  <tr><td><a href="">Empty href</a></td></tr>
  <tr><td><a href="mailto:help@example.org">Email us</a></td></tr>
  <tr><td><a href="resources/figure%20one.png"><img src="fig.png" alt="figure"></a></td></tr>
</table>
</body></html>
"""

BORDEN_URL = BASE + "/content/borden_en_2026-11/"
OCW_URL = BASE + "/content/ocw_18.01/"


def run(coro):
    return asyncio.run(coro)


# --- parse_index_nav: Borden-like bundle ------------------------------------


def test_borden_index_entries_resolve_and_titles():
    nav = reader.parse_index_nav(
        BORDEN_INDEX,
        BORDEN_URL,
        "/content/borden_en_2026-11/A/bordens_ch03_general.pdf",
    )
    titles = [entry["title"] for entry in nav]
    assert titles == [
        "Whole book (EPUB)",
        "Chapter 1 — Interviewing & History",
        "Chapter 2: Symptoms",
        "Chapter 3 — General Examination",
        "Chapter 4 — Skin",
    ]
    assert [entry["href"] for entry in nav] == [
        "/content/borden_en_2026-11/A/whole_book.epub",
        "/content/borden_en_2026-11/A/bordens_ch01_history.pdf",
        "/content/borden_en_2026-11/A/bordens_ch02_symptoms.pdf",
        "/content/borden_en_2026-11/A/bordens_ch03_general.pdf",
        "/content/borden_en_2026-11/A/bordens_ch04_skin.pdf",
    ]
    assert [entry["is_current"] for entry in nav] == [
        False,
        False,
        False,
        True,
        False,
    ]


def test_borden_current_marked_exact():
    nav = reader.parse_index_nav(
        BORDEN_INDEX,
        BORDEN_URL,
        "/content/borden_en_2026-11/A/bordens_ch04_skin.pdf",
    )
    current = [entry["href"] for entry in nav if entry["is_current"]]
    assert current == ["/content/borden_en_2026-11/A/bordens_ch04_skin.pdf"]


# --- parse_index_nav: OCW-like bundle ----------------------------------------


def test_ocw_index_resolves_mixed_href_styles():
    nav = reader.parse_index_nav(
        OCW_INDEX, OCW_URL, "/content/ocw_18.01/never-current.pdf"
    )
    assert [(e["title"], e["href"]) for e in nav] == [
        ("Course home", "/content/ocw_18.01/courses/18-01/index.html"),
        (
            "Chapter 1 (complete)",
            "/content/ocw_18.01/resources/mit18_01_ch01_complete.pdf",
        ),
        ("Chapter 2 notes", "/content/ocw_18.01/resources/mit18_01_ch02_notes.pdf"),
        ("Chapter 3", "/content/ocw_18.01/resources/mit18_01_ch03.pdf"),
        ("figure one.png", "/content/ocw_18.01/resources/figure one.png"),
    ]


def test_ocw_index_drops_noise_links():
    nav = reader.parse_index_nav(OCW_INDEX, OCW_URL, "/content/ocw_18.01/x.pdf")
    hrefs = [entry["href"] for entry in nav]
    assert not any(h.startswith("http") for h in hrefs)
    assert not any(h.startswith("#") for h in hrefs)
    assert not any(h.startswith("mailto:") for h in hrefs)
    assert all(h.startswith("/content/ocw_18.01/") for h in hrefs)


def test_ocw_absolute_content_href_marks_current():
    nav = reader.parse_index_nav(
        OCW_INDEX, OCW_URL, "/content/ocw_18.01/resources/mit18_01_ch03.pdf"
    )
    assert [e["href"] for e in nav if e["is_current"]] == [
        "/content/ocw_18.01/resources/mit18_01_ch03.pdf"
    ]


def test_img_only_anchor_title_falls_back_to_filename():
    nav = reader.parse_index_nav(OCW_INDEX, OCW_URL, "/content/ocw_18.01/x.pdf")
    figure = nav[-1]
    assert figure["title"] == "figure one.png"


# --- current-marking variants -------------------------------------------------


def test_current_marked_for_dotdot_relative_href():
    # Index lives in A/ but the current document is in B/.
    html = '<a href="../B/chapter_2.pdf">Chapter 2</a><a href="../B/chapter_3.pdf">Chapter 3</a>'
    nav = reader.parse_index_nav(
        html,
        BASE + "/content/book/A/index.html",
        "/content/book/B/chapter_2.pdf",
    )
    assert [e["is_current"] for e in nav] == [True, False]


def test_current_index_html_equivalence():
    # current document IS the index page; entries pointing at the
    # directory or at index.html both count.
    html = '<a href="./">Home</a><a href="index.html">Home (explicit)</a><a href="other.pdf">Other</a>'
    nav = reader.parse_index_nav(
        html,
        BASE + "/content/book/A/index.html",
        "/content/book/A/index.html",
    )
    assert [e["is_current"] for e in nav] == [True, True, False]


def test_current_unquoted_and_raw_stripped():
    html = (
        '<a href="ch%201.pdf?raw=1">Chapter 1</a>'
        '<a href="ch%201.pdf?raw=0">Chapter 1 (raw=0)</a>'
    )
    nav = reader.parse_index_nav(
        html,
        BASE + "/content/book/A/",
        "/content/book/A/ch%201.pdf",
    )
    # raw=1 is stripped for identity; raw=0 is a different document URL.
    assert [e["is_current"] for e in nav] == [True, False]


def test_current_ignores_fragment():
    nav = reader.parse_index_nav(
        '<a href="ch1.pdf#page=3">Chapter 1 p3</a>',
        BASE + "/content/book/A/",
        "/content/book/A/ch1.pdf",
    )
    assert nav[0]["is_current"] is True


def test_no_current_entry_when_document_not_in_index():
    nav = reader.parse_index_nav(
        BORDEN_INDEX,
        BORDEN_URL,
        "/content/borden_en_2026-11/A/unlisted_extra.pdf",
    )
    assert all(not entry["is_current"] for entry in nav)


def test_parse_error_yields_empty_nav():
    class ExplodingParser(reader._AnchorParser):
        def feed(self, data):
            raise ValueError("boom")

    monkey_htm = "<a href='x.pdf'>x</a>"
    original = reader._AnchorParser
    reader._AnchorParser = ExplodingParser
    try:
        assert reader.parse_index_nav(monkey_htm, BORDEN_URL, "/content/b/x.pdf") == []
    finally:
        reader._AnchorParser = original


def test_malformed_html_still_parses():
    html = "<a href='a.pdf'>A<a href='b.pdf'>B</ul><<>>"
    nav = reader.parse_index_nav(html, BASE + "/content/book/", "/content/book/a.pdf")
    assert any(e["href"].endswith("a.pdf") and e["is_current"] for e in nav)


# --- load_book_nav: fetch, cache, failures ------------------------------------


def index_handler(html, book="borden_en_2026-11", counter=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if counter is not None:
            counter.append(request.url.path)
        if request.url.path == f"/content/{book}/":
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        return httpx.Response(404)

    return handler


def test_load_book_nav_fetches_and_marks_current():
    cache: dict = {}
    nav = run(
        reader.load_book_nav(
            "borden_en_2026-11/A/bordens_ch01_history.pdf",
            base_url=BASE,
            transport=httpx.MockTransport(index_handler(BORDEN_INDEX)),
            cache=cache,
        )
    )
    assert len(nav) == 5
    assert nav[1]["is_current"] is True
    assert list(cache) == [(BASE, "borden_en_2026-11")]


def test_load_book_nav_defaults_current_href_to_the_document():
    nav = run(
        reader.load_book_nav(
            "borden_en_2026-11/A/bordens_ch03_general.pdf",
            base_url=BASE,
            transport=httpx.MockTransport(index_handler(BORDEN_INDEX)),
            cache={},
        )
    )
    assert [e["href"] for e in nav if e["is_current"]] == [
        "/content/borden_en_2026-11/A/bordens_ch03_general.pdf"
    ]


def test_load_book_nav_cache_hit_skips_second_fetch():
    counter: list = []
    transport = httpx.MockTransport(
        index_handler(BORDEN_INDEX, counter=counter)
    )
    cache: dict = {}
    kwargs = {"base_url": BASE, "transport": transport, "cache": cache}
    run(reader.load_book_nav("borden_en_2026-11/A/x.pdf", **kwargs))
    nav2 = run(reader.load_book_nav("borden_en_2026-11/A/y.pdf", **kwargs))
    assert counter == ["/content/borden_en_2026-11/"]  # one fetch, two docs
    assert len(nav2) == 5


def test_load_book_nav_different_books_fetch_separately():
    counter: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        counter.append(request.url.path)
        return httpx.Response(200, text=BORDEN_INDEX, headers={"content-type": "text/html"})

    kwargs = {
        "base_url": BASE,
        "transport": httpx.MockTransport(handler),
        "cache": {},
    }
    run(reader.load_book_nav("book_one/A/x.pdf", **kwargs))
    run(reader.load_book_nav("book_two/A/x.pdf", **kwargs))
    assert counter == ["/content/book_one/", "/content/book_two/"]


def test_load_book_nav_redirect_resolves_entries_against_final_url():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/content/book/":
            return httpx.Response(
                302, headers={"location": "/content/book/A/index.html"}
            )
        if request.url.path == "/content/book/A/index.html":
            return httpx.Response(
                200,
                text='<a href="ch1.pdf">Chapter 1</a><a href="../B/ch2.pdf">Chapter 2</a>',
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    nav = run(
        reader.load_book_nav(
            "book/A/ch1.pdf",
            base_url=BASE,
            transport=httpx.MockTransport(handler),
            cache={},
        )
    )
    assert [(e["href"], e["is_current"]) for e in nav] == [
        ("/content/book/A/ch1.pdf", True),
        ("/content/book/B/ch2.pdf", False),
    ]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404),
        httpx.Response(500),
        httpx.Response(200, text="plain", headers={"content-type": "text/plain"}),
        httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}),
        httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"}),
    ],
    ids=["404", "500", "text-plain", "pdf-content-type", "html-no-anchors"],
)
def test_load_book_nav_failures_yield_empty_nav(response):
    counter: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        counter.append(request.url.path)
        return response

    kwargs = {
        "base_url": BASE,
        "transport": httpx.MockTransport(handler),
        "cache": {},
    }
    nav1 = run(reader.load_book_nav("book/A/x.pdf", **kwargs))
    nav2 = run(reader.load_book_nav("book/A/y.pdf", **kwargs))
    assert nav1 == [] and nav2 == []
    # Failures are NOT cached: every render retries (a kiwix that comes
    # back appears without a reboot). No-anchors success IS cached above.
    expected_requests = 1 if response.headers.get("content-type") == "text/html" else 2
    assert len(counter) == expected_requests


def test_load_book_nav_transport_error_yields_empty_nav():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("kiwix down", request=request)

    nav = run(
        reader.load_book_nav(
            "book/A/x.pdf",
            base_url=BASE,
            transport=httpx.MockTransport(handler),
            cache={},
        )
    )
    assert nav == []


def test_load_book_nav_empty_book_path():
    nav = run(reader.load_book_nav("", base_url=BASE, cache={}))
    assert nav == []


# --- build_reader_context with nav --------------------------------------------


def test_build_reader_context_carries_nav_and_availability():
    nav = [{"title": "Ch 1", "href": "/content/b/A/ch1.pdf", "is_current": True}]
    ctx = reader.build_reader_context("/content/b/A/ch1.pdf", "", {}, nav=nav)
    assert ctx["nav"] == nav
    assert ctx["nav_available"] is True

    ctx = reader.build_reader_context("/content/b/A/ch1.pdf", "", {})
    assert ctx["nav"] == []
    assert ctx["nav_available"] is False

    ctx = reader.build_reader_context("/content/b/A/ch1.pdf", "", {}, nav=[])
    assert ctx["nav_available"] is False


# --- App wiring: nav through the interception branch ----------------------------

PDF_PATH = "/content/borden_en_2026-11/A/bordens_ch01_history.pdf"
PDF_BYTES = b"%PDF-1.4\n" + bytes(range(256)) * 4
BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "formulary.db"


def counting_stub(counter):
    def handler(request: httpx.Request) -> httpx.Response:
        counter.append(request.url.path)
        if request.url.path == "/content/borden_en_2026-11/":
            return httpx.Response(
                200, text=BORDEN_INDEX, headers={"content-type": "text/html"}
            )
        if request.url.path == "/content/borden_en_2026-11/A/bordens_ch01_history.pdf":
            return httpx.Response(
                200, content=PDF_BYTES, headers={"content-type": "application/pdf"}
            )
        return httpx.Response(404)

    return handler


def test_reader_fetches_book_index_once_for_renders(db_path):
    counter: list = []
    app = create_app(
        db_path,
        kiwix_base_url=BASE,
        kiwix_transport=httpx.MockTransport(counting_stub(counter)),
    )
    client = TestClient(app)
    for _ in range(3):
        page = client.get(PDF_PATH, headers={"accept": BROWSER_ACCEPT})
        assert page.status_code == 200
        assert 'class="reader"' in page.text
    assert counter.count("/content/borden_en_2026-11/") == 1  # per-book cache


def test_reader_renders_without_sidebar_when_index_missing(db_path):
    # The whole upstream is down: the shell still renders (200), only the
    # nav degrades to empty. This supersedes R10's "no upstream touch":
    # the nav fetch fails soft instead of being absent.
    app = create_app(
        db_path,
        kiwix_base_url=BASE,
        kiwix_transport=httpx.MockTransport(lambda r: httpx.Response(503)),
    )
    client = TestClient(app)
    page = client.get(PDF_PATH, headers={"accept": BROWSER_ACCEPT})
    assert page.status_code == 200
    assert 'class="reader"' in page.text


def test_load_book_nav_unbuildable_url_yields_empty_nav():
    # A book segment with a raw control char makes the index URL
    # unbuildable: httpx raises InvalidURL, which inherits from Exception
    # (NOT httpx.HTTPError), so it must be caught explicitly — the nav
    # degrades to empty exactly like any other upstream failure.
    nav = run(
        reader.load_book_nav(
            "bad\rbook/A/x.pdf",
            base_url=BASE,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200)
            ),
        )
    )
    assert nav == []
