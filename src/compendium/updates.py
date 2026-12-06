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

``apply`` (wave 3, Task 7) installs those updates without ever leaving
the appliance worse off than before the run:

- a catalog entry WITHOUT a sha256 is refused before any download;
- the new ZIM streams to ``<name>.part``, is sha256-verified against the
  catalog checksum (mismatch -> ``.part`` deleted, previous file
  untouched), fsynced, then ``os.replace``d into place atomically;
- the kiwix ``library.xml`` catalog is regenerated (default:
  ``kiwix-manage`` rebuild, W3-R8; injectable — skipped with a log line
  when kiwix-manage is absent) so the restart below serves the new ZIM;
- a smoke check (default: kiwix-serve restart; injectable for tests)
  runs AFTER the swap and catalog regeneration — on failure of either
  the new file is removed, the previous catalog restored, the previous
  file (never yet deleted) keeps serving, and the state file is
  untouched;
- only after smoke passes are the state file
  (``data/updates-state.json``; missing -> empty, corrupt -> loud
  :class:`UpdateError`, never silently reset) updated, zims.json
  regenerated through the pipeline's single writer, and the superseded
  file deleted;
- a projected bundle total over ``budget_gb`` refuses the update before
  the download starts, and orphan ``.part`` files from a crashed run are
  cleaned on entry.

