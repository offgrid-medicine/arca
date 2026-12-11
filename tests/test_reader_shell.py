"""Reader shell: chrome, theme, sidebar, PDF.js + epub.js wiring (Tasks 4-5).

JS behavior is exercised live in Task 6's VM smoke; these tests pin the
server-rendered shell (structure, strings, hooks, vendored references) and
the new pure helpers. All offline: app-level tests stub kiwix with
httpx.MockTransport (the conftest kill-switch forbids real connections).
"""

import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import compendium.web.app as web_app_module
from compendium import reader
from compendium.web.app import create_app

STATIC_DIR = Path(web_app_module.__file__).parent / "static"

BASE = "http://localhost:8080"
ORIGIN = "http://testserver"

BOOK = "borden_en_2026-11"
CH1 = "/content/borden_en_2026-11/A/bordens_ch01_history.pdf"
EPUB = "/content/borden_en_2026-11/A/whole_book.epub"

BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"

PDF_BYTES = b"%PDF-1.4\n" + bytes(range(256)) * 4

BORDEN_INDEX = """
<!DOCTYPE html>
<html><head><title>Borden index</title></head><body>
<ul>
  <li><a href="A/whole_book.epub">Whole book (EPUB)</a></li>
  <li><a href="A/bordens_ch01_history.pdf">Chapter 1 — Interviewing &amp; History</a></li>
  <li><a href="A/bordens_ch02_symptoms.pdf">Chapter 2 — Symptoms</a></li>
</ul>
</body></html>
"""


# --- pure helpers ------------------------------------------------------------


@pytest.mark.parametrize(
    "path,expected",
    [
        ("borden_en_2026-11/A/ch1.pdf", "/content/borden_en_2026-11/"),
        ("book", "/content/book/"),
        ("book/", "/content/book/"),
        ("", "/content/"),
    ],
)
def test_bundle_url(path, expected):
    assert reader.bundle_url(path) == expected


@pytest.mark.parametrize(
    "referer,path,expected",
    [
        # Same-origin page inside the document's own book → that page.
        (ORIGIN + "/content/book/A/index.html", "book/A/ch1.pdf", "/content/book/A/index.html"),
        (ORIGIN + "/content/book/", "book/A/ch1.pdf", "/content/book/"),
        # Query/fragment dropped: the back link targets the page itself.
        (ORIGIN + "/content/book/A/?x=1#y", "book/A/ch1.pdf", "/content/book/A/"),
        # Cross-origin, other book, hub page, garbage → None (bundle root).
        ("http://evil.example/content/book/A/", "book/A/ch1.pdf", None),
        (ORIGIN + "/content/other/A/index.html", "book/A/ch1.pdf", None),
        (ORIGIN + "/search?q=x", "book/A/ch1.pdf", None),
        (ORIGIN + "/", "book/A/ch1.pdf", None),
        ("", "book/A/ch1.pdf", None),
        ("not a url", "book/A/ch1.pdf", None),
        # A document with no book segment matches nothing.
        (ORIGIN + "/content/book/A/", "", None),
    ],
)
def test_referer_back_url(referer, path, expected):
    assert reader.referer_back_url(referer, path, ORIGIN) == expected


def test_context_title_prefers_current_nav_entry():
    nav = [
        {"title": "Chapter 1 — Interviewing & History", "href": CH1, "is_current": True},
        {"title": "Chapter 2 — Symptoms", "href": "/content/b/A/bordens_ch02_symptoms.pdf", "is_current": False},
    ]
    ctx = reader.build_reader_context(CH1, "", {}, nav=nav)
    assert ctx["title"] == "Chapter 1 — Interviewing & History"


def test_context_title_falls_back_to_filename():
    ctx = reader.build_reader_context(CH1, "", {})
    assert ctx["title"] == "bordens ch01 history"


