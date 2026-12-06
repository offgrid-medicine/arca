"""CDC HTML scrape lane (wave 2): Yellow Book + Field Epidemiology Manual.

Both manuals are HTML-only on cdc.gov — no official PDF of any current
edition exists (wave-1 vetting, 2026-12-05) — so they ship via this
multi-page scrape lane. The CDC-authored web content is a US federal
government work (public-domain-us-gov); CDC's "Use of Agency Materials"
page requires attribution to the agency, which every rendered page footer
carries. "CDC Yellow Book™" is a trademark: it is never the ZIM's brand.

:func:`scrape_manual` fetches a manual's index page, enumerates chapter
links matching the manifest's ``link_regex`` (both manuals use CDC
TemplatePackage 5.0 with a single ``div#content`` main container,
verified live 2026-12-06), fetches each chapter sequentially with a
politeness delay, and renders one offline :class:`HtmlPage` per chapter:

- the content is the page's ``div#content`` with scripts/nav/forms/
  buttons and remote media stripped; ``<img>`` tags are dropped keeping
  alt text (no media is staged), while in-content third-party figure
  credits survive as plain text — they are attribution, not links;
- the offline rule is binding: links to other scraped chapters become
  local relative links, every other hyperlink (external sites, mailto,
  unscrapeable same-host pages) is unwrapped to its anchor text, and
  in-page ``#anchor`` links are kept;
- every page ends with a plain attribution footer: source, edition,
  fetch date, "US government work, public domain".

Failures are loud, never partial (Review Focus 3): an unreachable index
fails the stage (there is NO Wayback fallback for multi-page scrapes — a
byte-identical preservation transport cannot replay a scrape), a chapter
page missing ``div#content`` errors naming the slug, and a scrape that
extracts zero pages is a hard error. Rendered pages are staged under
``staging/<source>/`` so ``--skip-fetch`` rebuilds offline.
"""

import posixpath
import re
import shutil
import time
from datetime import UTC, datetime
from html import escape, unescape
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from compendium.medlineplus import HtmlPage

# Floor between chapter fetches; the tests monkeypatch time.sleep, never
# this value, so a live scrape always stays polite.
POLITENESS_DELAY = 0.5

_FETCH_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)

# UI chrome and active/remote content stripped from the extracted
# div#content (the real pages keep scripts/nav outside it, but in-content
# share/print widgets and tracking scripts are dropped defensively).
_STRIP_TAGS = (
    "script",
    "style",
    "nav",
    "form",
    "iframe",
    "video",
    "audio",
    "button",
    "select",
)


class HtmlScrapeError(Exception):
    """A manual index/chapter fetch or content extraction failed."""


def scrape_manual(
    index_url: str,
    link_regex: str,
    *,
    source_label: str,
    transport: httpx.BaseTransport | None = None,
    fetch_date: str | None = None,
) -> list[HtmlPage]:
    """Scrape one manual into offline pages, one per chapter link.

    ``link_regex`` matches against the URL PATH of links found on the
    index page (so absolute and root-relative hrefs to the same chapter
    dedupe). Local page paths are the chapter paths relative to their
    common base directory. ``source_label`` names the source and edition
    in the attribution footer (e.g. "CDC Yellow Book 2026, cdc.gov");
    ``fetch_date`` defaults to today (UTC).
    """
    try:
        pattern = re.compile(link_regex)
    except re.error as exc:
        raise HtmlScrapeError(f"invalid link_regex {link_regex!r}: {exc}") from exc
    if fetch_date is None:
        fetch_date = datetime.now(UTC).date().isoformat()
    with httpx.Client(
        transport=transport, follow_redirects=True, timeout=_FETCH_TIMEOUT
    ) as client:
        index_html = _get(client, index_url, what="manual index")
        links = _enumerate_links(index_html, index_url, pattern)
        if not links:
            raise HtmlScrapeError(
                f"no chapter links on {index_url} matched link_regex {link_regex!r}"
            )
        link_map = dict(zip(links, _local_paths(links), strict=True))
        pages = []
        for url in links:
            time.sleep(POLITENESS_DELAY)
            html = _get(client, url, what=f"chapter {url}")
            pages.append(
                _render_page(
                    url,
                    html,
                    link_map,
                    source_label=source_label,
                    fetch_date=fetch_date,
                )
            )
    return pages


def _get(client: httpx.Client, url: str, *, what: str) -> str:
    try:
        response = client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise HtmlScrapeError(f"{what}: fetch failed: {exc}") from exc
    return response.text


def _enumerate_links(index_html: str, index_url: str, pattern) -> list[str]:
    """Chapter URLs on the index page, in document order, deduplicated."""
    soup = BeautifulSoup(index_html, "html.parser")
    index_parts = urlsplit(index_url)
    links = []
    for anchor in soup.find_all("a", href=True):
        parts = urlsplit(urljoin(index_url, anchor["href"]))
        if parts.hostname != index_parts.hostname:
            continue
        if parts.path == index_parts.path:
            continue
        if not pattern.match(parts.path):
            continue
        url = f"{parts.scheme}://{parts.netloc}{parts.path}"
        if url not in links:
            links.append(url)
    return links


