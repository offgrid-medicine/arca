"""Resumable, cached, hash-verified download of manifest sources.

Every content source (Wikipedia ZIMs, eEML page, DailyMed, Hesperian PDFs)
is downloaded through :func:`fetch_source`. Downloads stream to a
``.part`` file and are atomically renamed into place only after
completion, so an existing final file is always complete. Files whose
``expected_sha256`` is declared are verified both on download and on
cache reuse; any mismatch raises :class:`FetchError`.

Integrity pinning is per FILE: the manifest's ``sha256:`` map keys the
expected digest by staged filename (so a multi-file source pins each of
its files individually). The pin is verified on fresh download and on
cache reuse alike; a mismatch is a hard :class:`FetchError` naming the
file, the expected and actual digests, and the serving candidate. A file
fetched while unpinned is not blocked — its digest is reported so it can
be backfilled into the manifest.

A source may declare an ordered fallback chain of URLs (official host
first, preservation mirrors after). Candidates are tried in order; one
that fails at the HTTP level or fails content sniffing (e.g. Wayback
serving an HTML error page where a PDF is expected) falls through to the
next. The candidate that served the content is recorded as
``FetchResult.served_url``; cache hits do not touch the network and
report the first candidate, since no provenance is persisted.
"""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from compendium.manifest import Source

_CHUNK_SIZE = 1024 * 1024
_TIMEOUT = httpx.Timeout(connect=30.0, read=300.0, write=60.0, pool=30.0)

_PDF_MAGIC = b"%PDF"
_SUPPORTED_SNIFFS = {"pdf"}


class FetchError(Exception):
    """A download or integrity failure for a manifest source."""


class _SniffError(Exception):
    """A candidate's content failed the requested content sniff."""


@dataclass
class FetchResult:
    path: Path
    sha256: str
    bytes: int
    from_cache: bool
    # Which URL candidate served the content; on cache hits this is the
    # first candidate (no provenance is persisted for cached files).
    served_url: str = ""


def fetch_source(
    source: Source,
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
    sniff: str | None = None,
) -> FetchResult:
    """Download ``source`` into ``dest_dir``, using the cache when valid.

    ``sniff="pdf"`` requires each candidate's content to start with the
    ``%PDF`` magic bytes; a candidate that fails sniffing falls through
    to the next URL in ``source.urls``.
    """
    if sniff is not None and sniff not in _SUPPORTED_SNIFFS:
        raise ValueError(
            f"unknown sniff kind {sniff!r}; supported: {sorted(_SUPPORTED_SNIFFS)}"
        )
    dest_dir = Path(dest_dir)
    final_path = dest_dir / source.name
    # Per-file integrity pin (manifest `sha256:` map, keyed by staged
    # filename). Verified on download AND on cache reuse.
    pin = source.sha256.get(source.name) if source.sha256 else None

    if final_path.exists():
        digest = _sha256_file(final_path)
        if pin is not None and digest != pin:
            raise FetchError(
                f"sha256 pin mismatch for {source.name}: expected {pin}, "
                f"got {digest} (cached file {final_path}; serving candidate "
                f"{source.urls[0]})"
            )
        if source.expected_sha256 is None or digest == source.expected_sha256:
            return FetchResult(
                path=final_path,
                sha256=digest,
                bytes=final_path.stat().st_size,
                from_cache=True,
                served_url=source.urls[0],
            )
        raise FetchError(
            f"cached file {final_path} does not match expected sha256 "
            f"{source.expected_sha256} (got {digest})"
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    part_path = dest_dir / f"{source.name}.part"

    failures = []
    for url in source.urls:
        try:
            digest, size = _download_candidate(url, part_path, sniff, transport)
        except (httpx.HTTPError, OSError, _SniffError) as exc:
            part_path.unlink(missing_ok=True)
            failures.append(f"{url}: {exc}")
            continue
        if pin is not None and digest != pin:
            part_path.unlink(missing_ok=True)
            raise FetchError(
                f"sha256 pin mismatch for {source.name}: expected {pin}, "
                f"got {digest} (served by {url})"
            )
        if source.expected_sha256 is not None and digest != source.expected_sha256:
            part_path.unlink(missing_ok=True)
            raise FetchError(
                f"sha256 mismatch for {source.name}: expected "
                f"{source.expected_sha256}, got {digest}"
            )
        os.replace(part_path, final_path)
        return FetchResult(
            path=final_path,
            sha256=digest,
            bytes=size,
            from_cache=False,
            served_url=url,
        )

    part_path.unlink(missing_ok=True)
    raise FetchError(
        f"all {len(failures)} candidate(s) failed for {source.name!r}: "
        + "; ".join(failures)
    )


def _download_candidate(
    url: str,
    part_path: Path,
    sniff: str | None,
    transport: httpx.BaseTransport | None,
) -> tuple[str, int]:
    """Stream one candidate URL to ``part_path``; return (sha256, size)."""
    hasher = hashlib.sha256()
    size = 0
    prefix = b""
    with (
        httpx.Client(
            transport=transport, follow_redirects=True, timeout=_TIMEOUT
        ) as client,
        client.stream("GET", url) as response,
    ):
        response.raise_for_status()
        with open(part_path, "wb") as part_file:
            for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE):
                if len(prefix) < len(_PDF_MAGIC):
                    prefix += chunk[: len(_PDF_MAGIC) - len(prefix)]
                hasher.update(chunk)
                part_file.write(chunk)
                size += len(chunk)
    if sniff == "pdf" and prefix != _PDF_MAGIC:
        raise _SniffError("content is not a PDF (missing %PDF magic bytes)")
    return hasher.hexdigest(), size


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
