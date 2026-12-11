"""Sphere resources harvest lane (content tranche 2, Task 6, spec row 15).

The on-demand ``humanitarian-standards`` pack: a per-item download+filter
harvest of the Sphere website's resources subset — NO catalog scrape, the
manifest lists every item's page URLs (probe-resolved, official URL first
+ timestamp-pinned Wayback ``id_`` replay second, the task-4 discipline:
spherestandards.org edge-blocks this network's egress with a Cloudflare
challenge, probed 2026-12-11 on every host/http variant).

The license model (spherestandards.org/intellectual-property/, verbatim):
"Unless otherwise stated, Sphere resources (except for third party
intellectual property within Sphere resources) are released under the
Attribution 4.0 International (CC BY 4.0) creative commons license" —
while "third-party (non-Sphere) resources ... are released under the
Attribution-NonCommercial-NoDerivatives 4.0 International (CC BY-NC-ND 4.0)"
default. Item pages carry the authorship signal the filter reads: the
pre-2026 layout's ``resource__providers`` ("By Sphere" / "By INEE" ...),
the 2026 layout's "Published by" fact, and sometimes an explicit license
statement in the description. Live probed 2026-12-11: the JSON-LD
``author`` is NOT a usable signal — every page on the 2025+ captures
carries ``"author": {"name": "Sphere"}``, including visibly third-party
resources (INEE, CPMS, CaLP) — so the visible provider wins.

:func:`classify_item` is the license filter before consumers (W3-R4
posture), at item granularity:

- explicit CC BY 4.0 statement on the page -> ``admit``
- explicit CC BY-NC-ND statement -> ``drop-nd`` (verbatim-only posture;
  default-drop this wave per ruling T2-R7)
- explicit all-rights-reserved / other license statement -> ``drop-arr``
- provider signal lists Sphere (co-authorship counts — the site's own
  attribution guidance treats Sphere co-authored resources as Sphere
  resources) -> ``admit`` under the site's CC BY 4.0 grant
- provider present without Sphere -> ``drop-nd`` (third-party default)
- no usable signal -> ``drop-ambiguous`` (never admit)

The lane (:func:`harvest_items`) stages each manifest item's page through
the fetch cache, classifies it, and only then — for admitted items, in
manifest priority order, under the B4 caps (:data:`SPHERE_MAX_ITEMS` ~20 /
:data:`SPHERE_MAX_BYTES` ~150 MB) — stages the item's file into the pack
artifact directory (``<content-dir>/humanitarian-standards/``, the
``data/<pack>/`` convention provisioning's generic pack hook pushes).
The pack never enters the core ZIM set or ``zims.json``; its
``index.json`` records the per-item census (verdicts, drop reasons,
provenance, sha256) alongside the verbatim grant. ``--skip-fetch``
re-classifies the staged page set and reuses the staged pack files,
failing loudly when either is missing.
"""

import dataclasses
import html as html_module
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit

import httpx

from compendium.fetch import FetchError, FetchResult, fetch_source
from compendium.manifest import Source

# The pack name doubles as the pipeline payload directory (data/<pack>/),
# the packs/<name>/pack.yaml declaration, and the zims.json-exclusion rule.
PACK_NAME = "humanitarian-standards"

# Harvest caps (spec builder's call B4): ~20 items / ~150 MB, breadth over
# depth. The cutoff stops cleanly at the first item that would exceed a
# cap (in manifest priority order) and is logged + recorded in index.json;
# an actual overrun is a loud SphereError, never a silent exceedance.
SPHERE_MAX_ITEMS = 20
SPHERE_MAX_BYTES = 150_000_000

# The site's grant, verbatim (spherestandards.org/intellectual-property/,
# archived capture 20250816024526 — the live host edge-blocks this
# network; the manifest entry's license_note carries the full quote).
GRANT_QUOTE = (
    "Unless otherwise stated, Sphere resources (except for third party "
    "intellectual property within Sphere resources) are released under "
    "the Attribution 4.0 International (CC BY 4.0) creative commons "
    "license."
)

