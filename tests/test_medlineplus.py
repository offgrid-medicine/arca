"""Offline tests for the MedlinePlus XML lane (wave 2, Task 3).

The fixture XML mirrors the real ``mplus_topics_YYYY-MM-DD.xml`` layout:
3 English + 3 Spanish standalone ``<health-topic>`` records with mapped
ids, HTML-entity-escaped ``<full-summary>`` markup, ``<site>`` outbound
records, and one summary-less topic (the real file has two).
"""

from pathlib import Path

import httpx

from compendium.manifest import Source
from compendium.medlineplus import (
    STAGED_FILENAME,
    fetch_topics_xml,
    parse_topics,
    render_pages,
    resolve_latest_topics_url,
)

FIXTURE = Path(__file__).parent / "fixtures" / "mplus_topics_sample.xml"

CROSS_ZIM = {"en": "medlineplus_en_2026-12", "es": "medlineplus_es_2026-12"}

FETCH_DATE = "2026-12-05"
LICENSE_NAME = "Public domain (US government work)"


def render(topics, lang):
    return render_pages(
        topics,
        only_lang=lang,
        fetch_date=FETCH_DATE,
        license_name=LICENSE_NAME,
        cross_zim=CROSS_ZIM,
    )


def page_by_path(pages, path):
    return next(page for page in pages if page.path == path)


# --- parse_topics ----------------------------------------------------------


def test_parse_topics_counts_and_languages():
    topics = parse_topics(FIXTURE)
    assert len(topics) == 6
    assert [t.lang for t in topics].count("en") == 3
    assert [t.lang for t in topics].count("es") == 3


def test_parse_topics_fields():
    topics = {t.id: t for t in parse_topics(FIXTURE)}
    a1c = topics["6308"]
    assert a1c.lang == "en"
    assert a1c.title == "A1C"
    assert a1c.slug == "a1c"
    assert a1c.mapped_id == "7308"
    assert a1c.also_called == ["Glycohemoglobin", "HbA1C"]
    assert a1c.groups == ["Laboratory Tests", "Diabetes"]
    # <site> outbound records survive only as plain-text org names.
    assert a1c.sources == [
        "National Institute of Diabetes and Digestive and Kidney Diseases"
    ]
    # The summary is unescaped HTML markup.
    assert a1c.summary_html.startswith("<p>")
    assert '<a href="https://medlineplus.gov/diabetestype2.html">' in a1c.summary_html


def test_parse_topics_spanish_text_preserved():
    topics = {t.id: t for t in parse_topics(FIXTURE)}
    es = topics["2175"]
    assert es.lang == "es"
    assert es.title == "Diabetes tipo 2"
    assert es.slug == "diabetestype2"
    assert "diabetes tipo 2 es una enfermedad crónica" in es.summary_html
    assert es.mapped_id == "1175"


def test_parse_topics_summary_less_topic_kept():
    # 2 real topics lack <full-summary> (Eczema and Toxoplasmosis, both EN):
    # they parse with summary_html None and are never dropped.
    topics = {t.id: t for t in parse_topics(FIXTURE)}
    eczema = topics["1215"]
    assert eczema.summary_html is None
    assert eczema.title == "Eczema"


# --- render_pages ----------------------------------------------------------


def test_render_pages_one_language_per_call():
    topics = parse_topics(FIXTURE)
    en_pages = render(topics, "en")
    es_pages = render(topics, "es")
    assert len(en_pages) == 3
    assert len(es_pages) == 3
    assert {p.path for p in en_pages} == {
        "a1c.html",
        "diabetestype2.html",
        "eczema.html",
    }
    by_path = {p.path: p for p in en_pages}
    assert by_path["a1c.html"].title == "A1C"
    assert by_path["diabetestype2.html"].title == "Diabetes Type 2"
    assert by_path["eczema.html"].title == "Eczema"


def test_render_rewrites_absolute_internal_links():
    pages = render(parse_topics(FIXTURE), "en")
    html = page_by_path(pages, "a1c.html").html
    assert 'href="diabetestype2.html"' in html
    assert "medlineplus.gov/diabetestype2.html" not in html


def test_render_rewrites_relative_links_against_topic_url():
    topics = parse_topics(FIXTURE)
    # EN page: bare "a1c.html" relative href resolves to the EN topic.
    en = page_by_path(render(topics, "en"), "diabetestype2.html").html
    assert 'href="a1c.html"' in en
    # ES page: "../spanish/diabetestype2.html" resolves to the ES topic.
    es = page_by_path(render(topics, "es"), "a1c.html").html
    assert 'href="diabetestype2.html"' in es
    assert "../spanish/" not in es


def test_render_unwraps_external_links_keeping_text():
    # Review Focus 2: outbound links (CDC, Mayo, <site> urls) must not
    # survive as hyperlinks; their anchor text stays readable.
    topics = parse_topics(FIXTURE)
    en = page_by_path(render(topics, "en"), "a1c.html").html
    assert "cdc.gov" not in en
    assert "CDC guidance" in en
    es = page_by_path(render(topics, "es"), "a1c.html").html
    assert "mayoclinic.org" not in es
    assert "la prueba de A1C en Mayo Clinic" in es


def test_render_unwraps_non_topic_medlineplus_links():
    # medlineplus.gov encyclopedia articles and unknown topic slugs are
    # not in the ZIM: unwrapped to plain text like any external link.
    pages = render(parse_topics(FIXTURE), "en")
    a1c = page_by_path(pages, "a1c.html").html
    assert "ency/article" not in a1c
    assert "encyclopedia article" in a1c
    diabetes = page_by_path(pages, "diabetestype2.html").html
    assert "notatopic.html" not in diabetes
    assert "missing topic link" in diabetes


