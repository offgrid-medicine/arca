"""StatPearls lane (wave 3, Task 2): verbatim chapters, pinned own-lane source.

StatPearls (StatPearls Publishing LLC) is a clinician-authored medical
reference distributed on NCBI Bookshelf under CC BY-NC-ND 4.0 (book page
NBK430685, accessed 2026-12-06): "permits others to distribute the work,
provided that the article is not altered or used commercially." The ND
clause is binding on this lane: chapter article HTML ships UNALTERED —
the only transformations applied are stripping page chrome
(script/style/nav/form/iframe) and neutralizing attributes that point
off-page (``href`` unless an in-page ``#anchor``, ``src``, ``srcset``,
``poster``, ``xlink:href``, URL-valued ``data-*``, and inline ``style``
containing ``url(``) — the offline rule: generated pages contain no
external hyperlinks. Content is never reworded, abridged, or
annotated, and every rendered page carries the attribution footer.

The lane has two pieces:

- :func:`enumerate_chapters` lists every chapter through NCBI
  E-utilities: esearch ``db=books`` with the term
  ``"statpearls"[book] AND chapter[rtype]`` (Count 8504, live-verified
  2026-12-06), paged with ``retstart``/``retmax=500``, then esummary in
  batches of 200. Each DocSum's ``RID`` item yields the chapter's
  ``NBK\\d+`` accession via regex (RIDs look like ``NBK537131`` or
  ``NBK537131/article-20400.s10``); records with no NBK in the RID are
  skipped and counted (logged), never fatal. E-utilities calls carry
  ``tool``/``email`` params per NCBI usage policy. (Note: db=books does
  not index an ``rtype`` field — NCBI reports ``FieldNotFound: rtype``
  and translates the term to ``chapter[All Fields]``; the query is kept
  verbatim as vetted and returns the expected 8504 hits.)
- :func:`scrape_statpearls` fetches each chapter as a Bookshelf HTML page
  at ``https://www.ncbi.nlm.nih.gov/books/<NBK>/`` (efetch db=books
  returns only an IdList — no full text — so the HTML page is the only
  full-text transport), at most 3 requests/second through a monotonic
  clock limiter shared by every request the lane makes, with an
  identifying User-Agent. Raw pages are cached under
  ``cache_dir/<NBK>.html`` (cache hit = no request, so an interrupted
  run resumes) and the enumeration snapshot under
  ``cache_dir/chapters.json`` so ``offline=True`` (pipeline
  ``--skip-fetch``) rebuilds with zero network.

Article container (Review Focus 5): the chapter is
``div.main-content`` (``itemtype="http://schema.org/CreativeWork"``, the
article-carrying child of ``div.document``), which holds
``div.meta-content`` (h1 title, authors, affiliations, last-update) and
``div.jig-ncbiinpagenav.body-content`` (the full chapter text, section
ids matching the RID suffixes, e.g. ``article-20400.s1``). Selector
verified live 2026-12-06: a bounded ``max_chapters=5`` run fetched 5
real chapters (100-193 KB raw pages, ``div.main-content`` present in
all, offline-clean output). Caution for other tooling: NCBI's edge runs
a reCAPTCHA Enterprise gate keyed on CLIENT FINGERPRINT — curl and
headless Chromium get the challenge page from the same IP at the same
minute that httpx is served real pages. A gated (or redesigned) page has
no ``div.main-content`` and fails loudly below, so a transport failure
can never silently ship an empty or chrome-only chapter.
"""

import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from compendium.medlineplus import HtmlPage

logger = logging.getLogger(__name__)

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
BOOKS_URL = "https://www.ncbi.nlm.nih.gov/books/{nbk}/"

ESEARCH_TERM = '"statpearls"[book] AND chapter[rtype]'

CONTACT_EMAIL = "ops@offgrid-medicine.org"
USER_AGENT = f"arca/1.0 (offline medical compendium; contact {CONTACT_EMAIL})"

# NCBI E-utilities usage policy: no more than 3 requests/second without
# an API key, tool+email params on every call.
MAX_RPS = 3.0
PAGE_SIZE = 500
SUMMARY_BATCH = 200

NBK_RE = re.compile(r"NBK\d+")

