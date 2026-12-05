import pytest

from compendium.manifest import ManifestError, load_manifest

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
