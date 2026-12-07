"""MIT OCW lecture-video staging lane (wave 2, Task 6b — ruling W2-R11).

User directive 2026-12-06: "video and other assets should also be
retrieved — we will find ways to serve them up later." This lane stores
now and serves later: each manifest ``payload: video`` source is one
vetted OCW course's lecture-video collection, staged under
``data/media/<course-slug>/`` (the source name minus its ``-videos``
suffix). It builds NO ZIM — serving comes later; the pipeline's bundle
stage lists each staged collection in zims.json (schema v3,
``kind: "media"``) for the hub.

Transport (the license gate applies to transport selection): the
official OCW course-zip endpoint never carries video (upstream policy),
so the approved transport is the Internet Archive copy uploaded by MIT
OpenCourseWare itself. Every source URL is an
``https://archive.org/details/<item-id>`` page; :func:`fetch_video_index`
reads the item's metadata API, REQUIRES the per-item ``licenseurl`` to
be a verified CC BY-NC-SA deed (4.0, or 3.0 for the older official
MIT uploads in the ``mit_ocw`` collection) — anything else is a
:class:`LicenseExcluded` skip, never a fetch — and selects the
low-resolution derivatives: the 300k MPEG4 mp4 per lecture plus its
SubRip subtitles (the ``.ia.mp4`` duplicates, Ogg alternates,
thumbnails, and torrent/metadata sidecars are never staged).

Every file is fetched through :func:`compendium.fetch.fetch_source`, so
per-file sha256 pins (the manifest ``sha256:`` map, keyed by staged
filename), cache reuse, and served-URL provenance work exactly as in
the other lanes. The total video budget (20 GB) is enforced by the
pipeline's media stage in manifest priority order: a course that would
exceed the cap is DEFERRED loudly and recorded, never partially staged.
"""

import json
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import httpx

from compendium.fetch import FetchResult, fetch_source
from compendium.manifest import Source

# Total video budget across all courses (ruling W2-R11): 20 GB.
VIDEO_BUDGET_BYTES = 20 * 1024**3

_TIMEOUT = httpx.Timeout(connect=30.0, read=120.0, write=60.0, pool=30.0)

_METADATA_API = "https://archive.org/metadata/{item_id}"
_DOWNLOAD_URL = "https://archive.org/download/{item_id}/{name}"

# IA derivative formats that make up the staged set: the low-res 300k
# MPEG4 derivative of each lecture and its SubRip subtitles.
_SELECTED_FORMATS = {"MPEG4", "SubRip"}

# Verified CC BY-NC-SA deeds accepted from an IA item's `licenseurl`.
# 3.0 is accepted because MIT's older official uploads (ocw-prod@mit.edu,
# mit_ocw collection) predate OCW's move to CC BY-NC-SA 4.0.
_ACCEPTED_LICENSE_URLS = frozenset(
    {
        "https://creativecommons.org/licenses/by-nc-sa/4.0/",
        "http://creativecommons.org/licenses/by-nc-sa/4.0/",
        "https://creativecommons.org/licenses/by-nc-sa/3.0/",
        "http://creativecommons.org/licenses/by-nc-sa/3.0/",
    }
)


class MediaError(Exception):
    """A video-index or staging failure for a manifest video source."""


class LicenseExcluded(MediaError):
    """The IA item's license is not verified CC BY-NC-SA.

    A transport-selection exclusion, not a build failure: the pipeline
    skips the course with a log line and documents it in the report.
    """


@dataclass
class VideoFile:
    """One selected file of an IA item: staged name, size, download URL."""

    name: str
    size: int
    url: str


def course_slug(source: Source) -> str:
    """The staging directory slug: the source name minus ``-videos``.

    Video sources are named ``<course-source-name>-videos`` so every
    staged tree at ``data/media/<course-slug>/`` maps 1:1 to its vetted
    OCW course entry.
    """
    if not source.name.endswith("-videos"):
        raise MediaError(
            f"video source {source.name!r}: name must end in '-videos' "
            "(<course-source-name>-videos) so the staging directory is the "
            "course slug"
        )
    return source.name[: -len("-videos")]


