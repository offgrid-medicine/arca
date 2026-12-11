"""Embedded reader: routing decision, settings, bundle nav (reader wave).

The hub's ``/content/`` proxy asks :func:`wants_reader` before proxying:
PDF/EPUB document URLs requested by a browser get the reader chrome
instead of a raw download, and the reader page loads the document from the
same URL plus ``?raw=1``, which streams through the untouched binary
passthrough. The routing/settings helpers are pure (no I/O, no template
access) so the decision table and settings resolution are unit-testable
offline; bundle navigation (:func:`load_book_nav`) is the one piece that
talks to the kiwix upstream, through the same httpx transport seam as the
proxy, with an in-process per-book cache and graceful degradation to an
empty nav.
"""

import os
import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

import httpx

READER_EXTENSIONS = (".pdf", ".epub")

THEMES = ("light", "dark", "system")
SIDEBAR_STATES = ("open", "closed")

DEFAULT_THEME = "system"
DEFAULT_SIDEBAR = "open"

_RAW_PARAM_RE = re.compile(r"^raw=")


@dataclass(frozen=True)
class ReaderSettings:
    """Server-side reader defaults, resolved from the environment.

    ``theme`` is the initial light/dark/system mode; per-user overrides
    live in localStorage (reader chrome, Task 4). ``sidebar`` is the
    desktop default (mobile presentation is client-side, Task 4).
    """

    theme: str
    sidebar: str


def reader_settings(environ: Mapping[str, str] | None = None) -> ReaderSettings:
    """Resolve ``ARCA_READER_THEME`` / ``ARCA_READER_SIDEBAR``.

    Values are matched case-insensitively (after stripping whitespace);
    anything unrecognized — including an unset variable — falls back to
    the default rather than breaking the page.
    """
    env = os.environ if environ is None else environ
    theme = str(env.get("ARCA_READER_THEME", "")).strip().lower()
    sidebar = str(env.get("ARCA_READER_SIDEBAR", "")).strip().lower()
    return ReaderSettings(
        theme=theme if theme in THEMES else DEFAULT_THEME,
        sidebar=sidebar if sidebar in SIDEBAR_STATES else DEFAULT_SIDEBAR,
    )


def _raw_requested(query: object) -> bool:
    """True when the query string carries ``raw=1``.

    Accepts a mapping (``request.query_params``) or a raw query string
    (with or without a leading ``?``). Only the exact ``raw=1`` pair
    opts out of the reader — ``raw=0`` (or any other value) does not.
    """
    if isinstance(query, str):
        body = query.removeprefix("?")
        return any(part == "raw=1" for part in body.split("&") if part)
    get = getattr(query, "get", None)
    if callable(get):
        return get("raw") == "1"
    return False


def _accepts_html(accept: str) -> bool:
    """True when the Accept header offers ``text/html`` or ``*/*``.

    Anything else (fetch/XHR JSON, ``application/pdf``, a bare
    ``text/*``) means a non-browser client and passes through raw. A
    missing/empty Accept header is treated the same way: browsers always
    send one, so its absence says "not a browser".
    """
    for item in accept.split(","):
        media_range = item.split(";", 1)[0].strip().lower()
        if media_range in ("text/html", "*/*"):
            return True
    return False


def wants_reader(path: str, query: object, method: str, accept: str) -> bool:
    """Interception decision for ``/content/`` requests (spec table).

    Reader iff ALL of: path ends in ``.pdf``/``.epub`` (case-insensitive),
    the query has no ``raw=1``, the method is GET (HEAD and anything else
    always pass through raw), and the Accept header includes
    ``text/html`` or ``*/*``.
    """
    if not path.lower().endswith(READER_EXTENSIONS):
        return False
    if _raw_requested(query):
        return False
    if method.upper() != "GET":
        return False
    return _accepts_html(accept)


def title_from_path(path: str) -> str:
    """Document title fallback: the filename stem, humanized.

    Percent-encoding is decoded and underscores become spaces (bundle
    files snake_case their names); hyphens are kept. An empty result
    falls back to the plain segment, then to a generic label.
    """
    segment = unquote(path.rsplit("/", 1)[-1])
    stem = re.sub(r"\.(pdf|epub)$", "", segment, flags=re.IGNORECASE)
    return stem.replace("_", " ") or segment or "document"


def raw_url(path: str, query: str) -> str:
    """The document URL the reader page loads: same path, ``raw=1`` added.

    Existing query parameters are preserved; a pre-existing ``raw`` param
    (any value) is replaced rather than duplicated.
    """
    params = [
        part for part in query.split("&") if part and not _RAW_PARAM_RE.match(part)
    ]
    params.append("raw=1")
    return f"{path}?{'&'.join(params)}"


