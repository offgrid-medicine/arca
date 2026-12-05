"""FDA structured product labels from the DailyMed API.

For each formulary drug name, the v2 API is queried for SPL setids
(``GET /spls.json?drug_name=<name>``); the first setid's full label XML
(``GET /spls/<setid>.xml``) is fetched and the sections in :data:`SECTIONS`
are extracted by LOINC code. SPL is a namespace-heavy HL7 v3 format, so
all element lookups use ``{urn:hl7-org:v3}``-qualified names, and section
text is gathered from the section's own ``<text>`` plus every nested
subsection's — top-level sections such as DOSAGE AND ADMINISTRATION often
carry no text of their own.

Results are cached one JSON file per drug (``cache_dir/<slug>.json``);
cached drugs never touch the network, so interrupted runs resume where
they stopped. Failures (HTTP errors, no matching label, malformed XML)
are recorded per drug and never abort the run. Live requests are
throttled to one per ``RATE_LIMIT_SECONDS`` (DailyMed fair use).
"""

import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

API_BASE = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
SECTIONS: tuple = (
    "indications_and_usage",
    "dosage_and_administration",
    "warnings",
    "contraindications",
    "pregnancy",
    "pediatric_use",
    "geriatric_use",
)
RATE_LIMIT_SECONDS = 0.4

_TIMEOUT = httpx.Timeout(60.0)
_HEADERS = {
    "User-Agent": "medical-compendium/0.1 (offline medical compendium pipeline)"
}
_NS = "{urn:hl7-org:v3}"

# LOINC codes used by SPL for each target section. 34071-1 is the
# pre-2006 standalone WARNINGS section, kept so older labels still match.
_SECTION_CODES = {
    "34067-9": "indications_and_usage",
    "34068-7": "dosage_and_administration",
    "43685-7": "warnings",
    "34071-1": "warnings",
    "34070-3": "contraindications",
    "42228-7": "pregnancy",
    "34081-0": "pediatric_use",
    "34082-8": "geriatric_use",
}


@dataclass
class LabelDoc:
    drug_name: str
    setid: str
    sections: dict[str, str]  # keys drawn from SECTIONS; sparse
    source_url: str


@dataclass
class LabelReport:
    labels: list[LabelDoc]
    failed: list[str]


def fetch_labels(
    drug_names: list[str],
    cache_dir: Path,
    transport: httpx.BaseTransport | None = None,
) -> LabelReport:
    """Fetch (or read from cache) one label per unique drug name.

    Per-drug failures are collected in ``LabelReport.failed``; the run
    always continues. Duplicate names are fetched once.
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    report = LabelReport(labels=[], failed=[])
    last_request: list[float] = []

    def throttle():
        if last_request:
            wait = RATE_LIMIT_SECONDS - (time.monotonic() - last_request[0])
            if wait > 0:
                time.sleep(wait)
        last_request[:] = [time.monotonic()]

    with httpx.Client(
        transport=transport, timeout=_TIMEOUT, headers=_HEADERS
    ) as client:
        for name in dict.fromkeys(drug_names):
            cache_path = cache_dir / f"{_slug(name)}.json"
            cached = _read_cache(cache_path)
            if cached is not None:
                report.labels.append(cached)
                continue
            try:
                doc = _fetch_one(client, name, throttle)
            except (
                httpx.HTTPError,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                ET.ParseError,
            ):
                report.failed.append(name)
                continue
            _write_cache(cache_path, doc)
            report.labels.append(doc)
    return report


def _fetch_one(client: httpx.Client, name: str, throttle) -> LabelDoc:
    throttle()
    response = client.get(f"{API_BASE}/spls.json", params={"drug_name": name})
    response.raise_for_status()
    data = response.json().get("data") or []
    if not data:
        raise ValueError(f"no DailyMed label found for {name!r}")
    setid = str(data[0]["setid"])

    source_url = f"{API_BASE}/spls/{setid}.xml"
    throttle()
    response = client.get(source_url)
    response.raise_for_status()
    return LabelDoc(
        drug_name=name,
        setid=setid,
        sections=_extract_sections(response.content),
        source_url=source_url,
    )


def _extract_sections(xml_bytes: bytes) -> dict[str, str]:
    root = ET.fromstring(xml_bytes)
    found: dict[str, list[str]] = {}
    for section in root.iter(f"{_NS}section"):
        code = section.find(f"{_NS}code")
        if code is None:
            continue
        key = _SECTION_CODES.get(code.get("code", ""))
        if key is None:
            continue
        text = _section_text(section)
        if text:
            found.setdefault(key, []).append(text)
    return {key: "\n\n".join(found[key]) for key in SECTIONS if key in found}


def _section_text(section: ET.Element) -> str:
    """Flatten a section's own <text> plus every nested subsection's."""
    parts = []
    text = section.find(f"{_NS}text")
    if text is not None:
        parts.append(_flatten(text))
    for sub in section.iter(f"{_NS}section"):
        if sub is section:
            continue
        sub_text = sub.find(f"{_NS}text")
        if sub_text is not None:
            parts.append(_flatten(sub_text))
    return "\n\n".join(part for part in parts if part)


def _flatten(element: ET.Element) -> str:
    return " ".join(" ".join(element.itertext()).split())


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "drug"


def _read_cache(cache_path: Path) -> LabelDoc | None:
    try:
        data = json.loads(cache_path.read_text())
        return LabelDoc(
            drug_name=str(data["drug_name"]),
            setid=str(data["setid"]),
            sections={str(k): str(v) for k, v in data["sections"].items()},
            source_url=str(data["source_url"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _write_cache(cache_path: Path, doc: LabelDoc):
    try:
        cache_path.write_text(json.dumps(asdict(doc), indent=2, sort_keys=True) + "\n")
    except OSError:
        pass