THIRD_PARTY_QUOTE = (
    "Unless otherwise stated, third-party (non-Sphere) resources (except "
    "for third party intellectual property within resources) are released "
    "under the Attribution-NonCommercial-NoDerivatives 4.0 International "
    "(CC BY-NC-ND 4.0) creative commons license."
)

# Verdicts returned by classify_item.
ADMIT = "admit"
DROP_ND = "drop-nd"
DROP_ARR = "drop-arr"
DROP_AMBIGUOUS = "drop-ambiguous"

# Staged page-set index: one JSON object per line, manifest order.
PAGES_INDEX = "pages.jsonl"
PACK_INDEX = "index.json"

_CHUNK_SIZE = 1024 * 1024

# Item-page authorship signals, both site layouts (probed live 2026-12-11).
_PROVIDERS_RE = re.compile(
    r'<div class=["\']resource__providers["\'][^>]*>(?P<body>.*?)</div>', re.DOTALL
)
# The 2026 redesign: <p class="resource-fact-label">Published by</p>
# followed by the value paragraph (may wrap the names in a link).
_PUBLISHED_BY_RE = re.compile(
    r'class=["\']resource-fact-label["\'][^>]*>\s*Published\s+by\s*</p>\s*'
    r'<p class=["\']resource-fact-value["\'][^>]*>\s*(?:<a[^>]*>)?(?P<names>[^<]+)',
    re.IGNORECASE,
)
# NOT the JSON-LD "author" — probed 2026-12-11 it is "Sphere" on every
# page including third-party resources; the visible provider wins.
_TAG_RE = re.compile(r"<[^>]+>")
_CC_HREF_RE = re.compile(
    r"creativecommons\.org/licenses/(?P<kind>by|by-nc-nd|by-nc|by-nd|by-sa|"
    r"by-nc-sa|zero)/(?P<version>\d\.\d)/?", re.IGNORECASE
)
_CC_TEXT_RE = re.compile(
    r"\bCC\s+BY(?P<rest>(?:-[A-Z]+)*)\s+(?P<version>\d\.\d)\b"
)
_ARR_RE = re.compile(r"all\s+rights\s+reserved", re.IGNORECASE)

# Sphere's own names on the site (EN/ES branding, probed 2026-12-11).
_SPHERE_NAMES = frozenset({"sphere", "esfera", "esphera"})


class SphereError(Exception):
    """A harvest failure: bad manifest shape, missing staged state, cap
    overrun, or a fetch the fallback chain could not serve."""


@dataclass
class ItemPage:
    """One staged Sphere resource item page: URL, title, raw HTML."""

    url: str
    title: str
    html: str


@dataclass
class ItemOutcome:
    """One item's classification verdict and the reason recorded for it."""

    slug: str
    title: str
    verdict: str
    reason: str
    page: str
    file: str | None = None


@dataclass
class HarvestResult:
    """The pack harvest: per-item outcomes + the staged file results."""

    outcomes: list[ItemOutcome] = field(default_factory=list)
    staged: list[FetchResult] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(result.bytes for result in self.staged)

    def admitted(self) -> list[ItemOutcome]:
        return [o for o in self.outcomes if o.verdict == ADMIT and o.file]

    def dropped(self) -> list[ItemOutcome]:
        return [o for o in self.outcomes if o.verdict != ADMIT]


# --- classification ------------------------------------------------------------


def extract_item_title(page_html: str) -> str | None:
    """The item's title (hero heading, then <title>, suffix stripped)."""
    match = re.search(
        r'class=["\']resource-hero-title["\'][^>]*>\s*(?P<title>[^<]+?)\s*<',
        page_html,
    ) or re.search(r'<title>(?P<title>[^<]+)</title>', page_html, re.IGNORECASE)
    if not match:
        return None
    title = " ".join(html_module.unescape(match.group("title")).split())
    return re.sub(r"\s*\|\s*Sphere\s*$", "", title).strip() or None