def test_context_format_from_suffix():
    assert reader.build_reader_context(CH1, "", {})["format"] == "pdf"
    assert reader.build_reader_context(EPUB, "", {})["format"] == "epub"
    assert reader.build_reader_context("/content/b/A/notes.mobi", "", {})["format"] == "other"
    assert reader.build_reader_context("/content/b/A/", "", {})["format"] == "other"


# --- app-level shell rendering ------------------------------------------------


def kiwix_stub(request: httpx.Request) -> httpx.Response:
    if request.url.path == f"/content/{BOOK}/":
        return httpx.Response(
            200, text=BORDEN_INDEX, headers={"content-type": "text/html"}
        )
    if request.url.path in (CH1, EPUB):
        return httpx.Response(
            200, content=PDF_BYTES, headers={"content-type": "application/pdf"}
        )
    return httpx.Response(404)


@pytest.fixture
def db_path(tmp_path):
    # Reader routes never query the formulary; the app only needs a path.
    return tmp_path / "formulary.db"


@pytest.fixture
def client(db_path, monkeypatch):
    for var in ("ARCA_READER_THEME", "ARCA_READER_SIDEBAR"):
        monkeypatch.delenv(var, raising=False)
    app = create_app(
        db_path,
        kiwix_base_url=BASE,
        kiwix_transport=httpx.MockTransport(kiwix_stub),
    )
    return TestClient(app)


def test_shell_chrome_renders(client):
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert page.status_code == 200
    # Topbar chrome: back, sidebar toggle, title, download, theme, lang.
    assert 'class="reader-back"' in page.text
    assert 'class="reader-sidebar-toggle"' in page.text
    assert 'class="reader-download"' in page.text
    assert f'href="{CH1}?raw=1"' in page.text
    assert 'download>' in page.text
    for option in ("light", "dark", "system"):
        assert f'data-theme-option="{option}"' in page.text
    assert 'class="reader-lang-toggle"' in page.text


def test_shell_title_comes_from_current_nav_entry(client):
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    # The bundle's own name for the document, not the raw filename.
    assert "<title>Chapter 1 — Interviewing &amp; History</title>" in page.text
    assert 'class="reader-title"' in page.text


def test_shell_sidebar_lists_nav_with_current_marked(client):
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert 'id="reader-sidebar"' in page.text
    assert 'class="reader-scrim"' in page.text
    assert 'aria-current="page"' in page.text
    assert 'class="current"' in page.text
    assert "/content/borden_en_2026-11/A/whole_book.epub" in page.text
    assert "/content/borden_en_2026-11/A/bordens_ch02_symptoms.pdf" in page.text
    # Exactly one current entry (the document itself).
    assert page.text.count('aria-current="page"') == 1


def test_shell_hides_sidebar_chrome_without_nav(db_path):
    app = create_app(
        db_path,
        kiwix_base_url=BASE,
        kiwix_transport=httpx.MockTransport(lambda r: httpx.Response(503)),
    )
    page = TestClient(app).get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert page.status_code == 200
    assert 'id="reader-sidebar"' not in page.text
    assert 'reader-sidebar-toggle' not in page.text
    assert 'class="reader-scrim"' not in page.text


def test_shell_back_link_prefers_same_book_referer(client):
    page = client.get(
        CH1,
        headers={
            "accept": BROWSER_ACCEPT,
            "referer": ORIGIN + f"/content/{BOOK}/A/index.html",
        },
    )
    assert 'href="/content/borden_en_2026-11/A/index.html"' in page.text


def test_shell_back_link_falls_back_to_bundle_root(client):
    # A hub referer is not a bundle page: back goes to the book root,
    # which kiwix redirects onto the book's main page.
    page = client.get(
        CH1,
        headers={"accept": BROWSER_ACCEPT, "referer": ORIGIN + "/search?q=x"},
    )
    assert 'href="/content/borden_en_2026-11/"' in page.text
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert 'href="/content/borden_en_2026-11/"' in page.text