def bundle_url(path: str) -> str:
    """The bundle root (``/content/<book>/``) for a document route path.

    ``path`` is the ``/content/{path:path}`` route parameter (book-relative,
    e.g. ``borden_en_2026-11/A/ch1.pdf``). kiwix redirects the bundle root
    onto the book's main page, so it is the deterministic "bundle page"
    even without a Referer.
    """
    book = path.split("/", 1)[0].strip("/")
    return f"/content/{book}/" if book else "/content/"


def referer_back_url(referer: str, path: str, origin: str) -> str | None:
    """The bundle page to link back to, from the Referer header.

    Returns the referer's path when the referer is a SAME-ORIGIN page
    inside the document's own book (``/content/<book>/...``); anything
    else — cross-origin, another book, a hub page, missing — yields None
    and the caller falls back to :func:`bundle_url`. Query and fragment
    are dropped: the back link targets the bundle page itself.
    """
    if not referer:
        return None
    parts = urlsplit(referer)
    if not parts.scheme or f"{parts.scheme}://{parts.netloc}" != origin:
        return None
    prefix = "/content/" + path.split("/", 1)[0].strip("/") + "/"
    if prefix != "/content//" and parts.path.startswith(prefix):
        return parts.path
    return None


# The nav fetch gets tighter bounds than the document proxy (10s): the
# reader chrome renders around the document, so a wedged upstream should
# cost the sidebar, not the page. Loopback connect failures are instant
# anyway; these bounds cap a hanging-accept kiwix.
NAV_TIMEOUT = httpx.Timeout(connect=5.0, read=5.0, write=5.0, pool=5.0)

# (base_url, book) -> parsed nav; only used when the caller does not pass
# its own cache. create_app passes an app-owned dict so tests (and future
# multi-app processes) never share entries across upstreams.
_NAV_CACHE: dict = {}

_INDEX_HTML = "index.html"


