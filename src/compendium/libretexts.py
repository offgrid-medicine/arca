"""LibreTexts Español audited per-book lane (content tranche 2, Task 5).

Each manifest ``payload: libretexts-book`` source is ONE hand-picked
LibreTexts Español book (controller ruling T2-R3 / W2-R7: book URLs stay
manifest-listed; no catalog enumeration — the license gate requires a
per-book audit trail). The lane is the license filter before consumers
applied to page-level metadata (the Khan W3-R4 posture):

1. The book's page set is enumerated breadth-first over the coverpage
   subtree — every MindTouch page HTML carries its children's links and
   its own ``div.autoattribution`` license footer, so no API token is
   needed. Each page HTML stages under ``pages/`` keyed by URL hash (the
   page set is the resumable cache; re-runs fetch only new pages).
2. :func:`audit_book_license` runs the per-page license census: every
   page's footer must resolve to an admitted license key or the WHOLE
   BOOK is rejected with :class:`LibreTextsLicenseError` naming the
   offending pages — no staging of the export, no ZIM. The admission
   set is the spec's gate: cc-by-4.0 / cc-by-sa-4.0 / cc-by-nc-sa-4.0
   (NOT the licenses.yaml verbatim-only ND keys).
3. Only after the audit passes does the lane fetch the book's whole-book
   PDF export through the downloads.libretexts.org job API
   (:func:`fetch_book_export_pdf`) — the single artifact the PDF ZIM is
   built from, sha256-pinned per staged filename like any other source.

The PDF export's own text layer is NOT the audit source: live probed
2026-12-10 on *Microbiología (Sin límites)*, five exported pages (Licensing,
Index, Glossary, 15.3A, 15.3B) carry no resolvable license name there, and
the PDF has no link annotations to check — while the site HTML shows the
truth (15.3A/15.3B declare ``not declared``; the structural pages state
nothing; the export's own Detailed Licensing reads "Detailed licensing
information for this resource is not available at this time."). The book
FAILED its audit and was rejected (ruling T2-R3); the site HTML footer is
the binding gate, the PDF the verbatim ship artifact. The staged page set
is a conservative superset of the export's page set (verified live: all
776 exported footer pages were inside the audited 782), so the audit
covers every shipped page.
"""

import hashlib
import html as html_module
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from compendium.fetch import FetchError, FetchResult
from compendium.manifest import Source

# LibreTexts whole-book export service (the "Download Full Book (PDF)"
# toolbar button's backend, read from libreExportButtons-1.1.1.min.js):
# POST {base}/job {url}; poll GET {base}/job/<id> until finished; the
# job's bookID gives GET {base}/download/<bookID>/pdf.
EXPORT_API_BASE = "https://downloads.libretexts.org/api/v1"

# The spec's admission gate (cc-by-sa-4.0 / cc-by-4.0 / cc-by-nc-sa-4.0).
ADMIT_LICENSES = frozenset({"cc-by-4.0", "cc-by-sa-4.0", "cc-by-nc-sa-4.0"})

# Per-book page cap: the audited *Microbiología (Sin límites)* exports
# ~777 pages; 2000 leaves generous headroom while stopping a runaway
# enumeration (a site layout change looping the BFS) from grinding the
# host — exceeding the cap is a loud error, never a silent truncation.
MAX_BOOK_PAGES = 2000

# Floor between page fetches, mirroring the htmlscrape lane's politeness.
POLITENESS_DELAY = 0.5

# Export job polling: the whole-book PDF of a ~800-page book took ~7 min
# server-side on 2026-12-10; 15 s polls inside a 45 min budget.
JOB_POLL_INTERVAL = 15.0
JOB_TIMEOUT = 2700.0

_PDF_MAGIC = b"%PDF"
_CHUNK_SIZE = 1024 * 1024