def extract_provider(page_html: str) -> str | None:
    """The item's visible authorship declaration ("By X" / "Published by").

    Returns the provider list as displayed, or ``None`` when the page
    carries neither layout's provider block.
    """
    match = _PROVIDERS_RE.search(page_html)
    if match:
        text = " ".join(
            html_module.unescape(_TAG_RE.sub(" ", match.group("body"))).split()
        )
        # EN pages: "By Sphere"; ES pages: "Por Esfera" (probed 2026-12-11).
        text = re.sub(r"^(?:By|Por)\s*", "", text).strip()
        return text or None
    match = _PUBLISHED_BY_RE.search(page_html)
    if match:
        return " ".join(html_module.unescape(match.group("names")).split()) or None
    return None


def _provider_is_sphere(provider: str | None) -> bool:
    if not provider:
        return False
    tokens = {
        token.strip().strip(",").lower()
        for token in re.split(r"[,;]| y | and ", provider)
    }
    return any(token in _SPHERE_NAMES for token in tokens if token)


def extract_download_hrefs(page_html: str, page_url: str) -> list[str]:
    """The item's file download URLs (2026 ``data-view-url`` button, then
    direct file links), absolute, deduped, in page order."""
    hrefs: list[str] = []
    for match in re.finditer(r'data-view-url="([^"]+)"', page_html):
        href = urljoin(page_url, html_module.unescape(match.group(1)))
        if href not in hrefs:
            hrefs.append(href)
    for match in re.finditer(
        r'href="([^"]+\.(?:pdf|zip|epub|pptx?|docx?))"', page_html, re.IGNORECASE
    ):
        href = urljoin(page_url, html_module.unescape(match.group(1)))
        if href not in hrefs:
            hrefs.append(href)
    return hrefs


def _explicit_license(page_html: str) -> str | None:
    """An explicit license statement on the page, as a normalized key
    (``cc-by-4.0`` / ``cc-by-nc-nd-4.0`` / ...), ``"arr"`` for an
    all-rights-reserved statement, or ``None`` when the page states none.
    """
    for match in _CC_HREF_RE.finditer(page_html):
        key = f"cc-{match.group('kind').lower()}-{match.group('version')}"
        if key not in ("cc-by-4.0",):
            return key
        return key
    text = html_module.unescape(_TAG_RE.sub(" ", page_html))
    for match in _CC_TEXT_RE.finditer(text):
        key = f"cc-by{match.group('rest').lower()}-{match.group('version')}"
        if key in ("cc-by-4.0",):
            return key
        return key
    if _ARR_RE.search(text):
        return "arr"
    return None


def classify_item(page: ItemPage) -> str:
    """The per-item license filter (ruling T2-R7, W3-R4 posture).

    An explicit license statement on the page wins; otherwise the visible
    authorship declaration applies the site's license model: Sphere (or
    Sphere co-authored) -> CC BY 4.0 grant -> ``admit``; a third-party
    provider -> the CC BY-NC-ND 4.0 third-party default -> ``drop-nd``;
    no usable signal -> ``drop-ambiguous`` (never admit). ``drop-arr`` is
    an explicit all-rights-reserved (or other non-grant) statement.
    """
    explicit = _explicit_license(page.html)
    if explicit == "cc-by-4.0":
        return ADMIT
    if explicit is not None and explicit != "arr":
        return DROP_ND if "nc-nd" in explicit else DROP_ARR
    if explicit == "arr":
        return DROP_ARR
    provider = extract_provider(page.html)
    if _provider_is_sphere(provider):
        return ADMIT
    if provider:
        return DROP_ND
    return DROP_AMBIGUOUS


def verdict_reason(verdict: str, page: ItemPage) -> str:
    """The human-readable reason recorded for a verdict (ledger + index)."""
    if verdict == ADMIT:
        provider = extract_provider(page.html)
        if provider:
            return (
                f"Sphere-authored per the item page's provider declaration "
                f"({provider!r}); admitted under the site's CC BY 4.0 grant"
            )
        return "explicit CC BY 4.0 statement on the item page"
    if verdict == DROP_ND:
        provider = extract_provider(page.html)
        if provider:
            return (
                f"third-party resource per the item page's provider "
                f"declaration ({provider!r}); the site's third-party "
                f"default is CC BY-NC-ND 4.0 (verbatim-only, default-drop "
                f"this wave)"
            )
        return "explicit CC BY-NC-ND statement on the item page"
    if verdict == DROP_ARR:
        return "explicit all-rights-reserved or non-grant statement on the item page"
    return "no license statement and no authorship signal on the item page"


