"""License-gated content source manifest.

No content source may enter the compendium pipeline unless its license is
on the allowlist in ``licenses.yaml`` and the source declares itself
redistributable. Every violation raises :class:`ManifestError`.
"""

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import yaml

_SHA256_HEX = re.compile(r"[0-9a-f]{64}")

FETCH_METHODS = {"http", "zim-download"}

UPDATE_POLICIES = {"track", "pinned"}

PAYLOADS = {
    "pdf",
    "zim",
    "api",
    "xml",
    "html",
    "ocw-zip",
    "fema-is",
    "libretexts-book",
    "sphere-resource",
    "video",
    "borden-books",
    "tool",
}

# Hub-UX wave (Task 1): the content-type vocabulary the hub's library
# facets and search grouping key on; emitted into zims.json as `type`.
CONTENT_TYPES = {
    "encyclopedia",
    "textbook",
    "guideline",
    "course",
    "talks",
    "reference",
    "formulary",
}

SOURCE_KEYS = {
    "name",
    "title",
    "license",
    "url",
    "urls",
    "languages",
    "tiers",
    "fetch_method",
    "expected_sha256",
    "sha256",
    "redistributable",
    "placeholder",
    "license_note",
    "payload",
    "link_regex",
    "update_policy",
    "content_type",
}


class ManifestError(Exception):
    """A manifest or license-allowlist violation."""


@dataclass
class Source:
    name: str
    license: str
    url: str
    languages: list[str]
    tiers: list[int]
    fetch_method: str  # "http" | "zim-download"
    expected_sha256: str | None
    redistributable: bool
    # True marks an entry whose content does not yet match its declared
    # metadata (e.g. wrong language); later tasks must replace or resolve it.
    placeholder: bool = False
    # Human display title for the hub and ZIM catalog; None falls back to
    # the derived slug (the source name) at the consumer.
    title: str | None = None
    # Ordered fallback chain (official host first, preservation mirrors
    # after); ``None`` normalizes to ``[url]`` so single-URL sources keep
    # working unchanged.
    urls: list[str] | None = None
    # Free-text licensing/provenance remark (e.g. why a mirror is acceptable).
    license_note: str | None = None
    # What the pipeline stages from this source: "pdf" (staged files, built
    # into a ZIM), "zim" (a ready-made ZIM download), "xml" (a structured
    # XML dataset parsed and rendered into HTML pages built into ZIMs —
    # the MedlinePlus lane), "html" (a multi-page HTML manual scraped from
    # its index page and built into a ZIM — the CDC manuals lane),
    # "ocw-zip" (an MIT OpenCourseWare course zip whose PDFs are extracted
    # and built into one ZIM per course — the OCW lane), "fema-is" (a FEMA
    # Independent Study complete-course zip whose PDFs are extracted and
    # built into one ZIM per course edition — the FEMA lane), "video" (an MIT
    # OCW course's lecture-video collection on Internet Archive, staged
    # under data/media/<course-slug>/ with NO ZIM build — the media lane,
    # ruling W2-R11: store now, serve later), "borden-books" (a pinned
    # Kiwix zimit ZIM of medcoe.army.mil staged as a build INPUT — never
    # shipped, never cataloged — whose book pages are re-packaged into
    # one ZIM per book, the Borden lane, content-quality Task 4),
    # "tool" (a pinned appliance runtime binary — the Kolibri pex — staged
    # by the university stage as an appliance INPUT: never a ZIM, never in
    # zims.json; university pack, Task 4),
    # "sphere-resource" (a per-item licensed harvest of the Sphere
    # website's resources subset: item pages classify BEFORE their files
    # stage; admitted items build into the on-demand
    # ``humanitarian-standards`` pack under data/<pack>/ — never a core
    # ZIM, never in zims.json; content tranche 2, Task 6), or
    # "api" (a
    # bespoke lane: REST/SPARQL APIs, web pages — anything the generic
    # pdf/zim/xml/html/ocw-zip staging does not consume).
    payload: str = "api"
    # For payload "html": the regex (matched against URL paths) that
    # enumerates the manual's chapter links on its index page.
    link_regex: str | None = None
    # Per-file integrity pins: staged filename -> expected sha256 hex digest.
    # ``fetch_source`` verifies the pin on download AND on cache reuse; a
    # mismatch is a hard FetchError. Files fetched while unpinned are
    # recorded (log + bundle manifest) and backfilled here.
    sha256: dict[str, str] | None = None
    # track = the update checker (listing + meta4, ruling W3-R6) may
    # replace this artifact; pinned = human-vetted, updater ignores it.
    # Only catalog ZIMs (fetch_method "zim-download") are refreshable,
    # so "track" is rejected for any other fetch method.
    update_policy: str = "pinned"
    # Hub-UX wave (Task 1): the library-facet bucket this source's
    # content belongs to (one of CONTENT_TYPES); emitted into zims.json
    # (schema v3) as the entry's `type`.
    content_type: str = "reference"

    def __post_init__(self) -> None:
        if self.urls is None:
            self.urls = [self.url]