Layer 2 (dormant, spec §updates): when ``updates.pubkey`` exists beside
the manifest, a fetched ``bundle-manifest.json`` is verified with
:func:`verify_signature` (ed25519, detached base64) before anything is
applied; no pubkey = layer 1 (TLS + upstream sha256) only.
"""

import argparse
import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from compendium.manifest import (
    ManifestError,
    Source,
    load_licenses,
    load_manifest,
)
from compendium.pipeline import license_display_name, source_title, write_zims_json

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
    pattern = re.compile(re.escape(stem_prefix) + r"_(\d{4}-\d{2})[a-z]?\.zim")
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


# --- apply (wave 3, Task 7) ---

_PUBKEY_NAME = "updates.pubkey"

# Layer-2 rendezvous for the dormant signature check. Today nothing is
# served there, so a configured pubkey fails CLOSED (UpdateError, exit 1)
# rather than applying unverified bytes; the constant moves to operator
# config when ARCA runs its own update server (spec §updates).
_BUNDLE_MANIFEST_URL = f"https://{_KIWIX_HOST}/zim/bundle-manifest.json"

_STREAM_CHUNK = 1024 * 1024


def load_state(path: Path) -> dict:
    """The updater state file: ``{"installed": {source: {...}}}``.

    A missing file is a fresh appliance (empty state); a CORRUPT file is
    a loud :class:`UpdateError` naming the path — installed-version
    bookkeeping is never silently reset.
    """
    path = Path(path)
    if not path.is_file():
        return {"installed": {}}
    try:
        state = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise UpdateError(f"state file {path} is corrupt JSON: {exc}") from exc
    if not isinstance(state, dict) or not isinstance(state.get("installed"), dict):
        raise UpdateError(
            f"state file {path} is corrupt: expected "
            '{"installed": {source_name: {...}}}'
        )
    return state


def save_state(state: dict, path: Path) -> None:
    """Write the state file atomically (temp file, fsync, ``os.replace``)."""
    path = Path(path)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w") as f:
        f.write(json.dumps(state, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def verify_signature(payload: Path, sig_path: Path, pubkey_path: Path) -> None:
    """Layer-2 ed25519 check: detached base64 signature over ``payload``.

    Raises :class:`UpdateError` on any failure — an unreadable or
    non-ed25519 key, a malformed signature, or a verification mismatch.
    """
    try:
        key = load_pem_public_key(Path(pubkey_path).read_bytes())
    except (OSError, ValueError) as exc:
        raise UpdateError(f"cannot load updates pubkey {pubkey_path}: {exc}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise UpdateError(f"updates pubkey {pubkey_path} is not an ed25519 key")
    try:
        signature = base64.b64decode(Path(sig_path).read_bytes().strip(), validate=True)
    except (OSError, binascii.Error) as exc:
        raise UpdateError(f"cannot read detached signature {sig_path}: {exc}") from exc
    try:
        payload_bytes = Path(payload).read_bytes()
    except OSError as exc:
        raise UpdateError(f"cannot read signed payload {payload}: {exc}") from exc
    try:
        key.verify(signature, payload_bytes)
    except InvalidSignature as exc:
        raise UpdateError(
            f"signature verification failed for {payload} (key {pubkey_path})"
        ) from exc


def _probe_online(host: str = _KIWIX_HOST, port: int = 443) -> bool:
    """Cheap connectivity probe for ``--if-online`` (short-timeout TCP
    connect to the catalog host)."""
    try:
        with socket.create_connection((host, port), timeout=5.0):
            return True
    except OSError:
        return False


def _default_smoke(zims_dir: Path) -> None:
    """Default post-swap smoke check: restart kiwix-serve and confirm it
    came back. Raises :class:`UpdateError` on any failure so the apply
    path rolls back. Tests inject their own callable.

    The restart alone does NOT make an update visible: kiwix-serve serves
    from ``library.xml``, which the catalog updater
    (:func:`_update_kiwix_catalog`) regenerates BEFORE this hook runs so
    the restart picks up the new catalog.
    """
    try:
        subprocess.run(
            ["systemctl", "restart", "kiwix-serve"],
            check=True,
            capture_output=True,
            timeout=60,
        )
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", "kiwix-serve"],
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"kiwix-serve restart smoke check failed: {exc}") from exc
    if result.returncode != 0:
        raise UpdateError("kiwix-serve is not active after restart")


def _update_kiwix_catalog(
    zims_dir: Path, entry: CatalogEntry, superseded: str | None
) -> None:
    """Default catalog updater (W3-R8): rebuild ``library.xml`` from the
    ZIMs directory with ``kiwix-manage``.

    Rebuild (not remove+add) matches how the appliance builds the catalog
    in ``image/build-image.sh`` (``rm`` + one ``kiwix-manage add`` per
    ZIM) and avoids depending on kiwix book IDs, which ``kiwix-manage
    remove`` requires and which are not derivable from filenames. The
    rebuild goes to a sibling ``.part`` file and is ``os.replace``d into
    place, so a failed rebuild never leaves a torn catalog. ``superseded``
    is informational only — the directory scan drops it naturally.

    When ``kiwix-manage`` is absent (dev machine), logs and skips: the
    smoke hook remains the real gate, and a missing catalog tool must
    never fail an apply. Non-zero ``kiwix-manage`` exits raise
    :class:`UpdateError`, which the apply path treats exactly like a
    smoke failure (rollback).
    """
    kiwix_manage = shutil.which("kiwix-manage")
    if kiwix_manage is None:
        print(
            "note: kiwix-manage not found; skipping library.xml "
            "regeneration (the new ZIM will not be served until the "
            "catalog is rebuilt)",
            file=sys.stderr,
        )
        return
    library_path = zims_dir.parent / "library.xml"
    part_path = library_path.with_name(library_path.name + ".part")
    part_path.unlink(missing_ok=True)
    try:
        for zim_path in sorted(zims_dir.glob("*.zim")):
            subprocess.run(
                [kiwix_manage, str(part_path), "add", str(zim_path)],
                check=True,
                capture_output=True,
                timeout=60,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        part_path.unlink(missing_ok=True)
        raise UpdateError(f"kiwix-manage catalog rebuild failed: {exc}") from exc
    os.replace(part_path, library_path)


def _download_verified(
    client: httpx.Client, entry: CatalogEntry, part_path: Path
) -> None:
    """Stream ``entry.url`` to ``part_path``, verify the catalog sha256,
    fsync. Any failure deletes the ``.part`` and raises; the previously
    installed file is never touched here. Disk errors (the dominant
    appliance failure mode is a full 40 GB disk) surface as plain
    :class:`UpdateError`, never a raw traceback."""
    hasher = hashlib.sha256()
    try:
        with client.stream("GET", entry.url) as response:
            response.raise_for_status()
            with open(part_path, "wb") as f:
                for chunk in response.iter_bytes(_STREAM_CHUNK):
                    hasher.update(chunk)
                    f.write(chunk)
    except httpx.HTTPError as exc:
        part_path.unlink(missing_ok=True)
        raise UpdateError(f"download failed ({entry.url}): {exc}") from exc
    except OSError as exc:
        part_path.unlink(missing_ok=True)
        raise UpdateError(
            f"cannot write {part_path.name} while downloading "
            f"{entry.filename} ({exc}); the disk is likely full"
        ) from exc
    digest = hasher.hexdigest()
    if digest != entry.sha256:
        part_path.unlink(missing_ok=True)
        raise UpdateError(
            f"checksum mismatch for {entry.filename}: catalog sha256 "
            f"{entry.sha256}, downloaded {digest}; refusing to install"
        )
    try:
        with open(part_path, "rb") as f:
            os.fsync(f.fileno())
    except OSError as exc:
        part_path.unlink(missing_ok=True)
        raise UpdateError(
            f"cannot fsync {part_path.name} after downloading "
            f"{entry.filename} ({exc}); the disk may be full or failing"
        ) from exc


def _superseded_files(zims_dir: Path, filename: str) -> list[Path]:
    """Older same-stem ZIMs that a new ``filename`` replaces."""
    stem = re.sub(r"_\d{4}-\d{2}[a-z]?$", "", Path(filename).stem)
    return sorted(
        path for path in zims_dir.glob(f"{stem}_*.zim") if path.name != filename
    )


def _read_existing_catalog(zims_dir: Path) -> list[dict]:
    """The current zims.json entries, or [] when none exists.

    An EXISTING but unparseable (or non-list) zims.json raises
    :class:`UpdateError` naming the path — silently treating it as empty
    would rewrite the catalog with only the updated sources, vanishing
    every pipeline-built entry from the hub on a device with no pipeline
    to regenerate it. The operator can delete the file deliberately to
    rebuild.
    """
    catalog_path = zims_dir / "zims.json"
    if not catalog_path.is_file():
        return []
    try:
        data = json.loads(catalog_path.read_text())
    except json.JSONDecodeError as exc:
        raise UpdateError(
            f"zims.json catalog {catalog_path} is corrupt JSON: {exc}; "
            "delete it deliberately to rebuild"
        ) from exc
    if not isinstance(data, list):
        raise UpdateError(
            f"zims.json catalog {catalog_path} is corrupt: expected a "
            "JSON list of entries; delete it deliberately to rebuild"
        )
    return [entry for entry in data if isinstance(entry, dict)]


def _regenerate_zims_json(
    zims_dir: Path,
    sources: list[Source],
    state: dict,
    licenses: dict[str, dict] | None = None,
) -> None:
    """Rebuild zims.json after an apply, composing entries from the
    manifest + state for updated sources and PRESERVING entries owned by
    other lanes (pipeline-built ZIMs the updater never touches).

    Composed entries carry the full schema v3 key set — including the
    manifest's ``content_type`` as ``type`` and ``kind: "zim"`` — so an
    apply never strips the hub-facet metadata from the updated source's
    entry (hub-UX wave, Task 1).
    """
    licenses = licenses or {}
    existing = _read_existing_catalog(zims_dir)
    managed = {
        source.name: source for source in sources if source.name in state["installed"]
    }
    catalog = [entry for entry in existing if entry.get("source") not in managed]
    for name, source in managed.items():
        record = state["installed"][name]
        catalog.append(
            {
                "name": Path(record["filename"]).stem,
                "title": source_title(source),
                "lang": source.languages[0],
                "tiers": source.tiers,
                "source": source.name,
                # No licenses map -> display falls back to the license
                # key (e.g. "cc-by-sa-4.0"); main always passes the real
                # map so appliance runs get human-readable names.
                "license_name": license_display_name(source, licenses),
                "type": source.content_type,
                "kind": "zim",
            }
        )
    write_zims_json(zims_dir, catalog)


def apply_updates(
    sources: list[Source],
    zims_dir: Path,
    state_path: Path,
    client: httpx.Client,
    *,
    budget_gb: float,
    smoke=None,
    catalog_updater: Callable[[Path, CatalogEntry, str | None], None] | None = None,
    licenses: dict[str, dict] | None = None,
) -> list[str]:
    """Install strictly-newer catalog ZIMs, atomically and reversibly.

    Per update: refuse checksum-less entries, refuse over-budget
    projections (both BEFORE downloading), stream to ``<name>.part``,
    verify sha256, fsync, ``os.replace``, regenerate the kiwix
    ``library.xml`` catalog (default: kiwix-manage rebuild, W3-R8;
    injectable), then smoke-check (default: kiwix-serve restart;
    injectable) — and only then write the state file, regenerate
    zims.json, and delete the superseded file. A catalog or smoke failure
    rolls back: the new file is removed, the previous library.xml is
    restored, the superseded file (never deleted) keeps serving, and the
    state file stays unchanged. Any failure raises :class:`UpdateError`.
    Returns the installed filenames.
    """
    zims_dir = Path(zims_dir)
    state_path = Path(state_path)
    if smoke is None:
        smoke = _default_smoke
    if catalog_updater is None:
        catalog_updater = _update_kiwix_catalog
    # Orphan .part files from a crashed run are never resumed or served.
    for part_path in zims_dir.glob("*.part"):
        part_path.unlink()
    state = load_state(state_path)
    # A torn zims.json (power cut during an earlier write) fails loudly
    # here — before any download or state change — rather than being
    # silently rewritten with only the updated sources.
    _read_existing_catalog(zims_dir)
    updates = check_updates(sources, zims_dir, client)
    budget_bytes = budget_gb * 1024**3
    used_bytes = sum(path.stat().st_size for path in zims_dir.glob("*.zim"))
    applied = []
    for update in updates:
        entry = update.available
        if entry.sha256 is None:
            raise UpdateError(
                f"source {update.source_name!r}: catalog meta4 has no sha256 "
                f"for {entry.filename}; refusing to install unverified bytes"
            )
        superseded = _superseded_files(zims_dir, entry.filename)
        superseded_bytes = sum(path.stat().st_size for path in superseded)
        projected = used_bytes - superseded_bytes + (entry.size or 0)
        if projected > budget_bytes:
            raise UpdateError(
                f"source {update.source_name!r}: installing {entry.filename} "
                f"would grow the bundle to ~{projected / 1024**3:.1f} GiB, "
                f"over the {budget_gb:.1f} GiB budget; refusing before download"
            )
        part_path = zims_dir / f"{entry.filename}.part"
        _download_verified(client, entry, part_path)
        target = zims_dir / entry.filename
        os.replace(part_path, target)
        # W3-R8: kiwix-serve serves from library.xml — regenerate it so
        # the smoke restart below picks up the new catalog. Snapshot the
        # previous catalog first so a post-swap failure can restore it.
        library_path = zims_dir.parent / "library.xml"
        library_backup = library_path.read_bytes() if library_path.is_file() else None
        superseded_name = superseded[-1].name if superseded else None
        try:
            catalog_updater(zims_dir, entry, superseded_name)
            smoke(zims_dir)
        except Exception as exc:
            # Roll back: the superseded file was never deleted, so removing
            # the new file and restoring the previous catalog returns to
            # the pre-apply serving state; the state file is written only
            # after this point, so it stays unchanged.
            target.unlink(missing_ok=True)
            if library_backup is not None:
                library_path.write_bytes(library_backup)
            elif library_path.is_file():
                library_path.unlink()
            raise UpdateError(
                f"source {update.source_name!r}: post-swap catalog/smoke "
                f"check failed after installing {entry.filename}; rolled "
                f"back to the previous file: {exc}"
            ) from exc
        state["installed"][update.source_name] = {
            "filename": entry.filename,
            "sha256": entry.sha256,
            "updated": datetime.now(UTC).date().isoformat(),
        }
        save_state(state, state_path)
        _regenerate_zims_json(zims_dir, sources, state, licenses)
        for old_path in superseded:
            old_path.unlink()
        used_bytes = used_bytes - superseded_bytes + target.stat().st_size
        applied.append(entry.filename)
    return applied


def _verify_bundle_manifest(client: httpx.Client, pubkey_path: Path) -> None:
    """Layer-2 hook: fetch bundle-manifest.json (+ .sig) and verify it.

    Invoked ONLY when ``updates.pubkey`` exists beside the manifest;
    absent pubkey = layer 1 only. Dormant until ARCA's update server
    exists — a configured pubkey with nothing served fails closed.
    """
    owner = Source(
        name="bundle-manifest",
        license="n/a",
        url=_BUNDLE_MANIFEST_URL,
        languages=[],
        tiers=[],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
    )
    payload = _get(client, _BUNDLE_MANIFEST_URL, owner, what="bundle-manifest")
    signature = _get(
        client, f"{_BUNDLE_MANIFEST_URL}.sig", owner, what="bundle-manifest signature"
    )
    with tempfile.TemporaryDirectory() as tmp:
        payload_path = Path(tmp) / "bundle-manifest.json"
        sig_path = Path(tmp) / "bundle-manifest.json.sig"
        payload_path.write_bytes(payload)
        sig_path.write_bytes(signature)
        verify_signature(payload_path, sig_path, pubkey_path)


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
    widths = [max(len(row[column]) for row in [header, *rows]) for column in range(4)]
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
    apply = subparsers.add_parser(
        "apply",
        help="download, verify, and atomically install strictly-newer ZIMs",
    )
    apply.add_argument("--manifest", type=Path, default=Path("manifest.yaml"))
    apply.add_argument("--licenses", type=Path, default=Path("licenses.yaml"))
    apply.add_argument(
        "--zims-dir",
        type=Path,
        default=Path("data/zims"),
        help="installed ZIM directory (default: data/zims/)",
    )
    apply.add_argument(
        "--state",
        type=Path,
        default=Path("data/updates-state.json"),
        help="updater state file (default: data/updates-state.json)",
    )
    apply.add_argument(
        "--budget-gb",
        type=float,
        default=64.0,
        help="refuse updates that would grow the bundle past this many GiB "
        "(default: 64)",
    )
    apply.add_argument(
        "--if-online",
        action="store_true",
        help="probe connectivity first; offline exits 0 quietly (timer use)",
    )
    args = parser.parse_args(argv)

    if args.command == "apply" and args.if_online and not _probe_online():
        print("offline, nothing to do")
        return 0
    try:
        sources = load_manifest(args.manifest, args.licenses)
        license_map = load_licenses(args.licenses) if args.command == "apply" else {}
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    with _open_client() as client:
        try:
            if args.command == "check":
                updates = check_updates(sources, args.zims_dir, client)
            else:
                pubkey_path = args.manifest.parent / _PUBKEY_NAME
                if pubkey_path.is_file():
                    _verify_bundle_manifest(client, pubkey_path)
                applied = apply_updates(
                    sources,
                    args.zims_dir,
                    args.state,
                    client,
                    budget_gb=args.budget_gb,
                    licenses=license_map,
                )
        except UpdateError as exc:
            print(f"error: update {args.command} failed: {exc}", file=sys.stderr)
            return 1
    if args.command == "check":
        _print_table(updates)
    elif applied:
        for filename in applied:
            print(f"installed: {filename}")
    else:
        print("All tracked sources are up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