# --- manifest url grouping ------------------------------------------------------


def _group_urls(source: Source) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Split ``source.urls`` into item-page groups and item-file groups.

    The fragment names the staged file (httpx never sends fragments):
    ``<item-page-url>#<slug>.html`` pairs with its Wayback pin as fallback
    candidates for the staged page; ``<file-url>#<name>.pdf`` (or .zip...)
    likewise for the staged artifact. Page and file groups couple by
    stem (``<slug>``), so one item is exactly one page + at most one file.
    """
    pages: dict[str, list[str]] = {}
    files: dict[str, list[str]] = {}
    for url in source.urls:
        name = urlsplit(url).fragment or PurePosixPath(urlsplit(url).path).name
        if not name:
            raise SphereError(
                f"{source.name}: url has no #fragment and an unusable path "
                f"basename: {url!r}"
            )
        if name.endswith(".html"):
            pages.setdefault(name, []).append(url)
        else:
            files.setdefault(name, []).append(url)
    if not pages:
        raise SphereError(
            f"{source.name}: no item-page URLs (#<slug>.html fragments) in urls"
        )
    return pages, files


def group_item_urls(source: Source) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Public wrapper over :func:`_group_urls` (test seam)."""
    return _group_urls(source)


# --- staging ---------------------------------------------------------------------


