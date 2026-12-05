"""Fetch the Hesperian Health Guides pilot set as PDFs.

Hesperian distributes its books for free as per-chapter PDFs; the full-book
PDFs are a paid store product. Each entry in :data:`HESPERIAN_TITLES`
therefore points at the book's section on the official Language Hub PDF
page, and :func:`fetch_hesperian` downloads every chapter PDF linked from
that section through the Task 2 fetcher (atomic, cached, hash-verified).

Hesperian asks that the pages, not the files, be treated as canonical —
file names change when books are revised — so chapter URLs are discovered
from the page at fetch time rather than hardcoded here.
"""

import re
from pathlib import Path

import httpx

from compendium.fetch import FetchError, fetch_source
from compendium.manifest import Source

HESPERIAN_TITLES: list[dict] = [
    {
        "title": "Where There Is No Doctor",
        "lang": "en",
        "url": "https://languages.hesperian.org/pages/en/pdf.html#wtnd",
    },
    {
        "title": "Donde no hay doctor",
        "lang": "es",
        "url": "https://languages.hesperian.org/pages/es/pdf.html#wtnd",
    },
    {
        "title": "Where Women Have No Doctor",
        "lang": "en",
        "url": "https://languages.hesperian.org/pages/en/pdf.html#wwhnd",
    },
    {
        "title": "Donde no hay doctor para mujeres",
        "lang": "es",
        "url": "https://languages.hesperian.org/pages/es/pdf.html#wwhnd",
    },
    {
        "title": "A Book for Midwives",
        "lang": "en",
        "url": "https://languages.hesperian.org/pages/en/pdf.html#midw",
    },
    {
        "title": "Un libro para parteras",
        "lang": "es",
        "url": "https://languages.hesperian.org/pages/es/pdf.html#midw",
    },
]

_PDF_HREF = re.compile(
    r'href="(https://hesperian\.org/wp-content/uploads/pdf/[^"]+\.pdf)"'
)
_TIMEOUT = httpx.Timeout(connect=30.0, read=60.0, write=30.0, pool=30.0)


def fetch_hesperian(
    dest_dir: Path, transport: httpx.BaseTransport | None = None
) -> list[Path]:
    """Download every chapter PDF of every pilot title into ``dest_dir``."""
    dest_dir = Path(dest_dir)
    pages: dict[str, str] = {}
    paths: list[Path] = []
    for entry in HESPERIAN_TITLES:
        page_url, _, anchor = entry["url"].partition("#")
        if page_url not in pages:
            pages[page_url] = _fetch_page(page_url, transport)
        for pdf_url in _PDF_HREF.findall(_extract_section(pages[page_url], anchor)):
            source = Source(
                name=f"hesperian-{anchor}-{entry['lang']}-{pdf_url.rsplit('/', 1)[-1]}",
                license="hesperian-free-distribution",
                url=pdf_url,
                languages=[entry["lang"]],
                tiers=[1, 2],
                fetch_method="http",
                expected_sha256=None,
                redistributable=True,
            )
            paths.append(fetch_source(source, dest_dir, transport=transport).path)
    return paths


def _fetch_page(url: str, transport: httpx.BaseTransport | None) -> str:
    try:
        with httpx.Client(
            transport=transport, follow_redirects=True, timeout=_TIMEOUT
        ) as client:
            response = client.get(url)
            response.raise_for_status()
            return response.text
    except httpx.HTTPError as exc:
        raise FetchError(f"download of {url} failed: {exc}") from exc


def _extract_section(page_html: str, anchor: str) -> str:
    start = page_html.find(f'<div id="{anchor}">')
    if start == -1:
        raise FetchError(f"section {anchor!r} not found on Hesperian downloads page")
    rest = page_html[start:]
    end = rest.find('<div id="', len(f'<div id="{anchor}">'))
    return rest[:end] if end != -1 else rest