def test_render_no_external_hyperlinks_anywhere():
    # Review Focus 2, binding: no rendered page contains an external
    # hyperlink — every href is a local page path or a sibling-ZIM path,
    # and no tag references a remote resource.
    topics = parse_topics(FIXTURE)
    for page in render(topics, "en") + render(topics, "es"):
        assert 'href="http' not in page.html, page.path
        assert 'src="http' not in page.html, page.path
        assert "://medlineplus.gov" not in page.html, page.path


def test_render_strips_remote_images():
    # The ZIM stages no images: <img> tags pointing at medlineplus.gov
    # (8 in the real 2026-12-05 file) are dropped, never left dangling.
    topics = parse_topics(FIXTURE)
    es = page_by_path(render(topics, "es"), "a1c.html").html
    assert "<img" not in es
    assert "ManSitting.jpg" not in es


def test_render_resolves_nlm_topic_tags():
    # NLM's <topic id="...">text</topic> markup becomes a local link when
    # the id is a known same-language topic, plain text otherwise.
    topics = parse_topics(FIXTURE)
    es = page_by_path(render(topics, "es"), "eczema.html").html
    assert '<a href="diabetestype2.html">diabetes tipo 2</a>' in es
    assert "un tema desconocido" in es
    assert "<topic" not in es


def test_render_stub_page_for_missing_summary():
    # Topics without a full-summary render a stub page, never dropped.
    topics = parse_topics(FIXTURE)
    stub = page_by_path(render(topics, "en"), "eczema.html")
    assert "Eczema" in stub.html
    assert "summary is not available" in stub.html.lower()
    # Its Spanish counterpart has a real summary.
    es = page_by_path(render(topics, "es"), "eczema.html")
    assert "comezón" in es.html


def test_render_cross_language_links():
    # EN<->ES pages cross-link to each other's language version through
    # the language-mapped-topic id, via the sibling ZIM's name.
    topics = parse_topics(FIXTURE)
    en = page_by_path(render(topics, "en"), "diabetestype2.html").html
    assert "../../medlineplus_es_2026-12/diabetestype2.html" in en
    es = page_by_path(render(topics, "es"), "diabetestype2.html").html
    assert "../../medlineplus_en_2026-12/diabetestype2.html" in es


def test_render_attribution_footer_on_every_page():
    topics = parse_topics(FIXTURE)
    for page in render(topics, "en") + render(topics, "es"):
        assert "Information from MedlinePlus.gov" in page.html, page.path
        assert FETCH_DATE in page.html, page.path
        assert LICENSE_NAME in page.html, page.path


def test_render_site_records_become_plain_text_source_lines():
    pages = render(parse_topics(FIXTURE), "en")
    html = page_by_path(pages, "a1c.html").html
    assert "National Institute of Diabetes and Digestive and Kidney Diseases" in html
    assert "niddk.nih.gov" not in html


# --- fetch / URL resolution -------------------------------------------------

PINNED_URL = "https://medlineplus.gov/xml/mplus_topics_2026-12-05.xml"
INDEX_URL = "https://medlineplus.gov/xml.html"
INDEX_HTML = """\
<html><body>
<a href="/xml/mplus_topics_2026-11-28.xml">November 28, 2026</a>
<a href="/xml/mplus_topics_2026-12-05.xml">December 5, 2026</a>
</body></html>
"""


def make_source(url=PINNED_URL):
    return Source(
        name="nih-medlineplus-topics",
        license="public-domain-us-gov",
        url=url,
        languages=["en", "es"],
        tiers=[0, 1, 2, 3],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        payload="xml",
    )


def test_resolve_latest_topics_url_picks_newest_dated_file():
    def handler(request):
        assert str(request.url) == INDEX_URL
        return httpx.Response(200, text=INDEX_HTML)

    url = resolve_latest_topics_url(transport=httpx.MockTransport(handler))
    assert url == "https://medlineplus.gov/xml/mplus_topics_2026-12-05.xml"


def test_fetch_topics_xml_falls_back_to_newest_when_pinned_404s(tmp_path):
    def handler(request):
        url = str(request.url)
        if url == "https://medlineplus.gov/xml/mplus_topics_2026-11-01.xml":
            return httpx.Response(404)
        if url == INDEX_URL:
            return httpx.Response(200, text=INDEX_HTML)
        if url == PINNED_URL:
            return httpx.Response(200, content=b"<health-topics/>")
        raise AssertionError(f"unexpected request: {url}")

    # Pin a date that 404s, so the lane resolves the newest dated file.
    source = make_source("https://medlineplus.gov/xml/mplus_topics_2026-11-01.xml")
    result = fetch_topics_xml(source, tmp_path, transport=httpx.MockTransport(handler))
    assert result.path.name == STAGED_FILENAME
    assert result.path.read_bytes() == b"<health-topics/>"
    assert result.served_url == PINNED_URL


def test_fetch_topics_xml_uses_cache_without_network(tmp_path):
    staged = tmp_path / STAGED_FILENAME
    staged.write_bytes(b"<health-topics cached/>")

    def exploding(request):
        raise AssertionError(f"network hit despite staged cache: {request.url}")

    result = fetch_topics_xml(
        make_source(), tmp_path, transport=httpx.MockTransport(exploding)
    )
    assert result.from_cache is True
    assert result.path == staged