def test_shell_chrome_strings_bilingual(client):
    en = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert ">Contents</button>" in en.text
    assert ">Download</a>" in en.text
    assert ">Dark</button>" in en.text
    es = client.get(
        CH1, params={"lang": "es"}, headers={"accept": BROWSER_ACCEPT}
    )
    assert 'lang="es"' in es.text
    assert ">Contenido</button>" in es.text
    assert ">Descargar</a>" in es.text
    assert ">Oscuro</button>" in es.text
    assert 'href="' + CH1 + '?lang=en"' in es.text  # toggle back to English
    assert "Volver al libro" in es.text


def test_shell_epub_renders_rendition_wiring(client):
    page = client.get(EPUB, headers={"accept": BROWSER_ACCEPT})
    assert page.status_code == 200
    assert 'data-format="epub"' in page.text
    # The epub.js runtime + its jszip dependency load before reader.js,
    # both vendored and same-origin (jszip is epub.js's external UMD dep).
    jszip_at = page.text.index("/static/vendor/jszip/jszip.min.js")
    epubjs_at = page.text.index("/static/vendor/epubjs/epub.min.js")
    readerjs_at = page.text.index("/static/reader.js")
    assert jszip_at < epubjs_at < readerjs_at
    # Topbar page-turn controls (the pdf zoom buttons stay pdf-only; the
    # zoom CSS rules still ride the inlined stylesheet).
    assert 'class="reader-page-nav"' in page.text
    assert 'data-nav="prev"' in page.text
    assert 'data-nav="next"' in page.text
    assert 'class="reader-zoom"' not in page.text
    assert 'aria-label="Previous page"' in page.text
    # The status line is live (loading shown) — this is also the failure
    # path surface — and the pending notice is gone.
    assert "EPUB rendering arrives with a future update" not in page.text
    assert not re.search(r'id="reader-status"[^>]*\shidden', page.text)
    assert 'id="reader-status"' in page.text
    # The surface hosts the rendition; pdf.js viewer class is pdf-only.
    assert 'id="reader-pages"' in page.text
    assert "pdfViewer" not in page.text
    # Download stays available as the corrupt-book fallback.
    assert f'href="{EPUB}?raw=1"' in page.text


def test_shell_epub_chrome_strings_bilingual(client):
    es = client.get(EPUB, params={"lang": "es"}, headers={"accept": BROWSER_ACCEPT})
    assert 'aria-label="Página anterior"' in es.text
    assert 'aria-label="Página siguiente"' in es.text


def test_shell_references_only_vendored_assets(client):
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    # Offline rule: every asset reference is a same-origin /static path.
    assert "/static/vendor/pdfjs/pdf_viewer.css" in page.text
    assert "/static/reader.js" in page.text
    assert "http://" not in page.text
    assert "https://" not in page.text
    # The shell's own styles ride one inline block (content-page pattern).
    assert page.text.count("<style>\n") == 1
    assert page.text.count("</style>") == 1
    assert "--arca-color-primary" in page.text  # tokens.css inlined
    assert ".reader-topbar" in page.text  # reader.css inlined


def test_shell_theme_attributes_from_env(client, monkeypatch):
    monkeypatch.setenv("ARCA_READER_THEME", "dark")
    monkeypatch.setenv("ARCA_READER_SIDEBAR", "closed")
    page = client.get(CH1, headers={"accept": BROWSER_ACCEPT})
    assert 'data-theme="dark"' in page.text
    assert 'data-sidebar-default="closed"' in page.text


def test_reader_static_and_vendor_assets_served(client):
    for path in (
        "/static/reader.js",
        "/static/reader.css",
        "/static/vendor/pdfjs/pdf.min.mjs",
        "/static/vendor/pdfjs/pdf.worker.min.mjs",
        "/static/vendor/pdfjs/pdf_viewer.css",
        "/static/vendor/epubjs/epub.min.js",
        "/static/vendor/jszip/jszip.min.js",
    ):
        response = client.get(path)
        assert response.status_code == 200, path


# --- static guards ------------------------------------------------------------


