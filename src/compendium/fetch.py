"""Resumable, cached, hash-verified download of manifest sources.

Every content source (Wikipedia ZIMs, eEML page, DailyMed, Hesperian PDFs)
is downloaded through :func:`fetch_source`. Downloads stream to a
``.part`` file and are atomically renamed into place only after
completion, so an existing final file is always complete. Files whose
``expected_sha256`` is declared are verified both on download and on
cache reuse; any mismatch raises :class:`FetchError`.
"""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from compendium.manifest import Source

_CHUNK_SIZE = 1024 * 1024
_TIMEOUT = httpx.Timeout(connect=30.0, read=300.0, write=60.0, pool=30.0)


class FetchError(Exception):
    """A download or integrity failure for a manifest source."""


@dataclass
class FetchResult:
    path: Path
    sha256: str
    bytes: int
    from_cache: bool


def fetch_source(
    source: Source,
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> FetchResult:
    """Download ``source`` into ``dest_dir``, using the cache when valid."""
    dest_dir = Path(dest_dir)
    final_path = dest_dir / source.name

    if final_path.exists():
        digest = _sha256_file(final_path)
        if source.expected_sha256 is None or digest == source.expected_sha256:
            return FetchResult(
                path=final_path,
                sha256=digest,
                bytes=final_path.stat().st_size,
                from_cache=True,
            )
        raise FetchError(
            f"cached file {final_path} does not match expected sha256 "
            f"{source.expected_sha256} (got {digest})"
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    part_path = dest_dir / f"{source.name}.part"

    hasher = hashlib.sha256()
    size = 0
    try:
        with (
            httpx.Client(
                transport=transport, follow_redirects=True, timeout=_TIMEOUT
            ) as client,
            client.stream("GET", source.url) as response,
        ):
            response.raise_for_status()
            with open(part_path, "wb") as part_file:
                for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE):
                    hasher.update(chunk)
                    part_file.write(chunk)
                    size += len(chunk)
    except (httpx.HTTPError, OSError) as exc:
        part_path.unlink(missing_ok=True)
        raise FetchError(f"download of {source.url} failed: {exc}") from exc

    digest = hasher.hexdigest()
    if source.expected_sha256 is not None and digest != source.expected_sha256:
        part_path.unlink(missing_ok=True)
        raise FetchError(
            f"sha256 mismatch for {source.name}: expected "
            f"{source.expected_sha256}, got {digest}"
        )

    os.replace(part_path, final_path)
    return FetchResult(path=final_path, sha256=digest, bytes=size, from_cache=False)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
