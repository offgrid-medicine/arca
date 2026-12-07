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
from compendium.web.app import STRINGS, create_app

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


# --- Mobile-responsive nav (plan 2026-12-07-hub-chrome, Task 2) -----------
#
# Below the breakpoint the menu collapses under a CSS-only <details>
# disclosure: native keyboard access, no form semantics, no JavaScript —
# proxied ZIM pages must not depend on injected scripts. The toggle ships in
# the ONE header component, so both renderers emit it identically.


def test_nav_toggle_renders_in_both_surfaces(chrome_clients):
    for page in (chrome_clients.get("/"), chrome_clients.get(ARTICLE_PATH)):
        assert page.status_code == 200
        header = header_of(page.text)
        assert '<details class="nav-toggle">' in header
        assert "<summary>" in header
        assert ">Menu</summary>" in header
    es_hub = chrome_clients.get("/", params={"lang": "es"})
    assert ">Menú</summary>" in header_of(es_hub.text)
    es_article = chrome_clients.get(ARTICLE_PATH, params={"lang": "es"})
    assert ">Menú</summary>" in header_of(es_article.text)


def test_nav_menu_string_is_bilingual():
    # The en/es parity of every STRINGS entry is guarded in test_web.py;
    # pin the labels themselves so the toggle never ships unilingual.
    assert STRINGS["nav_menu"] == {"en": "Menu", "es": "Menú"}


def test_mobile_collapse_rules_live_in_the_shared_content_css():
    # The collapse is pure CSS inside the single-sourced header block: below
    # the breakpoint the closed nav hides, the toggle becomes a real touch
    # target, and the open nav drops to a full-width column. Custom
    # properties cannot ride in @media preludes, so the media query cites
    # the breakpoint literally and this guard cross-references it against
    # the --arca-bp-nav token — one value, two sources, kept in lockstep.
    content = (STATIC_DIR / "content.css").read_text()
    tokens = (STATIC_DIR / "tokens.css").read_text()
    token_bp = re.search(r"(?<![-\w])--arca-bp-nav:\s*(\d+)px", tokens)
    assert token_bp, "tokens.css must define --arca-bp-nav"
    media_bp = re.search(r"@media[^{]*max-width:\s*(\d+)px", content)
    assert media_bp, "content.css must collapse the nav below a breakpoint"
    assert media_bp.group(1) == token_bp.group(1)
    assert re.search(
        r"#arca-topbar \.nav-toggle:not\(\[open\]\) \+ nav\s*\{[^}]*"
        r"display:\s*none",
        content,
    )
    assert re.search(
        r"#arca-topbar \.nav-toggle summary\s*\{[^}]*"
        r"min-height:\s*var\(--arca-touch\)",
        content,
    )
    assert re.search(
        r"#arca-topbar nav\s*\{[^}]*flex-basis:\s*100%",
        content,
    )
