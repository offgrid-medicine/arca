# --- Hub chrome unification guards (plan 2026-12-07-hub-chrome, Task 1) ----
#
# The hub header and the top bar injected into proxied kiwix pages are ONE
# component: both renderers emit the same _topbar.html markup, and the
# header rule set lives in a single block in content.css (style.css
# includes it via @import on hub pages; the /content/ proxy inlines it into
# the injected <style> payload). These tests pin that contract so the two
# surfaces cannot silently re-diverge.

import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import compendium.web.app as web_app_module
from compendium.web.app import create_app

ZIMS = [
    "wikipedia_en_medicine_maxi_2026-10",
    "wikipedia_es_medicine_maxi_2026-10",
]

ARTICLE_PATH = "/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
ARTICLE_BODY_TAG = '<body class="article mw-body" dir="ltr">'
ARTICLE_HTML = (
    b"<!DOCTYPE html><html><head><title>Paracetamol</title></head>"
    + ARTICLE_BODY_TAG.encode()
    + b"<h1>Paracetamol</h1><p>Article body text.</p></body></html>"
)

STATIC_DIR = Path(web_app_module.__file__).parent / "static"


def kiwix_stub(request: httpx.Request) -> httpx.Response:
    if request.url.path == ARTICLE_PATH:
        return httpx.Response(
            200,
            content=ARTICLE_HTML,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    return httpx.Response(404, content=b"not found")


@pytest.fixture
def db_path(tmp_path):
    # The chrome tests render "/" (header presence), which tolerates a
    # bare appliance DB — base_context falls back to empty metadata.
    return tmp_path / "formulary.db"


@pytest.fixture
def chrome_clients(db_path):
    """Hub-surface and injected-surface clients over the same app config."""
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=ZIMS,
        kiwix_transport=httpx.MockTransport(kiwix_stub),
    )
    return TestClient(app)


@pytest.fixture
def chrome_university_clients(db_path):
    """Both surfaces with the university destination enabled."""
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=ZIMS,
        university_url="http://127.0.0.1:8085",
        kiwix_transport=httpx.MockTransport(kiwix_stub),
    )
    return TestClient(app)


def header_of(page_text: str) -> str:
    """The rendered site-chrome header block, markup verbatim."""
    start = page_text.index('<header id="arca-topbar" class="site-chrome">')
    return page_text[start : page_text.index("</header>", start) + len("</header>")]


def test_header_markup_is_identical_on_hub_and_injected_surfaces(chrome_clients):
    # One component: the header block base.html renders and the header
    # block the proxy injects are byte-identical _topbar.html output.
    # `toggle_url` is the one context value allowed to differ per surface
    # (it targets the current page), so normalize it out of the compare.
    hub = chrome_clients.get("/", params={"lang": "en"})
    assert hub.status_code == 200
    article = chrome_clients.get(ARTICLE_PATH)
    assert article.status_code == 200

    def normalized(page_text: str) -> str:
        header = header_of(page_text)
        return re.sub(
            r'(<a class="arca-lang-toggle" href=")[^"]*(")',
            r"\1\2",
            header,
        )

    assert normalized(hub.text) == normalized(article.text)


def test_injected_header_is_first_body_child_and_content_stays_unwrapped(
    chrome_clients,
):
    # Review Focus 1 (binding contract): the bar is a SIBLING inserted as
    # the first child of <body> — never a wrapper around the ZIM page.
    page = chrome_clients.get(ARTICLE_PATH)
    body_end = page.text.index(ARTICLE_BODY_TAG) + len(ARTICLE_BODY_TAG)
    assert page.text[body_end:].startswith(
        '<header id="arca-topbar" class="site-chrome">'
    )
    assert "<h1>Paracetamol</h1>" in page.text
    assert page.text.count('id="arca-topbar"') == 1


def test_bilingual_toggle_renders_in_both_surfaces(chrome_clients):
    hub = chrome_clients.get("/", params={"lang": "en"})
    assert 'class="arca-lang-toggle"' in header_of(hub.text)
    assert ">Español</a>" in header_of(hub.text)
    article = chrome_clients.get(ARTICLE_PATH)
    assert 'class="arca-lang-toggle"' in header_of(article.text)
    assert ">Español</a>" in header_of(article.text)
    es_hub = chrome_clients.get("/", params={"lang": "es"})
    assert ">English</a>" in header_of(es_hub.text)


def test_university_link_renders_in_both_surfaces_when_enabled(
    chrome_university_clients,
):
    # The injected bar carries the same menu as hub pages — Learn included
    # when the pack is enabled, absent from both surfaces otherwise.
    hub = chrome_university_clients.get("/")
    article = chrome_university_clients.get(ARTICLE_PATH)
    assert 'href="/learn/"' in header_of(hub.text)
    assert 'href="/learn/"' in header_of(article.text)


def test_style_css_includes_content_css():
    # Ruling HC-R2: the header rule set lives ONCE, in content.css (the
    # injected stylesheet); style.css includes it rather than duplicating
    # or overriding it.
    style = (STATIC_DIR / "style.css").read_text()
    content = (STATIC_DIR / "content.css").read_text()
    assert '@import url("/static/content.css")' in style
    import_at = style.index("@import")
    first_rule_at = style.index("{")
    assert import_at < first_rule_at, "@import must precede all rules"
    # No per-surface header rules left behind in style.css.
    assert "#arca-topbar" not in style
    assert ".site-header" not in style
    assert ".site-nav" not in style
    assert ".arca-lang-toggle" not in style
    # The single header block lives in content.css.
    assert "#arca-topbar" in content
    assert ".arca-lang-toggle" in content


def test_hub_pages_serve_the_included_content_css(chrome_clients):
    # style.css's @import resolves on the hub's own static mount.
    assert chrome_clients.get("/static/content.css").status_code == 200
    assert chrome_clients.get("/static/style.css").status_code == 200
