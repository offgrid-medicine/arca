"""Embedded reader: routing decision and settings (reader wave).

The hub's ``/content/`` proxy asks :func:`wants_reader` before proxying:
PDF/EPUB document URLs requested by a browser get the reader chrome
instead of a raw download, and the reader page loads the document from the
same URL plus ``?raw=1``, which streams through the untouched binary
passthrough. Everything here is pure (no I/O, no template access) so the
decision table and settings resolution are unit-testable offline.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import unquote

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


def build_reader_context(
    path: str, query: str, environ: Mapping[str, str] | None = None
) -> dict:
    """Template context for the reader shell.

    Task 2 seam: settings + raw document URL + filename title, with an
    empty ``nav`` list Task 3 fills from the bundle index (task 3 extends
    this function; the template reads only the keys it needs).
    """
    settings = reader_settings(environ)
    return {
        "settings": settings,
        "theme": settings.theme,
        "sidebar_default": settings.sidebar,
        "raw_url": raw_url(path, query),
        "title": title_from_path(path),
        "nav": [],
    }