class _AnchorParser(HTMLParser):
    """Collect (href, text) for every <a> in a bundle index page.

    Anchor text is captured across nested inline markup (<b>, <span>, ...);
    a nested <a> closes the previous one and any anchor still open at EOF
    is flushed on close() — real indexes are not always well-formed.
    ``convert_charrefs`` decodes entities so titles are clean.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._open: list[list] = []  # [[href, [text chunks]], ...]
        self.anchors: list[tuple[str, str]] = []

    def _emit(self, href: str, chunks: list) -> None:
        title = " ".join("".join(chunks).split())
        self.anchors.append((href, title))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href is not None:
                if self._open:
                    self._emit(*self._open.pop())  # nested <a> closes previous
                self._open.append([href, []])

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._open:
            self._emit(*self._open.pop())

    def handle_data(self, data: str) -> None:
        for entry in self._open:
            entry[1].append(data)

    def close(self) -> None:
        super().close()
        while self._open:
            self._emit(*self._open.pop())


def _normalize_doc_url(url: str) -> str:
    """Identity for current-marking: unquoted path, raw=1 stripped.

    Fragments never count (``ch1.pdf#page=2`` is still ``ch1.pdf``); the
    exact ``raw=1`` pair is dropped so index links that carry it still
    match; a trailing ``index.html`` is equivalent to its directory
    (``/A/index.html`` == ``/A/``).
    """
    parts = urlsplit(url)
    path = unquote(parts.path)
    if path.endswith("/" + _INDEX_HTML):
        path = path[: -len(_INDEX_HTML)]
    query = "&".join(
        sorted(part for part in parts.query.split("&") if part and part != "raw=1")
    )
    return f"{path}?{query}" if query else path


def _book_content_prefix(index_url: str) -> str:
    """``/content/<book>/`` for an index URL, or "" when not a content URL.

    The index URL is the final upstream URL after redirects, so a kiwix
    redirect of ``/content/<book>/`` onto the book's main page (e.g.
    ``/content/<book>/A/index.html``) still yields the book prefix.
    """
    segments = [unquote(s) for s in urlsplit(index_url).path.split("/") if s]
    if len(segments) >= 2 and segments[0] == "content":
        return "/" + segments[0] + "/" + segments[1] + "/"
    return ""


def parse_index_nav(html: str, index_url: str, current_href: str) -> list[dict]:
    """Bundle index anchors → ``[{title, href, is_current}]``.

    Hrefs are resolved relative to ``index_url`` (the final upstream URL
    after any redirect) and returned hub-relative — ``/content/<book>/...``
    with query/fragment kept — so sidebar links open in the reader via the
    hub proxy. The nav lists the book's own files: entries whose resolved
    path leaves ``/content/<book>/`` (kiwix chrome, external sites) and
    fragment/empty hrefs are dropped. Anchors with no text fall back to
    their filename.
    """
    parser = _AnchorParser()
    try:
        parser.feed(html)
        parser.close()
    except (ValueError, AssertionError):
        return []  # exotic parser fault on hostile markup → no nav, never an error
    prefix = _book_content_prefix(index_url)
    current = _normalize_doc_url(current_href)
    nav: list[dict] = []
    for raw_href, title in parser.anchors:
        raw_href = raw_href.strip()
        if not raw_href or raw_href.startswith("#"):
            continue
        resolved = urljoin(index_url, raw_href)
        parts = urlsplit(resolved)
        if parts.scheme not in ("", "http", "https"):
            continue  # mailto:, javascript:, ...
        path = unquote(parts.path)
        if prefix and not path.startswith(prefix):
            continue  # kiwix chrome / another book / external site
        params = [p for p in parts.query.split("&") if p and not _RAW_PARAM_RE.match(p)]
        href = path + ("?" + "&".join(params) if params else "")
        if parts.fragment:
            href += "#" + parts.fragment
        nav.append(
            {
                "title": title or path.rsplit("/", 1)[-1] or raw_href,
                "href": href,
                "is_current": _normalize_doc_url(resolved) == current,
            }
        )
    return nav


async def load_book_nav(
    path: str,
    current_href: str | None = None,
    *,
    base_url: str,
    transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    timeout: httpx.Timeout | None = None,
    cache: MutableMapping | None = None,
) -> list[dict]:
    """Fetch and parse the bundle index nav for ``/content/<book>/<doc>``.

    The bundle root (``/content/<book>/``) is fetched from the kiwix
    upstream through the SAME httpx transport seam the proxy uses
    (``kiwix_transport`` in tests). Any failure — unreachable upstream,
    non-200, non-HTML, parse error — yields ``[]`` (the reader renders
    without a sidebar; never an error page). Successful parses (including
    an index with no usable anchors) are cached per book for the process
    lifetime; failures are NOT cached so a kiwix that comes back appears
    without a reboot.
    """
    book = path.split("/", 1)[0].strip("/")
    if not book:
        return []
    store = _NAV_CACHE if cache is None else cache
    key = (base_url, book)
    if key in store:
        return list(store[key])
    client = httpx.AsyncClient(
        base_url=base_url,
        timeout=NAV_TIMEOUT if timeout is None else timeout,
        transport=transport,
    )
    try:
        response = await client.get(
            f"/content/{book}/", follow_redirects=True
        )
    except (httpx.HTTPError, httpx.InvalidURL):
        return []  # upstream down or unbuildable URL — sidebar degrades
    finally:
        await client.aclose()
    if response.status_code != 200:
        return []
    media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type != "text/html":
        return []
    nav = parse_index_nav(
        response.text,
        str(response.url),
        current_href if current_href is not None else "/content/" + path,
    )
    store[key] = list(nav)
    return nav


def build_reader_context(
    path: str,
    query: str,
    environ: Mapping[str, str] | None = None,
    *,
    nav: list[dict] | None = None,
) -> dict:
    """Template context for the reader shell.

    Settings + raw document URL + title + format + bundle nav. The title
    prefers the current nav entry's title (the bundle's own name for the
    document) and falls back to the humanized filename; ``format`` is
    ``pdf``/``epub``/``other`` from the path suffix (the template renders
    an EPUB pending notice, Task 5 wires the rendition). ``nav_available``
    is False when the bundle index gave us no entries — the template hides
    the sidebar chrome instead of rendering an empty drawer.
    """
    settings = reader_settings(environ)
    nav = list(nav or [])
    current = next((entry for entry in nav if entry.get("is_current")), None)
    suffix = path.rsplit("/", 1)[-1].rsplit(".", 1)
    format_ = suffix[1].lower() if len(suffix) == 2 and suffix[1] else "other"
    return {
        "settings": settings,
        "theme": settings.theme,
        "sidebar_default": settings.sidebar,
        "raw_url": raw_url(path, query),
        "title": current["title"] if current else title_from_path(path),
        "format": format_ if format_ in ("pdf", "epub") else "other",
        "nav": nav,
        "nav_available": bool(nav),
    }