# Page chrome stripped from the extracted article container (the offline
# rule and the ZIM's no-active-content posture; article text is untouched).
_STRIP_TAGS = ("script", "style", "nav", "form", "iframe")

# Attributes neutralized wherever they appear inside the article: href is
# handled separately (in-page #anchors survive); these never do.
_STRIP_ATTRS = ("src", "srcset", "poster", "xlink:href")

# A data-* attribute whose value looks like a URL (scheme: or //) points
# at remote content (lazy-load images etc.) and is neutralized too.
_URLISH_VALUE = re.compile(r"\s*([a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)

# The enumeration snapshot that makes offline (--skip-fetch) rebuilds
# possible without an esearch call.
LISTING_FILENAME = "chapters.json"

_FETCH_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)

# Transient-status retries (NCBI answers bursts with 429): back off
# exponentially, honoring Retry-After when present. Anything else is loud.
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_RETRIES = 4
_RETRY_BACKOFF = 2.0

_ATTRIBUTION = (
    "From StatPearls (StatPearls Publishing LLC), CC BY-NC-ND 4.0, "
    "fetched {date}. Chapter reproduced unaltered."
)


class StatPearlsError(Exception):
    """Enumeration, chapter fetch, or article extraction failed."""


@dataclass
class ChapterRef:
    nbk: str
    title: str


class _RateLimiter:
    """Monotonic-clock limiter: at most ``rps`` requests per second."""

    def __init__(self, rps: float):
        self._interval = 1.0 / rps
        self._next = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        delay = self._next - now
        if delay > 0:
            time.sleep(delay)
            now = time.monotonic()
        self._next = now + self._interval


def enumerate_chapters(
    client: httpx.Client, *, email: str, tool: str = "arca"
) -> list[ChapterRef]:
    """List every StatPearls chapter via E-utilities esearch + esummary.

    ``client`` is caller-owned (the caller controls transport, politeness,
    and identity headers); every request carries ``tool``/``email``.
    """
    ids = _esearch_ids(client, email=email, tool=tool)
    chapters = []
    seen = set()
    skipped = 0
    for start in range(0, len(ids), SUMMARY_BATCH):
        batch = ids[start : start + SUMMARY_BATCH]
        for title, rid in _esummary_batch(client, batch, email=email, tool=tool):
            match = NBK_RE.search(rid)
            if match is None:
                skipped += 1
                continue
            nbk = match.group(0)
            if nbk in seen:
                continue
            seen.add(nbk)
            chapters.append(ChapterRef(nbk=nbk, title=title or nbk))
    if skipped:
        logger.warning(
            "statpearls: %d esummary record(s) had no NBK accession in RID; skipped",
            skipped,
        )
    return chapters


def _get_with_retries(client: httpx.Client, url: str, *, what: str, params=None):
    delay = _RETRY_BACKOFF
    for attempt in range(_MAX_RETRIES + 1):
        try:
            response = client.get(url, params=params)
        except httpx.TransportError as exc:
            # Disconnects/timeouts happen mid-run on a long fetch; retry
            # like a transient status, then fail loudly.
            if attempt == _MAX_RETRIES:
                raise StatPearlsError(f"{what}: request failed: {exc}") from exc
            logger.warning(
                "%s: %s; retrying in %.1fs (attempt %d/%d)",
                what,
                exc,
                delay,
                attempt + 1,
                _MAX_RETRIES,
            )
            time.sleep(delay)
            delay *= 2
            continue
        except httpx.HTTPError as exc:
            raise StatPearlsError(f"{what}: request failed: {exc}") from exc
        if response.status_code not in _RETRY_STATUSES or attempt == _MAX_RETRIES:
            try:
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise StatPearlsError(f"{what}: request failed: {exc}") from exc
            return response
        retry_after = response.headers.get("Retry-After", "")
        wait = float(retry_after) if retry_after.isdigit() else delay
        logger.warning(
            "%s: HTTP %d; retrying in %.1fs (attempt %d/%d)",
            what,
            response.status_code,
            wait,
            attempt + 1,
            _MAX_RETRIES,
        )
        time.sleep(wait)
        delay *= 2


def _get_xml(client: httpx.Client, url: str, params: dict, *, what: str):
    response = _get_with_retries(client, url, what=what, params=params)
    try:
        return ET.fromstring(response.text)
    except ET.ParseError as exc:
        raise StatPearlsError(f"{what}: invalid XML: {exc}") from exc


