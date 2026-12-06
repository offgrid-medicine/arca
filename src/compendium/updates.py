"""Update-discovery client + ``compendium.update check`` (wave 3, Task 6).

Ruling W3-R6 (live spike 2026-12-06, see
``.superpowers/sdd/2026-12-06-sources-wave3/opds-spike.md``): refresh
discovery is the Apache-style directory listing plus ``.meta4`` metalink
on ``download.kiwix.org`` — the same host and trust anchor as the
original downloads. OPDS Atom was dropped from scope because its search
matches title tokens only, so "newest file for collection X" cannot be
resolved through it.

Discovery per tracked source:

1. :func:`catalog_location` parses the manifest URL into the collection
   listing URL and the filename stem (``wikipedia_en_medicine_maxi``);
   non-Kiwix URLs (the archive.org WikEM entry) yield ``None`` and are
   skipped, never a crash.
2. :func:`parse_listing` extracts ``<stem>_YYYY-MM.zim`` filenames from
   the directory index; the newest ``YYYY-MM`` wins.
3. :func:`parse_meta4` reads the file's ``.meta4`` metalink for the
   sha-256 hash and size. A meta4 WITHOUT a sha-256 yields
   ``CatalogEntry(sha256=None)`` — ``check`` may display it, but
   Task 7's ``apply`` MUST refuse it: an unpinned download is never
   applied.

:func:`check_updates` considers ONLY ``update_policy == "track"``
``zim-download`` sources (Review Focus 3: pinned sources never appear in
check output) and reports only strictly-newer catalog dates against the
installed ZIM's on-disk ``_YYYY-MM`` filename suffix. Every fetch or
parse failure raises :class:`UpdateError` naming the source; the CLI
prints it plainly and exits 1. Tests are MockTransport/fixture-only —
no network (suite conftest kill-switch, ruling W2-R10).
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from compendium.manifest import ManifestError, Source, load_manifest

_KIWIX_HOST = "download.kiwix.org"

_FETCH_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


class UpdateError(Exception):
    """A catalog listing/meta4 fetch or parse failure, naming the source."""


@dataclass
class CatalogEntry:
    """The newest catalog file resolved for one tracked source.

    ``date`` is the filename's ``YYYY-MM`` suffix; ``collection`` is the
    ``download.kiwix.org/zim/<collection>/`` directory name. ``sha256``
    is ``None`` when the meta4 carries no sha-256 hash — such an entry is
    displayable by ``check`` but never applyable.
    """

    collection: str
    filename: str
    url: str
    sha256: str | None
    size: int | None
    date: str


@dataclass
class AvailableUpdate:
    source_name: str
    installed: str
    available: CatalogEntry


def catalog_location(source: Source) -> tuple[str, str] | None:
    """(listing_url, stem_prefix) for a download.kiwix.org source URL.

    ``stem_prefix`` is the URL's filename minus its ``_YYYY-MM.zim``
    suffix (e.g. ``wikipedia_en_medicine_maxi``). Returns ``None`` for
    any URL that is not a dated ZIM under ``download.kiwix.org/zim/``
    (e.g. the archive.org WikEM entry) — callers skip, never crash.
    """
    parts = urlsplit(source.url)
    if parts.hostname != _KIWIX_HOST:
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) != 3 or segments[0] != "zim":
        return None
    match = re.fullmatch(r"(.+)_\d{4}-\d{2}[a-z]?\.zim", segments[2])
    if match is None:
        return None
    return f"https://{_KIWIX_HOST}/zim/{segments[1]}/", match.group(1)


def parse_listing(html: bytes, stem_prefix: str) -> list[tuple[str, str]]:
    """(filename, date) pairs for ``<stem>_YYYY-MM.zim`` links in a
    directory-index page, in document order, deduplicated. Links to
    other stems, ``.meta4`` sidecars, and directories are ignored."""
    soup = BeautifulSoup(html, "html.parser")
    pattern = re.compile(
        re.escape(stem_prefix) + r"_(\d{4}-\d{2})[a-z]?\.zim"
    )
    matches = []
    for anchor in soup.find_all("a", href=True):
        name = unquote(urlsplit(anchor["href"]).path).rsplit("/", 1)[-1]
        match = pattern.fullmatch(name)
        if match is None:
            continue
        entry = (name, match.group(1))
        if entry not in matches:
            matches.append(entry)
    return matches


def parse_meta4(xml_bytes: bytes) -> tuple[str | None, int | None]:
    """(sha256, size) from a MirrorBrain ``.meta4`` metalink.

    The sha-256 comes from the file-level ``<hash type="sha-256">``
    element (chunk hashes inside ``<pieces>`` carry no ``type`` and are
    ignored); the size from ``<size>``. Either is ``None`` when absent
    or malformed.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise UpdateError(f"invalid meta4 XML: {exc}") from exc
    sha256 = None
    size = None
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "hash" and element.get("type") == "sha-256" and sha256 is None:
            digest = (element.text or "").strip()
            if _SHA256_HEX.fullmatch(digest):
                sha256 = digest
        elif tag == "size" and size is None:
            try:
                size = int((element.text or "").strip())
            except ValueError:
                size = None
    return sha256, size


