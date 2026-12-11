from pathlib import Path

import pytest
import yaml

from compendium.manifest import (
    CONTENT_TYPES,
    ManifestError,
    load_licenses,
    load_manifest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

LICENSES_YAML = """\
cc-by-sa-4.0:
  spdx_or_url: CC-BY-SA-4.0
  redistribution: true
public-domain-us-gov:
  spdx_or_url: https://www.usa.gov/government-copyright
  redistribution: true
"""


def write_files(tmp_path, manifest_text):
    manifest_path = tmp_path / "manifest.yaml"
    licenses_path = tmp_path / "licenses.yaml"
    manifest_path.write_text(manifest_text)
    licenses_path.write_text(LICENSES_YAML)
    return manifest_path, licenses_path


def test_load_manifest_valid(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: dailymed-labels
    license: public-domain-us-gov
    url: https://dailymed.nlm.nih.gov/dailymed/
    languages: [en]
    tiers: [3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
  - name: wikipedia-en-medicine
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0, 1, 2, 3, 4]
    fetch_method: zim-download
    expected_sha256: abc123
    redistributable: true
""",
    )
    sources = load_manifest(manifest_path, licenses_path)
    assert len(sources) == 2
    daily = sources[0]
    assert daily.name == "dailymed-labels"
    assert daily.license == "public-domain-us-gov"
    assert daily.url == "https://dailymed.nlm.nih.gov/dailymed/"
    assert daily.languages == ["en"]
    assert daily.tiers == [3]
    assert daily.fetch_method == "http"
    assert daily.expected_sha256 is None
    assert daily.redistributable is True
    wiki = sources[1]
    assert wiki.name == "wikipedia-en-medicine"
    assert wiki.fetch_method == "zim-download"
    assert wiki.expected_sha256 == "abc123"
    assert wiki.tiers == [0, 1, 2, 3, 4]


def test_rejects_unlisted_license(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: shady-source
    license: proprietary
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="shady-source"):
        load_manifest(manifest_path, licenses_path)


def test_rejects_missing_license(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: no-license-source
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="no-license-source"):
        load_manifest(manifest_path, licenses_path)


def test_rejects_non_redistributable(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: read-only-source
    license: cc-by-sa-4.0
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: false
""",
    )
    with pytest.raises(ManifestError, match="read-only-source"):
        load_manifest(manifest_path, licenses_path)


def test_placeholder_flag(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: placeholder-source
    license: cc-by-sa-4.0
    url: https://example.com/english-only.zip
    languages: [es]
    tiers: [3]
    fetch_method: http
    redistributable: true
    placeholder: true
  - name: real-source
    license: cc-by-sa-4.0
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    sources = load_manifest(manifest_path, licenses_path)
    assert sources[0].placeholder is True
    assert sources[1].placeholder is False


def test_rejects_unknown_key(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: typo-source
    license: cc-by-sa-4.0
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
    placeholer: true
""",
    )
    with pytest.raises(ManifestError, match="typo-source"):
        load_manifest(manifest_path, licenses_path)


def test_single_url_normalizes_to_one_element_urls(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: single-url-source
    license: cc-by-sa-4.0
    url: https://example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.url == "https://example.com/data.zip"
    assert source.urls == ["https://example.com/data.zip"]
    assert source.license_note is None


def test_urls_list_parsing(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: mirrored-source
    license: public-domain-us-gov
    urls:
      - https://official.example.gov/data.pdf
      - https://web.archive.org/web/20260101000000/https://official.example.gov/data.pdf
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
    license_note: "US government work; mirror preserves the official file"
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.urls == [
        "https://official.example.gov/data.pdf",
        "https://web.archive.org/web/20260101000000/https://official.example.gov/data.pdf",
    ]
    # The official host stays the primary URL for filename derivation etc.
    assert source.url == "https://official.example.gov/data.pdf"
    assert source.license_note == (
        "US government work; mirror preserves the official file"
    )


def test_url_and_urls_conflict_raises(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: conflicted-source
    license: cc-by-sa-4.0
    url: https://example.com/data.zip
    urls:
      - https://example.com/data.zip
      - https://mirror.example.com/data.zip
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="conflicted-source"):
        load_manifest(manifest_path, licenses_path)


def test_urls_must_be_nonempty_string_list(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: empty-urls-source
    license: cc-by-sa-4.0
    urls: []
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="empty-urls-source"):
        load_manifest(manifest_path, licenses_path)


def test_repo_manifest_loads():
    # The repo's real manifest.yaml must pass the license gate in
    # licenses.yaml with all expected pilot sources present.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    expected = {
        "who-eml-en",
        "wikidata-inn-es",
        "dailymed-labels",
        "wikipedia-en-medicine",
        "wikipedia-es-medicine",
        "hesperian-guides",
    }
    assert expected <= set(by_name)
    assert all(source.redistributable for source in sources)
    # Hesperian stays a placeholder until redistribution permission (R7).
    assert by_name["hesperian-guides"].placeholder is True


def test_who_guidelines_tagged_cc_by_nc_sa_3_0_igo():
    # The WHO guideline PDFs' copyright pages carry CC BY-NC-SA 3.0 IGO —
    # NOT the generic who-free-use key (final review finding).
    from compendium.manifest import load_licenses

    licenses = load_licenses(REPO_ROOT / "licenses.yaml")
    entry = licenses["cc-by-nc-sa-3.0-igo"]
    assert entry["redistribution"] is True
    assert entry["spdx_or_url"].startswith("https://creativecommons.org/")

    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    assert by_name["who-guidelines-en"].license == "cc-by-nc-sa-3.0-igo"
    assert by_name["who-guidelines-es"].license == "cc-by-nc-sa-3.0-igo"


def test_payload_key_parsing_and_validation(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: pdf-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: pdf
  - name: zim-source
    license: cc-by-sa-4.0
    url: https://example.com/encyclopedia.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
    payload: zim
  - name: api-source
    license: public-domain-us-gov
    url: https://example.gov/api/v2/
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
    payload: api
""",
    )
    sources = load_manifest(manifest_path, licenses_path)
    assert [s.payload for s in sources] == ["pdf", "zim", "api"]

    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: bad-payload-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: epub
""",
    )
    with pytest.raises(ManifestError, match="bad-payload-source"):
        load_manifest(manifest_path, licenses_path)


def test_title_key_round_trip(tmp_path):
    # Optional human display title (wave 2): used for hub/ZIM display;
    # absent -> None and consumers fall back to the derived slug.
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: titled-source
    title: WHO Guidelines (English)
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: pdf
  - name: untitled-source
    license: cc-by-sa-4.0
    url: https://example.com/other.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: pdf
""",
    )
    sources = load_manifest(manifest_path, licenses_path)
    assert sources[0].title == "WHO Guidelines (English)"
    assert sources[1].title is None

    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: bad-title-source
    title: 42
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="bad-title-source"):
        load_manifest(manifest_path, licenses_path)


def test_payload_fetch_method_consistency(tmp_path):
    # Consistency ruling: only the known pairs are constrained —
    # payload zim requires fetch_method zim-download, payload pdf, xml,
    # html, and ocw-zip require fetch_method http. payload api +
    # fetch_method http stays valid.
    def manifest_with(payload, fetch_method):
        link_regex = (
            "\n    link_regex: '^/manual/[^/]+\\.html$'" if payload == "html" else ""
        )
        return f"""\
sources:
  - name: inconsistent-source
    license: cc-by-sa-4.0
    url: https://example.com/content
    languages: [en]
    tiers: [2]
    fetch_method: {fetch_method}
    redistributable: true
    payload: {payload}{link_regex}
"""

    for payload, fetch_method in (
        ("zim", "http"),
        ("pdf", "zim-download"),
        ("xml", "zim-download"),
        ("html", "zim-download"),
        ("ocw-zip", "zim-download"),
        ("tool", "zim-download"),
    ):
        manifest_path, licenses_path = write_files(
            tmp_path, manifest_with(payload, fetch_method)
        )
        with pytest.raises(ManifestError, match="inconsistent-source"):
            load_manifest(manifest_path, licenses_path)

    for payload, fetch_method in (
        ("zim", "zim-download"),
        ("pdf", "http"),
        ("xml", "http"),
        ("html", "http"),
        ("ocw-zip", "http"),
        ("api", "http"),
        ("tool", "http"),
    ):
        manifest_path, licenses_path = write_files(
            tmp_path, manifest_with(payload, fetch_method)
        )
        (source,) = load_manifest(manifest_path, licenses_path)
        assert source.payload == payload
        assert source.fetch_method == fetch_method