def load_manifest(path: Path, licenses_path: Path) -> list[Source]:
    allowed = _load_allowed_licenses(licenses_path)
    data = _load_yaml(path, "manifest")
    entries = data.get("sources")
    if not isinstance(entries, list):
        raise ManifestError(f"{path}: 'sources' must be a list")
    return [_parse_source(entry, allowed) for entry in entries]


def _load_yaml(path: Path, kind: str) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text())
    except FileNotFoundError:
        raise ManifestError(f"{kind} file not found: {path}") from None
    except yaml.YAMLError as exc:
        raise ManifestError(f"{kind} file {path} is not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise ManifestError(f"{kind} file {path} must contain a mapping")
    return data


def load_licenses(path: Path) -> dict[str, dict]:
    """The full license allowlist: license key -> entry mapping.

    Every entry must carry ``spdx_or_url``; entries may also carry a
    human-readable ``name`` (used in ZIM attribution footers) and must set
    ``redistribution: true`` to admit sources.
    """
    data = _load_yaml(path, "licenses")
    for key, entry in data.items():
        if not isinstance(entry, dict) or "spdx_or_url" not in entry:
            raise ManifestError(f"license {key!r}: entry must include 'spdx_or_url'")
    return data


def _load_allowed_licenses(licenses_path: Path) -> set[str]:
    return {
        key
        for key, entry in load_licenses(licenses_path).items()
        if entry.get("redistribution") is True
    }


def _parse_source(entry: object, allowed: set[str]) -> Source:
    if not isinstance(entry, dict):
        raise ManifestError(f"manifest entry must be a mapping, got {entry!r}")
    name = entry.get("name", "<unnamed>")

    def fail(reason: str) -> ManifestError:
        return ManifestError(f"source {name!r}: {reason}")

    unknown = set(entry) - SOURCE_KEYS
    if unknown:
        raise fail(f"unknown keys: {sorted(unknown)}")

    license_key = entry.get("license")
    if license_key is None:
        raise fail("missing 'license' key")
    if license_key not in allowed:
        raise fail(
            f"license {license_key!r} is not on the allowlist "
            "(or does not permit redistribution)"
        )
    if entry.get("redistributable") is not True:
        raise fail("must declare 'redistributable: true'")
    if not isinstance(entry.get("name"), str) or not entry["name"]:
        raise fail("missing or invalid 'name'")
    if "url" in entry and "urls" in entry:
        raise fail("'url' and 'urls' are mutually exclusive; use one")
    if "urls" in entry:
        urls = entry["urls"]
        if (
            not isinstance(urls, list)
            or not urls
            or not all(isinstance(u, str) and u for u in urls)
        ):
            raise fail("'urls' must be a non-empty list of strings")
    else:
        if not isinstance(entry.get("url"), str) or not entry["url"]:
            raise fail("missing or invalid 'url'")
        urls = [entry["url"]]
    license_note = entry.get("license_note")
    if license_note is not None and not isinstance(license_note, str):
        raise fail("'license_note' must be a string or null")
    languages = entry.get("languages")
    if not isinstance(languages, list) or not all(
        isinstance(lang, str) for lang in languages
    ):
        raise fail("'languages' must be a list of strings")
    tiers = entry.get("tiers")
    if not isinstance(tiers, list) or not all(isinstance(t, int) for t in tiers):
        raise fail("'tiers' must be a list of integers")
    fetch_method = entry.get("fetch_method")
    if fetch_method not in FETCH_METHODS:
        raise fail(
            f"'fetch_method' must be one of {sorted(FETCH_METHODS)}, "
            f"got {fetch_method!r}"
        )
    update_policy = entry.get("update_policy")
    if update_policy is None:
        update_policy = "track" if fetch_method == "zim-download" else "pinned"
    elif update_policy not in UPDATE_POLICIES:
        raise fail(
            f"'update_policy' must be one of {sorted(UPDATE_POLICIES)}, "
            f"got {update_policy!r}"
        )
    if update_policy == "track" and fetch_method != "zim-download":
        raise fail("'update_policy: track' requires 'fetch_method: zim-download'")
    content_type = entry.get("content_type")
    if content_type is None:
        content_type = "reference"
    elif content_type not in CONTENT_TYPES:
        raise fail(
            f"'content_type' must be one of {sorted(CONTENT_TYPES)}, "
            f"got {content_type!r}"
        )
    expected_sha256 = entry.get("expected_sha256")
    if expected_sha256 is not None and not isinstance(expected_sha256, str):
        raise fail("'expected_sha256' must be a string or null")
    sha256 = entry.get("sha256")
    if sha256 is not None and (
        not isinstance(sha256, dict)
        or not all(
            isinstance(filename, str)
            and filename
            and isinstance(digest, str)
            and _SHA256_HEX.fullmatch(digest)
            for filename, digest in sha256.items()
        )
    ):
        raise fail("'sha256' must be a mapping of staged filename to 64-hex digest")
    placeholder = entry.get("placeholder", False)
    if not isinstance(placeholder, bool):
        raise fail("'placeholder' must be a boolean")
    title = entry.get("title")
    if title is not None and not isinstance(title, str):
        raise fail("'title' must be a string or null")
    payload = entry.get("payload")
    if payload is None:
        payload = _infer_payload(fetch_method, urls)
    elif payload not in PAYLOADS:
        raise fail(f"'payload' must be one of {sorted(PAYLOADS)}, got {payload!r}")
    # Payload/fetch-method consistency, constrained to the known
    # pairs only (ruling): other payloads — api today, future lanes — are
    # not restricted here.
    if payload == "zim" and fetch_method != "zim-download":
        raise fail("'payload: zim' requires 'fetch_method: zim-download'")
    if payload == "pdf" and fetch_method != "http":
        raise fail("'payload: pdf' requires 'fetch_method: http'")
    if payload == "xml" and fetch_method != "http":
        raise fail("'payload: xml' requires 'fetch_method: http'")
    if payload == "ocw-zip" and fetch_method != "http":
        raise fail("'payload: ocw-zip' requires 'fetch_method: http'")
    if payload == "fema-is" and fetch_method != "http":
        raise fail("'payload: fema-is' requires 'fetch_method: http'")
    if payload == "libretexts-book" and fetch_method != "http":
        raise fail("'payload: libretexts-book' requires 'fetch_method: http'")
    if payload == "sphere-resource" and fetch_method != "http":
        raise fail("'payload: sphere-resource' requires 'fetch_method: http'")
    if payload == "video" and fetch_method != "http":
        raise fail("'payload: video' requires 'fetch_method: http'")
    if payload == "borden-books" and fetch_method != "zim-download":
        raise fail("'payload: borden-books' requires 'fetch_method: zim-download'")
    if payload == "tool" and fetch_method != "http":
        raise fail("'payload: tool' requires 'fetch_method: http'")
    link_regex = entry.get("link_regex")
    if link_regex is not None and not isinstance(link_regex, str):
        raise fail("'link_regex' must be a string or null")
    if payload == "html":
        if fetch_method != "http":
            raise fail("'payload: html' requires 'fetch_method: http'")
        if not link_regex:
            raise fail("'payload: html' requires a 'link_regex' pattern")
        try:
            re.compile(link_regex)
        except re.error as exc:
            raise fail(f"'link_regex' is not a valid regex: {exc}") from None

    return Source(
        name=name,
        license=license_key,
        url=urls[0],
        languages=languages,
        tiers=tiers,
        fetch_method=fetch_method,
        expected_sha256=expected_sha256,
        redistributable=True,
        placeholder=placeholder,
        title=title,
        urls=urls,
        license_note=license_note,
        payload=payload,
        link_regex=link_regex,
        sha256=sha256,
        update_policy=update_policy,
        content_type=content_type,
    )


def _infer_payload(fetch_method: str, urls: list[str]) -> str:
    """Default payload for entries without an explicit ``payload`` key."""
    if fetch_method == "zim-download":
        return "zim"
    for url in urls:
        parts = urlsplit(url)
        name = parts.fragment or PurePosixPath(parts.path).name
        if name.lower().endswith(".pdf"):
            return "pdf"
    return "api"