def resolve_latest(client: httpx.Client, source: Source) -> CatalogEntry | None:
    """The newest catalog entry for a tracked source, or ``None``.

    ``None`` when the source has no Kiwix catalog location or the
    listing holds no file for its stem. The client must follow
    redirects (the listing URL 301s to its trailing-slash form). Fetch
    and parse failures raise :class:`UpdateError` naming the source.
    """
    location = catalog_location(source)
    if location is None:
        return None
    listing_url, stem_prefix = location
    listing_html = _get(client, listing_url, source, what="catalog listing")
    matches = parse_listing(listing_html, stem_prefix)
    if not matches:
        return None
    filename, date = max(matches, key=lambda match: (match[1], match[0]))
    file_url = urljoin(listing_url, filename)
    meta4 = _get(client, f"{file_url}.meta4", source, what="meta4 metalink")
    try:
        sha256, size = parse_meta4(meta4)
    except UpdateError as exc:
        raise UpdateError(f"source {source.name!r}: {exc}") from exc
    collection = urlsplit(listing_url).path.rstrip("/").rsplit("/", 1)[-1]
    return CatalogEntry(
        collection=collection,
        filename=filename,
        url=file_url,
        sha256=sha256,
        size=size,
        date=date,
    )


def check_updates(
    sources: list[Source], zims_dir: Path, client: httpx.Client
) -> list[AvailableUpdate]:
    """Strictly-newer catalog entries for tracked sources.

    Only ``update_policy == "track"`` ``zim-download`` sources are
    considered — pinned sources never appear (Review Focus 3). The
    installed date is the newest ``_YYYY-MM`` suffix among the stem's
    ZIMs on disk; a tracked source with no on-disk ZIM is skipped
    (check reports updates, not missing content).
    """
    updates = []
    for source in sources:
        if source.update_policy != "track" or source.fetch_method != "zim-download":
            continue
        location = catalog_location(source)
        if location is None:
            continue
        installed = _installed_date(Path(zims_dir), location[1])
        if installed is None:
            continue
        entry = resolve_latest(client, source)
        if entry is not None and entry.date > installed:
            updates.append(
                AvailableUpdate(
                    source_name=source.name, installed=installed, available=entry
                )
            )
    return updates


def _installed_date(zims_dir: Path, stem_prefix: str) -> str | None:
    """Newest ``YYYY-MM`` among ``<stem>_YYYY-MM.zim`` files on disk."""
    pattern = re.compile(re.escape(stem_prefix) + r"_(\d{4}-\d{2})[a-z]?\.zim")
    dates = [
        match.group(1)
        for path in zims_dir.glob(f"{stem_prefix}_*.zim")
        if (match := pattern.fullmatch(path.name))
    ]
    return max(dates) if dates else None


def _get(client: httpx.Client, url: str, source: Source, *, what: str) -> bytes:
    try:
        response = client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise UpdateError(
            f"source {source.name!r}: {what} fetch failed ({url}): {exc}"
        ) from exc
    return response.content


def _open_client() -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=_FETCH_TIMEOUT)


def _format_size(size: int | None) -> str:
    if size is None:
        return "unknown"
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} GiB"
    return f"{size / 1024**2:.1f} MiB"


def _print_table(updates: list[AvailableUpdate]) -> None:
    if not updates:
        print("All tracked sources are up to date.")
        return
    rows = [
        (
            update.source_name,
            update.installed,
            update.available.date,
            _format_size(update.available.size),
        )
        for update in updates
    ]
    header = ("source", "installed", "available", "size")
    widths = [
        max(len(row[column]) for row in [header, *rows]) for column in range(4)
    ]
    for row in [header, *rows]:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    for update in updates:
        if update.available.sha256 is None:
            print(
                f"note: {update.source_name}: catalog meta4 has no sha256; "
                "this update cannot be applied automatically"
            )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="compendium.update")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser(
        "check", help="list strictly-newer catalog ZIMs for tracked sources"
    )
    check.add_argument("--manifest", type=Path, default=Path("manifest.yaml"))
    check.add_argument("--licenses", type=Path, default=Path("licenses.yaml"))
    check.add_argument(
        "--zims-dir",
        type=Path,
        default=Path("data/zims"),
        help="installed ZIM directory (default: data/zims/)",
    )
    args = parser.parse_args(argv)

    try:
        sources = load_manifest(args.manifest, args.licenses)
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    with _open_client() as client:
        try:
            updates = check_updates(sources, args.zims_dir, client)
        except UpdateError as exc:
            print(f"error: update check failed: {exc}", file=sys.stderr)
            return 1
    _print_table(updates)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
