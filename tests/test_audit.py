"""Content-quality Task 5: the offline link-audit guard.

Pages WE generate (ZIM index pages, transcripts, info pages) must never
link the live internet — a page that does is un-shippable for an offline
appliance. ``external_links`` finds absolute http(s) ``href``/``src``
values plus protocol-relative ``//host`` ones; ``mailto:``, ``#fragment``
and relative paths are legitimate offline links and never flagged.
"""

import pytest

from compendium.audit import (
    ExternalLinkError,
    assert_no_external_links,
    external_links,
)


def test_external_href_and_src_are_flagged():
    html = (
        '<a href="https://evil.example/x">x</a>'
        '<img src="http://cdn.example/y.png">'
    )
    assert external_links(html) == [
        "https://evil.example/x",
        "http://cdn.example/y.png",
    ]


def test_internal_links_are_not_flagged():
    html = (
        '<a href="mailto:permissions@hesperian.org">mail</a>'
        '<a href="#section">fragment</a>'
        '<a href="/content/zim/page">root-relative</a>'
        '<a href="page.html">relative</a>'
        '<a href="pages/2.html">nested relative</a>'
        '<img src="favicon.png">'
    )
    assert external_links(html) == []


def test_protocol_relative_links_are_flagged():
    assert external_links('<a href="//evil.example/x">x</a>') == [
        "//evil.example/x"
    ]
    assert external_links('<img src="//cdn.example/y.png">') == [
        "//cdn.example/y.png"
    ]


def test_single_quoted_and_unquoted_attributes():
    assert external_links("<a href='https://evil.example'>x</a>") == [
        "https://evil.example"
    ]
    assert external_links("<a href=https://evil.example>x</a>") == [
        "https://evil.example"
    ]


def test_matching_is_case_insensitive():
    assert external_links('<A HREF="HTTPS://EVIL.EXAMPLE">x</A>') == [
        "HTTPS://EVIL.EXAMPLE"
    ]


def test_text_mentioning_a_url_is_not_a_link():
    # Only href/src attribute values count — prose URLs and other
    # attributes (e.g. <link>, data-*) are out of scope.
    html = (
        "<p>See https://example.org for details.</p>"
        '<div data-href="https://evil.example/x.css"></div>'
    )
    assert external_links(html) == []


def test_assert_no_external_links_passes_clean_html():
    assert_no_external_links('<a href="page.html">ok</a>', "clean page")


def test_assert_no_external_links_raises_with_context_and_links():
    html = (
        '<a href="https://evil.example/a">a</a>'
        '<img src="//evil.example/b">'
    )
    with pytest.raises(ExternalLinkError) as excinfo:
        assert_no_external_links(html, "ocw_intro_biology — index.html")

    message = str(excinfo.value)
    assert "ocw_intro_biology — index.html" in message
    assert "https://evil.example/a" in message
    assert "//evil.example/b" in message
    assert excinfo.value.context == "ocw_intro_biology — index.html"
    assert excinfo.value.links == ["https://evil.example/a", "//evil.example/b"]