def item_id(source: Source) -> str:
    """The Internet Archive item identifier from the source URL."""
    parts = urlsplit(source.url)
    path = parts.path.strip("/")
    if parts.hostname != "archive.org" or not path.startswith("details/"):
        raise MediaError(
            f"{source.name}: video source URL must be an "
            f"https://archive.org/details/<item-id> page, got {source.url!r}"
        )
    return path.split("/", 1)[1]


def download_url(item: str, name: str) -> str:
    return _DOWNLOAD_URL.format(item_id=item, name=name)


def _require_plain_basename(source_name: str, name: str) -> None:
    """Reject an IA file entry whose name is not a plain basename.

    Staged names flow into filesystem paths under ``data/media/<slug>/``;
    a name with directory parts, an absolute path, or ``..`` segments
    would let a hostile or malformed item write outside the course
    directory.
    """
    if (
        not name
        or "\\" in name
        or PurePosixPath(name).is_absolute()
        or ".." in PurePosixPath(name).parts
        or PurePosixPath(name).name != name
    ):
        raise MediaError(
            f"{source_name}: archive.org file entry name {name!r} is not a "
            "plain basename — refusing to let it escape the staging "
            "directory"
        )


def fetch_video_index(
    source: Source, transport: httpx.BaseTransport | None = None
) -> list[VideoFile]:
    """Read the IA item's metadata; verify its license; select files.

    Raises :class:`LicenseExcluded` when the item's ``licenseurl`` is not
    a verified CC BY-NC-SA deed (the license gate applies to transport
    selection — an unlicensed item is skipped and documented, never
    fetched), and :class:`MediaError` when the item carries no files in
    the selected formats.
    """
    item = item_id(source)
    with httpx.Client(
        transport=transport, follow_redirects=True, timeout=_TIMEOUT
    ) as client:
        response = client.get(_METADATA_API.format(item_id=item))
        response.raise_for_status()
    try:
        data = json.loads(response.content)
    except ValueError as exc:
        raise MediaError(
            f"{source.name}: archive.org metadata for {item} is not JSON: {exc}"
        ) from exc
    metadata = data.get("metadata") or {}
    licenseurl = str(metadata.get("licenseurl") or "").strip().lower()
    if licenseurl not in _ACCEPTED_LICENSE_URLS:
        raise LicenseExcluded(
            f"{source.name}: archive.org item {item} license is "
            f"{metadata.get('licenseurl')!r}, not a verified CC BY-NC-SA "
            "deed — the license gate applies to transport selection, so "
            "this item is excluded"
        )
    files = []
    for entry in data.get("files") or []:
        name = entry.get("name") or ""
        if entry.get("format") not in _SELECTED_FORMATS:
            # Unselected formats never touch the filesystem — IA's
            # auto-generated derivatives (e.g. .thumbs/*.jpg) legitimately
            # carry directory parts, so the path-safety check below runs
            # only on entries that can actually be staged.
            continue
        _require_plain_basename(source.name, name)
        if name.endswith(".ia.mp4"):
            continue  # IA's on-the-fly duplicate of the same derivative
        if not name.lower().endswith((".mp4", ".srt")):
            continue
        files.append(
            VideoFile(
                name=name,
                size=int(entry.get("size") or 0),
                url=download_url(item, name),
            )
        )
    if not files:
        raise MediaError(
            f"{source.name}: archive.org item {item} has no video files in "
            f"the selected formats {sorted(_SELECTED_FORMATS)}"
        )
    return sorted(files, key=lambda video: video.name)


def stage_course_videos(
    source: Source,
    files: list[VideoFile],
    dest_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> list[FetchResult]:
    """Fetch every selected file through the generic fetcher.

    Each file is staged at ``dest_dir/<name>`` with the manifest's
    per-file sha256 pin verified on download AND on cache reuse; results
    carry served-URL provenance like every other lane.
    """
    results = []
    for video in files:
        file_source = replace(source, name=video.name, url=video.url, urls=[video.url])
        results.append(fetch_source(file_source, Path(dest_dir), transport=transport))
    return results