def test_html_payload_link_regex_rules(tmp_path):
    # payload html requires a link_regex (the pattern that enumerates a
    # manual's chapter links on its index page), and the pattern must
    # compile at manifest load — not fail mid-scrape.
    def manifest_with(extra):
        return f"""\
sources:
  - name: html-source
    license: cc-by-sa-4.0
    url: https://example.com/manual/index.html
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: html
{extra}"""

    manifest_path, licenses_path = write_files(tmp_path, manifest_with(""))
    with pytest.raises(ManifestError, match="link_regex"):
        load_manifest(manifest_path, licenses_path)

    manifest_path, licenses_path = write_files(
        tmp_path, manifest_with("    link_regex: '([unclosed'\n")
    )
    with pytest.raises(ManifestError, match="link_regex"):
        load_manifest(manifest_path, licenses_path)

    manifest_path, licenses_path = write_files(
        tmp_path, manifest_with("    link_regex: '^/manual/[^/]+\\.html$'\n")
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.link_regex == r"^/manual/[^/]+\.html$"

    # non-html payloads default to no link_regex
    manifest_path, licenses_path = write_files(
        tmp_path, manifest_with("").replace("payload: html", "payload: api")
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.link_regex is None


HEX_A = "a" * 64
HEX_B = "b" * 64


def test_sha256_map_parsing(tmp_path):
    # Per-file integrity pins: staged filename -> expected sha256 digest.
    # A multi-file source pins each staged file individually.
    manifest_path, licenses_path = write_files(
        tmp_path,
        f"""\
sources:
  - name: who-guidelines-en
    license: cc-by-sa-4.0
    urls:
      - "https://iris.example.org/a/content#who-ipc-en.pdf"
      - "https://iris.example.org/b/content#who-bec-en.pdf"
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    payload: pdf
    sha256:
      who-ipc-en.pdf: {HEX_A}
      who-bec-en.pdf: {HEX_B}
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.sha256 == {"who-ipc-en.pdf": HEX_A, "who-bec-en.pdf": HEX_B}


def test_sha256_map_absent_defaults_to_none(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: unpinned-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.sha256 is None


@pytest.mark.parametrize(
    "bad_map",
    [
        "'not-a-mapping'",
        "{who-ipc-en.pdf: 'not-hex'}",
        "{who-ipc-en.pdf: 'abc'}",
        "{who-ipc-en.pdf: 123}",
        "['who-ipc-en.pdf']",
    ],
)
def test_sha256_map_validation(tmp_path, bad_map):
    manifest_path, licenses_path = write_files(
        tmp_path,
        f"""\
sources:
  - name: bad-pin-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    sha256: {bad_map}
""",
    )
    with pytest.raises(ManifestError, match="bad-pin-source"):
        load_manifest(manifest_path, licenses_path)


def test_payload_inferred_when_absent(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: zim-download-source
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
  - name: pdf-url-source
    license: cc-by-sa-4.0
    url: "https://iris.who.int/server/api/core/bitstreams/abc/content#who-doc-en.pdf"
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
  - name: plain-http-source
    license: public-domain-us-gov
    url: https://dailymed.nlm.nih.gov/dailymed/services/v2/
    languages: [en]
    tiers: [3]
    fetch_method: http
    redistributable: true
""",
    )
    by_name = {s.name: s for s in load_manifest(manifest_path, licenses_path)}
    assert by_name["zim-download-source"].payload == "zim"
    assert by_name["pdf-url-source"].payload == "pdf"
    assert by_name["plain-http-source"].payload == "api"


def test_update_policy_defaults_track_for_zim_download(tmp_path):
    # Catalog ZIMs are OPDS-refreshable, so they track updates by default.
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: catalog-zim-source
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.update_policy == "track"


def test_update_policy_defaults_pinned_for_http(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: http-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.update_policy == "pinned"


def test_update_policy_explicit_pinned_wins(tmp_path):
    # A human-vetted ZIM can opt out of OPDS replacement.
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: vetted-zim-source
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
    update_policy: pinned
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.update_policy == "pinned"


def test_update_policy_rejects_unknown_value(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: daily-update-source
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
    update_policy: daily
""",
    )
    with pytest.raises(ManifestError, match="daily-update-source.*must be one of"):
        load_manifest(manifest_path, licenses_path)


def test_update_policy_track_requires_zim_download(tmp_path):
    # Only catalog ZIMs are OPDS-refreshable; http sources cannot track.
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: http-track-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
    update_policy: track
""",
    )
    with pytest.raises(ManifestError, match="http-track-source.*zim-download"):
        load_manifest(manifest_path, licenses_path)


# --- Wave 2, Task 2: Kiwix catalog wave (zim-download sources) ---

WAVE2_ZIM_SOURCES = {
    "borden-military-medicine": ("public-domain-us-gov", ["en"], [2, 3]),
    "fas-military-medicine": ("public-domain-us-gov", ["en"], [1, 2]),
    "nhs-medicines-az": ("ogl-3.0", ["en"], [0, 1, 2, 3]),
    "cdc-travelers-health": ("public-domain-us-gov", ["en"], [0, 1, 2]),
    "mdwiki": ("cc-by-sa-4.0", ["en"], [2, 3]),
    "wikibooks-en": ("cc-by-sa-4.0", ["en"], [0, 1, 2]),
    "wikibooks-es": ("cc-by-sa-4.0", ["es"], [0, 1, 2]),
    "wikivet": ("cc-by-nc-nd-3.0", ["en"], [1, 2]),
    "medical-sciences-se": ("cc-by-sa-4.0", ["en"], [2, 3]),
    "ted-medicine": ("cc-by-nc-nd-4.0", ["mul"], [0, 1, 2, 3]),
    "ted-surgery": ("cc-by-nc-nd-4.0", ["mul"], [3]),
}

WAVE2_ND_SOURCES = {"wikivet", "ted-medicine", "ted-surgery"}


def test_wave2_kiwix_license_keys_on_allowlist():
    from compendium.manifest import load_licenses

    licenses = load_licenses(REPO_ROOT / "licenses.yaml")
    expected = {
        "ogl-3.0": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
        "cc-by-nc-nd-3.0": "https://creativecommons.org/licenses/by-nc-nd/3.0/",
        "cc-by-nc-nd-4.0": "https://creativecommons.org/licenses/by-nc-nd/4.0/",
    }
    for key, url in expected.items():
        entry = licenses[key]
        assert entry["redistribution"] is True, key
        assert entry["spdx_or_url"] == url, key
        assert entry["name"], key


def test_wave2_zim_sources_present_titled_and_gated():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name, (license_key, languages, tiers) in WAVE2_ZIM_SOURCES.items():
        source = by_name[name]
        # Content-quality Task 4: the Borden zimit ZIM is a build INPUT
        # for the per-book lane, not a shipped payload: zim.
        expected_payload = (
            "borden-books" if name == "borden-military-medicine" else "zim"
        )
        assert source.payload == expected_payload, name
        assert source.fetch_method == "zim-download", name
        assert source.license == license_key, name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.url.startswith("https://download.kiwix.org/zim/"), name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.title, f"{name}: wave-2 entries must carry a display title"
        note = source.license_note or ""
        assert "2026-12-05" in note or "2026-12-06" in note, (
            f"{name}: license_note must record the verification date"
        )
        assert "http" in note, f"{name}: license_note must cite the terms URL"


def test_wave2_nd_sources_declare_verbatim_shipping():
    # CC BY-NC-ND forbids derivatives: wikivet and the TED ZIMs must ship
    # byte-verbatim, and their license_note must say so.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in WAVE2_ND_SOURCES:
        note = (by_name[name].license_note or "").lower()
        assert "verbatim" in note, name


def test_borden_entry_is_a_pinned_build_input():
    # Content-quality Task 4: the zimit ZIM feeds the per-book Borden
    # lane — it is pinned (never OPDS-tracked) and its license_note
    # records the re-packaging posture.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    source = {s.name: s for s in sources}["borden-military-medicine"]
    assert source.payload == "borden-books"
    assert source.fetch_method == "zim-download"
    assert source.update_policy == "pinned"
    note = source.license_note or ""
    assert "re-packaged from the pinned Kiwix zimit scrape" in note
    # Ruling CQ-R3: attribution is source-level; the note must describe
    # the behavior that actually occurs (per-book build logging).
    assert "source-level" in note
    assert "page title and file count" in note


def test_borden_books_payload_requires_zim_download(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: borden-military-medicine
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/zimit/medcoe.army.mil_en_borden_2026-12c.zim
    languages: [en]
    tiers: [2, 3]
    fetch_method: http
    payload: borden-books
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="borden-books.*zim-download"):
        load_manifest(manifest_path, licenses_path)


def test_wikem_pinned_catalog_entry():
    # Wave 3, Task 5 (ruling W3-R5): Kiwix removed WikEM from its catalog,
    # so the compliant artifact is the 2020-06 Kiwix-built ZIM served via
    # archive.org — pinned (never OPDS-refreshed), edition dated in the
    # title, and shipped WITHOUT scraping wikem.org (ToU requires written
    # consent for automated bulk harvesting).
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    source = by_name["wikem"]
    assert source.license == "cc-by-sa-4.0"
    assert source.update_policy == "pinned"
    assert source.fetch_method == "zim-download"
    assert source.payload == "zim"
    assert source.redistributable is True
    assert source.placeholder is False
    # Staleness is a user-facing safety label: the edition date rides in
    # the title wherever the source appears.
    assert source.title is not None and "2020 edition" in source.title
    note = source.license_note or ""
    # Both CC BY-SA versions (copyright page 4.0 vs Terms of Use 3.0).
    assert "4.0" in note and "3.0" in note
    # The consent clause: no scraping without written consent.
    assert "consent" in note.lower()


def test_repo_manifest_payloads_set_on_every_entry():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    assert all(
        source.payload
        in {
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
        for source in sources
    )
    assert by_name["wikipedia-en-medicine"].payload == "zim"
    assert by_name["dailymed-labels"].payload == "api"
    assert by_name["hesperian-guides"].payload == "pdf"
    assert by_name["nih-medlineplus-topics"].payload == "xml"
    assert by_name["cdc-yellow-book"].payload == "html"
    assert by_name["cdc-field-epi-manual"].payload == "html"
    for name in (
        "openstax-anatomy-physiology",
        "openstax-microbiology",
        "openstax-biology-2e",
        "who-guidelines-en",
        "who-guidelines-es",
        "fda-emergency-reference",
        "cdc-principles-epidemiology",
    ):
        assert by_name[name].payload == "pdf", name


# --- Hub-UX wave, Task 1: content_type (zims.json schema v3) ------------------


def test_content_types_allowlist():
    # The hub's library facets and search grouping (hub-UX Tasks 4-6) key
    # on exactly this vocabulary.
    assert CONTENT_TYPES == {
        "encyclopedia",
        "textbook",
        "guideline",
        "course",
        "talks",
        "reference",
        "formulary",
    }


def test_content_type_defaults_to_reference(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: untyped-source
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.content_type == "reference"


def test_content_type_round_trip(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: typed-source
    content_type: encyclopedia
    license: cc-by-sa-4.0
    url: https://example.com/encyclopedia.zim
    languages: [en]
    tiers: [0]
    fetch_method: zim-download
    redistributable: true
""",
    )
    (source,) = load_manifest(manifest_path, licenses_path)
    assert source.content_type == "encyclopedia"


def test_content_type_rejects_unknown_value(tmp_path):
    manifest_path, licenses_path = write_files(
        tmp_path,
        """\
sources:
  - name: podcast-source
    content_type: podcast
    license: cc-by-sa-4.0
    url: https://example.com/doc.pdf
    languages: [en]
    tiers: [2]
    fetch_method: http
    redistributable: true
""",
    )
    with pytest.raises(ManifestError, match="podcast-source.*must be one of"):
        load_manifest(manifest_path, licenses_path)


def test_repo_manifest_annotates_every_source():
    # Hub-UX wave, Task 1: EVERY manifest entry carries an explicit
    # content_type — the hub's facets never see the bare default by
    # omission.
    data = yaml.safe_load((REPO_ROOT / "manifest.yaml").read_text())
    missing = [
        entry.get("name", "<unnamed>")
        for entry in data["sources"]
        if "content_type" not in entry
    ]
    assert not missing, f"sources without content_type: {missing}"
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    assert all(source.content_type in CONTENT_TYPES for source in sources)


# --- University pack, Task 3: Khan Academy (Español) lane ---------------------

KHAN_ES_CHANNEL_ID = "c1f2b7e6ac9f56a2bb44fa7a48b66dce"


def test_khan_es_entries_present_with_evidence():
    # The four ES topic sources pass the license gate on the shared
    # cc-by-nc-sa-4.0 key, and each license_note carries the ES-specific
    # evidence in the EN khan-* entries' shape: the ES channel id, the
    # 2026-12-06 license census, and the access date.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in (
        "khan-es-biology",
        "khan-es-arithmetic",
        "khan-es-pre-algebra",
        "khan-es-algebra-1",
    ):
        source = by_name[name]
        assert source.license == "cc-by-nc-sa-4.0"
        assert source.languages == ["es"]
        assert source.payload == "api"
        assert source.content_type == "course"
        assert source.redistributable is True
        assert source.placeholder is False
        note = source.license_note or ""
        assert KHAN_ES_CHANNEL_ID in note
        assert "16,055" in note  # CC BY-NC-SA census (kept)
        assert "7,933" in note  # Special Permissions census (dropped)
        assert "CC BY-NC-ND" in note  # no-derivatives census (dropped)
        assert "2026-12-06" in note


# --- University pack, Task 4: pinned Kolibri runtime (payload: tool) ---------


def test_university_kolibri_tool_entry_present_with_evidence():
    # The pinned Kolibri runtime is a tool payload: staged for the
    # appliance, never cataloged, MIT-licensed (Kolibri is open source).
    from compendium.manifest import load_licenses

    licenses = load_licenses(REPO_ROOT / "licenses.yaml")
    assert licenses["mit"]["redistribution"] is True

    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    tool = by_name["university-kolibri"]
    assert tool.payload == "tool"
    assert tool.fetch_method == "http"
    assert tool.license == "mit"
    assert "kolibri-0.19.5.pex" in tool.url
    assert tool.update_policy == "pinned"
    assert tool.placeholder is False
    note = tool.license_note or ""
    assert "MIT" in note
    assert "0.19.5" in note


# --- Content tranche 1, Task 2: WHO emerging-illness batch (EN + ES) --------

TRANCHE1_WHO_SOURCES = {
    "who-managing-epidemics": (["en"], [2, 3, 4]),
    "who-emt-blue-book": (["en"], [1, 2, 3]),
    "who-quality-health-services": (["en"], [3, 4]),
    "who-quality-health-services-es": (["es"], [3, 4]),
    "who-chw-curriculum": (["en"], [1, 2]),
    "who-chw-curriculum-es": (["es"], [1, 2]),
}

# WHO iris (and the WHO EMT extranet) are the only hosts the batch ships
# from; every URL was a live 200 PDF probe on 2026-12-07.
TRANCHE1_WHO_HOSTS = ("iris.who.int", "iris.paho.org", "extranet.who.int")


def test_tranche1_who_sources_present_and_gated():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name, (languages, tiers) in TRANCHE1_WHO_SOURCES.items():
        source = by_name[name]
        assert source.payload == "pdf", name
        assert source.fetch_method == "http", name
        assert source.license == "cc-by-nc-sa-3.0-igo", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.content_type == "guideline", name


def test_tranche1_who_urls_are_live_probed_iris_bitstreams():
    # The batch's URLs must be live-probed bitstreams, not invented paths:
    # https scheme, a known WHO host, and an explicit PDF staging name
    # (iris bitstream /content endpoints carry a #name.pdf fragment).
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in TRANCHE1_WHO_SOURCES:
        for url in by_name[name].urls:
            assert url.startswith("https://"), f"{name}: {url} must be https"
            host = url.split("/", 3)[2]
            assert host in TRANCHE1_WHO_HOSTS, f"{name}: unexpected host {host}"
            assert url.endswith(".pdf") or "#" in url and url.split("#", 1)[
                1
            ].endswith(".pdf"), f"{name}: no .pdf staging name in {url}"


def test_tranche1_who_license_notes_carry_verbatim_evidence():
    # Every license_note records the verbatim CC BY-NC-SA 3.0 IGO evidence,
    # the live-probe date, and the sha256 pins from the 2026-12-07 fetch.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in TRANCHE1_WHO_SOURCES:
        source = by_name[name]
        note = source.license_note or ""
        assert "CC BY-NC-SA 3.0 IGO" in note, name
        assert "2026-12-07" in note, name
        assert "URL verified live 2026-12-07" in note, (
            f"{name}: license_note must record the live verification line"
        )
        assert len(source.sha256 or {}) == len(source.urls), (
            f"{name}: sha256 pins recorded at first live fetch"
        )


# --- Content tranche 1, Task 3: CDC + biosafety batch (EN + ES) --------------

TRANCHE1_CDC_SOURCES = {
    "cdc-emergency-response-guide": (["en"], [1, 2, 3, 4], "reference"),
    "cdc-emergency-response-guide-es": (["es"], [1, 2, 3, 4], "reference"),
    "cdc-bmbl-6e": (["en"], [2, 3, 4], "guideline"),
}
# nih-biosafety-manual was DROPPED at probe time 2026-12-07 (no live
# official PDF; findings recorded in the manifest section header comment
# and the task report) — its absence here is deliberate.


def test_tranche1_cdc_sources_present_and_gated():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name, (languages, tiers, content_type) in TRANCHE1_CDC_SOURCES.items():
        source = by_name[name]
        assert source.payload == "pdf", name
        assert source.fetch_method == "http", name
        assert source.license == "public-domain-us-gov", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.content_type == content_type, name


def test_tranche1_cdc_usgov_entries_carry_wayback_id_fallback():
    # Preservation standing rule (wave-1 pattern): every US-gov entry ships
    # the official URL first and a timestamp-pinned Wayback `id_` URL
    # second (raw-bytes replay, sha256-compatible).
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in TRANCHE1_CDC_SOURCES:
        urls = by_name[name].urls
        assert len(urls) == 2, f"{name}: official URL + one Wayback fallback"
        official, fallback = urls
        assert fallback.startswith("https://web.archive.org/web/"), (
            f"{name}: fallback must be a timestamped Wayback URL"
        )
        assert "id_" in fallback.split("web.archive.org/web/", 1)[1].split("/", 1)[0] or "id_/" in fallback, (
            f"{name}: fallback must be a raw-bytes id_ replay"
        )
        assert official.split("/", 3)[2] != "web.archive.org", (
            f"{name}: first URL must be the official host"
        )
        staged = official.split("#", 1)[1] if "#" in official else official.rsplit("/", 1)[1]
        assert staged.endswith(".pdf"), f"{name}: no .pdf staging name in {official}"


def test_tranche1_cdc_urls_are_live_probed_hosts():
    # All URLs must be live-probed, https, and on a US-gov/Wayback host —
    # never invented paths.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in TRANCHE1_CDC_SOURCES:
        for url in by_name[name].urls:
            assert url.startswith("https://"), f"{name}: {url} must be https"
            host = url.split("/", 3)[2]
            assert host in TRANCHE1_CDC_HOSTS, f"{name}: unexpected host {host}"


TRANCHE1_CDC_HOSTS = (
    "www.cdc.gov",
    "stacks.cdc.gov",
    "web.archive.org",
)


def test_tranche1_cdc_license_notes_carry_verbatim_evidence():
    # Every license_note records the verbatim public-domain evidence, the
    # CDC attribution requirement, the live-probe date, and the sha256 pin
    # from the 2026-12-07 full-byte fetch.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in TRANCHE1_CDC_SOURCES:
        source = by_name[name]
        note = source.license_note or ""
        assert "public domain" in note.lower(), name
        assert "attribution" in note.lower() or "attribute" in note.lower(), name
        assert "2026-12-07" in note, name
        assert "URL verified live 2026-12-07" in note, (
            f"{name}: license_note must record the live verification line"
        )
        pins = source.sha256 or {}
        assert len(pins) >= 1, f"{name}: sha256 pin recorded at full-byte fetch"
        assert all(len(digest) == 64 for digest in pins.values()), (
            f"{name}: sha256 pins must be full 64-hex digests"
        )


# --- Content tranche 1, Task 4: OpenStax ES editions — DROPPED ---------------
# The brief's OpenStax ES pair (openstax-anatomy-physiology-es,
# openstax-biology-2e-es) was DROPPED at probe time 2026-12-07 — no live
# official source exists (probe evidence in the manifest section header
# comment and the task report):
#   1. The host the research file cites (es.openstax.org) does not resolve
#      in public DNS (8.8.8.8 / 1.1.1.1 / 9.9.9.9 all empty) and has ZERO
#      Wayback snapshots — the citation is not reproducible.
#   2. OpenStax's current Spanish catalog (openstax.org/es/, the site's own
#      Wagtail CMS API, locale=es — the data source the SPA renders from)
#      contains exactly 11 books, all math/physics/chemistry/statistics: NO
#      Anatomía y fisiología, NO Biología 2e.
#   3. The full 130-title EN catalog API contains no Spanish-language titles.
#   4. Plausible assets.openstax.org filenames for the ES editions all
#      return S3 AccessDenied (nonexistent), and no Wayback snapshot exists
#      for any ES details page or guessed asset URL.
# The only ES A&P text in the wild is LibreTexts Español's hosted
# "Libro: Anatomía y Fisiología 1e (OpenStax)" — a LibreTexts derivative
# (per-book license audit surface), and the LibreTexts lane is deferred per
# the research file. ES science-textbook coverage stands on who-guidelines-es
# + wikibooks-es + khan-es until another ES-native source is vetted.
# The absence of the two entries below is deliberate.

TRANCHE1_OPENSTAX_ES_DROPPED = {
    "openstax-anatomy-physiology-es",
    "openstax-biology-2e-es",
}


def test_tranche1_openstax_es_drop_recorded():
    # The drop must be RECORDED, not just implied by absence: locate the
    # tranche-1 Task 4 section header in the manifest text and assert the
    # drop record (both dropped names + the DROPPED marker + the evidence
    # summary) is there. Absence alone would pass if the header comment
    # were silently deleted, and would false-positive if a future tranche
    # legitimately ships an ES source under one of these names.
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 1, Task 4")
    section = text[header:]
    for name in TRANCHE1_OPENSTAX_ES_DROPPED:
        assert name in section, f"drop record must name {name}"
    assert "DROPPED" in section, "drop record must carry the DROPPED marker"
    assert "es.openstax.org" in section, "drop record must cite the probe evidence"

    # The EN counterparts stay untouched EN-only.
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    by_name = {source.name: source for source in sources}
    for name in ("openstax-anatomy-physiology", "openstax-biology-2e"):
        source = by_name[name]
        assert source.languages == ["en"], name
        assert source.payload == "pdf", name
        assert source.license == "cc-by-nc-sa-4.0", name
        assert source.sha256, f"{name}: EN pin untouched"

    # Absence of the dropped names as manifest SOURCES. This assertion
    # must be EDITED (not just deleted) if a future tranche legitimately
    # ships an ES source under one of these names — the section-header
    # record above documents why the drop happened.
    for name in TRANCHE1_OPENSTAX_ES_DROPPED:
        assert name not in by_name, f"{name}: dropped entry must stay absent"


# --- Content tranche 2, Task 1: iris/PAHO batch completion (spec rows 1-6) ----
# Live probe 2026-12-10 via the DSpace REST chain (pid/find -> bundles ->
# bitstreams) on iris.who.int / iris.paho.org; every URL below is a bitstream
# UUID resolved that day, full-byte fetched, and sha256-pinned. Every title's
# dc.rights metadata AND fetched-PDF copyright page carry CC BY-NC-SA 3.0 IGO
# (the standing iris discipline; LBM4e was NEW and verified first-hand, both
# sources agreeing).
# ROW 4 (WHO Hospital Safety Index) WAS DROPPED at probe: both PDFs of the
# current edition (guide for evaluators 2e + evaluation forms, WHO/PAHO 2015)
# print "All rights reserved" on their copyright pages and the iris item has
# no dc.rights license metadata — the per-title license gate failed. The drop
# record lives in the manifest's tranche-2 section header comment and is
# asserted below (tranche-1 OpenStax-ES-drop precedent).

TRANCHE2_IRIS_SOURCES = {
    # Row 1: WHO/PAHO IPC-outbreak framework & toolkit (2021) — the title the
    # tranche-1 spec table named but that never shipped (gap closure).
    "who-ipc-outbreak-toolkit": (["en"], [2, 3]),
    "who-ipc-outbreak-toolkit-es": (["es"], [2, 3]),
    # Row 2: PAHO ES administration curation (8 hand-picked ES-native titles).
    "paho-es-admin": (["es"], [2, 4]),
    # Row 3: WHO WASH FIT 2e (2022), EN + ES.
    "who-wash-fit-2e": (["en"], [2, 4]),
    "who-wash-fit-2e-es": (["es"], [2, 4]),
    # Row 5: WHO Quality immunization services: a planning guide (2022), EN+ES.
    "who-quality-immunization-2022": (["en"], [2, 4]),
    "who-quality-immunization-2022-es": (["es"], [2, 4]),
    # Row 6: WHO Laboratory Biosafety Manual, 4th ed (2020), EN + ES — [NEW]
    # title, admitted only after first-hand dc.rights + copyright-page CC.
    "who-laboratory-biosafety-manual-4e": (["en"], [3]),
    "who-laboratory-biosafety-manual-4e-es": (["es"], [3]),
}

# Entries whose probe found a byte-identical Wayback `id_` replay (verified by
# full-byte fetch 2026-12-10, same sha256 as the official bitstream).
TRANCHE2_WAYBACK_PINNED = {
    "who-ipc-outbreak-toolkit": ["20251207234118"],
    "who-wash-fit-2e": ["20251104054642"],
    "who-laboratory-biosafety-manual-4e-es": ["20260925013604"],
    # The PAHO curation pins two of its eight files.
    "paho-es-admin": ["20261013013929", "20261012201351"],
}

TRANCHE2_IRIS_HOSTS = ("iris.who.int", "iris.paho.org", "web.archive.org")


def _tranche2_sources():
    sources = load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    return {source.name: source for source in sources}


def test_tranche2_iris_sources_present_and_gated():
    by_name = _tranche2_sources()
    for name, (languages, tiers) in TRANCHE2_IRIS_SOURCES.items():
        source = by_name[name]
        assert source.payload == "pdf", name
        assert source.fetch_method == "http", name
        assert source.license == "cc-by-nc-sa-3.0-igo", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.content_type == "guideline", name
        assert source.title, f"{name}: tranche-2 entries must carry a display title"


def test_tranche2_ipc_toolkit_gap_closure():
    # Tranche-1 ruling T2-R1: this title was in the tranche-1 spec table but
    # never planned or shipped. Its presence here IS the recorded gap closure
    # (spec row 1); the entry must name the 2021 framework-and-toolkit title.
    by_name = _tranche2_sources()
    source = by_name["who-ipc-outbreak-toolkit"]
    assert source.languages == ["en"]
    note = source.license_note or ""
    assert "Framework and toolkit" in note
    assert "2021" in note
    # The ES edition (spec row 1's per-title ES check) resolved on
    # iris.who.int and ships as its own entry.
    assert by_name["who-ipc-outbreak-toolkit-es"].languages == ["es"]


def test_tranche2_urls_are_live_probed_iris_bitstreams():
    # Every URL is a bitstream UUID resolved live via the DSpace REST chain
    # (or a timestamped Wayback id_ replay of one) — never an invented path.
    by_name = _tranche2_sources()
    for name in TRANCHE2_IRIS_SOURCES:
        for url in by_name[name].urls:
            assert url.startswith("https://"), f"{name}: {url} must be https"
            host = url.split("/", 3)[2]
            assert host in TRANCHE2_IRIS_HOSTS, f"{name}: unexpected host {host}"
            if host == "web.archive.org":
                replay = url.split("web.archive.org/web/", 1)[1].split("/", 1)[0]
                assert "id_" in replay, (
                    f"{name}: Wayback fallback must be a raw-bytes id_ replay"
                )
            else:
                assert "/server/api/core/bitstreams/" in url, (
                    f"{name}: {url} is not a resolved DSpace bitstream"
                )
                staged = url.split("#", 1)[1]
                assert staged.endswith(".pdf"), (
                    f"{name}: no .pdf staging name in {url}"
                )


def test_tranche2_license_notes_carry_verbatim_evidence():
    # Every license_note records the verbatim CC BY-NC-SA 3.0 IGO evidence
    # (dc.rights and/or copyright page), the live-probe date, and per-staged-
    # file sha256 pins from the 2026-12-10 full-byte fetch.
    by_name = _tranche2_sources()
    for name in TRANCHE2_IRIS_SOURCES:
        source = by_name[name]
        note = source.license_note or ""
        assert "CC BY-NC-SA 3.0 IGO" in note, name
        assert "2026-12-10" in note, name
        assert "URL verified live 2026-12-10" in note, (
            f"{name}: license_note must record the live verification line"
        )
        pins = source.sha256 or {}
        official = [
            url
            for url in source.urls
            if url.split("/", 3)[2] != "web.archive.org"
        ]
        assert len(pins) == len(official), (
            f"{name}: one sha256 pin per staged file ({len(official)} official "
            f"URLs, {len(pins)} pins)"
        )
        for url in official:
            staged = url.split("#", 1)[1]
            assert len(pins[staged]) == 64, (
                f"{name}: pin for {staged} must be a full 64-hex digest"
            )


def test_tranche2_wayback_pins_where_byte_identical():
    # Spec: non-US-gov entries get a Wayback `id_` pin WHERE a byte-identical
    # replay exists. Pinned entries carry the id_ URL as an ordered fallback
    # candidate (same #name.pdf fragment as its official predecessor) and say
    # "byte-identical" in the note; unpinned entries must document the absence
    # so a silently missing pin fails here.
    by_name = _tranche2_sources()
    for name in TRANCHE2_IRIS_SOURCES:
        source = by_name[name]
        timestamps = TRANCHE2_WAYBACK_PINNED.get(name, [])
        wayback_urls = [
            url for url in source.urls if url.split("/", 3)[2] == "web.archive.org"
        ]
        assert len(wayback_urls) == len(timestamps), (
            f"{name}: {len(timestamps)} byte-identical replay(s) expected, "
            f"{len(wayback_urls)} pinned"
        )
        for url, ts in zip(wayback_urls, timestamps, strict=True):
            assert f"web.archive.org/web/{ts}id_/" in url, (
                f"{name}: unexpected Wayback timestamp in {url}"
            )
        note = source.license_note or ""
        if timestamps:
            assert "byte-identical" in note, (
                f"{name}: pinned replay must be recorded as byte-identical"
            )
        else:
            assert "no byte-identical Wayback replay exists" in note, (
                f"{name}: unpinned entry must document the CDX probe result"
            )


def test_tranche2_lbm4_first_hand_license_evidence():
    # Row 6 was [NEW]: admitted only because BOTH first-hand sources agree —
    # the iris item's dc.rights metadata and the fetched PDF's copyright page.
    by_name = _tranche2_sources()
    source = by_name["who-laboratory-biosafety-manual-4e"]
    note = source.license_note or ""
    assert "dc.rights" in note
    assert "copyright page" in note
    assert "CC BY-NC-SA 3.0 IGO" in note
    # The EN capture found in the Wayback Machine (20251106193410) is STALE —
    # iris re-served the file after capture, and the replay is NOT byte-
    # identical to the pinned official bytes, so no pin is carried and the
    # note records why.
    assert "not byte-identical" in note
    es_note = by_name["who-laboratory-biosafety-manual-4e-es"].license_note or ""
    assert "byte-identical" in es_note  # ES replay verified identical


def test_tranche2_paho_es_admin_curation():
    # Row 2 (B1): 6-10 hand-picked ES-native iris.paho.org titles across
    # health-services management, immunization-program management, and
    # epidemiological-surveillance field guides.
    by_name = _tranche2_sources()
    source = by_name["paho-es-admin"]
    assert source.languages == ["es"]
    official = [
        url for url in source.urls if url.split("/", 3)[2] == "iris.paho.org"
    ]
    assert 6 <= len(official) <= 10, f"B1 curation size: {len(official)} titles"
    note = source.license_note or ""
    # Verbatim PAHO permissions evidence (spec license gate).
    assert "PAHO's open access applies to: all publications published by PAHO" in note
    # The per-title probe census (title -> bytes + license source) is recorded.
    assert "dc.rights" in note
    assert "copyright page" in note


TRANCHE2_HSI_DROPPED = "who-hospital-safety-index"


def test_tranche2_hospital_safety_index_drop_recorded():
    # Row 4 DROPPED at probe (2026-12-10): the current HSI edition's two PDFs
    # (guide for evaluators 2e + evaluation forms, WHO/PAHO 2015) both print
    # "All rights reserved" and the iris item carries no dc.rights license —
    # the per-title license gate failed, never assumed. The drop must be
    # RECORDED in the manifest section header (tranche-1 OpenStax-ES precedent).
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 1")
    section = text[header:]
    assert TRANCHE2_HSI_DROPPED in section, "drop record must name the entry"
    assert "DROPPED" in section, "drop record must carry the DROPPED marker"
    assert "All rights reserved" in section, "drop record must cite the evidence"
    by_name = _tranche2_sources()
    assert TRANCHE2_HSI_DROPPED not in by_name, (
        "dropped entry must stay absent from the manifest sources"
    )


# --- Content tranche 2, Task 2: FEMA per-file completion (spec rows 7-10) ----
# Live probe 2026-12-10 via the courseMaterials.aspx?code=<CODE> traversal on
# training.fema.gov. SPEC ROWS 7-9 RESOLVE EMPTY: IS-800.d's course-files
# folder lists no files (its overview carries a "temporarily unavailable"
# banner; delivery is FEMA-SID-sign-in-gated), IS-3 is RETIRED (its overview
# 302-redirects to cdp.dhs.gov), and IS-360 lists no course-files (content
# delivered via emilms sign-in). All three are DROPPED with records in the
# manifest's tranche-2 Task-2 section header — never forced, per the tranche-1
# IS-230.e/241.b/288/362 drop precedent. ROW 10 (PDS): the current-edition PDS
# course pages probed (IS-120.c, IS-230.e, IS-235.c, IS-240.c, IS-242.c,
# IS-244.b, IS-288.a, IS-393.b) all list nothing except IS-288.a, whose single
# course-materials PDF is admitted through the per-file pdf lane tranche-1
# could not use. EXTRAS (<=4, per the plan's catalog allowance): IS-703.b and
# IS-75 (complete/all-files zips -> payload fema-is), IS-505 (student-manual
# PDF -> payload pdf), IS-909 (official EN+ES PDF set -> payload pdf; the L0
# community-preparedness layer with a real Español edition on the page).
# Zombie folders of retired codes (is-279, is-809, is-810, is-813, legacy
# is-288) were excluded: their overview pages say "Course cannot be found.
# This course may be retired."

TRANCHE2_FEMA_PDF_SOURCES = {
    # Row 10 (PDS): the one current-edition PDS course whose materials page
    # still lists a download — a single course-materials PDF (tranche-1
    # dropped IS-288 only because it was not a complete-course zip).
    "fema-is-288a-en": (["en"], [1, 2, 3, 4]),
    # Extras:
    "fema-is-505-en": (["en"], [1, 2, 4]),
    "fema-is-909-en": (["en"], [0, 1, 2]),
    "fema-is-909-es": (["es"], [0, 1, 2]),
}

# Extras whose live pages list a complete-course-style zip -> fema-is lane
# (asserted here; the lane-level staging tests live in tests/test_fema.py).
TRANCHE2_FEMA_ZIP_SOURCES = {
    "fema-is-703b-en": (["en"], [1, 2, 3, 4]),
    "fema-is-75-en": (["en"], [2, 3, 4]),
}


def test_tranche2_fema_sources_present_and_gated():
    by_name = _tranche2_sources()
    for name, (languages, tiers) in {
        **TRANCHE2_FEMA_PDF_SOURCES,
        **TRANCHE2_FEMA_ZIP_SOURCES,
    }.items():
        source = by_name[name]
        assert source.fetch_method == "http", name
        assert source.license == "public-domain-us-gov", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        assert source.content_type == "course", name
        assert source.title, f"{name}: tranche-2 entries must carry a display title"
        if name in TRANCHE2_FEMA_PDF_SOURCES:
            assert source.payload == "pdf", name
        else:
            assert source.payload == "fema-is", name


def test_tranche2_fema_urls_are_probe_recorded_course_files_hrefs():
    # Never-invent discipline: every URL is an href seen on the course's
    # live materials page (courseMaterials.aspx?code=<CODE>), under the
    # _course-files tree; pdf-lane entries stage under #name.pdf fragments.
    by_name = _tranche2_sources()
    prefix = "https://training.fema.gov/programs/independent-study/_course-files/"
    for name in TRANCHE2_FEMA_PDF_SOURCES:
        assert by_name[name].urls, f"{name}: pdf entries carry explicit url lists"
        for url in by_name[name].urls:
            assert url.startswith(prefix), f"{name}: {url} is not a probe-recorded href"
            staged = url.split("#", 1)[1]
            assert staged.endswith(".pdf"), f"{name}: no .pdf staging name in {url}"
    for name in TRANCHE2_FEMA_ZIP_SOURCES:
        url = by_name[name].url
        assert url.startswith(prefix), f"{name}: {url} is not a probe-recorded href"
        assert url.endswith(".zip"), f"{name}: {url} is not a course zip"


def test_tranche2_fema_license_notes_carry_verbatim_evidence():
    # Same gate as the tranche-1 FEMA lane: per-entry EMI §105 quote, NDEMU
    # attribution, the "unless otherwise indicated" third-party caveat, the
    # per-course third-party front-matter check result, the materials-page
    # provenance, the live-verification line, and sha256 pins from the
    # 2026-12-10 full-byte fetch (pdf lane: one pin per staged file).
    by_name = _tranche2_sources()
    for name in {**TRANCHE2_FEMA_PDF_SOURCES, **TRANCHE2_FEMA_ZIP_SOURCES}:
        note = by_name[name].license_note or ""
        assert "17 USC" in note and "105" in note, name
        assert "public domain" in note, name
        assert "unless otherwise indicated" in note.lower(), name
        assert "NDEMU" in note, name
        assert "courseMaterials.aspx?code=" in note, name
        assert "front matter" in note.lower(), name
        assert "2026-12-10" in note, name
        assert "no byte-identical Wayback replay exists" in note, (
            f"{name}: the 2026-12-10 CDX/availability probe found zero captures "
            "of _course-files URLs; the entry must document the absent pin"
        )
    for name in TRANCHE2_FEMA_PDF_SOURCES:
        pins = by_name[name].sha256 or {}
        assert len(pins) == len(by_name[name].urls), (
            f"{name}: one sha256 pin per staged file"
        )
        for staged, digest in pins.items():
            assert staged.endswith(".pdf"), name
            assert len(digest) == 64, f"{name}: pin for {staged} must be 64-hex"


def test_tranche2_fema_es_disposition_explicit():
    # ES disposition is never silent: EN-only entries record that the live
    # materials page carried no Español section; IS-909's official SPANISH
    # files ship as their own -es entry (fetched HTTP 200, never a 404'd ES
    # href left as EN-only).
    by_name = _tranche2_sources()
    for name in TRANCHE2_FEMA_PDF_SOURCES:
        source = by_name[name]
        assert name.endswith(f"-{source.languages[0]}"), name
        note = source.license_note or ""
        if name.endswith("-es"):
            assert "SPANISH" in note, f"{name}: ES entry must name the SPANISH files"
        else:
            # EN-only entries record the absent Español section; IS-909's EN
            # entry instead names its shipped -es companion (an explicit ES
            # disposition either way — never silent).
            assert "no ES edition" in note or "-es" in note, (
                f"{name}: EN entry must record the Español-section check"
            )
    for name in TRANCHE2_FEMA_ZIP_SOURCES:
        note = by_name[name].license_note or ""
        assert "no ES edition" in note, (
            f"{name}: EN-only entry must record the Español-section check"
        )


def test_tranche2_fema_no_wayback_pins_documented_absence():
    # US-gov preservation rule: a Wayback id_ pin ships only where a
    # byte-identical replay exists. The 2026-12-10 CDX + availability probe
    # found ZERO captures of any _course-files URL, so these entries carry no
    # web.archive.org URL and document the absent replay in the note
    # (asserted verbatim above).
    by_name = _tranche2_sources()
    for name in TRANCHE2_FEMA_PDF_SOURCES:
        assert not [
            url for url in by_name[name].urls if "web.archive.org" in url
        ], name


TRANCHE2_FEMA_DROPPED = ("IS-800.d", "IS-3", "IS-360")


def test_tranche2_fema_spec_row_drops_recorded():
    # Rows 7-9 DROPPED at probe 2026-12-10 (never forced): the records live
    # in the manifest's tranche-2 Task-2 section header, asserted here per
    # the tranche-1 IS-230.e/241.b/288/362 precedent.
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 2")
    section = text[header:]
    for code in TRANCHE2_FEMA_DROPPED:
        assert code in section, f"drop record must name {code}"
    assert "DROPPED" in section, "drop record must carry the DROPPED marker"
    lowered = section.lower()
    assert "temporarily unavailable" in lowered, "IS-800.d drop must cite the evidence"
    assert "cdp.dhs.gov" in section, "IS-3 drop must cite the retirement redirect"
    assert "emilms" in section, "IS-360 drop must cite the sign-in-only delivery"
    by_name = _tranche2_sources()
    for name in by_name:
        assert not any(code.lower() in name for code in ("800d", "is-3-", "360")), (
            f"dropped course leaked into the manifest as {name}"
        )


def test_tranche2_fema_pds_row_admits_only_288a():
    # Spec row 10 (PDS series): of the current-edition PDS courses probed,
    # only IS-288.a lists a download; the admission must be exactly that
    # course's materials PDF (title names the course).
    by_name = _tranche2_sources()
    source = by_name["fema-is-288a-en"]
    assert "Voluntary Organizations" in source.title
    note = source.license_note or ""
    assert "IS-288.a" in note and "PDS" in note, (
        "the PDS-row admission must record its series provenance"
    )


def test_tranche2_fema_extra_courses_capped_at_four():
    # The plan caps extras at <=4 high-value codes from the materials
    # catalog. Admitted extras: IS-703.b, IS-75, IS-505, IS-909 (EN+ES).
    # IS-274 and IS-995 (single training-aid PDFs) were probed and passed
    # over as low value; retired-code zombie folders (is-279, is-809/810/813)
    # must not appear.
    by_name = _tranche2_sources()
    extras = {
        "fema-is-703b-en": "Resource Management",
        "fema-is-75-en": "Military Resources",
        "fema-is-505-en": "Religious Literacy",
        "fema-is-909-en": "Community Preparedness",
    }
    for name, title_part in extras.items():
        assert title_part in by_name[name].title, name
    assert len(extras) <= 4, "plan cap: at most four extra codes"
    for zombie in ("fema-is-279", "fema-is-809", "fema-is-810", "fema-is-813"):
        assert zombie not in by_name, f"zombie folder of a retired course admitted: {zombie}"


# --- Content tranche 2, Task 3: NIH Biosafety Monograph (spec row 12) -------
# Owner gate Q1: NO veto on record in the ledger as of 2026-12-10, so this
# task proceeded under the spec's recorded default (ruling T2-R2):
# include-if-license-clean. Live probe 2026-12-10 found the official host
# ALIVE AGAIN (the tranche-1 "ors.od.nih.gov is dead" finding was stale — the
# NIH Division of Safety's SharePoint now serves the official path, Last-
# Modified 2026-09-28): https://ors.od.nih.gov/sr/ds/Documents/biosafety-
# monograph.pdf -> HTTP 200, application/pdf, 94210958 bytes — exactly the
# size recorded from the 2026-12-07 fetch. The file was full-byte fetched
# from the official URL, %PDF-magic checked, sha256-pinned. Front matter +
# FULL-DOCUMENT third-party check (text extraction of every page 2026-12-10):
# the monograph is an NIH Office of Research Services / Division of
# Occupational Health and Safety work ("Safety by Design: 2015 Biosafety
# Monograph", cover + title page), with three inline third-party credits,
# each recorded verbatim in the entry's license_note: one short reprinted
# symposium excerpt explicitly marked "Permission granted to reprint a
# portion of:" an ABSA anthology chapter (pp. 89-90), one facility figure
# credited "Courtesy of Welter and Clinton, 2011" (p. 172), and two
# bibliographic citations carrying their publishers' copyright lines
# (Appendix B; citations, not reproduced content). Aggregate third-party
# material is ~2 pages + 1 figure of a 219-page federal work — documented
# per the spec's "any hit is documented in the license_note" option, the
# same "unless otherwise indicated" posture as the tranche-1/tranche-2 FEMA
# entries. ADMITTED.
# Preservation standing rule (US-gov): official URL + Wayback id_ pin +
# sha256. The 2026-12-10 Wayback probe (CDX exact-URL + availability API +
# direct id_ redirect, across http/https and bare/www host variants of the
# official path) found ZERO captures of the file, so — per the tranche-2
# Task-2 documented-absence discipline — no id_ pin is carried and the
# entry documents the absent replay.

TRANCHE2_NIH_SOURCE = "nih-biosafety-monograph-2015"
TRANCHE2_NIH_EXPECTED_BYTES = 94_210_958


def test_tranche2_nih_monograph_present_and_gated():
    by_name = _tranche2_sources()
    source = by_name[TRANCHE2_NIH_SOURCE]
    assert source.payload == "pdf"
    assert source.fetch_method == "http"
    assert source.license == "public-domain-us-gov"
    assert source.languages == ["en"]
    assert source.tiers == [3]
    assert source.redistributable is True
    assert source.placeholder is False
    assert source.content_type == "guideline"
    assert "Safety by Design" in source.title


def test_tranche2_nih_monograph_official_url_live_probed():
    # The ors.od.nih.gov host was recorded DEAD at tranche-1 probe
    # (2026-12-07) — the serving source had to be re-resolved live. The
    # 2026-12-10 probe found the official SharePoint serving the official
    # path again; every URL must be that official origin (never invented),
    # and any Wayback fallback must be a raw-bytes id_ replay.
    by_name = _tranche2_sources()
    source = by_name[TRANCHE2_NIH_SOURCE]
    assert source.urls, "entry must carry explicit url lists"
    for url in source.urls:
        assert url.startswith("https://"), url
        host = url.split("/", 3)[2]
        assert host in ("ors.od.nih.gov", "web.archive.org"), (
            f"{url}: not the official origin or a Wayback replay"
        )
        staged = url.split("#", 1)[1]
        assert staged.endswith(".pdf"), f"no .pdf staging name in {url}"
        if host == "web.archive.org":
            replay = url.split("web.archive.org/web/", 1)[1].split("/", 1)[0]
            assert "id_" in replay, "Wayback fallback must be a raw-bytes id_ replay"


def test_tranche2_nih_monograph_license_note_carry_usgov105_evidence():
    # Same US-gov gate as the other public-domain-us-gov entries: the §105
    # evidence (usa.gov government-copyright page), the live-verification
    # line, and the front-matter third-party check result with its census.
    by_name = _tranche2_sources()
    note = by_name[TRANCHE2_NIH_SOURCE].license_note or ""
    assert "17 U.S.C. 105" in note
    assert "usa.gov/government-copyright" in note
    assert "public domain" in note
    assert "URL verified live 2026-12-10" in note
    assert "front matter" in note.lower()
    # The third-party census is recorded verbatim, not waved at: the ABSA
    # reprint permission credit, the Welter and Clinton figure credit, and
    # the two Appendix B bibliographic citations.
    assert "Permission granted to reprint" in note
    assert "Anthology of Biosafety" in note
    assert "Courtesy of Welter and Clinton" in note
    assert "Cold Spring Harbor" in note
    assert "ASM Press" in note


def test_tranche2_nih_monograph_byte_count_near_94mb():
    # The spec/ledger record 94,210,958 bytes (live-fetched 2026-12-07); the
    # 2026-12-10 official fetch reproduced that count exactly. The note must
    # record the byte count within ±5% of the recorded figure (tolerance for
    # a genuinely re-served file).
    by_name = _tranche2_sources()
    note = by_name[TRANCHE2_NIH_SOURCE].license_note or ""
    import re

    counts = [int(m) for m in re.findall(r"\b(\d{7,9})\b", note) if 80_000_000 <= int(m) <= 110_000_000]
    assert counts, "license_note must record the verified byte count (~94 MB)"
    for count in counts:
        assert abs(count - TRANCHE2_NIH_EXPECTED_BYTES) / TRANCHE2_NIH_EXPECTED_BYTES <= 0.05, (
            f"recorded byte count {count} outside ±5% tolerance of {TRANCHE2_NIH_EXPECTED_BYTES}"
        )


def test_tranche2_nih_monograph_sha256_pin():
    by_name = _tranche2_sources()
    source = by_name[TRANCHE2_NIH_SOURCE]
    pins = source.sha256 or {}
    assert len(pins) == 1, "one staged file, one pin"
    (staged, digest), = pins.items()
    assert staged == "nih-biosafety-monograph-2015.pdf"
    assert len(digest) == 64


def test_tranche2_nih_monograph_wayback_absence_documented():
    # US-gov preservation rule: a Wayback id_ pin ships only where a
    # byte-identical replay exists. The 2026-12-10 probe found ZERO captures
    # of the official path (CDX + availability API + direct id_ redirect,
    # http/https x bare/www variants), so no web.archive.org URL is pinned
    # and the note must document the absent replay (Task-2 discipline —
    # a silently missing pin must fail here).
    by_name = _tranche2_sources()
    source = by_name[TRANCHE2_NIH_SOURCE]
    assert not [url for url in source.urls if "web.archive.org" in url]
    note = source.license_note or ""
    assert "no byte-identical Wayback replay exists" in note


def test_tranche2_nih_monograph_resolves_parked_owner_question():
    # Q1/T2-R2 ruling recorded: the tranche-1 manifest header parked the
    # Monograph as "flagged to the owner ... not silently swapped in"; the
    # tranche-2 spec set the default include-if-license-clean, no owner veto
    # exists in the ledger, and the admission must name that disposition.
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 3")
    section = text[header:]
    assert "include-if-license-clean" in section, (
        "the section header must record the Q1 default ruling the entry ships under"
    )
    assert "Q1" in section
    by_name = _tranche2_sources()
    note = by_name[TRANCHE2_NIH_SOURCE].license_note or ""
    assert "include-if-license-clean" in note or "Q1" in note or "owner" in note.lower()


# --- Content tranche 2, Task 4: Ready.gov/listo.gov L0 civil-defense layer ---
# Live probe 2026-12-10. www.ready.gov / www.fema.gov / listo.gov are
# Akamai-fronted and hard-block this network's egress (HTTP 403 edge denial,
# all UA variants), so the probe ran the tranche-1 CDC discipline inverted:
# official item pages were read as same-week Wayback captures (2026-10 through
# 2026-12), every PDF href was then full-byte fetched as a timestamp-pinned
# `id_` raw-bytes replay (the archived original response body, %PDF-magic
# verified, sha256-pinned), and each entry carries the official URL FIRST plus
# the Wayback pin SECOND (pipeline tries the official host, falls back to the
# pin). listo.gov itself 301/302-redirects to www.ready.gov/es (capture
# 20261204214507), so the ES counterpart lane is ready.gov/es item pages.
# ES verification was content-level, not filename-level: two files linked FROM
# ES pages (2020-03 ready_emergency-supply-kit-checklist.pdf, 2021-01
# ready_financial-emergency_info-sheet.pdf) extracted as ENGLISH and were
# REPLACED by the genuine _spanish files (OpenStax-ES lesson); every shipped
# ES file's Spanish content was verified by pdftotext 2026-12-10.
# DROPS, all recorded in the manifest's Task-4 section header: five EN hazard
# sheets (thunderstorm, landslide, cyberattack, avalanche, novel-pandemic) and
# their three fetched 2021-08 ES counterparts dropped for the B3 ~20 MB cap;
# the EN 12-ways postcard dropped for the same cap (its ES counterpart ships);
# the pet-owners fact sheet pair probed but budget-passed; the 2020-11 ES
# family-communication-plan dropped (superseded by the 2025-06 fillable ES
# form). Flood ES counterpart does not exist upstream (es/inundaciones links
# only a flood-insurance doc) -> flood sheet is EN-only, recorded.

TRANCHE2_READY_SOURCES = {
    # L0 household core, EN + ES (spec row 11: chw L0-L1 layer).
    "ready-gov-household-en": (["en"], [0, 1, 2]),
    "ready-gov-household-es": (["es"], [0, 1, 2]),
    # Hazard-specific information sheets, EN + ES.
    "ready-gov-hazards-en": (["en"], [0, 1, 2]),
    "ready-gov-hazards-es": (["es"], [0, 1, 2]),
    # The ledger-flagged fema.gov framework item: the NRF document the
    # task-2 IS-800.d drop banner points at (fourth edition).
    "fema-nrf": (["en"], [3, 4]),
}

TRANCHE2_READY_HOSTS = ("www.ready.gov", "www.fema.gov", "web.archive.org")

# Staged-file counts per entry (probe 2026-12-10) and the B3 budget total.
TRANCHE2_READY_FILE_COUNTS = {
    "ready-gov-household-en": 4,
    "ready-gov-household-es": 4,
    "ready-gov-hazards-en": 10,
    "ready-gov-hazards-es": 9,
    "fema-nrf": 1,
}
TRANCHE2_READY_TOTAL_BYTES = 19_220_845


def test_tranche2_ready_sources_present_and_gated():
    by_name = _tranche2_sources()
    for name, (languages, tiers) in TRANCHE2_READY_SOURCES.items():
        source = by_name[name]
        assert source.payload == "pdf", name
        assert source.fetch_method == "http", name
        assert source.license == "public-domain-us-gov", name
        assert source.languages == languages, name
        assert source.tiers == tiers, name
        assert source.redistributable is True, name
        assert source.placeholder is False, name
        expected_type = "reference" if name == "fema-nrf" else "guideline"
        assert source.content_type == expected_type, name
        assert source.title, f"{name}: tranche-2 entries must carry a display title"


def test_tranche2_ready_urls_are_probe_recorded_with_id_replays():
    # Never-invent discipline under the Akamai block: every official URL is an
    # href read on an archived official item page 2026-12-10 (capture
    # timestamps in the license notes), and every file carries its
    # timestamp-pinned `id_` raw-bytes replay second (tranche-1 CDC fallback
    # pattern), full-byte fetched and sha256-pinned that day.
    by_name = _tranche2_sources()
    for name in TRANCHE2_READY_SOURCES:
        source = by_name[name]
        urls = source.urls
        assert len(urls) == 2 * TRANCHE2_READY_FILE_COUNTS[name], (
            f"{name}: official URL + id_ replay per staged file"
        )
        staged = [url.split("#", 1)[1] for url in urls]
        assert len(set(staged)) == TRANCHE2_READY_FILE_COUNTS[name], (
            f"{name}: exactly one official+replay pair per staged file"
        )
        for official, replay in zip(urls[::2], urls[1::2]):
            assert official.split("/", 3)[2] in TRANCHE2_READY_HOSTS[:2], (
                f"{name}: {official} is not an official ready.gov/fema.gov URL"
            )
            assert official.split("#", 1)[1].endswith(".pdf"), name
            assert replay.startswith("https://web.archive.org/web/"), (
                f"{name}: {replay} is not a Wayback replay"
            )
            marker = replay.split("web.archive.org/web/", 1)[1].split("/", 1)[0]
            assert "id_" in marker, f"{name}: {replay} must be a raw-bytes id_ replay"
            replay_origin = replay.split("id_/", 1)[1].split("#", 1)[0]
            assert replay_origin == official.split("#", 1)[0], (
                f"{name}: replay must reproduce the official URL {official}"
            )
        pins = source.sha256 or {}
        assert len(pins) == TRANCHE2_READY_FILE_COUNTS[name], (
            f"{name}: one sha256 pin per staged file"
        )
        for staged_name, digest in pins.items():
            assert staged_name.endswith(".pdf"), name
            assert len(digest) == 64, f"{name}: pin for {staged_name} must be 64-hex"


def test_tranche2_ready_license_notes_carry_verbatim_evidence():
    # Same gate as every US-gov lane: verbatim public-domain evidence
    # (usa.gov government-copyright page, fetched live 2026-12-10), the
    # usa.gov third-party caveat, the per-file front-matter third-party
    # check result, the probe date, per-file bytes, and the id_ replay pins.
    by_name = _tranche2_sources()
    for name in TRANCHE2_READY_SOURCES:
        note = by_name[name].license_note or ""
        assert "17 U.S.C. 105" in note and "public domain" in note, name
        assert "usa.gov/government-copyright" in note, name
        assert (
            "Government work is something created by a U.S. government "
            "officer or employee" in note
        ), f"{name}: verbatim usa.gov quote required"
        assert "protected intellectual property used with the right holder's permission" in note, (
            f"{name}: usa.gov third-party caveat required"
        )
        lowered = note.lower()
        assert "full text extraction" in lowered and "no third-party credit lines" in lowered, (
            f"{name}: per-file third-party check result required"
        )
        assert "2026-12-10" in note, name
        assert " bytes" in note, f"{name}: per-file byte counts required"


def test_tranche2_ready_es_disposition_explicit():
    # ES disposition is never silent, and this lane verifies ES by CONTENT
    # (pdftotext), not filename. ES entries record the Spanish-content check;
    # EN entries record, per missing counterpart, either the shipped -es
    # companion or the upstream-absence/flood-only finding.
    by_name = _tranche2_sources()
    for name in TRANCHE2_READY_SOURCES:
        source = by_name[name]
        assert name.endswith(f"-{source.languages[0]}") or name == "fema-nrf", name
        note = source.license_note or ""
        if name.endswith("-es"):
            assert "Spanish content verified" in note, (
                f"{name}: ES entry must carry the pdftotext content verification"
            )
    en_household = by_name["ready-gov-household-en"].license_note or ""
    assert "ES counterparts ship as ready-gov-household-es" in en_household
    en_hazards = by_name["ready-gov-hazards-en"].license_note or ""
    assert "ES counterparts ship as ready-gov-hazards-es" in en_hazards
    assert "no ES counterpart exists upstream (flood)" in en_hazards, (
        "flood's EN-only status must be recorded upstream-absence, not silence"
    )
    nrf_note = by_name["fema-nrf"].license_note or ""
    assert "no ES edition" in nrf_note, "NRF's EN-only status must be recorded"


def test_tranche2_ready_wayback_replays_are_same_week_captures():
    # The Akamai block made same-week archived item pages the probe source;
    # the pins must be 2025-2026 captures (no stale replays), and each
    # license note names the item page the href was read on.
    by_name = _tranche2_sources()
    for name in TRANCHE2_READY_SOURCES:
        note = by_name[name].license_note or ""
        assert "ready.gov/" in note or "fema.gov/" in note or "cap 2026" in note, (
            f"{name}: license_note must name the official item page(s)"
        )
        for replay in [u for u in by_name[name].urls if "web.archive.org" in u]:
            ts = replay.split("web.archive.org/web/", 1)[1].split("id_", 1)[0]
            year = int(ts[:4])
            assert 2025 <= year <= 2026, f"{name}: stale replay {replay}"


def test_tranche2_ready_budget_within_b3_cap():
    by_name = _tranche2_sources()
    total = 0
    for name, count in TRANCHE2_READY_FILE_COUNTS.items():
        urls = by_name[name].urls
        assert len({u.split('#', 1)[1] for u in urls}) == count, name
        total += count
    assert total == 28, "28 staged files across the 5 entries"
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 4")
    section = text[header:]
    assert "19,220,845 bytes" in section, "probe-total must be recorded in the header"
    assert "B3" in section and "20 MB" in section, "the B3 cap ruling must be recorded"
    assert TRANCHE2_READY_TOTAL_BYTES <= 20_000_000


def test_tranche2_nrf_framework_entry_resolves_is800d_pointer():
    # Ledger-flagged L0/framework candidate, admitted: the NRF document is
    # the fema.gov framework item the task-2 IS-800.d drop banner points at
    # (live IS-800.d overview on training.fema.gov fetched 2026-12-10 ->
    # frameworks/response page -> NRF fourth-edition PDF href).
    by_name = _tranche2_sources()
    source = by_name["fema-nrf"]
    assert "National Response Framework" in source.title
    assert "Fourth" in source.title
    note = source.license_note or ""
    assert "frameworks/response" in note, "provenance: the FEMA frameworks page"
    assert "IS-800.d" in note, "the entry must record the task-2 drop pointer it resolves"
    assert "2026-12-10" in note


TRANCHE2_READY_DROPPED = (
    "thunderstorm",
    "landslide",
    "cyberattack",
    "avalanche",
    "novel-pandemic",
)


def test_tranche2_ready_drops_recorded():
    # Budget/upstream drops are recorded in the Task-4 section header, per
    # the tranche-1 OpenStax-ES precedent, and no dropped file leaked in.
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 4")
    section = text[header:]
    for topic in TRANCHE2_READY_DROPPED:
        assert topic in section, f"drop record must name {topic}"
    assert "dropped for the B3" in section, "drop records must cite the budget ruling"
    assert "listo.gov" in section and "ready.gov/es" in section, (
        "the listo.gov -> ready.gov/es redirect must be recorded"
    )
    assert "ready_emergency-supply-kit-checklist.pdf" in section and "ENGLISH" in section, (
        "the 2020-03 ES-page/EN-content disproof must be recorded"
    )
    assert "ready_financial-emergency_info-sheet.pdf" in section, (
        "the 2021-01 ES-page/EN-content disproof must be recorded"
    )
    assert "flood-insurance" in section, "flood ES-absence record must cite the probed ES page"
    by_name = _tranche2_sources()
    all_urls = " ".join(u for name in TRANCHE2_READY_SOURCES for u in by_name[name].urls)
    for topic in TRANCHE2_READY_DROPPED:
        assert topic not in all_urls, f"dropped sheet leaked into a URL: {topic}"


# --- Content tranche 2, Task 5: LibreTexts Español audited lane (rows 13-14) ---
# Live probe 2026-12-10/11. The lane (src/compendium/libretexts.py, payload
# libretexts-book) shipped with its full fixture matrix; the first probed
# book — Microbiología (Sin límites) (spec row 13) — FAILED its per-page
# license audit and was REJECTED (ruling T2-R3): two exported content pages
# (15.3A, 15.3B) declare "not declared" licenses, three exported structural
# pages (Licensing, Index, Glossary) carry no license statement, and the
# export's own Detailed Licensing section says the resource's licensing
# information "is not available at this time". Per the HSI/task-1 drop
# discipline the rejection is recorded in the manifest section header and
# pinned here — NO libretexts-book entry may exist (it would fail every
# pipeline run, breaking the task-8 rebuild), and row 14 does not proceed
# (B2 gates further titles on the first audit passing).

TRANCHE2_LIBRETEXTS_BOOK = "libretexts-microbiologia-es"


def test_tranche2_libretexts_book_rejected_no_manifest_entry():
    by_name = _tranche2_sources()
    assert TRANCHE2_LIBRETEXTS_BOOK not in by_name, (
        "the rejected book must NOT be a manifest entry: it would fail the "
        "pipeline's audit on every run (the rejection belongs in the "
        "section header + ledger, the HSI drop discipline)"
    )
    assert not [
        name for name in by_name if name.startswith("libretexts-")
    ], "no LibreTexts source may ship while its audit is unpassed"


def test_tranche2_libretexts_rejection_recorded_in_section_header():
    text = (REPO_ROOT / "manifest.yaml").read_text()
    header = text.index("Content tranche 2, Task 5")
    section = text[header:]
    # The live probe record: export mechanism, byte count + sha256 pin,
    # the census, and the named offending pages.
    assert "downloads.libretexts.org" in section
    assert "espanol-59862" in section
    assert "49,064,204" in section
    assert "234928c4d56a706bb5f4705d19cf347be91b0569756e08d70e20ae1a77559cd2" in section
    assert "782" in section, "the audited page-set size must be recorded"
    assert "767" in section, "the CC BY-SA 4.0 census count must be recorded"
    assert "not declared" in section
    assert "15.3A" in section and "15.3B" in section
    assert "not available at this time" in section, (
        "the export's own Detailed Licensing disclaimer must be quoted"
    )
    # The verdict and its consequences.
    assert "REJECTED" in section
    assert "T2-R3" in section
    assert "B2" in section, "row-14 gating must be recorded"
    assert "no byte-identical Wayback replay" in section


def test_tranche2_libretexts_no_new_license_keys():
    # Only CC BY-SA 4.0 was found on the audited pages; licenses.yaml must
    # not have gained keys for licenses that never survived a census.
    licenses = load_licenses(REPO_ROOT / "licenses.yaml")
    assert "cc-by-sa-4.0" in licenses
    for key in licenses:
        assert not key.startswith("libretexts-"), (
            f"spurious lane-scoped license key {key!r}: licenses.yaml keys "
            "are licenses, not lanes"
        )
