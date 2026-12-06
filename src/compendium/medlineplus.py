"""MedlinePlus health-topics XML lane (wave 2): bilingual consumer health.

NLM publishes the whole MedlinePlus health-topics dataset as one dated
XML file (``mplus_topics_YYYY-MM-DD.xml``, ~30 MB, updated Tue-Sat) with
English and Spanish topics as standalone ``<health-topic>`` records,
paired by ``<language-mapped-topic>`` ids. Redistribution is permitted
with attribution (medlineplus.gov/xml.html, vetted 2026-12-05); the
attribution line ships in every rendered page footer and in the ZIM
index.

The lane has three pieces:

- :func:`parse_topics` reads the XML into :class:`Topic` records (both
  languages from the one file).
- :func:`render_pages` renders each topic to an offline :class:`HtmlPage`.
  The offline rule is binding: rendered pages contain NO external
  hyperlinks. ``<site>`` records (outbound links) become plain-text
  source lines (org names), external and non-topic hrefs inside summaries
  are unwrapped to their anchor text, internal medlineplus.gov topic
  links are rewritten to local page paths, and EN<->ES pages cross-link
  to each other's language version via the mapped id. Topics without a
  ``<full-summary>`` (2 known in the 2026-12-05 file) render a stub page
  — they are never dropped.
- :func:`fetch_topics_xml` stages the XML through
  :func:`compendium.fetch.fetch_source` (cache + provenance for free).
  Dated filenames rotate; when the manifest's pinned date 404s, the
  newest ``mplus_topics_YYYY-MM-DD.xml`` linked from
  https://medlineplus.gov/xml.html is resolved and fetched instead.

Alternatives considered: no existing parser for the mplus_topics format
exists — the official Kiwix medlineplus ZIMs are zimit full-site crawls,
not XML-derived, and are license-contaminated with A.D.A.M. content — so
this hand-rolled lane is the recorded, justified choice.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field, replace
from html import escape
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from compendium.fetch import FetchError, FetchResult, fetch_source
from compendium.manifest import Source

TOPICS_INDEX_URL = "https://medlineplus.gov/xml.html"

# Stable staged filename: the dated upstream name rotates, so the cache
# and the offline (--skip-fetch) check key on this fixed name.
STAGED_FILENAME = "mplus_topics.xml"

DATED_FILE_RE = re.compile(r"mplus_topics_(\d{4}-\d{2}-\d{2})\.xml")

ZIM_TITLES = {"en": "MedlinePlus (English)", "es": "MedlinePlus (Español)"}

_LANG_CODES = {"English": "en", "Spanish": "es"}

# Per-language UI strings for the rendered pages.
_STRINGS = {
    "en": {
        "also_called": "Also called:",
        "groups": "Topics:",
        "sources": "Sources:",
        "stub": "A summary is not available for this topic.",
        "cross_link": "Lea esta página en español",
        "footer": "Information from MedlinePlus.gov",
    },
    "es": {
        "also_called": "También se conoce como:",
        "groups": "Temas:",
        "sources": "Fuentes:",
        "stub": "El resumen de este tema no está disponible.",
        "cross_link": "Read this page in English",
        "footer": "Información de MedlinePlus.gov (Information from MedlinePlus.gov)",
    },
}

_FETCH_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)


class MedlinePlusError(Exception):
    """The MedlinePlus topics index or XML could not be resolved."""


@dataclass
class Topic:
    id: str
    lang: str  # "en" | "es"
    title: str
    slug: str
    summary_html: str | None
    also_called: list[str]
    groups: list[str]
    mapped_id: str | None
    # Original medlineplus.gov URL; the base for resolving relative hrefs
    # inside the summary (EN pages live at /, ES pages at /spanish/).
    url: str = ""
    # <site> records reduced to plain-text organization names (the
    # outbound URLs themselves never reach a rendered page).
    sources: list[str] = field(default_factory=list)


@dataclass
class HtmlPage:
    path: str
    title: str
    html: str


def parse_topics(xml_path: Path) -> list[Topic]:
    """Parse an ``mplus_topics`` XML file into :class:`Topic` records."""
    root = ET.parse(xml_path).getroot()
    topics = []
    for el in root.findall("health-topic"):
        language = el.get("language")
        if language not in _LANG_CODES:
            raise MedlinePlusError(f"unknown topic language {language!r}")
        url = el.get("url") or ""
        slug = PurePosixPath(urlsplit(url).path).name.removesuffix(".html")
        summary_el = el.find("full-summary")
        summary = (summary_el.text or "").strip() if summary_el is not None else ""
        mapped = el.find("language-mapped-topic")
        topics.append(
            Topic(
                id=el.get("id") or "",
                lang=_LANG_CODES[language],
                title=el.get("title") or "",
                slug=slug,
                summary_html=summary or None,
                also_called=_texts(el, "also-called"),
                groups=_texts(el, "group"),
                mapped_id=mapped.get("id") if mapped is not None else None,
                url=url,
                sources=_texts(el, "site/organization"),
            )
        )
    return topics


def _texts(el: ET.Element, path: str) -> list[str]:
    return [
        child.text.strip()
        for child in el.findall(path)
        if child.text and child.text.strip()
    ]


def render_pages(
    topics: list[Topic],
    *,
    only_lang: str | None = None,
    fetch_date: str | None = None,
    license_name: str = "Public domain (US government work)",
    cross_zim: dict[str, str] | None = None,
) -> list[HtmlPage]:
    """Render topics to offline HTML pages, one per topic.

    ``topics`` should carry BOTH languages so EN<->ES cross-links resolve
    through the language-mapped ids; ``only_lang`` selects which language
    gets pages (the pipeline builds one ZIM per language). ``cross_zim``
    maps language -> sibling ZIM stem for the cross-language links.
    """
    by_id = {topic.id: topic for topic in topics}
    slugs = {
        lang: {t.slug: t for t in topics if t.lang == lang}
        for lang in {t.lang for t in topics}
    }
    pages = []
    for topic in topics:
        if only_lang is not None and topic.lang != only_lang:
            continue
        summary = (
            _rewrite_summary(topic, by_id, slugs, cross_zim or {})
            if topic.summary_html
            else None
        )
        pages.append(
            HtmlPage(
                path=f"{topic.slug}.html",
                title=topic.title,
                html=_render_page(
                    topic, by_id, summary, fetch_date, license_name, cross_zim or {}
                ),
            )
        )
    return pages


def _rewrite_summary(
    topic: Topic,
    by_id: dict[str, Topic],
    slugs: dict[str, dict[str, Topic]],
    cross_zim: dict[str, str],
) -> str:
    """Make one summary offline-clean.

    Internal topic links become local paths; every other hyperlink is
    unwrapped to its anchor text. NLM's own ``<topic id="...">`` markup
    becomes a local link when the id is a known same-language topic.
    ``<img>`` tags are dropped (the ZIM stages no images; their srcs
    point at medlineplus.gov) keeping any alt text.
    """
    soup = BeautifulSoup(topic.summary_html, "html.parser")
    for img in soup.find_all("img"):
        alt = (img.get("alt") or "").strip()
        if alt:
            img.replace_with(alt)
        else:
            img.decompose()
    for topic_tag in soup.find_all("topic"):
        mapped = by_id.get(topic_tag.get("id", ""))
        if mapped is not None and mapped.lang == topic.lang:
            topic_tag.name = "a"
            topic_tag.attrs = {"href": f"{mapped.slug}.html"}
        else:
            topic_tag.unwrap()
    for anchor in soup.find_all("a"):
        target = _resolve_topic_link(anchor.get("href", ""), topic, slugs, cross_zim)
        if target is None:
            anchor.unwrap()
        else:
            anchor["href"] = target
    return soup.decode()


def _resolve_topic_link(
    href: str,
    topic: Topic,
    slugs: dict[str, dict[str, Topic]],
    cross_zim: dict[str, str],
) -> str | None:
    """Map a summary href to a local page path, or None to unwrap it."""
    if not href:
        return None
    # Relative hrefs ("a1c.html", "../spanish/x.html") resolve against the
    # topic's own URL: EN topics live at /, ES topics at /spanish/.
    parts = urlsplit(urljoin(topic.url, href))
    if parts.netloc and parts.netloc != "medlineplus.gov":
        return None
    path = parts.path
    if path.startswith("/spanish/"):
        lang, slug = "es", path.removeprefix("/spanish/").removesuffix(".html")
    elif path.startswith("/") and path.endswith(".html"):
        lang, slug = "en", path[1:].removesuffix(".html")
    else:
        return None
    if slug not in slugs.get(lang, {}):
        return None
    if lang == topic.lang:
        return f"{slug}.html"
    if lang in cross_zim:
        return f"../../{cross_zim[lang]}/{slug}.html"
    return None


def _render_page(
    topic: Topic,
    by_id: dict[str, Topic],
    summary: str | None,
    fetch_date: str | None,
    license_name: str,
    cross_zim: dict[str, str],
) -> str:
    strings = _STRINGS[topic.lang]
    parts = [
        "<!DOCTYPE html>",
        f'<html lang="{topic.lang}">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{escape(topic.title)}</title>",
        "</head>",
        "<body>",
        f"<h1>{escape(topic.title)}</h1>",
    ]
    if topic.also_called:
        also = ", ".join(escape(name) for name in topic.also_called)
        parts.append(f"<p><strong>{strings['also_called']}</strong> {also}</p>")
    if summary is not None:
        parts.append(f'<div class="summary">{summary}</div>')
    else:
        parts.append(f"<p><em>{strings['stub']}</em></p>")
    if topic.groups:
        groups = ", ".join(escape(group) for group in topic.groups)
        parts.append(f"<p><strong>{strings['groups']}</strong> {groups}</p>")
    if topic.sources:
        items = "\n".join(f"    <li>{escape(org)}</li>" for org in topic.sources)
        parts.append(
            f"<p><strong>{strings['sources']}</strong></p>\n  <ul>\n{items}\n  </ul>"
        )
    mapped = by_id.get(topic.mapped_id or "")
    if mapped is not None and mapped.lang in cross_zim:
        parts.append(
            f'<p><a href="../../{cross_zim[mapped.lang]}/{mapped.slug}.html">'
            f"{strings['cross_link']}</a></p>"
        )
    fetched = f" — {escape(fetch_date)}" if fetch_date else ""
    parts.append(
        f"<footer><p>{strings['footer']}{fetched}. "
        f"License: {escape(license_name)}.</p></footer>"
    )
    parts.append("</body>")
    parts.append("</html>")
    return "\n".join(parts) + "\n"


def resolve_latest_topics_url(transport: httpx.BaseTransport | None = None) -> str:
    """Resolve the newest ``mplus_topics_YYYY-MM-DD.xml`` from the index page."""
    with httpx.Client(
        transport=transport, follow_redirects=True, timeout=_FETCH_TIMEOUT
    ) as client:
        response = client.get(TOPICS_INDEX_URL)
        response.raise_for_status()
    dates = DATED_FILE_RE.findall(response.text)
    if not dates:
        raise MedlinePlusError(
            f"no mplus_topics_YYYY-MM-DD.xml link found on {TOPICS_INDEX_URL}"
        )
    return f"https://medlineplus.gov/xml/mplus_topics_{max(dates)}.xml"


def fetch_topics_xml(
    source: Source,
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> FetchResult:
    """Stage the topics XML under :data:`STAGED_FILENAME`.

    The manifest pins a dated file; dated names rotate as NLM republishes,
    so when the pinned URL fails, the newest dated file linked from the
    XML index page is fetched instead. Cache reuse (and the sha256 pin
    machinery, if a pin is ever added) comes from ``fetch_source``.
    """
    staged = replace(
        source, name=STAGED_FILENAME, url=source.urls[0], urls=[source.urls[0]]
    )
    try:
        return fetch_source(staged, dest_dir, transport=transport)
    except FetchError:
        latest = resolve_latest_topics_url(transport=transport)
        staged = replace(source, name=STAGED_FILENAME, url=latest, urls=[latest])
        return fetch_source(staged, dest_dir, transport=transport)