def stage_item_pages(
    source: Source,
    pages_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[ItemPage]:
    """Stage every item page through the fetch cache (official URL first,
    Wayback pin on fallback), resumable; returns the pages in manifest
    order. Each page is one cached file, so re-runs touch the network only
    for pages not yet staged. The staged set is indexed in
    ``pages.jsonl``.
    """
    pages_dir = Path(pages_dir)
    pages_dir.mkdir(parents=True, exist_ok=True)
    pages_by_name, _ = _group_urls(source)
    pages: list[ItemPage] = []
    for name, candidates in pages_by_name.items():
        page_source = dataclasses.replace(
            source,
            name=name,
            url=candidates[0],
            urls=candidates,
        )
        result = fetch_source(page_source, pages_dir, transport=transport)
        page_html = result.path.read_text(encoding="utf-8", errors="replace")
        pages.append(
            ItemPage(
                url=candidates[0].split("#", 1)[0],
                title=extract_item_title(page_html) or name,
                html=page_html,
            )
        )
    (pages_dir / PAGES_INDEX).write_text(
        "".join(
            json.dumps({"url": p.url, "title": p.title, "file": name})
            + "\n"
            for (name, _), p in zip(pages_by_name.items(), pages)
        )
    )
    return pages


def load_staged_item_pages(pages_dir: Path) -> list[ItemPage]:
    """The staged page set from a previous (possibly live) run, offline."""
    pages_dir = Path(pages_dir)
    index_path = pages_dir / PAGES_INDEX
    if not index_path.is_file():
        raise SphereError(
            f"no staged Sphere item-page set at {index_path}; "
            "run once without --skip-fetch"
        )
    pages = []
    for line in index_path.read_text().splitlines():
        entry = json.loads(line)
        name = entry.get("file") or urlsplit(entry["url"]).fragment
        path = pages_dir / name
        if not path.is_file():
            raise SphereError(f"staged item page missing: {path}")
        pages.append(
            ItemPage(
                url=entry["url"],
                title=entry["title"],
                html=path.read_text(encoding="utf-8", errors="replace"),
            )
        )
    return pages


# --- harvest ---------------------------------------------------------------------


def harvest_items(
    source: Source,
    *,
    pack_dir: Path,
    pages_dir: Path,
    transport: httpx.BaseTransport | None = None,
    skip_fetch: bool = False,
    max_items: int = SPHERE_MAX_ITEMS,
    max_bytes: int = SPHERE_MAX_BYTES,
) -> HarvestResult:
    """Harvest the pack: classify every item page BEFORE staging any file.

    Live (``skip_fetch=False``): stage the item pages through the cache,
    classify each, then stage admitted items' files (manifest priority
    order) into ``pack_dir`` under the caps. The item cap (~20, spec B4)
    cuts before any fetch; the byte cap (~150 MB) cuts a cached item
    before its fetch (size known) and a cold item right after its fetch
    (pre-fetch size metadata is never trusted — the one over-cap download
    is dropped, never packed, always recorded). Offline: re-classify the
    staged page set and reuse the staged pack files (strict: a missing
    page, or a missing file that a previous run did NOT record as
    cap-cut, fails loudly). Either way the pack's ``index.json`` records
    the per-item census (verdicts, drop reasons, provenance, sha256) —
    the per-item admission record the plan requires.
    """
    pages_by_name, files_by_name = _group_urls(source)
    if skip_fetch:
        pages = load_staged_item_pages(pages_dir)
    else:
        pages = stage_item_pages(source, pages_dir, transport=transport)
    # Offline rebuild: items the previous run recorded as cap-cut were
    # never staged (and must not be re-fetched); their cut is replayed
    # from the pack index instead of failing as a missing staged file.
    previous_cuts: set[str] = set()
    if skip_fetch:
        index_path = Path(pack_dir) / PACK_INDEX
        if index_path.is_file():
            previous = json.loads(index_path.read_text())
            previous_cuts = {
                entry["slug"]
                for entry in previous.get("dropped", [])
                if "cap" in entry.get("reason", "")
            }

    result = HarvestResult()
    staged_bytes = 0
    staged_count = 0
    capped = False
    for name, page in zip(pages_by_name, pages):
        slug = name[: -len(".html")]
        title = page.title or slug
        file_name = next(
            (fname for fname in files_by_name if fname.rsplit(".", 1)[0] == slug),
            None,
        )
        # The license filter runs FIRST, for every item — a cap cutoff
        # never short-circuits classification (the census stays honest).
        verdict = classify_item(page)
        if verdict != ADMIT:
            result.outcomes.append(
                ItemOutcome(
                    slug=slug,
                    title=title,
                    verdict=verdict,
                    reason=verdict_reason(verdict, page),
                    page=page.url,
                )
            )
            continue
        # Admitted: stage the item's file unless the caps cut it here.
        existing = Path(pack_dir) / file_name if file_name else None
        estimated = existing.stat().st_size if existing and existing.is_file() else None
        over_item_cap = staged_count + 1 > max_items
        over_byte_cap = estimated is not None and staged_bytes + estimated > max_bytes
        if file_name is None or capped or over_item_cap or over_byte_cap:
            # The caps cut the harvest cleanly (spec B4), in manifest
            # priority order; the cutoff is recorded, never silent.
            capped = capped or over_item_cap or over_byte_cap
            if file_name is None:
                reason = (
                    "admitted (CC BY 4.0) but the manifest carries no "
                    "file URL for this item; nothing to stage"
                )
                cut_verdict = DROP_AMBIGUOUS
            else:
                reason = (
                    f"harvest cap reached ({max_items} items / "
                    f"{max_bytes} bytes); not staged (lower priority)"
                )
                cut_verdict = DROP_ND
            result.outcomes.append(
                ItemOutcome(
                    slug=slug,
                    title=title,
                    verdict=cut_verdict,
                    reason=reason,
                    page=page.url,
                )
            )
            continue
        candidates = files_by_name[file_name]
        file_source = dataclasses.replace(
            source,
            name=file_name,
            url=candidates[0],
            urls=candidates,
        )
        if skip_fetch and existing.is_file():
            fetch = FetchResult(
                path=existing,
                sha256=_sha256_file(existing),
                bytes=existing.stat().st_size,
                from_cache=True,
                served_url=candidates[0],
            )
            pin = source.sha256.get(file_name) if source.sha256 else None
            if pin is not None and fetch.sha256 != pin:
                raise FetchError(
                    f"sha256 pin mismatch for {file_name}: expected {pin}, "
                    f"got {fetch.sha256} (staged file {existing})"
                )
            result.staged.append(fetch)
            staged_count += 1
            staged_bytes += fetch.bytes
        else:
            if skip_fetch:
                if slug in previous_cuts:
                    # Cut by a previous live run (recorded in the pack
                    # index): nothing was ever staged to reuse.
                    capped = True
                    result.outcomes.append(
                        ItemOutcome(
                            slug=slug,
                            title=title,
                            verdict=DROP_ND,
                            reason=(
                                f"harvest cap reached ({max_items} items / "
                                f"{max_bytes} bytes) at the staged run; "
                                "not staged (lower priority)"
                            ),
                            page=page.url,
                        )
                    )
                    continue
                raise SphereError(
                    f"--skip-fetch but staged pack file missing: {existing}; "
                    "run once without --skip-fetch"
                )
            sniff = "pdf" if file_name.lower().endswith(".pdf") else None
            fetch = fetch_source(
                file_source, pack_dir, transport=transport, sniff=sniff
            )
            if staged_bytes + fetch.bytes > max_bytes:
                # Cold byte-cap cut: the size was unknowable before the
                # fetch, so the file downloads and is dropped HERE — never
                # landing in the pack, always recorded (the ~1 over-cap
                # download per cold rebuild is the cost of not trusting
                # pre-fetch size metadata).
                fetch.path.unlink()
                capped = True
                result.outcomes.append(
                    ItemOutcome(
                        slug=slug,
                        title=title,
                        verdict=DROP_ND,
                        reason=(
                            f"harvest byte cap ({max_bytes}) reached: "
                            f"{fetch.path.name} ({fetch.bytes} bytes) not "
                            "staged (lower priority)"
                        ),
                        page=page.url,
                    )
                )
                continue
            result.staged.append(fetch)
            staged_count += 1
            staged_bytes += fetch.bytes
        if staged_bytes > max_bytes:
            raise SphereError(
                f"Sphere pack harvest exceeded the {max_bytes}-byte cap "
                f"at item {slug!r} ({staged_bytes} bytes staged)"
            )
        outcome = ItemOutcome(
            slug=slug,
            title=title,
            verdict=ADMIT,
            reason=verdict_reason(ADMIT, page),
            page=page.url,
            file=file_name,
        )
        result.outcomes.append(outcome)
    _write_pack_index(source, result, pack_dir)
    return result


def _write_pack_index(source: Source, result: HarvestResult, pack_dir: Path) -> Path:
    """The pack's self-describing index: the grant, the per-item census
    (admissions with provenance + sha256, drops with reasons), totals."""
    pack_dir = Path(pack_dir)
    pack_dir.mkdir(parents=True, exist_ok=True)
    sha_by_name = {fetch.path.name: fetch.sha256 for fetch in result.staged}
    size_by_name = {fetch.path.name: fetch.bytes for fetch in result.staged}
    # Offline runs reuse staged files: fill provenance from disk.
    for outcome in result.admitted():
        path = pack_dir / outcome.file
        if outcome.file not in sha_by_name and path.is_file():
            sha_by_name[outcome.file] = _sha256_file(path)
            size_by_name[outcome.file] = path.stat().st_size
    index = {
        "pack": PACK_NAME,
        "source": source.name,
        "built_at": datetime.now(UTC).isoformat(),
        "grant": GRANT_QUOTE,
        "third_party_default": THIRD_PARTY_QUOTE,
        "items": [
            {
                "slug": outcome.slug,
                "title": outcome.title,
                "page": outcome.page,
                "file": outcome.file,
                "license": "CC BY 4.0",
                "sha256": sha_by_name.get(outcome.file),
                "bytes": size_by_name.get(outcome.file),
            }
            for outcome in result.admitted()
        ],
        "dropped": [
            {
                "slug": outcome.slug,
                "title": outcome.title,
                "verdict": outcome.verdict,
                "reason": outcome.reason,
                "page": outcome.page,
            }
            for outcome in result.dropped()
        ],
        "totals": {
            "admitted": len(result.admitted()),
            "dropped": len(result.dropped()),
            "bytes": sum(size_by_name.values()),
        },
    }
    path = pack_dir / PACK_INDEX
    path.write_text(json.dumps(index, indent=2) + "\n")
    return path


def _sha256_file(path: Path) -> str:
    import hashlib

    hasher = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()