def _esearch_ids(client: httpx.Client, *, email: str, tool: str) -> list[str]:
    ids = []
    retstart = 0
    count = None
    while count is None or retstart < count:
        root = _get_xml(
            client,
            ESEARCH_URL,
            {
                "db": "books",
                "term": ESEARCH_TERM,
                "retstart": retstart,
                "retmax": PAGE_SIZE,
                "retmode": "xml",
                "tool": tool,
                "email": email,
            },
            what="esearch",
        )
        if count is None:
            count = int(root.findtext("Count") or 0)
        page = [el.text or "" for el in root.findall("IdList/Id")]
        if not page:
            break
        ids.extend(page)
        retstart += len(page)
    return ids


def _esummary_batch(
    client: httpx.Client, ids: list[str], *, email: str, tool: str
) -> list[tuple[str, str]]:
    """(title, RID) per DocSum, in esummary's document order."""
    root = _get_xml(
        client,
        ESUMMARY_URL,
        {
            "db": "books",
            "id": ",".join(ids),
            "retmode": "xml",
            "tool": tool,
            "email": email,
        },
        what="esummary",
    )
    records = []
    for docsum in root.findall("DocSum"):
        title = rid = ""
        for item in docsum.findall("Item"):
            if item.get("Name") == "Title":
                title = item.text or ""
            elif item.get("Name") == "RID":
                rid = item.text or ""
        records.append((title, rid))
    return records


def extract_article(page_html: str, nbk: str):
    """Extract the chapter article from a Bookshelf page, offline-cleaned.

    Returns the ``div.main-content`` element with chrome stripped and
    off-page references removed — the ONLY transformations the ND license
    permits: ``href`` (unless an in-page ``#anchor``), ``src``, ``srcset``,
    ``poster``, and ``xlink:href`` attributes, ``data-*`` attributes whose
    value looks like a URL, and inline ``style`` attributes containing
    ``url(``. Tests apply this same function to the fixture page to pin
    "no other alteration". A page without the container (redesign, bot
    gate, error page) raises :class:`StatPearlsError` naming the NBK.
    """
    soup = BeautifulSoup(page_html, "html.parser")
    article = soup.find("div", class_="main-content")
    if article is None:
        raise StatPearlsError(
            f"chapter {nbk}: page has no div.main-content article container"
        )
    for tag in article.find_all(_STRIP_TAGS):
        tag.decompose()
    for tag in article.find_all(True):
        href = tag.get("href")
        if href is not None and not href.strip().startswith("#"):
            del tag["href"]
        for attr in _STRIP_ATTRS:
            if tag.get(attr) is not None:
                del tag[attr]
        style = tag.get("style")
        if style is not None and "url(" in style.lower():
            del tag["style"]
        for attr in list(tag.attrs):
            if attr.startswith("data-") and _URLISH_VALUE.match(str(tag[attr])):
                del tag[attr]
    return article


