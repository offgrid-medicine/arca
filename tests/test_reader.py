"""Reader routing + settings (reader wave Task 2).

All tests are offline: the decision helpers are pure, and the app-level
tests stub kiwix with httpx.MockTransport (the conftest kill-switch
forbids real connections).
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from compendium import reader
from compendium.web.app import create_app


# Reader routes never query the formulary; the app only needs a path it
# can lazily connect to.
@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "formulary.db"

BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;"
    "q=0.9,image/avif,image/webp,*/*;q=0.8"
)

PDF_PATH = "/content/borden_en_2026-11/A/clinical_exam_chapter_1.pdf"


# --- wants_reader: the spec's interception decision table ------------------

DECISION_TABLE = [
    # (path, query, method, accept, expected)
    (PDF_PATH, {}, "GET", BROWSER_ACCEPT, True),
    ("/content/book/A/whole_book.epub", {}, "GET", BROWSER_ACCEPT, True),
    # Extension match is case-insensitive.
    ("/content/book/A/chapter.PDF", {}, "GET", BROWSER_ACCEPT, True),
    ("/content/book/A/whole_book.EPUB", {}, "GET", BROWSER_ACCEPT, True),
    ("/content/book/A/Mixed.Pdf", {}, "GET", BROWSER_ACCEPT, True),
    # raw=1 opts out, alone or combined with other params.
    (PDF_PATH, {"raw": "1"}, "GET", BROWSER_ACCEPT, False),
    (PDF_PATH, {"foo": "x", "raw": "1"}, "GET", BROWSER_ACCEPT, False),
    # raw with any other value does NOT opt out.
    (PDF_PATH, {"raw": "0"}, "GET", BROWSER_ACCEPT, True),
    (PDF_PATH, {"raw": "yes"}, "GET", BROWSER_ACCEPT, True),
    # HEAD (and anything that is not GET) always passes through raw.
    (PDF_PATH, {}, "HEAD", BROWSER_ACCEPT, False),
    (PDF_PATH, {}, "head", BROWSER_ACCEPT, False),
    (PDF_PATH, {}, "POST", BROWSER_ACCEPT, False),
    # Method match is case-insensitive.
    (PDF_PATH, {}, "get", BROWSER_ACCEPT, True),
    # Non-document paths are never intercepted.
    ("/content/book/A/index.html", {}, "GET", BROWSER_ACCEPT, False),
    ("/content/book/A/figure.png", {}, "GET", BROWSER_ACCEPT, False),
    ("/content/book/A/notes.mobi", {}, "GET", BROWSER_ACCEPT, False),
    ("/content/book/A/notpdf", {}, "GET", BROWSER_ACCEPT, False),
    ("/content/book/A/pdfx", {}, "GET", BROWSER_ACCEPT, False),
    ("/content/book/A/.pdf", {}, "GET", BROWSER_ACCEPT, True),
    # Accept must include text/html or */*.
    (PDF_PATH, {}, "GET", "*/*", True),
    (PDF_PATH, {}, "GET", "text/html", True),
    (PDF_PATH, {}, "GET", "text/html;q=0.9", True),
    (PDF_PATH, {}, "GET", "application/xhtml+xml, text/html;q=0.8", True),
    # XHR/fetch / API clients pass through raw.
    (PDF_PATH, {}, "GET", "application/json", False),
    (PDF_PATH, {}, "GET", "application/pdf", False),
    (PDF_PATH, {}, "GET", "text/*", False),
    (PDF_PATH, {}, "GET", "application/json, text/plain", False),
    # A missing Accept header means "not a browser".
    (PDF_PATH, {}, "GET", "", False),
]


@pytest.mark.parametrize("path,query,method,accept,expected", DECISION_TABLE)
def test_wants_reader_decision_table(path, query, method, accept, expected):
    assert reader.wants_reader(path, query, method, accept) is expected


def test_wants_reader_accepts_raw_query_string():
    # The helper also accepts a raw query string (with or without "?").
    assert reader.wants_reader(PDF_PATH, "raw=1", "GET", BROWSER_ACCEPT) is False
    assert reader.wants_reader(PDF_PATH, "?raw=1", "GET", BROWSER_ACCEPT) is False
    assert reader.wants_reader(PDF_PATH, "foo=x&raw=1", "GET", BROWSER_ACCEPT) is False
    assert reader.wants_reader(PDF_PATH, "foo=x&raw=0", "GET", BROWSER_ACCEPT) is True
    assert reader.wants_reader(PDF_PATH, "", "GET", BROWSER_ACCEPT) is True


# --- reader_settings --------------------------------------------------------

SETTINGS_TABLE = [
    # (env, expected theme, expected sidebar)
    ({}, "system", "open"),
    ({"ARCA_READER_THEME": "light"}, "light", "open"),
    ({"ARCA_READER_THEME": "dark"}, "dark", "open"),
    ({"ARCA_READER_THEME": "system"}, "system", "open"),
    ({"ARCA_READER_SIDEBAR": "closed"}, "system", "closed"),
    ({"ARCA_READER_SIDEBAR": "open"}, "system", "open"),
    (
        {"ARCA_READER_THEME": "dark", "ARCA_READER_SIDEBAR": "closed"},
        "dark",
        "closed",
    ),
    # Values are matched case-insensitively, whitespace-tolerantly.
    ({"ARCA_READER_THEME": "Dark"}, "dark", "open"),
    ({"ARCA_READER_THEME": " dark "}, "dark", "open"),
    ({"ARCA_READER_SIDEBAR": "CLOSED"}, "system", "closed"),
    # Invalid values fall back to the defaults, never an error.
    ({"ARCA_READER_THEME": "neon"}, "system", "open"),
    ({"ARCA_READER_THEME": ""}, "system", "open"),
    ({"ARCA_READER_SIDEBAR": "yes"}, "system", "open"),
    ({"ARCA_READER_SIDEBAR": ""}, "system", "open"),
]


@pytest.mark.parametrize("env,theme,sidebar", SETTINGS_TABLE)
def test_reader_settings_resolution(monkeypatch, env, theme, sidebar):
    for var in ("ARCA_READER_THEME", "ARCA_READER_SIDEBAR"):
        monkeypatch.delenv(var, raising=False)
    settings = reader.reader_settings(env)
    assert settings.theme == theme
    assert settings.sidebar == sidebar


# --- build_reader_context (Task 2 seam; Task 3 adds nav) --------------------


def test_build_reader_context_settings_and_raw_url():
    env = {"ARCA_READER_THEME": "dark", "ARCA_READER_SIDEBAR": "closed"}
    ctx = reader.build_reader_context(PDF_PATH, "lang=es", env)
    assert ctx["settings"] == reader.ReaderSettings(theme="dark", sidebar="closed")
    assert ctx["theme"] == "dark"
    assert ctx["sidebar_default"] == "closed"
    assert ctx["raw_url"] == PDF_PATH + "?lang=es&raw=1"
    assert ctx["nav"] == []  # Task 3 seam


def test_build_reader_context_raw_url_replaces_existing_raw():
    ctx = reader.build_reader_context(PDF_PATH, "raw=0&foo=x", {})
    assert ctx["raw_url"] == PDF_PATH + "?foo=x&raw=1"


def test_title_from_path_humanizes_the_filename():
    assert reader.title_from_path(PDF_PATH) == "clinical exam chapter 1"
    assert reader.title_from_path("/content/book/A/whole_book.epub") == "whole book"
    assert reader.title_from_path("/content/book/A/Chapter-2.PDF") == "Chapter-2"
    assert reader.title_from_path("/content/book/A/100%20ways.pdf") == "100 ways"
    assert reader.title_from_path("/content/book/A/") == "document"
    assert reader.title_from_path("") == "document"


# --- App wiring: interception in /content/ -----------------------------------

PDF_BYTES = b"%PDF-1.4\n" + bytes(range(256)) * 16


def kiwix_stub(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/content/borden_en_2026-11/A/clinical_exam_chapter_1.pdf":
        return httpx.Response(
            200, content=PDF_BYTES, headers={"content-type": "application/pdf"}
        )
    if path == "/content/borden_en_2026-11/A/whole_book.epub":
        return httpx.Response(
            200, content=b"EPUB\x00" * 64, headers={"content-type": "application/epub+zip"}
        )
    return httpx.Response(404)


@pytest.fixture
def client(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(kiwix_stub),
    )
    return TestClient(app)


def test_pdf_get_renders_reader_shell(client):
    page = client.get(PDF_PATH)
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert 'class="reader"' in page.text
    assert "clinical exam chapter 1" in page.text
    assert f'data-raw-url="{PDF_PATH}?raw=1"' in page.text
    assert f'href="{PDF_PATH}?raw=1"' in page.text


def test_epub_get_renders_reader_shell(client):
    page = client.get("/content/borden_en_2026-11/A/whole_book.epub")
    assert page.status_code == 200
    assert 'class="reader"' in page.text


def test_raw_passthrough_is_byte_identical(client):
    page = client.get(PDF_PATH, params={"raw": "1"})
    assert page.status_code == 200
    assert page.content == PDF_BYTES
    assert page.headers["content-type"] == "application/pdf"
    assert b"reader" not in page.content[:64]


def test_head_passes_through_raw(client):
    page = client.head(PDF_PATH)
    assert page.status_code == 200
    assert page.headers["content-type"] == "application/pdf"
    assert 'class="reader"' not in page.text


def test_xhr_accept_passes_through_raw(client):
    page = client.get(PDF_PATH, headers={"accept": "application/json"})
    assert page.status_code == 200
    assert page.content == PDF_BYTES
    assert 'class="reader"' not in page.text


def test_reader_settings_env_overrides_render_into_shell(client, monkeypatch):
    monkeypatch.setenv("ARCA_READER_THEME", "dark")
    monkeypatch.setenv("ARCA_READER_SIDEBAR", "closed")
    page = client.get(PDF_PATH)
    assert 'data-theme="dark"' in page.text
    assert 'data-sidebar-default="closed"' in page.text

    monkeypatch.setenv("ARCA_READER_THEME", "banana")
    page = client.get(PDF_PATH)
    assert 'data-theme="system"' in page.text


def test_reader_shell_is_not_upstream_proxied(db_path):
    # A 503ing upstream must not break the reader shell: the nav fetch
    # (Task 3) degrades to an empty nav on any upstream failure, and the
    # document itself still streams from ?raw=1 (here: 502/503 passthrough
    # per upstream status).
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(
            lambda request: httpx.Response(503)
        ),
    )
    client = TestClient(app)
    page = client.get(PDF_PATH)
    assert page.status_code == 200
    assert 'class="reader"' in page.text
    raw = client.get(PDF_PATH, params={"raw": "1"})
    assert raw.status_code == 503


# --- Final-review regressions: guard ordering + InvalidURL handling --------


def test_dot_segment_document_path_404s_before_interception(db_path):
    # The dot-segment guard used to run AFTER the reader interception, so
    # GET /content/%2e%2e/x.pdf with a browser Accept rendered a 200 reader
    # shell — and the nav fetch for the "book" normalized to kiwix's root,
    # silently dropping parse_index_nav's prefix filter. Dot-segments are
    # never legitimate article paths: 404, upstream never contacted.
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path)
        return httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )

    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(handler),
    )
    client = TestClient(app)
    page = client.get(
        "/content/%2e%2e/x.pdf", headers={"accept": BROWSER_ACCEPT}
    )
    assert page.status_code == 404
    assert 'class="reader"' not in page.text
    assert seen == []


def test_control_char_book_segment_renders_shell_with_empty_nav(db_path):
    # A raw control char in the book segment (e.g. %0d, percent-decoded by
    # Starlette) makes the nav URL unbuildable; httpx.InvalidURL inherits
    # from Exception, not HTTPError, so it escaped the failure handler and
    # surfaced as a 500. It must degrade to the empty-nav reader shell.
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(
            lambda request: httpx.Response(200)
        ),
    )
    client = TestClient(app)
    page = client.get(
        "/content/bad%0db/A/x.pdf", headers={"accept": BROWSER_ACCEPT}
    )
    assert page.status_code == 200
    assert 'class="reader"' in page.text