def _local_paths(links: list[str]) -> list[str]:
    """Local ZIM paths: chapter URL paths relative to their common base."""
    paths = [urlsplit(url).path for url in links]
    if len(paths) > 1:
        base = posixpath.commonpath(paths)
    else:
        base = posixpath.dirname(paths[0])
    return [
        path.removeprefix(base).lstrip("/") or posixpath.basename(path)
        for path in paths
    ]


def _render_page(
    page_url: str,
    html: str,
    link_map: dict[str, str],
    *,
    source_label: str,
    fetch_date: str,
) -> HtmlPage:
    soup = BeautifulSoup(html, "html.parser")
    content = soup.find("div", id="content")
    if content is None:
        raise HtmlScrapeError(
            f"chapter {link_map[page_url]}: page has no div#content ({page_url})"
        )
    title = _page_title(soup, page_url)
    _strip_chrome(content)
    _rewrite_links(content, page_url, link_map)
    footer = (
        f"Source: {escape(source_label)}, fetched {escape(fetch_date)}"
        " — US government work, public domain"
    )
    page_html = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{escape(title)}</title>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{escape(title)}</h1>\n"
        f'<div class="content">\n{content.decode_contents()}\n</div>\n'
        f"<footer><p>{footer}</p></footer>\n"
        "</body>\n</html>\n"
    )
    return HtmlPage(path=link_map[page_url], title=title, html=page_html)


def _page_title(soup: BeautifulSoup, page_url: str) -> str:
    """Chapter title: the page <h1> (which on CDC TemplatePackage 5.0
    pages lives OUTSIDE div#content), else the <title> tag sans the
    " | CDC …" suffix, else the slug."""
    h1 = soup.find("h1")
    if h1 is not None and h1.get_text(strip=True):
        return h1.get_text(strip=True)
    if soup.title is not None and soup.title.get_text(strip=True):
        return soup.title.get_text(strip=True).split(" | ")[0]
    slug = posixpath.basename(urlsplit(page_url).path)
    return slug.removesuffix(".html")


def _strip_chrome(content) -> None:
    for tag in content.find_all(_STRIP_TAGS):
        tag.decompose()
    # No media is staged: <img> tags go, alt text stays. In-content
    # figure credits are separate caption text and survive untouched.
    for img in content.find_all("img"):
        alt = (img.get("alt") or "").strip()
        if alt:
            img.replace_with(alt)
        else:
            img.decompose()


def _rewrite_links(content, page_url: str, link_map: dict[str, str]) -> None:
    """Same-manual links become local relative links; every other
    hyperlink unwraps to its anchor text. In-page anchors are kept."""
    current = link_map[page_url]
    for anchor in content.find_all("a"):
        href = (anchor.get("href") or "").strip()
        if href.startswith("#"):
            continue
        target = _local_target(href, page_url, current, link_map)
        if target is None:
            anchor.unwrap()
        else:
            anchor.attrs = {"href": target}


def _local_target(
    href: str, page_url: str, current: str, link_map: dict[str, str]
) -> str | None:
    if not href:
        return None
    parts = urlsplit(urljoin(page_url, href))
    url = f"{parts.scheme}://{parts.netloc}{parts.path}"
    target = link_map.get(url)
    if target is None:
        return None
    rel = posixpath.relpath(target, posixpath.dirname(current) or ".")
    if parts.fragment:
        rel = f"{rel}#{parts.fragment}"
    return rel


def stage_pages(pages: list[HtmlPage], staged_dir: Path) -> None:
    """Write rendered pages under ``staged_dir``, replacing any stale
    staging (a rescrape must never leave removed chapters behind)."""
    staged_dir = Path(staged_dir)
    if staged_dir.exists():
        shutil.rmtree(staged_dir)
    for page in pages:
        target = staged_dir / page.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page.html, encoding="utf-8")


def load_staged_pages(staged_dir: Path) -> list[HtmlPage]:
    """Reload staged pages for an offline (--skip-fetch) rebuild.

    Loud when the staging directory is missing or holds zero pages —
    never a silent skip, never an empty ZIM.
    """
    staged_dir = Path(staged_dir)
    if not staged_dir.is_dir():
        raise HtmlScrapeError(
            f"no staged pages directory at {staged_dir}; run once without --skip-fetch"
        )
    pages = []
    for path in sorted(staged_dir.rglob("*.html")):
        html = path.read_text(encoding="utf-8")
        match = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
        title = unescape(match.group(1)).strip() if match else path.stem
        pages.append(
            HtmlPage(
                path=path.relative_to(staged_dir).as_posix(), title=title, html=html
            )
        )
    if not pages:
        raise HtmlScrapeError(f"zero pages staged in {staged_dir}")
    return pages