# The MindTouch autoattribution footer, seen live 2026-12-10:
#   <div class="autoattribution"><p>This page titled
#   <a class="internal mt-self-link" ...>1.1: Título</a> was last
#   modified on ... and is shared under a
#   <a href="https://creativecommons.org/licenses/by-sa/4.0">CC BY-SA
#   4.0</a> license and was authored, remixed, and/or curated by ...
# Undeclared licenses render as an EMPTY-HREF anchor ("not declared"),
# and LibreTexts-generated structural pages (TitlePage, Index, ...) may
# carry no footer sentence at all — both are loud-reject outcomes.
_SELF_LINK_RE = re.compile(
    r'<a\b[^>]*class="[^"]*mt-self-link[^"]*"[^>]*>(?P<title>[^<]+)</a>',
    re.IGNORECASE,
)
_FOOTER_RE = re.compile(
    r"is shared under (?:a|an)\s+"
    r'(?:<a\b[^>]*?href="(?P<href>[^"]*)"[^>]*>(?P<anchor_text>[^<]{0,80}?)</a>\s*)?'
    r"(?P<text>[^<]{0,80}?)"
    r"\s+license\b",
    re.IGNORECASE,
)
_CC_PATH_RE = re.compile(r"/licenses/([a-z\-]+)/(\d\.\d)")
_CC_TEXT_RE = re.compile(r"\b(CC)\s+([A-Z\-]+)\s+(\d\.\d)\b")
_TITLE_SUFFIX_RE = re.compile(r"\s+-\s+LibreTexts.*$", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")

# Index of the staged page set: one JSON object per line, BFS order.
PAGES_INDEX = "pages.jsonl"


class LibreTextsLicenseError(Exception):
    """A book failed the per-page license audit; names offending pages."""


class LibreTextsError(Exception):
    """A book enumeration/staging failure (cap exceeded, bad page set)."""


@dataclass
class Page:
    """One exported book page: its URL, self-declared title, raw HTML."""

    url: str
    title: str
    html: str


@dataclass
class AuditResult:
    """The per-page license census of an audited book."""

    census: dict[str, list[str]] = field(default_factory=dict)

    @property
    def pages(self) -> int:
        return sum(len(titles) for titles in self.census.values())

    def summary(self) -> str:
        parts = ", ".join(
            f"{len(titles)}× {key}" for key, titles in self.census.items()
        )
        return f"{self.pages} pages: {parts}"

    def to_json(self) -> str:
        return json.dumps({"pages": self.pages, "census": self.census})

    @classmethod
    def from_json(cls, raw: str) -> "AuditResult":
        data = json.loads(raw)
        return cls(census={key: list(titles) for key, titles in data["census"].items()})


def _normalize_cc(href: str | None, text: str | None) -> str | None:
    """Map a footer license href/text to a canonical ``cc-<...>-<ver>`` key."""
    if href:
        match = _CC_PATH_RE.search(html_module.unescape(href))
        if match:
            return f"cc-{match.group(1)}-{match.group(2)}"
    if text:
        match = _CC_TEXT_RE.search(html_module.unescape(text).upper())
        if match:
            return f"cc-{match.group(2).lower()}-{match.group(3)}"
    return None


def extract_page_license(page_html: str) -> str | None:
    """Resolve a page's autoattribution footer to a license key.

    Returns the canonical key (``cc-by-sa-4.0``) when the footer names a
    Creative Commons license (a creativecommons.org href wins over link
    text); the literal footer statement for a present-but-unrecognized
    one (``"not declared"`` on *Microbiología (Sin límites)*'s 15.3A/
    15.3B, seen live 2026-12-10); or ``None`` when no footer sentence
    exists at all.
    """
    match = _FOOTER_RE.search(page_html)
    if match is None:
        return None
    href = match.group("href") or ""
    if not href.startswith("https://creativecommons.org/licenses/"):
        href = None
    statement = match.group("anchor_text") if match.group("anchor_text") is not None else match.group("text")
    key = _normalize_cc(href, statement)
    if key is not None:
        return key
    text = " ".join((statement or "").split())
    return text or "empty"


def extract_page_title(page_html: str) -> str | None:
    """A page's self-declared title (the mt-self-link text)."""
    match = _SELF_LINK_RE.search(page_html)
    if match:
        return " ".join(html_module.unescape(match.group("title")).split())
    match = re.search(r"<title>(?P<title>[^<]+)</title>", page_html, re.IGNORECASE)
    if match:
        title = " ".join(html_module.unescape(match.group("title")).split())
        return _TITLE_SUFFIX_RE.sub("", title).strip() or None
    return None


def audit_book_license(export_pages, admit=ADMIT_LICENSES) -> AuditResult:
    """The license filter before consumers, at page granularity.

    Every page's license footer must resolve to a key in ``admit`` or
    the whole book is rejected: :class:`LibreTextsLicenseError` names
    each offending page and why. An empty page set is a loud rejection
    too (never a silently empty audit). On success returns the census.
    """
    offenders: list[str] = []
    census: dict[str, list[str]] = {}
    if not export_pages:
        raise LibreTextsLicenseError(
            "LibreTexts book audit FAILED — the exported page set is empty; "
            "the book is rejected (no staging, no ZIM)"
        )
    for page in export_pages:
        title = page.title or page.url
        key = extract_page_license(page.html)
        if key is None:
            offenders.append(f"{title} (no license footer)")
        elif key not in admit:
            offenders.append(f"{title} (license {key!r} is not admitted)")
        else:
            census.setdefault(key, []).append(title)
    if offenders:
        raise LibreTextsLicenseError(
            f"LibreTexts book audit FAILED — {len(offenders)} of "
            f"{len(export_pages)} page(s) off-license or unparseable; the "
            "whole book is rejected (no staging, no ZIM): "
            + "; ".join(offenders)
        )
    return AuditResult(census=census)


def parse_book_tree(page_html: str, cover_url: str) -> list[str]:
    """Direct child page URLs of one book page, sorted and deduped.

    Only same-host URLs strictly under the coverpath are kept (fragments
    and query strings dropped): the book subtree is closed under this
    rule, so breadth-first traversal from the coverpage enumerates
    exactly the book's pages and nothing outside it.
    """
    prefix = cover_url.rstrip("/") + "/"
    children: dict[str, None] = {}
    for match in re.finditer(r'href="([^"]+)"', page_html):
        href = html_module.unescape(match.group(1))
        href = href.split("#", 1)[0].split("?", 1)[0]
        if not href.startswith(prefix):
            continue
        children[href] = None
    return sorted(children)


def _page_filename(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".html"


def _get(url: str, transport: httpx.BaseTransport | None) -> httpx.Response:
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        return client.get(url)


def stage_book_pages(
    cover_url: str,
    pages_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    max_pages: int = MAX_BOOK_PAGES,
    delay: float = POLITENESS_DELAY,
) -> list[Page]:
    """Breadth-first stage the book's page set into ``pages_dir``.

    Already-staged pages come from the cache (no request, no delay);
    only new pages hit the network. A page fetch that fails at the HTTP
    level is a loud :class:`compendium.fetch.FetchError` naming the page
    — never a partial page set. The staged set is recorded in
    ``pages.jsonl`` (BFS order) for offline audit/rebuild.
    """
    pages_dir = Path(pages_dir)
    pages_dir.mkdir(parents=True, exist_ok=True)
    index_path = pages_dir / PAGES_INDEX
    index: list[dict] = []
    if index_path.is_file():
        index = [json.loads(line) for line in index_path.read_text().splitlines()]

    queued: dict[str, None] = {cover_url: None}
    order: list[str] = []
    seen: dict[str, None] = {}
    queue = [cover_url]
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        seen[url] = None
        order.append(url)
        path = pages_dir / _page_filename(url)
        if path.is_file():
            page_html = path.read_text(encoding="utf-8", errors="replace")
        else:
            response = _get(url, transport)
            if response.status_code != 200:
                raise FetchError(
                    f"LibreTexts page fetch failed for {url}: "
                    f"HTTP {response.status_code}"
                )
            page_html = response.text
            path.write_text(page_html, encoding="utf-8")
            if delay:
                time.sleep(delay)
        for child in parse_book_tree(page_html, cover_url):
            if child not in queued:
                queued[child] = None
                queue.append(child)
        if len(order) > max_pages:
            raise LibreTextsError(
                f"book at {cover_url}: enumeration exceeded the "
                f"{max_pages}-page cap — the site layout changed; "
                "re-verify before shipping"
            )

    index = [
        {
            "url": url,
            "title": extract_page_title(
                (pages_dir / _page_filename(url)).read_text(
                    encoding="utf-8", errors="replace"
                )
            )
            or url,
            "file": _page_filename(url),
        }
        for url in order
    ]
    index_path.write_text("".join(json.dumps(entry) + "\n" for entry in index))
    return [
        Page(
            url=entry["url"],
            title=entry["title"],
            html=(pages_dir / entry["file"]).read_text(
                encoding="utf-8", errors="replace"
            ),
        )
        for entry in index
    ]


def load_staged_pages(pages_dir: Path) -> list[Page]:
    """The staged page set from a previous (possibly live) run, offline."""
    pages_dir = Path(pages_dir)
    index_path = pages_dir / PAGES_INDEX
    if not index_path.is_file():
        raise LibreTextsError(f"no staged page set at {index_path}")
    pages = []
    for line in index_path.read_text().splitlines():
        entry = json.loads(line)
        page_html = (pages_dir / entry["file"]).read_text(
            encoding="utf-8", errors="replace"
        )
        pages.append(
            Page(url=entry["url"], title=extract_page_title(page_html) or entry["title"], html=page_html)
        )
    return pages


def fetch_book_export_pdf(
    source: Source,
    dest_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    poll_interval: float = JOB_POLL_INTERVAL,
    job_timeout: float = JOB_TIMEOUT,
) -> FetchResult:
    """Fetch the whole-book PDF export through the export job API.

    ``source.name`` IS the staged filename (``<source-name>.pdf``); the
    manifest's ``sha256:`` map pins it per file, verified on download and
    on cache reuse like :func:`compendium.fetch.fetch_source`. A failed
    job, a 404, or content without the ``%PDF`` magic is a loud
    :class:`compendium.fetch.FetchError` — never a staged non-PDF.
    """
    dest_dir = Path(dest_dir)
    final_path = dest_dir / source.name
    pin = source.sha256.get(source.name) if source.sha256 else None

    if final_path.is_file():
        digest = _sha256_file(final_path)
        if pin is not None and digest != pin:
            raise FetchError(
                f"sha256 pin mismatch for {source.name}: expected {pin}, "
                f"got {digest} (cached file {final_path})"
            )
        return FetchResult(
            path=final_path,
            sha256=digest,
            bytes=final_path.stat().st_size,
            from_cache=True,
            served_url=source.urls[0],
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        job = _create_export_job(client, source.urls[0])
        book_id = _poll_export_job(client, job, poll_interval, job_timeout)
        digest, size = _download_export(client, book_id, dest_dir, source.name)

    if pin is not None and digest != pin:
        final_path.unlink(missing_ok=True)
        raise FetchError(
            f"sha256 pin mismatch for {source.name}: expected {pin}, "
            f"got {digest} (served by {EXPORT_API_BASE}/download/{book_id}/pdf)"
        )
    return FetchResult(
        path=final_path,
        sha256=digest,
        bytes=size,
        from_cache=False,
        served_url=f"{EXPORT_API_BASE}/download/{book_id}/pdf",
    )


def _create_export_job(client: httpx.Client, cover_url: str) -> str:
    try:
        response = client.post(
            f"{EXPORT_API_BASE}/job",
            json={"url": cover_url},
            headers={"Content-Type": "application/json"},
        )
        response.raise_for_status()
        job_id = response.json()["data"]["id"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise FetchError(
            f"LibreTexts export job creation failed for {cover_url}: {exc}"
        ) from exc
    if not job_id:
        raise FetchError(
            f"LibreTexts export job creation failed for {cover_url}: no job id"
        )
    return job_id


def _poll_export_job(
    client: httpx.Client, job_id: str, poll_interval: float, job_timeout: float
) -> str:
    deadline = time.monotonic() + job_timeout
    while True:
        try:
            response = client.get(f"{EXPORT_API_BASE}/job/{job_id}")
            response.raise_for_status()
            data = response.json()["data"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise FetchError(
                f"LibreTexts export job {job_id} status fetch failed: {exc}"
            ) from exc
        status = data.get("status")
        if status == "finished":
            book_id = data.get("bookID")
            if book_id:
                return book_id
            raise FetchError(
                f"LibreTexts export job {job_id} finished without a bookID"
            )
        if status == "failed":
            raise FetchError(
                f"LibreTexts export job {job_id} failed: "
                f"{data.get('failureReason') or 'no reason recorded'}"
            )
        if time.monotonic() > deadline:
            raise FetchError(
                f"LibreTexts export job {job_id} did not finish within "
                f"{job_timeout}s (last status: {status!r})"
            )
        time.sleep(poll_interval)


def _download_export(
    client: httpx.Client, book_id: str, dest_dir: Path, name: str
) -> tuple[str, int]:
    part_path = dest_dir / f"{name}.part"
    hasher = hashlib.sha256()
    size = 0
    prefix = b""
    url = f"{EXPORT_API_BASE}/download/{book_id}/pdf"
    try:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            with open(part_path, "wb") as part_file:
                for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE):
                    if len(prefix) < len(_PDF_MAGIC):
                        prefix += chunk[: len(_PDF_MAGIC) - len(prefix)]
                    hasher.update(chunk)
                    part_file.write(chunk)
                    size += len(chunk)
    except httpx.HTTPError as exc:
        part_path.unlink(missing_ok=True)
        raise FetchError(f"LibreTexts export download failed ({url}): {exc}") from exc
    if prefix != _PDF_MAGIC:
        part_path.unlink(missing_ok=True)
        raise FetchError(
            f"LibreTexts export from {url} is not a PDF (missing %PDF magic bytes)"
        )
    part_path.replace(dest_dir / name)
    return hasher.hexdigest(), size


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