def scrape_statpearls(
    cache_dir: Path,
    *,
    email: str,
    transport: httpx.BaseTransport | None = None,
    max_chapters: int | None = None,
    offline: bool = False,
    fetch_date: str | None = None,
) -> list[HtmlPage]:
    """Fetch every StatPearls chapter into offline :class:`HtmlPage` records.

    Raw chapter pages are cached under ``cache_dir/<NBK>.html`` (a cache
    hit makes no request, so an interrupted full fetch resumes where it
    stopped) and the enumeration snapshot under ``cache_dir/chapters.json``.
    With ``offline=True`` (pipeline ``--skip-fetch``) no network is
    touched: the snapshot and every cached page must already exist, and
    anything missing is a loud :class:`StatPearlsError`, never a silent
    partial build. ``fetch_date`` dates the attribution footer (default:
    today, UTC).
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    if fetch_date is None:
        fetch_date = datetime.now(UTC).date().isoformat()
    if offline:
        chapters = _load_listing(cache_dir / LISTING_FILENAME)
        if max_chapters is not None:
            chapters = chapters[:max_chapters]
        return [
            _render_page(chapter, _cached_article(cache_dir, chapter), fetch_date)
            for chapter in chapters
        ]
    limiter = _RateLimiter(MAX_RPS)
    with httpx.Client(
        transport=transport,
        follow_redirects=True,
        timeout=_FETCH_TIMEOUT,
        headers={"User-Agent": USER_AGENT},
        event_hooks={"request": [lambda request: limiter.wait()]},
    ) as client:
        chapters = enumerate_chapters(client, email=email)
        if not chapters:
            raise StatPearlsError(
                "esearch returned zero chapters — refusing to build an "
                "empty lane (check the query and the network)"
            )
        (cache_dir / LISTING_FILENAME).write_text(
            json.dumps([asdict(chapter) for chapter in chapters], indent=1) + "\n",
            encoding="utf-8",
        )
        if max_chapters is not None:
            chapters = chapters[:max_chapters]
        return [
            _render_page(
                chapter, _fetch_article(client, cache_dir, chapter), fetch_date
            )
            for chapter in chapters
        ]


def _load_listing(path: Path) -> list[ChapterRef]:
    if not path.is_file():
        raise StatPearlsError(
            f"no chapter listing at {path}; run once without --skip-fetch"
        )
    chapters = [
        ChapterRef(nbk=entry["nbk"], title=entry["title"])
        for entry in json.loads(path.read_text(encoding="utf-8"))
    ]
    if not chapters:
        raise StatPearlsError(f"zero chapters in {path}")
    return chapters


def _cached_article(cache_dir: Path, chapter: ChapterRef):
    cache_file = cache_dir / f"{chapter.nbk}.html"
    if not cache_file.is_file():
        raise StatPearlsError(
            f"chapter {chapter.nbk}: --skip-fetch but no cached page at "
            f"{cache_file}; run once without --skip-fetch"
        )
    return extract_article(cache_file.read_text(encoding="utf-8"), chapter.nbk)


def _fetch_article(client: httpx.Client, cache_dir: Path, chapter: ChapterRef):
    cache_file = cache_dir / f"{chapter.nbk}.html"
    if cache_file.is_file():
        try:
            return extract_article(cache_file.read_text(encoding="utf-8"), chapter.nbk)
        except StatPearlsError:
            # A truncated entry (mid-write kill) must not poison every
            # future run: drop it and fall through to re-fetch.
            logger.warning(
                "chapter %s: cached page at %s has no article container; "
                "discarding and re-fetching",
                chapter.nbk,
                cache_file,
            )
            cache_file.unlink()
    url = BOOKS_URL.format(nbk=chapter.nbk)
    delay = _RETRY_BACKOFF
    for attempt in range(_MAX_RETRIES + 1):
        response = _get_with_retries(client, url, what=f"chapter {chapter.nbk}")
        try:
            # Extract BEFORE caching: a gated/error page (no article
            # container) never poisons the cache.
            article = extract_article(response.text, chapter.nbk)
        except StatPearlsError:
            # NCBI's edge gate is intermittent (score-based), so a missing
            # container is retried like a transient status; a genuine
            # redesign fails every attempt and still raises, naming the NBK.
            if attempt == _MAX_RETRIES:
                raise
            logger.warning(
                "chapter %s: no article container (intermittent bot gate or "
                "transient page); retrying in %.1fs (attempt %d/%d)",
                chapter.nbk,
                delay,
                attempt + 1,
                _MAX_RETRIES,
            )
            time.sleep(delay)
            delay *= 2
            continue
        _write_cache(cache_file, response.text)
        return article


def _write_cache(cache_file: Path, text: str) -> None:
    """Atomic cache write: temp file + rename, so a mid-write kill can
    never leave a truncated <NBK>.html at the final path."""
    tmp = cache_file.with_name(cache_file.name + ".part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, cache_file)


def _render_page(chapter: ChapterRef, article, fetch_date: str) -> HtmlPage:
    footer = _ATTRIBUTION.format(date=escape(fetch_date))
    html = (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{escape(chapter.title)}</title>\n"
        "</head>\n"
        "<body>\n"
        f'<div class="content">\n{article.decode_contents()}\n</div>\n'
        f"<footer><p>{footer}</p></footer>\n"
        "</body>\n</html>\n"
    )
    return HtmlPage(path=f"chapters/{chapter.nbk}.html", title=chapter.title, html=html)
