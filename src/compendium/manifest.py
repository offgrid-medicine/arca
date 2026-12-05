"""License-gated content source manifest.

No content source may enter the compendium pipeline unless its license is
on the allowlist in ``licenses.yaml`` and the source declares itself
redistributable. Every violation raises :class:`ManifestError`.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

FETCH_METHODS = {"http", "zim-download"}

SOURCE_KEYS = {
    "name",
    "license",
    "url",
    "languages",
    "tiers",
    "fetch_method",
    "expected_sha256",
    "redistributable",
    "placeholder",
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


def _load_allowed_licenses(licenses_path: Path) -> set[str]:
    data = _load_yaml(licenses_path, "licenses")
    allowed = set()
    for key, entry in data.items():
        if not isinstance(entry, dict) or "spdx_or_url" not in entry:
            raise ManifestError(f"license {key!r}: entry must include 'spdx_or_url'")
        if entry.get("redistribution") is True:
            allowed.add(key)
    return allowed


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
    if not isinstance(entry.get("url"), str) or not entry["url"]:
        raise fail("missing or invalid 'url'")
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
    expected_sha256 = entry.get("expected_sha256")
    if expected_sha256 is not None and not isinstance(expected_sha256, str):
        raise fail("'expected_sha256' must be a string or null")
    placeholder = entry.get("placeholder", False)
    if not isinstance(placeholder, bool):
        raise fail("'placeholder' must be a boolean")

    return Source(
        name=name,
        license=license_key,
        url=entry["url"],
        languages=languages,
        tiers=tiers,
        fetch_method=fetch_method,
        expected_sha256=expected_sha256,
        redistributable=True,
        placeholder=placeholder,
    )