def test_reader_css_consumes_tokens_and_stays_offline():
    css = (STATIC_DIR / "reader.css").read_text()
    assert "var(--arca-" in css
    # Same single-source rule as style/content.css: never redeclare tokens.
    assert not re.search(r"--arca-[\w-]+\s*:", css)
    assert "http" not in css.lower()
    assert "!important" not in re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def test_reader_css_mobile_drawer_matches_token_breakpoint():
    tokens = (STATIC_DIR / "tokens.css").read_text()
    token_bp = re.search(r"(?<![-\w])--arca-bp-nav:\s*(\d+)px", tokens)
    assert token_bp
    css = (STATIC_DIR / "reader.css").read_text()
    mobile = re.search(r"@media[^{]*max-width:\s*(\d+)px", css)
    assert mobile and mobile.group(1) == token_bp.group(1)
    desktop = re.search(r"@media[^{]*min-width:\s*(\d+)px", css)
    assert desktop and int(desktop.group(1)) == int(token_bp.group(1)) + 1
    # Drawer mechanics: transform off-canvas, scrim overlay, print hides chrome.
    assert ".reader-sidebar.open" in css
    assert "translateX(-105%)" in css
    assert ".reader-scrim" in css
    assert "@media print" in css


def test_reader_js_dark_mode_and_same_origin_only():
    source = (STATIC_DIR / "reader.js").read_text()
    # The offline rule: the module loader path and the worker are vendored
    # /static paths; the only network read is the document's own raw URL.
    for primitive in ("https://", "XMLHttpRequest", "WebSocket", "sendBeacon"):
        assert primitive not in source, f"network primitive {primitive} in reader.js"
    assert 'import("/static/vendor/pdfjs/pdf.min.mjs")' in source
    assert '"/static/vendor/pdfjs/pdf.worker.min.mjs"' in source
    # Dark-mode hooks: pdf.js viewer variable overrides + canvas inversion.
    css = (STATIC_DIR / "reader.css").read_text()
    assert "--page-bg-color" in css
    assert "hue-rotate(180deg)" in css
    assert "prefers-color-scheme: dark" in css
    # Theme override persistence key, mirroring the progress.js pattern.
    assert 'arca.reader.theme.v1' in source


def test_reader_js_epub_rendition_wiring():
    source = (STATIC_DIR / "reader.js").read_text()
    # The epub failure path: openFailed is the corrupt-book signal (the
    # Book constructor swallows ready rejections), surfaced via the shared
    # status line; reading location persists per document for resume.
    assert 'book.on("openFailed"' in source
    assert "arca.reader.epub-loc.v1" in source
    assert 'rendition.themes.register("light"' in source
    assert 'rendition.themes.register("dark"' in source
    # epub.js 0.3.93's registerRules serializer only supports the
    # [selector, [[prop, value, important], ...]] array form (the
    # {selector: [[prop, value, important]]} object form serializes to
    # empty rules — Task 6 live-smoke finding). Pin the working form and
    # the night-reading colors.
    assert '["body", [["background", "#141519", true], ["color", "#e6e8eb", true]]]' in source
    assert 'rendition.themes.select(' in source
    assert 'rendition.on("relocated"' in source
    assert 'spread: "auto"' in source
    # Page turns: topbar chrome (server-rendered, bound here by class) +
    # keyboard shortcuts.
    assert 'querySelectorAll(".reader-page-nav")' in source
    assert '"ArrowRight"' in source
    assert '"ArrowLeft"' in source
    assert '"PageDown"' in source
    assert '"PageUp"' in source


def test_reader_css_epub_surface_follows_theme():
    css = (STATIC_DIR / "reader.css").read_text()
    # The epub rendition surface hugs the main area and its backdrop rides
    # the --reader-canvas-bg alias, which the dark blocks re-bind.
    assert 'body.reader[data-format="epub"] .reader-pages' in css
    assert "var(--reader-canvas-bg)" in css
