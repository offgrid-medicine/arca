"""Offline tests for the end-to-end pipeline orchestrator (Task 9).

The orchestrator is exercised with ``--skip-fetch`` (no network: an offline
transport fails every request) against pre-seeded caches under the content
dir, so the whole manifest → EML parse → ES merge → DailyMed → db build →
bundle-manifest flow runs hermetically on the Task 3/4 fixtures.
"""

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from compendium.eml import parse_eeml
from compendium.pipeline import INN_TO_USAN, main

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
LICENSES = REPO_ROOT / "licenses.yaml"

MANIFEST = """\
sources:
  - name: who-eml-en
    license: who-free-use
    url: https://www.who.int/publications/i/item/WHO-MHP-HPS-EML-2023.02
    languages: [en]
    tiers: [3]
    fetch_method: http
    expected_sha256: null
    redistributable: true

  - name: wikidata-inn-es
    license: cc0-1.0
    url: https://query.wikidata.org/sparql
    languages: [es]
    tiers: [3]
    fetch_method: http
    expected_sha256: null
    redistributable: true

  - name: dailymed-labels
    license: public-domain-us-gov
    url: https://dailymed.nlm.nih.gov/dailymed/services/v2/
    languages: [en]
    tiers: [3]
    fetch_method: http
    expected_sha256: null
    redistributable: true

  - name: wikipedia-en-medicine
    content_type: encyclopedia
    license: cc-by-sa-4.0
    url: https://download.kiwix.org/zim/wikipedia/wikipedia_en_medicine_maxi_2026-10.zim
    languages: [en]
    tiers: [0, 1, 2, 3, 4]
    fetch_method: zim-download
    expected_sha256: null
    redistributable: true

  - name: hesperian-guides
    license: hesperian-free-distribution
    url: https://hesperian.org/free-downloads/
    languages: [en, es]
    tiers: [1, 2]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    placeholder: true
"""

ES_CACHE = {
    "amoxicillin + clavulanic acid": "amoxicilina + ácido clavulánico",
    "paracetamol (acetaminophen)": "paracetamol",
}

ACETAMINOPHEN_LABEL = {
    "drug_name": "acetaminophen",
    "setid": "fake-setid",
    "sections": {"indications_and_usage": "Relief of pain and fever."},
    "source_url": "https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/fake-setid.xml",
}

ZIM_NAME = "wikipedia_en_medicine_maxi_2026-10.zim"
ZIM_BYTES = b"fake zim payload for hashing"
ZIM_SHA256 = hashlib.sha256(ZIM_BYTES).hexdigest()

MEDIA_SLUG = "ocw-test-course"
MEDIA_MP4 = b"\x00\x00\x00\x18ftypmp42 pipeline media digest fixture"
MEDIA_SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHello.\n"
MEDIA_PINS = {
    "MITX_000F20_lec01_300k.mp4": hashlib.sha256(MEDIA_MP4).hexdigest(),
    "MITX_000F20_lec01_300k.srt": hashlib.sha256(MEDIA_SRT).hexdigest(),
}

MEDIA_SOURCE = f"""\
  - name: {MEDIA_SLUG}-videos
    payload: video
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://archive.org/details/MITX.000F20
    languages: [en]
    tiers: [2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    sha256:
      MITX_000F20_lec01_300k.mp4: "{MEDIA_PINS["MITX_000F20_lec01_300k.mp4"]}"
      MITX_000F20_lec01_300k.srt: "{MEDIA_PINS["MITX_000F20_lec01_300k.srt"]}"
"""


@pytest.fixture
def content_dir(tmp_path, monkeypatch):
    # No throttle sleeps: every DailyMed request fails offline anyway.
    monkeypatch.setattr("compendium.dailymed.RATE_LIMIT_SECONDS", 0)

    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(MANIFEST)

    content = tmp_path / "data"
    (content / "sources").mkdir(parents=True)
    shutil.copyfile(
        FIXTURES / "eeml_sample.html", content / "sources" / "who-eml-en.html"
    )
    (content / "zims").mkdir()
    (content / "zims" / ZIM_NAME).write_bytes(ZIM_BYTES)
    cache = content / "cache"
    (cache / "dailymed").mkdir(parents=True)
    (cache / "wikidata_es_labels.json").write_text(json.dumps(ES_CACHE))
    (cache / "dailymed" / "acetaminophen.json").write_text(
        json.dumps(ACETAMINOPHEN_LABEL)
    )
    return content, manifest_path


def run(content, manifest_path, *extra):
    return main(
        [
            "--content-dir",
            str(content),
            "--manifest",
            str(manifest_path),
            "--licenses",
            str(LICENSES),
            "--skip-fetch",
            "--skip-zim",
            "--min-eml-entries",
            "5",
            *extra,
        ]
    )


def test_offline_run_builds_db_and_bundle_manifest(content_dir, capsys):
    content, manifest_path = content_dir
    assert run(content, manifest_path) == 0

    out = capsys.readouterr().out
    # Ruling R7: placeholder sources are skipped, and the skip is logged.
    assert "skipping placeholder source 'hesperian-guides'" in out
    # The bundle manifest lists every artifact.
    assert "bundle manifest" in out
    assert "formulary.db" in out

    db_path = content / "formulary.db"
    assert db_path.is_file()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    entries = parse_eeml(FIXTURES / "eeml_sample.html", min_entries=5)
    assert conn.execute("SELECT COUNT(*) FROM drugs").fetchone()[0] == len(entries)

    # Wikidata cache supplied the Spanish name.
    row = conn.execute(
        "SELECT name_es, translation_status FROM drugs "
        "WHERE name_en = 'paracetamol (acetaminophen)'"
    ).fetchone()
    assert row["name_es"] == "paracetamol"
    assert row["translation_status"] == "source-es"

    # Ruling R5: the label was fetched under the USAN name (acetaminophen,
    # served here from cache) but is joined to the INN drug row.
    label = conn.execute(
        "SELECT ls.text_en FROM label_sections ls "
        "JOIN drugs d ON d.id = ls.drug_id "
        "WHERE d.name_en = 'paracetamol (acetaminophen)' "
        "AND ls.section = 'indications_and_usage'"
    ).fetchone()
    assert label is not None
    assert "Relief of pain" in label["text_en"]

    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()
    failed = json.loads(meta["labels_failed"])
    # Uncached drugs failed offline and are recorded under their INN names.
    assert "abacavir" in failed
    assert "acetaminophen" not in failed
    assert "paracetamol (acetaminophen)" not in failed
    assert "source:who-eml-en" in meta

    # ZIM source versions record the content sha256 (not the size); a ZIM
    # reused under --skip-fetch is marked cached but still hashed.
    assert meta[f"source:{Path(ZIM_NAME).stem}"] == f"sha256:{ZIM_SHA256} (cached)"

    # The bundle manifest is also written next to the artifacts, with the
    # sha256 and byte size of each artifact recorded separately.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    assert bundle["within_budget"] is True
    paths = [a["path"] for a in bundle["artifacts"]]
    assert any(p.endswith("formulary.db") for p in paths)
    zim_entry = next(a for a in bundle["artifacts"] if a["path"].endswith(".zim"))
    assert zim_entry["sha256"] == ZIM_SHA256
    assert zim_entry["bytes"] == len(ZIM_BYTES)
    db_entry = next(
        a for a in bundle["artifacts"] if a["path"].endswith("formulary.db")
    )
    assert len(db_entry["sha256"]) == 64


def test_bundle_manifest_reuses_media_fetch_digests(content_dir, monkeypatch, capsys):
    # The media stage already hashed every staged file during fetch; the
    # bundle stage must reuse those digests (as it does for ZIMs) instead
    # of re-hashing the staged videos — ~8 GiB of avoidable I/O on a full
    # run.
    from compendium import pipeline

    content, manifest_path = content_dir
    manifest_path.write_text(MANIFEST + MEDIA_SOURCE)
    staged = content / "media" / MEDIA_SLUG
    staged.mkdir(parents=True)
    (staged / "MITX_000F20_lec01_300k.mp4").write_bytes(MEDIA_MP4)
    (staged / "MITX_000F20_lec01_300k.srt").write_bytes(MEDIA_SRT)

    real_sha256_file = pipeline._sha256_file

    def no_media_rehash(path):
        if Path(path).suffix in (".mp4", ".srt"):
            raise AssertionError(f"media artifact re-hashed by bundle stage: {path}")
        return real_sha256_file(path)

    monkeypatch.setattr(pipeline, "_sha256_file", no_media_rehash)

    # No --skip-zim: the full run must reuse the media digests end-to-end.
    assert (
        main(
            [
                "--content-dir",
                str(content),
                "--manifest",
                str(manifest_path),
                "--licenses",
                str(LICENSES),
                "--skip-fetch",
                "--min-eml-entries",
                "5",
            ]
        )
        == 0
    )

    bundle = json.loads((content / "bundle-manifest.json").read_text())
    media_entries = [a for a in bundle["artifacts"] if a.get("kind") == "media"]
    assert len(media_entries) == 2
    for name, digest in MEDIA_PINS.items():
        (entry,) = [a for a in media_entries if a["path"].endswith(name)]
        assert entry["sha256"] == digest


def test_zims_json_schema_v3_keys_and_media_entries(pdf_content_dir, capsys):
    # Hub-UX wave, Task 1: every zim entry carries type (the source's
    # manifest content_type) + kind "zim"; each staged media collection
    # appears as a kind "media" entry named media/<slug>. The hub's
    # library facets and search grouping (Tasks 4-6) key on these.
    content, manifest_path = pdf_content_dir
    manifest_path.write_text(manifest_path.read_text() + MEDIA_SOURCE)
    staged = content / "media" / MEDIA_SLUG
    staged.mkdir(parents=True)
    (staged / "MITX_000F20_lec01_300k.mp4").write_bytes(MEDIA_MP4)
    (staged / "MITX_000F20_lec01_300k.srt").write_bytes(MEDIA_SRT)

    assert run_without_skip_zim(content, manifest_path) == 0
    capsys.readouterr()

    from compendium.manifest import CONTENT_TYPES

    catalog = json.loads((content / "zims" / "zims.json").read_text())
    zim_entries = [entry for entry in catalog if entry["kind"] == "zim"]
    assert zim_entries
    for entry in zim_entries:
        assert set(entry) == {
            "name",
            "title",
            "lang",
            "tiers",
            "source",
            "license_name",
            "type",
            "kind",
        }
        assert entry["type"] in CONTENT_TYPES

    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["media/ocw-test-course"] == {
        "name": "media/ocw-test-course",
        "title": "ocw-test-course-videos",  # no manifest title -> slug
        "lang": "en",
        "tiers": [2, 3],
        "source": "ocw-test-course-videos",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "media",
    }


def test_missing_eeml_page_fails_naming_stage(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("compendium.dailymed.RATE_LIMIT_SECONDS", 0)
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(MANIFEST)
    content = tmp_path / "data"
    content.mkdir()

    assert run(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "fetch-eml" in err


def test_over_budget_fails_naming_stage(content_dir, capsys):
    content, manifest_path = content_dir
    assert run(content, manifest_path, "--budget-gb", "0") == 1
    err = capsys.readouterr().err
    assert "bundle" in err
    assert "budget" in err


def test_inn_to_usan_alias_map_is_curated():
    # Ruling R5: a small curated map of well-known INN/USAN divergences.
    assert INN_TO_USAN["paracetamol"] == "acetaminophen"
    assert INN_TO_USAN["salbutamol"] == "albuterol"
    assert INN_TO_USAN["adrenaline"] == "epinephrine"
    assert INN_TO_USAN["noradrenaline"] == "norepinephrine"
    assert INN_TO_USAN["frusemide"] == "furosemide"
    assert INN_TO_USAN["rifampicin"] == "rifampin"
    assert INN_TO_USAN["co-trimoxazole"] == "sulfamethoxazole and trimethoprim"
    assert INN_TO_USAN["lignocaine"] == "lidocaine"
    # Carbimazole is a prodrug of methimazole, not a synonym: no alias, so
    # carbimazole lands in labels_failed rather than borrowing the wrong label.
    assert "carbimazole" not in INN_TO_USAN
    assert 10 <= len(INN_TO_USAN) <= 30


# --- Task 4: manifest-driven zims stage ---------------------------------------

OPENSTAX_SOURCE_YAML = """\

  - name: openstax-microbiology
    content_type: textbook
    license: cc-by-nc-sa-4.0
    url: "https://assets.openstax.org/oscms-prodcms/media/documents/microbiology_-_WEB.pdf#openstax-microbiology.pdf"
    languages: [en]
    tiers: [2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    payload: pdf
"""

STAGED_PDF = b"%PDF-1.7 fake openstax microbiology"


@pytest.fixture
def pdf_content_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("compendium.dailymed.RATE_LIMIT_SECONDS", 0)

    manifest_path = tmp_path / "manifest.yaml"
    # The zims stage keys on payload: pdf; give the placeholder hesperian
    # entry an explicit pdf payload (as the real manifest does) so the R7
    # skip is exercised, and add one real pdf source.
    manifest_path.write_text(
        MANIFEST.replace(
            "    redistributable: true\n    placeholder: true\n",
            "    redistributable: true\n    placeholder: true\n    payload: pdf\n",
        )
        + OPENSTAX_SOURCE_YAML
    )

    content = tmp_path / "data"
    (content / "sources").mkdir(parents=True)
    shutil.copyfile(
        FIXTURES / "eeml_sample.html", content / "sources" / "who-eml-en.html"
    )
    (content / "zims").mkdir()
    (content / "zims" / ZIM_NAME).write_bytes(ZIM_BYTES)
    cache = content / "cache"
    (cache / "dailymed").mkdir(parents=True)
    (cache / "wikidata_es_labels.json").write_text(json.dumps(ES_CACHE))
    (cache / "dailymed" / "acetaminophen.json").write_text(
        json.dumps(ACETAMINOPHEN_LABEL)
    )
    # The pdf source is already staged (a previous run downloaded it), so the
    # zims stage works from cache without network under --skip-fetch.
    staged = content / "staging" / "openstax-microbiology"
    staged.mkdir(parents=True)
    (staged / "openstax-microbiology.pdf").write_bytes(STAGED_PDF)
    return content, manifest_path


def run_without_skip_zim(content, manifest_path, *extra):
    return main(
        [
            "--content-dir",
            str(content),
            "--manifest",
            str(manifest_path),
            "--licenses",
            str(LICENSES),
            "--skip-fetch",
            "--min-eml-entries",
            "5",
            *extra,
        ]
    )


def test_zims_stage_builds_pdf_zim_and_skips_placeholder(
    pdf_content_dir, monkeypatch, capsys
):
    content, manifest_path = pdf_content_dir
    built = {}

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        built["pdf_paths"] = [Path(p) for p in pdf_paths]
        built["title"] = title
        built["lang"] = lang
        built["out_path"] = Path(out_path)
        built["kwargs"] = kwargs
        Path(out_path).write_bytes(b"fake built zim")
        return Path(out_path)

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # Ruling R7: the placeholder pdf source is logged-skipped by the zims
    # stage and no ZIM is built for it.
    assert "[zims]" in out
    assert "hesperian-guides" in out
    placeholder_lines = [
        line for line in out.splitlines() if "hesperian-guides" in line
    ]
    assert any("placeholder" in line for line in placeholder_lines)

    # The staged pdf source got a ZIM under the wave-1 naming convention.
    assert built["out_path"].name == "openstax_microbiology_en_2026-12.zim"
    assert built["out_path"].parent == content / "zims"
    assert [p.name for p in built["pdf_paths"]] == ["openstax-microbiology.pdf"]
    assert built["lang"] == "en"
    assert "OpenStax" in built["title"]

    # Provenance: the staged file came from the cache, and the log line says
    # so with the full sha256 (the expected_sha256 backfill report).
    staged_sha = hashlib.sha256(STAGED_PDF).hexdigest()
    zim_lines = [line for line in out.splitlines() if "[zims]" in line]
    assert any(
        "openstax-microbiology.pdf" in line and staged_sha in line and "cached" in line
        for line in zim_lines
    )

    # The bundle manifest records the built ZIM with sha256, provenance, and
    # its per-file inputs.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    zim_entry = next(
        a
        for a in bundle["artifacts"]
        if a["path"].endswith("openstax_microbiology_en_2026-12.zim")
    )
    assert zim_entry["sha256"] == hashlib.sha256(b"fake built zim").hexdigest()
    assert "openstax-microbiology" in zim_entry["provenance"]
    (input_entry,) = zim_entry["inputs"]
    assert input_entry["path"].endswith("openstax-microbiology.pdf")
    assert input_entry["sha256"] == staged_sha
    assert input_entry["provenance"] == "cached"

    # Downloaded ZIMs keep their sha256 and gain a provenance marker.
    wiki_entry = next(a for a in bundle["artifacts"] if a["path"].endswith(ZIM_NAME))
    assert wiki_entry["sha256"] == ZIM_SHA256
    assert wiki_entry["provenance"] == "cached"

    # The zim catalog (zims.json schema v3) maps every servable ZIM to a
    # human title, language, audience tiers, source, license name, and
    # content type for the hub; raw slugs never reach the page.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["openstax_microbiology_en_2026-12"] == {
        "name": "openstax_microbiology_en_2026-12",
        "title": "OpenStax Microbiology",
        "lang": "en",
        "tiers": [2, 3],
        "source": "openstax-microbiology",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "textbook",
        "kind": "zim",
    }
    wiki = by_name[Path(ZIM_NAME).stem]
    assert wiki["title"] == "Wikipedia Medicine (English)"
    assert wiki["lang"] == "en"
    assert wiki["tiers"] == [0, 1, 2, 3, 4]
    assert wiki["source"] == "wikipedia-en-medicine"
    assert wiki["license_name"] == "CC BY-SA 4.0"
    assert wiki["type"] == "encyclopedia"
    assert wiki["kind"] == "zim"


def test_zims_stage_skip_zim_stages_nothing_builds_nothing(pdf_content_dir, capsys):
    content, manifest_path = pdf_content_dir
    assert run(content, manifest_path) == 0  # --skip-fetch --skip-zim
    capsys.readouterr()
    assert not list((content / "zims").glob("openstax_*.zim"))
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    assert all("openstax" not in a["path"] for a in bundle["artifacts"])


def test_skip_zim_run_leaves_existing_zims_json_untouched(pdf_content_dir, capsys):
    # zims.json is the hub's metadata source of truth; a --skip-zim run
    # only sees partial state (no downloads, no builds), so it must NEVER
    # rewrite the catalog — the previous full-run catalog stays intact.
    content, manifest_path = pdf_content_dir
    catalog_path = content / "zims" / "zims.json"
    sentinel = json.dumps(
        [
            {
                "name": "openstax_microbiology_en_2026-12",
                "title": "OpenStax Microbiology",
                "lang": "en",
                "tiers": [2, 3],
                "source": "openstax-microbiology",
                "license_name": "CC BY-NC-SA 4.0",
            }
        ],
        indent=2,
    )
    catalog_path.write_text(sentinel)

    assert run(content, manifest_path) == 0  # --skip-fetch --skip-zim
    out = capsys.readouterr().out
    assert catalog_path.read_text() == sentinel
    assert "zims.json" in out and "--skip-zim" in out

    # And a run that never had a catalog does not fabricate a partial one.
    catalog_path.unlink()
    assert run(content, manifest_path) == 0
    capsys.readouterr()
    assert not catalog_path.exists()


def test_zims_stage_reports_pin_backfill_and_verification(
    pdf_content_dir, monkeypatch, capsys
):
    content, manifest_path = pdf_content_dir

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        Path(out_path).write_bytes(b"fake built zim")
        return Path(out_path)

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)

    # Unpinned staged file: the stage records the digest and says it must be
    # backfilled into the manifest's sha256 map.
    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out
    staged_sha = hashlib.sha256(STAGED_PDF).hexdigest()
    assert any(
        "openstax-microbiology.pdf" in line
        and staged_sha in line
        and "unpinned" in line.lower()
        for line in out.splitlines()
    )

    # Pinned staged file: the stage reports the pin as verified.
    pinned = manifest_path.read_text().replace(
        "    redistributable: true\n    payload: pdf\n",
        "    redistributable: true\n    payload: pdf\n"
        f"    sha256:\n      openstax-microbiology.pdf: {staged_sha}\n",
    )
    manifest_path.write_text(pinned)
    (content / "zims" / "openstax_microbiology_en_2026-12.zim").unlink()
    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out
    assert any(
        "openstax-microbiology.pdf" in line and "pin verified" in line
        for line in out.splitlines()
    )


TWO_FILE_SOURCE_YAML = """\

  - name: who-guidelines-en
    license: who-free-use
    urls:
      - "https://iris.example.org/u1/content#who-ipc-en.pdf"
      - "https://iris.example.org/u2/content#who-bec-en.pdf"
    languages: [en]
    tiers: [2, 3, 4]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    payload: pdf
"""


def test_skip_fetch_with_missing_staged_files_fails_naming_gap(pdf_content_dir, capsys):
    # Offline mode is strict: a partially-staged source under --skip-fetch
    # is a loud stage failure naming the missing files — never a download,
    # never a silent skip.
    content, manifest_path = pdf_content_dir
    manifest_path.write_text(manifest_path.read_text() + TWO_FILE_SOURCE_YAML)
    staged = content / "staging" / "who-guidelines-en"
    staged.mkdir(parents=True)
    (staged / "who-ipc-en.pdf").write_bytes(b"%PDF-1.7 staged")
    # who-bec-en.pdf is deliberately NOT staged.

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "who-bec-en.pdf" in err
    assert "who-ipc-en.pdf" not in err


def test_zim_attribution_carries_license_name_and_url():
    # The ZIM index footer must name the source's actual license and link
    # it — WHO guidelines are CC BY-NC-SA 3.0 IGO, not "who-free-use".
    from compendium.manifest import load_licenses, load_manifest
    from compendium.pipeline import _zim_attribution

    licenses = load_licenses(LICENSES)
    sources = {s.name: s for s in load_manifest(REPO_ROOT / "manifest.yaml", LICENSES)}
    attribution = _zim_attribution(sources["who-guidelines-en"], licenses)
    assert "CC BY-NC-SA 3.0 IGO" in attribution
    assert "https://creativecommons.org/licenses/by-nc-sa/3.0/igo/" in attribution

    attribution = _zim_attribution(sources["openstax-microbiology"], licenses)
    assert "CC BY-NC-SA 4.0" in attribution
    assert "https://creativecommons.org/licenses/by-nc-sa/4.0/" in attribution


def test_zim_filename_wave1_convention():
    from compendium.manifest import Source
    from compendium.pipeline import zim_filename

    def src(name, lang="en"):
        return Source(
            name=name,
            license="x",
            url="https://example.org/doc.pdf",
            languages=[lang],
            tiers=[2],
            fetch_method="http",
            expected_sha256=None,
            redistributable=True,
            payload="pdf",
        )

    assert (
        zim_filename(src("openstax-anatomy-physiology"))
        == "openstax_anatomy_physiology_en_2026-12.zim"
    )
    assert (
        zim_filename(src("openstax-biology-2e")) == "openstax_biology_2e_en_2026-12.zim"
    )
    assert zim_filename(src("who-guidelines-en")) == "who_guidelines_en_2026-12.zim"
    assert (
        zim_filename(src("who-guidelines-es", "es")) == "who_guidelines_es_2026-12.zim"
    )
    assert (
        zim_filename(src("fda-emergency-reference"))
        == "publichealth_fda_emergency_reference_en_2026-12.zim"
    )
    assert (
        zim_filename(src("cdc-principles-epidemiology"))
        == "publichealth_cdc_principles_epidemiology_en_2026-12.zim"
    )


def test_zim_payload_sources_never_reach_zimwriterfs(tmp_path, monkeypatch):
    # Review Focus 5 (wave 2): ready-made ZIM downloads (payload: zim) are
    # fetched by the fetch-zim lane and must never enter the zims build
    # stage — no staging directory, no zimwriterfs invocation.
    import compendium.zim
    from compendium.manifest import Source
    from compendium.pipeline import _build_source_zims

    def explode(*args, **kwargs):
        raise AssertionError("zim-payload source reached the ZIM build stage")

    monkeypatch.setattr(compendium.zim, "build_pdf_zim", explode)
    source = Source(
        name="borden-military-medicine",
        license="public-domain-us-gov",
        url=(
            "https://download.kiwix.org/zim/zimit/"
            "medcoe.army.mil_en_borden_2026-12c.zim"
        ),
        languages=["en"],
        tiers=[2, 3],
        fetch_method="zim-download",
        expected_sha256=None,
        redistributable=True,
        payload="zim",
    )
    built = _build_source_zims(
        [source],
        staging_root=tmp_path / "staging",
        zims_dir=tmp_path / "zims",
        manifest_path=REPO_ROOT / "manifest.yaml",
        licenses_path=LICENSES,
        skip_fetch=False,
        skip_zim=False,
    )
    assert built == []
    assert not (tmp_path / "staging" / source.name).exists()


# --- Wave 2, Task 3: MedlinePlus XML lane (one source -> two ZIMs) -----------

MEDLINEPLUS_SOURCE_YAML = """\

  - name: nih-medlineplus-topics
    payload: xml
    content_type: reference
    license: public-domain-us-gov
    url: https://medlineplus.gov/xml/mplus_topics_2026-12-05.xml
    languages: [en, es]
    tiers: [0, 1, 2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""


@pytest.fixture
def medlineplus_content_dir(content_dir):
    from compendium.medlineplus import STAGED_FILENAME

    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + MEDLINEPLUS_SOURCE_YAML)
    # The XML is already staged (a previous run downloaded it), so the zims
    # stage works from cache without network under --skip-fetch.
    staged = content / "staging" / "nih-medlineplus-topics"
    staged.mkdir(parents=True)
    shutil.copyfile(FIXTURES / "mplus_topics_sample.xml", staged / STAGED_FILENAME)
    return content, manifest_path


def test_zims_stage_builds_both_medlineplus_zims(medlineplus_content_dir, capsys):
    content, manifest_path = medlineplus_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    capsys.readouterr()

    en_zim = content / "zims" / "medlineplus_en_2026-12.zim"
    es_zim = content / "zims" / "medlineplus_es_2026-12.zim"
    assert en_zim.is_file() and es_zim.is_file()

    # One source -> TWO zims.json entries (schema v3).
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["medlineplus_en_2026-12"] == {
        "name": "medlineplus_en_2026-12",
        "title": "MedlinePlus (English)",
        "lang": "en",
        "tiers": [0, 1, 2, 3],
        "source": "nih-medlineplus-topics",
        "license_name": "Public domain (US government work)",
        "type": "reference",
        "kind": "zim",
    }
    assert by_name["medlineplus_es_2026-12"] == {
        "name": "medlineplus_es_2026-12",
        "title": "MedlinePlus (Español)",
        "lang": "es",
        "tiers": [0, 1, 2, 3],
        "source": "nih-medlineplus-topics",
        "license_name": "Public domain (US government work)",
        "type": "reference",
        "kind": "zim",
    }

    # Spot-check: the ES ZIM serves a Spanish topic page, offline-clean.
    from libzim.reader import Archive

    archive = Archive(es_zim)
    html = bytes(archive.get_entry_by_path("a1c.html").get_item().content).decode()
    assert "diabetes tipo 2" in html
    assert 'href="http' not in html
    assert "Information from MedlinePlus.gov" in html

    # The bundle manifest records both built ZIMs with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    medlineplus_entries = [a for a in bundle["artifacts"] if "medlineplus" in a["path"]]
    assert len(medlineplus_entries) == 2
    for entry in medlineplus_entries:
        assert len(entry["sha256"]) == 64
        assert "nih-medlineplus-topics" in entry["provenance"]


def test_medlineplus_skip_fetch_with_missing_staged_xml_fails(
    medlineplus_content_dir, capsys
):
    # Offline mode is strict for the xml lane too: a missing staged XML is
    # a loud stage failure, never a download, never a silent skip.
    from compendium.medlineplus import STAGED_FILENAME

    content, manifest_path = medlineplus_content_dir
    (content / "staging" / "nih-medlineplus-topics" / STAGED_FILENAME).unlink()

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert STAGED_FILENAME in err


# --- Wave 2, Task 4: CDC HTML scrape lane (one source -> one ZIM) ------------

CDC_HTML_SOURCE_YAML = """\

  - name: cdc-yellow-book
    title: "CDC Yellow Book 2026"
    payload: html
    content_type: guideline
    license: public-domain-us-gov
    url: https://www.cdc.gov/yellow-book/hcp/contents/index.html
    link_regex: '^/yellow-book/hcp/[^/]+/(?!index\\.html$)[^/]+\\.html$'
    languages: [en]
    tiers: [2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""

CDC_HTML_FOOTER = (
    "Source: CDC Yellow Book 2026, cdc.gov, fetched "
    "2026-12-06 — US government work, public domain"
)


@pytest.fixture
def cdc_html_content_dir(content_dir):
    from compendium.htmlscrape import stage_pages
    from compendium.medlineplus import HtmlPage

    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + CDC_HTML_SOURCE_YAML)
    # The manual is already scraped and staged (a previous run fetched it),
    # so the zims stage works from the staged pages under --skip-fetch.
    pages = [
        HtmlPage(
            path="alpha/chapter-one.html",
            title="Chapter One",
            html=(
                '<!DOCTYPE html>\n<html lang="en">\n<head>\n'
                '<meta charset="utf-8">\n<title>Chapter One</title>\n'
                "</head>\n<body>\n<h1>Chapter One</h1>\n"
                "<p>Purpose text for chapter one.</p>\n"
                f"<footer><p>{CDC_HTML_FOOTER}</p></footer>\n"
                "</body>\n</html>\n"
            ),
        ),
        HtmlPage(
            path="beta/chapter-three.html",
            title="Chapter Three",
            html=(
                '<!DOCTYPE html>\n<html lang="en">\n<head>\n'
                '<meta charset="utf-8">\n<title>Chapter Three</title>\n'
                "</head>\n<body>\n<h1>Chapter Three</h1>\n"
                "<p>Chapter three text.</p>\n"
                f"<footer><p>{CDC_HTML_FOOTER}</p></footer>\n"
                "</body>\n</html>\n"
            ),
        ),
    ]
    stage_pages(pages, content / "staging" / "cdc-yellow-book")
    return content, manifest_path


def test_zims_stage_builds_cdc_html_zim(cdc_html_content_dir, capsys):
    content, manifest_path = cdc_html_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    capsys.readouterr()

    zim = content / "zims" / "publichealth_cdc_yellow_book_en_2026-12.zim"
    assert zim.is_file()

    # One zims.json entry (schema v3), manifest title winning over the slug.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["publichealth_cdc_yellow_book_en_2026-12"] == {
        "name": "publichealth_cdc_yellow_book_en_2026-12",
        "title": "CDC Yellow Book 2026",
        "lang": "en",
        "tiers": [2, 3],
        "source": "cdc-yellow-book",
        "license_name": "Public domain (US government work)",
        "type": "guideline",
        "kind": "zim",
    }

    # Spot-check: the ZIM serves a staged chapter page, offline-clean.
    from libzim.reader import Archive

    archive = Archive(zim)
    html = bytes(
        archive.get_entry_by_path("alpha/chapter-one.html").get_item().content
    ).decode()
    assert "<h1>Chapter One</h1>" in html
    assert 'href="http' not in html
    assert CDC_HTML_FOOTER in html

    # The bundle manifest records the built ZIM with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [a for a in bundle["artifacts"] if "cdc_yellow_book" in a["path"]]
    assert len(entries) == 1
    assert len(entries[0]["sha256"]) == 64
    assert "cdc-yellow-book" in entries[0]["provenance"]


def test_cdc_html_skip_fetch_with_missing_staged_pages_fails(
    cdc_html_content_dir, capsys
):
    # Offline mode is strict for the html lane too: missing staged pages
    # are a loud stage failure, never a download, never a silent skip.
    content, manifest_path = cdc_html_content_dir
    shutil.rmtree(content / "staging" / "cdc-yellow-book")

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "cdc-yellow-book" in err


# --- Wave 3, Task 2: StatPearls lane (verbatim chapters, one ZIM) -------------

STATPEARLS_SOURCE_YAML = """\

  - name: statpearls
    title: StatPearls
    payload: api
    content_type: reference
    license: cc-by-nc-nd-4.0
    url: https://www.ncbi.nlm.nih.gov/books/NBK430685/
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    update_policy: pinned
"""


@pytest.fixture
def statpearls_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + STATPEARLS_SOURCE_YAML)
    # The chapter cache is already populated (a previous run fetched it),
    # so the statpearls stage rebuilds offline under --skip-fetch.
    cache = content / "cache" / "statpearls"
    cache.mkdir(parents=True)
    (cache / "chapters.json").write_text(
        json.dumps(
            [{"nbk": "NBK537131", "title": "Dermoscopy, Trichoscopy, and Onychoscopy"}]
        )
    )
    shutil.copyfile(
        FIXTURES / "statpearls" / "chapter_NBK537131.html",
        cache / "NBK537131.html",
    )
    return content, manifest_path


def test_statpearls_stage_builds_zim(statpearls_content_dir, capsys):
    content, manifest_path = statpearls_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    capsys.readouterr()

    zim = content / "zims" / "statpearls_en_all_2026-12.zim"
    assert zim.is_file()

    # One zims.json entry (schema v3), same record shape as other lanes.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["statpearls_en_all_2026-12"] == {
        "name": "statpearls_en_all_2026-12",
        "title": "StatPearls",
        "lang": "en",
        "tiers": [1, 2],
        "source": "statpearls",
        "license_name": "CC BY-NC-ND 4.0",
        "type": "reference",
        "kind": "zim",
    }

    # Spot-check: the ZIM serves the chapter, offline-clean, with the
    # ND attribution footer.
    from libzim.reader import Archive

    archive = Archive(zim)
    html = bytes(
        archive.get_entry_by_path("chapters/NBK537131.html").get_item().content
    ).decode()
    assert "Dermoscopy" in html
    assert 'href="http' not in html
    assert (
        "From StatPearls (StatPearls Publishing LLC), CC BY-NC-ND 4.0, fetched" in html
    )
    assert "Chapter reproduced unaltered." in html

    # The bundle manifest records the built ZIM with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [a for a in bundle["artifacts"] if "statpearls_en_all" in a["path"]]
    assert len(entries) == 1
    assert len(entries[0]["sha256"]) == 64
    assert "statpearls" in entries[0]["provenance"]


def test_statpearls_stage_skip_fetch_without_cache_skips(
    statpearls_content_dir, capsys
):
    # Under --skip-fetch with no chapter cache the stage is skipped (the
    # lane may simply never have been fetched), never a download.
    content, manifest_path = statpearls_content_dir
    shutil.rmtree(content / "cache" / "statpearls")

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out
    assert "statpearls" in out
    assert "no chapter cache" in out
    assert not (content / "zims" / "statpearls_en_all_2026-12.zim").exists()


# --- Wave 2, Task 5: MIT OCW course-zip lane (one course -> one ZIM) ---------

OCW_SOURCE_YAML = """\

  - name: ocw-test-course
    title: "MIT OCW: Test Course"
    payload: ocw-zip
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://ocw.mit.edu/courses/ocw-test-course-fall-2020/ocw.test-fall-2020.zip
    languages: [en]
    tiers: [2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""

OCW_ZIP_NAME = "ocw.test-fall-2020.zip"
OCW_PDF_A = b"%PDF-1.7 fake ocw lecture one"
OCW_PDF_B = b"%PDF-1.7 fake ocw lecture two"


def _ocw_fixture_zip(path):
    import zipfile

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "static_resources/0a6e1af21c6654caac02ec9d98edc667_lec1.pdf", OCW_PDF_A
        )
        zf.writestr("static_resources/lec2.pdf", OCW_PDF_B)
        zf.writestr("static_resources/lec1.mp4", b"\x00\x00\x00\x18ftypmp42")
        zf.writestr("../evil.pdf", b"%PDF-1.7 must never be extracted")
    return path


@pytest.fixture
def ocw_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + OCW_SOURCE_YAML)
    # The course zip is already staged (a previous run downloaded it), so
    # the zims stage works from cache under --skip-fetch.
    staged = content / "staging" / "ocw-test-course"
    staged.mkdir(parents=True)
    _ocw_fixture_zip(staged / OCW_ZIP_NAME)
    return content, manifest_path


def test_zims_stage_builds_ocw_zim(ocw_content_dir, monkeypatch, capsys):
    content, manifest_path = ocw_content_dir
    built = {}

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        built["pdf_paths"] = [Path(p) for p in pdf_paths]
        built["title"] = title
        built["lang"] = lang
        built["out_path"] = Path(out_path)
        Path(out_path).write_bytes(b"fake built ocw zim")
        return Path(out_path)

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # The staged zip was extracted (hash prefix stripped, mp4 and the
    # unsafe entry dropped) and built into one ZIM per course.
    assert [p.name for p in built["pdf_paths"]] == ["lec1.pdf", "lec2.pdf"]
    assert built["out_path"].name == "ocw_test_course_en_2026-12.zim"
    assert built["out_path"].parent == content / "zims"
    assert built["title"] == "MIT OCW: Test Course"
    assert built["lang"] == "en"
    assert "ocw-test-course" in out

    # One zims.json entry (schema v3) for the built course ZIM.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["ocw_test_course_en_2026-12"] == {
        "name": "ocw_test_course_en_2026-12",
        "title": "MIT OCW: Test Course",
        "lang": "en",
        "tiers": [2, 3],
        "source": "ocw-test-course",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "zim",
    }

    # The bundle manifest records the built ZIM with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [a for a in bundle["artifacts"] if "ocw_test_course" in a["path"]]
    assert len(entries) == 1
    assert "ocw-test-course" in entries[0]["provenance"]


def test_ocw_skip_fetch_with_missing_staged_zip_fails(ocw_content_dir, capsys):
    # Offline mode is strict for the ocw lane too: a missing staged zip is
    # a loud stage failure, never a download, never a silent skip.
    content, manifest_path = ocw_content_dir
    shutil.rmtree(content / "staging" / "ocw-test-course")

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "ocw-test-course" in err


def test_ocw_lane_downloads_zip_through_fetcher(tmp_path, monkeypatch):
    # A live (mock-transport) run fetches the zip through fetch_source —
    # sha256-pin verified, provenance recorded — then extracts and builds.
    import httpx

    from compendium.manifest import Source, load_licenses
    from compendium.pipeline import _build_ocw_source_zims

    fixture_zip = _ocw_fixture_zip(tmp_path / "fixture.zip").read_bytes()
    source = Source(
        name="ocw-test-course",
        title="MIT OCW: Test Course",
        license="cc-by-nc-sa-4.0",
        url=f"https://ocw.mit.edu/courses/ocw-test-course-fall-2020/{OCW_ZIP_NAME}",
        languages=["en"],
        tiers=[2, 3],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        payload="ocw-zip",
        sha256={OCW_ZIP_NAME: hashlib.sha256(fixture_zip).hexdigest()},
    )

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake zim")
        return out_path

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=fixture_zip)
    )

    record = _build_ocw_source_zims(
        source,
        staging_root=tmp_path / "staging",
        zims_dir=tmp_path / "zims",
        license_map=load_licenses(LICENSES),
        skip_fetch=False,
        transport=transport,
    )

    assert (tmp_path / "staging" / "ocw-test-course" / OCW_ZIP_NAME).is_file()
    assert record["path"].name == "ocw_test_course_en_2026-12.zim"
    assert record["source"] == "ocw-test-course"
    assert record["lang"] == "en"
    assert len(record["sha256"]) == 64
    (input_result,) = record["inputs"]
    assert input_result.served_url == source.url
    assert input_result.sha256 == hashlib.sha256(fixture_zip).hexdigest()


# --- Content tranche 1, Task 1: FEMA Independent Study course-zip lane ---------

FEMA_SOURCE_YAML = """\

  - name: fema-is-test
    title: "FEMA IS-TEST: Test Course"
    payload: fema-is
    content_type: course
    license: public-domain-us-gov
    url: https://training.fema.gov/programs/independent-study/_course-files/is-test/IS-TEST_Complete.zip
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""

FEMA_ZIP_NAME = "IS-TEST_Complete.zip"
FEMA_PDF_A = b"%PDF-1.7 fake fema student manual"
FEMA_PDF_B = b"%PDF-1.7 fake fema handout"


def _fema_fixture_zip(path):
    import zipfile

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("03 SM/IS-TEST_SM.pdf", FEMA_PDF_A)
        zf.writestr("06 Handouts/IS-TEST_handout.pdf", FEMA_PDF_B)
        zf.writestr("05 Visuals/intro.mp4", b"\x00\x00\x00\x18ftypmp42")
        zf.writestr("../evil.pdf", b"%PDF-1.7 must never be extracted")
    return path


@pytest.fixture
def fema_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + FEMA_SOURCE_YAML)
    # The course zip is already staged (a previous run downloaded it), so
    # the zims stage works from cache under --skip-fetch.
    staged = content / "staging" / "fema-is-test"
    staged.mkdir(parents=True)
    _fema_fixture_zip(staged / FEMA_ZIP_NAME)
    return content, manifest_path


def test_zims_stage_builds_fema_zim(fema_content_dir, monkeypatch, capsys):
    content, manifest_path = fema_content_dir
    built = {}

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        built["pdf_paths"] = [Path(p) for p in pdf_paths]
        built["title"] = title
        built["lang"] = lang
        built["out_path"] = Path(out_path)
        Path(out_path).write_bytes(b"fake built fema zim")
        return Path(out_path)

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # The staged zip was extracted (flattened to basenames, mp4 and the
    # unsafe entry dropped) and built into one ZIM per course edition.
    assert [p.name for p in built["pdf_paths"]] == [
        "IS-TEST_SM.pdf",
        "IS-TEST_handout.pdf",
    ]
    assert built["out_path"].name == "fema_is_test_en_2026-12.zim"
    assert built["out_path"].parent == content / "zims"
    assert built["title"] == "FEMA IS-TEST: Test Course"
    assert built["lang"] == "en"
    assert "fema-is-test" in out

    # One zims.json entry (schema v3) for the built course ZIM.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["fema_is_test_en_2026-12"] == {
        "name": "fema_is_test_en_2026-12",
        "title": "FEMA IS-TEST: Test Course",
        "lang": "en",
        "tiers": [1, 2],
        "source": "fema-is-test",
        "license_name": "Public domain (US government work)",
        "type": "course",
        "kind": "zim",
    }

    # The bundle manifest records the built ZIM with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [a for a in bundle["artifacts"] if "fema_is_test" in a["path"]]
    assert len(entries) == 1
    assert "fema-is-test" in entries[0]["provenance"]


def test_fema_skip_fetch_with_missing_staged_zip_fails(fema_content_dir, capsys):
    # Offline mode is strict for the fema lane too: a missing staged zip is
    # a loud stage failure, never a download, never a silent skip.
    content, manifest_path = fema_content_dir
    shutil.rmtree(content / "staging" / "fema-is-test")

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "fema-is-test" in err


def test_fema_lane_downloads_zip_through_fetcher(tmp_path, monkeypatch):
    # A live (mock-transport) run fetches the zip through fetch_source —
    # sha256-pin verified, provenance recorded — then extracts and builds.
    import httpx

    from compendium.manifest import Source, load_licenses
    from compendium.pipeline import _build_fema_source_zims

    fixture_zip = _fema_fixture_zip(tmp_path / "fixture.zip").read_bytes()
    source = Source(
        name="fema-is-test",
        title="FEMA IS-TEST: Test Course",
        license="public-domain-us-gov",
        url=f"https://training.fema.gov/programs/independent-study/_course-files/is-test/{FEMA_ZIP_NAME}",
        languages=["en"],
        tiers=[1, 2],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        payload="fema-is",
        content_type="course",
        sha256={FEMA_ZIP_NAME: hashlib.sha256(fixture_zip).hexdigest()},
    )

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake zim")
        return out_path

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=fixture_zip)
    )

    record = _build_fema_source_zims(
        source,
        staging_root=tmp_path / "staging",
        zims_dir=tmp_path / "zims",
        license_map=load_licenses(LICENSES),
        skip_fetch=False,
        transport=transport,
    )

    assert (tmp_path / "staging" / "fema-is-test" / FEMA_ZIP_NAME).is_file()
    assert record["path"].name == "fema_is_test_en_2026-12.zim"
    assert record["source"] == "fema-is-test"
    assert record["lang"] == "en"
    assert record["type"] == "course"
    assert len(record["sha256"]) == 64
    (input_result,) = record["inputs"]
    assert input_result.served_url == source.url
    assert input_result.sha256 == hashlib.sha256(fixture_zip).hexdigest()


# --- Content-quality wave, Task 3: OCW lane builds structured course ZIMs -----


def _ocw_structured_fixture_zip(path):
    # Same course as _ocw_fixture_zip but carrying the OCW data.json
    # metadata the structure parser (Task 1) consumes.
    import zipfile

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "data.json",
            json.dumps(
                {
                    "course_title": "MIT OCW: Test Course",
                    "course_description": "<p>A test course.</p>",
                }
            ),
        )
        zf.writestr(
            "resources/lec1/data.json",
            json.dumps(
                {
                    "title": "Lecture 1: Introduction",
                    "file": "0a6e1af21c6654caac02ec9d98edc667_lec1.pdf",
                    "parent_title": "Lectures",
                }
            ),
        )
        zf.writestr(
            "resources/lec2/data.json",
            json.dumps(
                {
                    "title": "Lecture 2: Cells",
                    "file": "lec2.pdf",
                    "parent_title": "Lectures",
                }
            ),
        )
        zf.writestr(
            "static_resources/0a6e1af21c6654caac02ec9d98edc667_lec1.pdf", OCW_PDF_A
        )
        zf.writestr("static_resources/lec2.pdf", OCW_PDF_B)
    return path


@pytest.fixture
def ocw_structured_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + OCW_SOURCE_YAML)
    staged = content / "staging" / "ocw-test-course"
    staged.mkdir(parents=True)
    _ocw_structured_fixture_zip(staged / OCW_ZIP_NAME)
    return content, manifest_path


def test_zims_stage_builds_structured_ocw_zim(
    ocw_structured_content_dir, monkeypatch, capsys
):
    content, manifest_path = ocw_structured_content_dir
    built = {}

    def fake_structured(structure, files_dir, title, lang, out_path, **kwargs):
        built["structure"] = structure
        built["files_dir"] = Path(files_dir)
        built["title"] = title
        built["lang"] = lang
        built["out_path"] = Path(out_path)
        built["kwargs"] = kwargs
        Path(out_path).write_bytes(b"fake built structured ocw zim")
        return Path(out_path)

    def fail_flat(*args, **kwargs):
        raise AssertionError("a structured course must not use the flat PDF lane")

    monkeypatch.setattr("compendium.zim.build_structured_zim", fake_structured)
    monkeypatch.setattr("compendium.zim.build_pdf_zim", fail_flat)

    assert run_without_skip_zim(content, manifest_path) == 0

    # The parsed course structure drives the build; item files carry the
    # hash-stripped staged names and exist in the extraction dir.
    structure = built["structure"]
    assert structure.title == "MIT OCW: Test Course"
    (section,) = structure.sections
    assert section.title == "Lectures"
    assert [(item.kind, item.file) for item in section.items] == [
        ("pdf", "lec1.pdf"),
        ("pdf", "lec2.pdf"),
    ]
    for item in section.items:
        assert (built["files_dir"] / item.file).is_file()
    assert built["title"] == "MIT OCW: Test Course"
    assert built["lang"] == "en"
    assert built["kwargs"]["creator"] == "MIT OpenCourseWare"
    assert "ocw-test-course" in built["kwargs"]["attribution"]
    assert built["out_path"].name == "ocw_test_course_en_2026-12.zim"

    # The record shape is identical to the flat lane's (schema v3).
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["ocw_test_course_en_2026-12"] == {
        "name": "ocw_test_course_en_2026-12",
        "title": "MIT OCW: Test Course",
        "lang": "en",
        "tiers": [2, 3],
        "source": "ocw-test-course",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "zim",
    }

    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [a for a in bundle["artifacts"] if "ocw_test_course" in a["path"]]
    assert len(entries) == 1
    assert "ocw-test-course" in entries[0]["provenance"]


# --- Content-quality Task 4: Borden book lane (zimit ZIM -> per-book ZIMs) ---

BORDEN_ZIM_NAME = "medcoe.army.mil_en_borden_2026-12c.zim"

BORDEN_SOURCE_YAML = """\

  - name: borden-military-medicine
    content_type: textbook
    title: "Borden Institute: Textbooks of Military Medicine"
    payload: borden-books
    license: public-domain-us-gov
    url: https://download.kiwix.org/zim/zimit/medcoe.army.mil_en_borden_2026-12c.zim
    languages: [en]
    tiers: [2, 3]
    fetch_method: zim-download
    expected_sha256: null
    redistributable: true
    update_policy: pinned
"""


@pytest.fixture
def borden_content_dir(content_dir):
    from test_borden import make_borden_fixture_zim

    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + BORDEN_SOURCE_YAML)
    # The zimit ZIM is already staged (a previous run downloaded it), so
    # the borden lane works from cache under --skip-fetch.
    staged = content / "staging" / "borden-military-medicine"
    staged.mkdir(parents=True)
    make_borden_fixture_zim(staged / BORDEN_ZIM_NAME)
    return content, manifest_path


def _capture_structured_builds(monkeypatch):
    built = []

    def fake_build(structure, files_dir, title, lang, out_path, **kwargs):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(f"fake built {title}".encode())
        built.append(
            {
                "structure": structure,
                "files_dir": Path(files_dir),
                "title": title,
                "lang": lang,
                "out_path": out_path,
                "kwargs": kwargs,
            }
        )
        return out_path

    monkeypatch.setattr("compendium.zim.build_structured_zim", fake_build)
    return built


def _borden_source(**overrides):
    from compendium.manifest import Source

    fields = {
        "name": "borden-military-medicine",
        "license": "public-domain-us-gov",
        "url": f"https://download.kiwix.org/zim/zimit/{BORDEN_ZIM_NAME}",
        "languages": ["en"],
        "tiers": [2, 3],
        "fetch_method": "zim-download",
        "expected_sha256": None,
        "redistributable": True,
        "payload": "borden-books",
        "content_type": "textbook",
    }
    fields.update(overrides)
    return Source(**fields)


def test_zims_stage_builds_borden_book_zims(borden_content_dir, monkeypatch, capsys):
    from test_borden import LASER_CH1

    content, manifest_path = borden_content_dir
    built = _capture_structured_builds(monkeypatch)

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    by_out = {record["out_path"].name: record for record in built}
    # One ZIM per book with extractable files; the ghost book (its only
    # chapter entry is missing from the zimit ZIM) is skipped with a
    # warning (Review Focus 2).
    assert sorted(by_out) == [
        "borden_borden_ems_en_2026-12.zim",
        "borden_borden_laser_en_2026-12.zim",
    ]
    assert "borden-ghost" in out

    laser = by_out["borden_borden_laser_en_2026-12.zim"]
    assert laser["title"] == "Textbook of Military Medicine: Laser"
    assert laser["lang"] == "en"
    (section,) = laser["structure"].sections
    assert section.title == "Chapters"
    # The whole-book EPUB leads, then chapters in page order — every
    # item kind "pdf" (a staged file link).
    assert [(item.title, item.kind, item.file) for item in section.items] == [
        ("Whole book (EPUB)", "pdf", "Laser Book.epub"),
        ("Laser Ch 1", "pdf", "Laser Ch 1.pdf"),
        ("Laser Ch 2", "pdf", "Laser Ch 2.pdf"),
    ]
    # Chapter bytes were extracted from the zimit ZIM into the lane's
    # staging area, which is what the builder staged from.
    assert laser["files_dir"] == (
        content / "staging" / "borden-military-medicine" / "files" / "borden-laser"
    )
    assert (laser["files_dir"] / "Laser Ch 1.pdf").read_bytes() == LASER_CH1
    assert laser["kwargs"]["creator"] == (
        "Borden Institute (U.S. Army Medical Center of Excellence)"
    )
    assert "borden-military-medicine" in laser["kwargs"]["attribution"]

    ems = by_out["borden_borden_ems_en_2026-12.zim"]
    (ems_section,) = ems["structure"].sections
    # The chapter whose entry is missing was skipped; the book builds.
    assert [item.file for item in ems_section.items] == ["EMS Ch 1.pdf"]

    # Schema v3 catalog records, one per book ZIM.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["borden_borden_laser_en_2026-12"] == {
        "name": "borden_borden_laser_en_2026-12",
        "title": "Textbook of Military Medicine: Laser",
        "lang": "en",
        "tiers": [2, 3],
        "source": "borden-military-medicine",
        "license_name": "Public domain (US government work)",
        "type": "textbook",
        "kind": "zim",
    }
    assert "borden_borden_ems_en_2026-12" in by_name
    # The zimit ZIM is a build input: never cataloged, never shipped.
    assert BORDEN_ZIM_NAME.removesuffix(".zim") not in by_name
    assert not (content / "zims" / BORDEN_ZIM_NAME).exists()

    bundle = json.loads((content / "bundle-manifest.json").read_text())
    artifact_paths = [entry["path"] for entry in bundle["artifacts"]]
    assert any("borden_borden_laser" in path for path in artifact_paths)
    assert not any(BORDEN_ZIM_NAME in path for path in artifact_paths)


def test_borden_skip_fetch_with_missing_zim_input_fails(borden_content_dir, capsys):
    # Offline mode is strict for the borden lane too: a missing staged
    # zimit ZIM is a loud stage failure, never a download.
    content, manifest_path = borden_content_dir
    shutil.rmtree(content / "staging" / "borden-military-medicine")

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "borden-military-medicine" in err


def test_download_zims_stages_borden_input_without_shipping(tmp_path):
    # payload "borden-books" makes the zim-download a build input: staged
    # under staging/<source>/, excluded from the shipped/cataloged
    # results; payload "zim" sources are unaffected.
    import httpx
    from test_borden import make_borden_fixture_zim

    from compendium.pipeline import _download_zims

    zim_bytes = make_borden_fixture_zim(tmp_path / "fixture.zim").read_bytes()
    borden = _borden_source(sha256={BORDEN_ZIM_NAME: hashlib.sha256(zim_bytes).hexdigest()})
    catalog_source = _borden_source(
        name="wikipedia-en-medicine",
        url=(
            "https://download.kiwix.org/zim/wikipedia/"
            "wikipedia_en_medicine_maxi_2026-10.zim"
        ),
        payload="zim",
    )

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name == BORDEN_ZIM_NAME:
            return httpx.Response(200, content=zim_bytes)
        return httpx.Response(200, content=ZIM_BYTES)

    results = _download_zims(
        [borden, catalog_source],
        tmp_path / "zims",
        skip=False,
        staging_root=tmp_path / "staging",
        transport=httpx.MockTransport(handler),
    )

    assert [source.name for source, _ in results] == ["wikipedia-en-medicine"]
    staged_input = tmp_path / "staging" / "borden-military-medicine" / BORDEN_ZIM_NAME
    assert staged_input.read_bytes() == zim_bytes
    assert not (tmp_path / "zims" / BORDEN_ZIM_NAME).exists()
    assert (tmp_path / "zims" / "wikipedia_en_medicine_maxi_2026-10.zim").is_file()


def test_borden_lane_downloads_zimit_through_fetcher(tmp_path, monkeypatch):
    # A live (mock-transport) run fetches the zimit ZIM through
    # fetch_source — sha256-pin verified, provenance recorded — then
    # enumerates, extracts, and builds one record per book.
    import httpx
    from test_borden import make_borden_fixture_zim

    from compendium.manifest import load_licenses
    from compendium.pipeline import _build_borden_source_zims

    zim_bytes = make_borden_fixture_zim(tmp_path / "fixture.zim").read_bytes()
    source = _borden_source(
        sha256={BORDEN_ZIM_NAME: hashlib.sha256(zim_bytes).hexdigest()}
    )
    _capture_structured_builds(monkeypatch)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=zim_bytes)
    )

    records = _build_borden_source_zims(
        source,
        staging_root=tmp_path / "staging",
        zims_dir=tmp_path / "zims",
        license_map=load_licenses(LICENSES),
        skip_fetch=False,
        transport=transport,
    )

    assert (tmp_path / "staging" / "borden-military-medicine" / BORDEN_ZIM_NAME).is_file()
    assert sorted(record["path"].name for record in records) == [
        "borden_borden_ems_en_2026-12.zim",
        "borden_borden_laser_en_2026-12.zim",
    ]
    record = records[0]
    assert record["source"] == "borden-military-medicine"
    assert record["type"] == "textbook"
    assert record["tiers"] == [2, 3]
    assert record["lang"] == "en"
    assert record["license_name"] == "Public domain (US government work)"
    assert len(record["sha256"]) == 64
    (input_result,) = record["inputs"]
    assert input_result.served_url == source.url
    assert input_result.sha256 == hashlib.sha256(zim_bytes).hexdigest()


def test_borden_lane_budget_cap_raises(tmp_path, monkeypatch):
    # Ruling CQ-R2: the per-lane byte cap is enforced in the pipeline
    # wiring as a loud StageError (borden.py stays pipeline-agnostic).
    from test_borden import make_borden_fixture_zim

    from compendium.manifest import load_licenses
    from compendium.pipeline import StageError, _build_borden_source_zims

    staged = tmp_path / "staging" / "borden-military-medicine"
    staged.mkdir(parents=True)
    make_borden_fixture_zim(staged / BORDEN_ZIM_NAME)
    monkeypatch.setattr("compendium.pipeline.BORDEN_BUDGET_BYTES", 10)

    with pytest.raises(StageError, match="budget"):
        _build_borden_source_zims(
            _borden_source(),
            staging_root=tmp_path / "staging",
            zims_dir=tmp_path / "zims",
            license_map=load_licenses(LICENSES),
            skip_fetch=True,
        )


# --- Wave 3, Task 4: Khan Academy channel lane (ruling W3-R4) ----------------

KHAN_DB_NAME = "c9d7f950ab6b5a1199e3d6c10d7f0103.sqlite3"

KHAN_SOURCES_YAML = """\

  - name: khan-biology
    title: Khan Academy — Biology
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://www.khanacademy.org/science/biology
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned

  - name: khan-arithmetic
    title: Khan Academy — Arithmetic
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://www.khanacademy.org/math/arithmetic
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned
"""

KHAN_NOTICE = "All Khan Academy content is available for free at www.khanacademy.org"

KHAN_MP4_A = b"\x00\x00\x00\x18ftypmp42 red blood cells lecture"
KHAN_MP4_B = b"\x00\x00\x00\x18ftypmp42 white blood cells lecture"
KHAN_MP4_C = b"\x00\x00\x00\x18ftypmp42 counting lecture"
KHAN_MP4_D = b"\x00\x00\x00\x18ftypmp42 partner lecture"
KHAN_PERSEUS = b'{"question": "practice"}'
KHAN_VTT_EN = (FIXTURES / "khan" / "8222b9b9654b120c0d6a55feb13c494d.vtt").read_bytes()
KHAN_VTT_EN_CHECKSUM = "8222b9b9654b120c0d6a55feb13c494d"


def _khan_md5(payload: bytes) -> str:
    # A file's Kolibri checksum IS the md5 of its bytes (storage name stem).
    return hashlib.md5(payload).hexdigest()


def _build_khan_channel_db(path: Path) -> Path:
    """Tiny synthetic Kolibri channel database mirroring the real v5 schema.

    Tree:

    - root (topic, level 0)
      - "Science & Engineering" (topic)
        - "Biology" (topic)
          - vid-a "Red blood cells" (video, CC BY-NC-SA) — mp4 + en vtt
          - vid-b "White blood cells" (video, CC BY-NC-SA) — mp4
          - vid-d "Partner video" (video, CC BY-NC-ND) — mp4, NEVER shipped
      - "Math" (topic)
        - "Arithmetic" (topic)
          - vid-c "Counting" (video, CC BY-NC-SA) — mp4
          - ex-a "Practice exercise" (exercise, Special Permissions) — dropped
    """
    import sqlite3 as sqlite

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite.connect(path)
    conn.executescript(
        """
        CREATE TABLE content_contentnode (
            id char(32) NOT NULL PRIMARY KEY,
            license_name varchar(50),
            title varchar(200) NOT NULL,
            description text,
            kind varchar(200) NOT NULL,
            parent_id char(32),
            tree_id integer NOT NULL,
            lft integer NOT NULL,
            rght integer NOT NULL,
            level integer NOT NULL
        );
        CREATE TABLE content_file (
            id char(32) NOT NULL PRIMARY KEY,
            checksum varchar(400) NOT NULL,
            extension varchar(40) NOT NULL,
            file_size integer,
            preset varchar(150) NOT NULL,
            contentnode_id char(32) NOT NULL,
            lang_id varchar(14)
        );
        """
    )
    nodes = [
        ("root", "", "Khan Academy (Test)", None, "topic", None, 1, 16, 0),
        ("sci", "", "Science & Engineering", None, "topic", "root", 2, 9, 1),
        ("bio", "", "Biology", None, "topic", "sci", 3, 8, 2),
        (
            "vid-a",
            "CC BY-NC-SA",
            "Red blood cells",
            "How they carry oxygen.",
            "video",
            "bio",
            4,
            5,
            3,
        ),
        (
            "vid-b",
            "CC BY-NC-SA",
            "White blood cells",
            "Immune defenders.",
            "video",
            "bio",
            6,
            7,
            3,
        ),
        (
            "vid-d",
            "CC BY-NC-ND",
            "Partner video",
            "No-derivatives partner content.",
            "video",
            "bio",
            8,
            9,
            3,
        ),
        ("math", "", "Math", None, "topic", "root", 10, 15, 1),
        ("arith", "", "Arithmetic", None, "topic", "math", 11, 14, 2),
        (
            "vid-c",
            "CC BY-NC-SA",
            "Counting",
            "Counting basics.",
            "video",
            "arith",
            12,
            13,
            3,
        ),
        (
            "ex-a",
            "Special Permissions",
            "Practice exercise",
            "College Board practice.",
            "exercise",
            "arith",
            14,
            15,
            3,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_contentnode (id, license_name, title, description,"
        " kind, parent_id, tree_id, lft, rght, level)"
        " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        nodes,
    )
    files = [
        (
            "f1",
            _khan_md5(KHAN_MP4_A),
            "mp4",
            len(KHAN_MP4_A),
            "low_res_video",
            "vid-a",
            None,
        ),
        (
            "f2",
            KHAN_VTT_EN_CHECKSUM,
            "vtt",
            len(KHAN_VTT_EN),
            "video_subtitle",
            "vid-a",
            "en",
        ),
        (
            "f3",
            _khan_md5(KHAN_MP4_B),
            "mp4",
            len(KHAN_MP4_B),
            "low_res_video",
            "vid-b",
            None,
        ),
        (
            "f4",
            _khan_md5(KHAN_MP4_D),
            "mp4",
            len(KHAN_MP4_D),
            "low_res_video",
            "vid-d",
            None,
        ),
        (
            "f5",
            _khan_md5(KHAN_MP4_C),
            "mp4",
            len(KHAN_MP4_C),
            "low_res_video",
            "vid-c",
            None,
        ),
        (
            "f6",
            _khan_md5(KHAN_PERSEUS),
            "perseus",
            len(KHAN_PERSEUS),
            "exercise",
            "ex-a",
            None,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_file (id, checksum, extension, file_size, preset,"
        " contentnode_id, lang_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        files,
    )
    conn.commit()
    conn.close()
    return path


def _khan_storage_transport():
    """Mock the Studio storage endpoint; serves fixture payloads by name."""
    import httpx

    payloads = {
        f"{_khan_md5(KHAN_MP4_A)}.mp4": KHAN_MP4_A,
        f"{KHAN_VTT_EN_CHECKSUM}.vtt": KHAN_VTT_EN,
        f"{_khan_md5(KHAN_MP4_B)}.mp4": KHAN_MP4_B,
        f"{_khan_md5(KHAN_MP4_D)}.mp4": KHAN_MP4_D,
        f"{_khan_md5(KHAN_MP4_C)}.mp4": KHAN_MP4_C,
        f"{_khan_md5(KHAN_PERSEUS)}.perseus": KHAN_PERSEUS,
    }
    requests = []

    def handler(request):
        requests.append(request.url.path)
        name = request.url.path.rsplit("/", 1)[-1]
        if name in payloads:
            return httpx.Response(200, content=payloads[name])
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    transport.requests = requests
    return transport


@pytest.fixture
def khan_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + KHAN_SOURCES_YAML)
    # The channel database is already in the pipeline cache (a previous run
    # downloaded it), so the stage works offline under --skip-fetch.
    _build_khan_channel_db(content / "cache" / "khan" / KHAN_DB_NAME)
    # Media already staged by a previous live run (md5-addressed storage
    # names): the three kept CC BY-NC-SA videos plus vid-a's subtitle.
    bio = content / "media" / "khan" / "science-engineering-biology"
    bio.mkdir(parents=True)
    (bio / f"{_khan_md5(KHAN_MP4_A)}.mp4").write_bytes(KHAN_MP4_A)
    (bio / f"{KHAN_VTT_EN_CHECKSUM}.vtt").write_bytes(KHAN_VTT_EN)
    (bio / f"{_khan_md5(KHAN_MP4_B)}.mp4").write_bytes(KHAN_MP4_B)
    arith = content / "media" / "khan" / "math-arithmetic"
    arith.mkdir(parents=True)
    (arith / f"{_khan_md5(KHAN_MP4_C)}.mp4").write_bytes(KHAN_MP4_C)
    return content, manifest_path


def test_khan_stage_builds_zim_and_stages_media(khan_content_dir, capsys):
    content, manifest_path = khan_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    zim = content / "zims" / "khan_academy_en_all_2026-12.zim"
    assert zim.is_file()

    # The license gate runs before render/stage and its kept/dropped counts
    # are logged; the dropped count includes the Special-Permissions
    # exercise (ruling W3-R4).
    khan_lines = [line for line in out.splitlines() if "[khan]" in line]
    assert any("dropped" in line for line in khan_lines)

    # One zims.json entry (schema v3) for the date-stemmed lane ZIM, plus
    # the staged media collection as a kind: media entry (hub-UX wave).
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["khan_academy_en_all_2026-12"] == {
        "name": "khan_academy_en_all_2026-12",
        "title": "Khan Academy",
        "lang": "en",
        "tiers": [1, 2],
        "source": "khan-academy",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "zim",
    }
    assert by_name["media/khan"] == {
        "name": "media/khan",
        "title": "Khan Academy",
        "lang": "en",
        "tiers": [1, 2],
        "source": "khan-academy",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "media",
    }

    # Spot-check: kept lessons render with the mandatory notice (verbatim,
    # plain text) and the staged transcript; partner (CC BY-NC-ND) and
    # Special-Permissions nodes are ABSENT from the ZIM.
    from libzim.reader import Archive

    archive = Archive(zim)
    html = bytes(
        archive.get_entry_by_path("lessons/vid-a.html").get_item().content
    ).decode()
    assert "Red blood cells" in html
    assert KHAN_NOTICE in html
    assert "count by tens" in html  # staged .vtt transcript rendered
    assert 'href="http' not in html
    assert archive.has_entry_by_path("lessons/vid-b.html")
    assert archive.has_entry_by_path("lessons/vid-c.html")
    assert not archive.has_entry_by_path("lessons/vid-d.html")
    assert not archive.has_entry_by_path("lessons/ex-a.html")

    # Media records reach the bundle manifest as kind: media with real
    # sha256 digests; the partner mp4 and the exercise are never staged.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    media_entries = [a for a in bundle["artifacts"] if a.get("kind") == "media"]
    khan_media = [a for a in media_entries if "/khan/" in a["path"]]
    names = {Path(a["path"]).name for a in khan_media}
    assert f"{_khan_md5(KHAN_MP4_A)}.mp4" in names
    assert f"{KHAN_VTT_EN_CHECKSUM}.vtt" in names
    assert f"{_khan_md5(KHAN_MP4_C)}.mp4" in names
    assert f"{_khan_md5(KHAN_MP4_D)}.mp4" not in names
    assert f"{_khan_md5(KHAN_PERSEUS)}.perseus" not in names
    for entry in khan_media:
        assert (
            entry["sha256"]
            == hashlib.sha256(Path(entry["path"]).read_bytes()).hexdigest()
        )

    # The built ZIM is a bundle artifact with lane provenance.
    zim_entry = next(
        a for a in bundle["artifacts"] if "khan_academy_en_all" in a["path"]
    )
    assert "khan" in zim_entry["provenance"]


def test_khan_stage_budget_cutoff_never_exceeds(tmp_path, monkeypatch, capsys):
    # The media budget (KHAN_BUDGET_BYTES, monkeypatched small here) stops
    # the download cleanly in topic priority order: Biology's files fit,
    # Arithmetic's video would push the total over the cap and is cut off
    # — logged, never exceeded. Pages are NOT budget-limited.
    from compendium import pipeline
    from compendium.manifest import Source

    _build_khan_channel_db(tmp_path / "cache" / "khan" / KHAN_DB_NAME)

    def source(name, url):
        return Source(
            name=name,
            title=f"Khan Academy — {name}",
            license="cc-by-nc-sa-4.0",
            url=url,
            languages=["en"],
            tiers=[1, 2],
            fetch_method="http",
            expected_sha256=None,
            redistributable=True,
            payload="api",
        )

    sources = [
        source("khan-biology", "https://www.khanacademy.org/science/biology"),
        source("khan-arithmetic", "https://www.khanacademy.org/math/arithmetic"),
    ]
    cap = len(KHAN_MP4_A) + len(KHAN_VTT_EN) + len(KHAN_MP4_B)
    monkeypatch.setattr(pipeline, "KHAN_BUDGET_BYTES", cap)

    zim_record, media_records = pipeline._stage_khan(
        sources,
        cache_root=tmp_path / "cache",
        media_root=tmp_path / "media",
        zims_dir=tmp_path / "zims",
        licenses_path=LICENSES,
        skip_fetch=False,
        skip_zim=False,
        transport=_khan_storage_transport(),
    )
    out = capsys.readouterr().out

    staged = [result.path for record in media_records for result in record["files"]]
    staged_names = {path.name for path in staged}
    assert f"{_khan_md5(KHAN_MP4_A)}.mp4" in staged_names
    assert f"{_khan_md5(KHAN_MP4_B)}.mp4" in staged_names
    # Arithmetic's video is past the cap: cut off, and the cutoff is logged.
    assert f"{_khan_md5(KHAN_MP4_C)}.mp4" not in staged_names
    assert "cutoff" in out
    # The partner (CC BY-NC-ND) mp4 is never even requested.
    assert f"{_khan_md5(KHAN_MP4_D)}.mp4" not in staged_names
    # Never exceed the cap.
    assert sum(path.stat().st_size for path in staged) <= cap
    (media_record,) = media_records
    assert media_record["status"] == "staged"
    assert media_record["bytes"] == sum(path.stat().st_size for path in staged)

    # The ZIM is still built and still carries EVERY kept lesson page —
    # the budget caps media staging, not the offline catalog.
    from libzim.reader import Archive

    archive = Archive(zim_record["path"])
    assert zim_record["path"].name == "khan_academy_en_all_2026-12.zim"
    assert archive.has_entry_by_path("lessons/vid-c.html")
    assert not archive.has_entry_by_path("lessons/vid-d.html")


def test_khan_skip_fetch_without_cached_channel_db_fails(khan_content_dir, capsys):
    # Offline mode is strict for the khan lane too: a missing cached
    # channel database is a loud stage failure, never a download.
    content, manifest_path = khan_content_dir
    (content / "cache" / "khan" / KHAN_DB_NAME).unlink()

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "khan" in err


# --- University pack, Task 3: Khan Academy (Español) lane ---------------------

KHAN_ES_DB_NAME = "c1f2b7e6ac9f56a2bb44fa7a48b66dce.sqlite3"

KHAN_ES_SOURCES_YAML = """\

  - name: khan-es-biology
    title: Khan Academy (ES) — Biología
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://es.khanacademy.org/science/biology-lessons
    languages: [es]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned

  - name: khan-es-arithmetic
    title: Khan Academy (ES) — Aritmética
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://es.khanacademy.org/math/arithmetic
    languages: [es]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned

  - name: khan-es-pre-algebra
    title: Khan Academy (ES) — Preálgebra
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://es.khanacademy.org/math/pre-algebra
    languages: [es]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned

  - name: khan-es-algebra-1
    title: Khan Academy (ES) — Álgebra I
    content_type: course
    license: cc-by-nc-sa-4.0
    url: https://es.khanacademy.org/math/algebra
    languages: [es]
    tiers: [1, 2]
    fetch_method: http
    payload: api
    expected_sha256: null
    redistributable: true
    update_policy: pinned
"""

KHAN_ES_MP4_A = b"\x00\x00\x00\x18ftypmp42 la c\xc3\xa9lula lecci\xc3\xb3n"
KHAN_ES_MP4_C = b"\x00\x00\x00\x18ftypmp42 sumar lecci\xc3\xb3n"
KHAN_ES_MP4_D = b"\x00\x00\x00\x18ftypmp42 video de socio"
KHAN_ES_MP4_E = b"\x00\x00\x00\x18ftypmp42 n\xc3\xbameros negativos"
KHAN_ES_MP4_F = b"\x00\x00\x00\x18ftypmp42 variables"
KHAN_ES_PERSEUS = b'{"pregunta": "practica"}'


def _build_khan_es_channel_db(path: Path) -> Path:
    """Tiny synthetic ES Kolibri channel database (mirrors the EN fixture).

    Tree:

    - root (topic, level 0)
      - "Ciencia" (topic)
        - "Lecciones de biología" (topic)
          - vid-es-a "La célula" (video, CC BY-NC-SA) — mp4 + es vtt
          - vid-es-d "Video de socio" (video, CC BY-NC-ND) — mp4, NEVER shipped
      - "Matemáticas" (topic)
        - "Aritmética" (topic)
          - vid-es-c "Sumar" (video, CC BY-NC-SA) — mp4
          - ex-es-a "Ejercicio de práctica" (exercise, Special Permissions) — dropped
        - "Preálgebra" (topic)
          - vid-es-e "Números negativos" (video, CC BY-NC-SA) — mp4
        - "Álgebra I" (topic)
          - vid-es-f "Variables" (video, CC BY-NC-SA) — mp4
    """
    import sqlite3 as sqlite

    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite.connect(path)
    conn.executescript(
        """
        CREATE TABLE content_contentnode (
            id char(32) NOT NULL PRIMARY KEY,
            license_name varchar(50),
            title varchar(200) NOT NULL,
            description text,
            kind varchar(200) NOT NULL,
            parent_id char(32),
            tree_id integer NOT NULL,
            lft integer NOT NULL,
            rght integer NOT NULL,
            level integer NOT NULL
        );
        CREATE TABLE content_file (
            id char(32) NOT NULL PRIMARY KEY,
            checksum varchar(400) NOT NULL,
            extension varchar(40) NOT NULL,
            file_size integer,
            preset varchar(150) NOT NULL,
            contentnode_id char(32) NOT NULL,
            lang_id varchar(14)
        );
        """
    )
    nodes = [
        ("root", "", "Khan Academy (Español)", None, "topic", None, 1, 20, 0),
        ("ciencia", "", "Ciencia", None, "topic", "root", 2, 9, 1),
        ("biologia", "", "Lecciones de biología", None, "topic", "ciencia", 3, 8, 2),
        (
            "vid-es-a",
            "CC BY-NC-SA",
            "La célula",
            "La unidad de la vida.",
            "video",
            "biologia",
            4,
            5,
            3,
        ),
        (
            "vid-es-d",
            "CC BY-NC-ND",
            "Video de socio",
            "Contenido de socio sin derivados.",
            "video",
            "biologia",
            6,
            7,
            3,
        ),
        ("matematicas", "", "Matemáticas", None, "topic", "root", 10, 19, 1),
        ("aritmetica", "", "Aritmética", None, "topic", "matematicas", 11, 14, 2),
        (
            "vid-es-c",
            "CC BY-NC-SA",
            "Sumar",
            "Sumar básico.",
            "video",
            "aritmetica",
            12,
            13,
            3,
        ),
        (
            "ex-es-a",
            "Special Permissions",
            "Ejercicio de práctica",
            "Práctica de College Board.",
            "exercise",
            "aritmetica",
            14,
            15,
            3,
        ),
        ("prealgebra", "", "Preálgebra", None, "topic", "matematicas", 15, 17, 2),
        (
            "vid-es-e",
            "CC BY-NC-SA",
            "Números negativos",
            "Introducción a los negativos.",
            "video",
            "prealgebra",
            16,
            17,
            3,
        ),
        ("algebra1", "", "Álgebra I", None, "topic", "matematicas", 18, 19, 2),
        (
            "vid-es-f",
            "CC BY-NC-SA",
            "Variables",
            "Qué es una variable.",
            "video",
            "algebra1",
            18,
            19,
            3,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_contentnode (id, license_name, title, description,"
        " kind, parent_id, tree_id, lft, rght, level)"
        " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        nodes,
    )
    files = [
        (
            "f1",
            _khan_md5(KHAN_ES_MP4_A),
            "mp4",
            len(KHAN_ES_MP4_A),
            "low_res_video",
            "vid-es-a",
            None,
        ),
        (
            "f2",
            KHAN_VTT_EN_CHECKSUM,
            "vtt",
            len(KHAN_VTT_EN),
            "video_subtitle",
            "vid-es-a",
            "es",
        ),
        (
            "f3",
            _khan_md5(KHAN_ES_MP4_D),
            "mp4",
            len(KHAN_ES_MP4_D),
            "low_res_video",
            "vid-es-d",
            None,
        ),
        (
            "f4",
            _khan_md5(KHAN_ES_MP4_C),
            "mp4",
            len(KHAN_ES_MP4_C),
            "low_res_video",
            "vid-es-c",
            None,
        ),
        (
            "f5",
            _khan_md5(KHAN_ES_PERSEUS),
            "perseus",
            len(KHAN_ES_PERSEUS),
            "exercise",
            "ex-es-a",
            None,
        ),
        (
            "f6",
            _khan_md5(KHAN_ES_MP4_E),
            "mp4",
            len(KHAN_ES_MP4_E),
            "low_res_video",
            "vid-es-e",
            None,
        ),
        (
            "f7",
            _khan_md5(KHAN_ES_MP4_F),
            "mp4",
            len(KHAN_ES_MP4_F),
            "low_res_video",
            "vid-es-f",
            None,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_file (id, checksum, extension, file_size, preset,"
        " contentnode_id, lang_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        files,
    )
    conn.commit()
    conn.close()
    return path


def _khan_es_storage_transport():
    """Mock the Studio storage endpoint; serves ES fixture payloads by name."""
    import httpx

    payloads = {
        f"{_khan_md5(KHAN_ES_MP4_A)}.mp4": KHAN_ES_MP4_A,
        f"{KHAN_VTT_EN_CHECKSUM}.vtt": KHAN_VTT_EN,
        f"{_khan_md5(KHAN_ES_MP4_D)}.mp4": KHAN_ES_MP4_D,
        f"{_khan_md5(KHAN_ES_MP4_C)}.mp4": KHAN_ES_MP4_C,
        f"{_khan_md5(KHAN_ES_PERSEUS)}.perseus": KHAN_ES_PERSEUS,
        f"{_khan_md5(KHAN_ES_MP4_E)}.mp4": KHAN_ES_MP4_E,
        f"{_khan_md5(KHAN_ES_MP4_F)}.mp4": KHAN_ES_MP4_F,
    }

    def handler(request):
        name = request.url.path.rsplit("/", 1)[-1]
        if name in payloads:
            return httpx.Response(200, content=payloads[name])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def khan_es_content_dir(content_dir):
    from compendium.khan import _topic_slug

    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + KHAN_ES_SOURCES_YAML)
    # The ES channel database is already in the pipeline cache (a previous
    # run downloaded it), so the stage works offline under --skip-fetch.
    _build_khan_es_channel_db(content / "cache" / "khan-es" / KHAN_ES_DB_NAME)
    # Media already staged by a previous live run (md5-addressed storage
    # names): the four kept CC BY-NC-SA videos plus vid-es-a's subtitle.
    bio = content / "media" / "khan-es" / _topic_slug("Ciencia/Lecciones de biología")
    bio.mkdir(parents=True)
    (bio / f"{_khan_md5(KHAN_ES_MP4_A)}.mp4").write_bytes(KHAN_ES_MP4_A)
    (bio / f"{KHAN_VTT_EN_CHECKSUM}.vtt").write_bytes(KHAN_VTT_EN)
    arith = content / "media" / "khan-es" / _topic_slug("Matemáticas/Aritmética")
    arith.mkdir(parents=True)
    (arith / f"{_khan_md5(KHAN_ES_MP4_C)}.mp4").write_bytes(KHAN_ES_MP4_C)
    pre = content / "media" / "khan-es" / _topic_slug("Matemáticas/Preálgebra")
    pre.mkdir(parents=True)
    (pre / f"{_khan_md5(KHAN_ES_MP4_E)}.mp4").write_bytes(KHAN_ES_MP4_E)
    alg = content / "media" / "khan-es" / _topic_slug("Matemáticas/Álgebra I")
    alg.mkdir(parents=True)
    (alg / f"{_khan_md5(KHAN_ES_MP4_F)}.mp4").write_bytes(KHAN_ES_MP4_F)
    return content, manifest_path


def test_khan_es_stage_builds_zims_and_stages_media(khan_es_content_dir, capsys):
    content, manifest_path = khan_es_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # One date-stemmed ZIM per khan-es-* source (the EN lane builds a
    # single _all_ ZIM; the ES lane is per-topic).
    for slug in ("biology", "arithmetic", "pre_algebra", "algebra_1"):
        assert (content / "zims" / f"khan_academy_es_{slug}_2026-12.zim").is_file()

    # The license gate runs before render/stage and its kept/dropped counts
    # are logged; the dropped count includes the Special-Permissions
    # exercise (ruling W3-R4 applies to the ES lane unchanged).
    khan_lines = [line for line in out.splitlines() if "[khan-es]" in line]
    assert any("dropped" in line for line in khan_lines)

    # One zims.json entry per topic ZIM plus the staged media collection.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["khan_academy_es_biology_2026-12"] == {
        "name": "khan_academy_es_biology_2026-12",
        "title": "Khan Academy (ES) — Biología",
        "lang": "es",
        "tiers": [1, 2],
        "source": "khan-es-biology",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "zim",
    }
    assert by_name["media/khan-es"] == {
        "name": "media/khan-es",
        "title": "Khan Academy (Español)",
        "lang": "es",
        "tiers": [1, 2],
        "source": "khan-academy-es",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "media",
    }

    # Spot-check: kept lessons render with the mandatory Khan notice
    # verbatim and the staged transcript; partner (CC BY-NC-ND) and
    # Special-Permissions nodes are ABSENT from every topic ZIM.
    from libzim.reader import Archive

    biology = Archive(content / "zims" / "khan_academy_es_biology_2026-12.zim")
    html = bytes(
        biology.get_entry_by_path("lessons/vid-es-a.html").get_item().content
    ).decode()
    assert "La célula" in html
    assert KHAN_NOTICE in html
    assert "count by tens" in html  # staged .vtt transcript rendered
    assert 'href="http' not in html
    assert not biology.has_entry_by_path("lessons/vid-es-d.html")
    arithmetic = Archive(content / "zims" / "khan_academy_es_arithmetic_2026-12.zim")
    assert arithmetic.has_entry_by_path("lessons/vid-es-c.html")
    assert not arithmetic.has_entry_by_path("lessons/ex-es-a.html")
    pre_algebra = Archive(content / "zims" / "khan_academy_es_pre_algebra_2026-12.zim")
    assert pre_algebra.has_entry_by_path("lessons/vid-es-e.html")
    algebra_1 = Archive(content / "zims" / "khan_academy_es_algebra_1_2026-12.zim")
    assert algebra_1.has_entry_by_path("lessons/vid-es-f.html")

    # Media records reach the bundle manifest as kind: media under
    # media/khan-es/; the partner mp4 and the exercise are never staged.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    media_entries = [a for a in bundle["artifacts"] if a.get("kind") == "media"]
    khan_es_media = [a for a in media_entries if "/khan-es/" in a["path"]]
    names = {Path(a["path"]).name for a in khan_es_media}
    assert f"{_khan_md5(KHAN_ES_MP4_A)}.mp4" in names
    assert f"{KHAN_VTT_EN_CHECKSUM}.vtt" in names
    assert f"{_khan_md5(KHAN_ES_MP4_C)}.mp4" in names
    assert f"{_khan_md5(KHAN_ES_MP4_E)}.mp4" in names
    assert f"{_khan_md5(KHAN_ES_MP4_F)}.mp4" in names
    assert f"{_khan_md5(KHAN_ES_MP4_D)}.mp4" not in names
    assert f"{_khan_md5(KHAN_ES_PERSEUS)}.perseus" not in names
    for entry in khan_es_media:
        assert (
            entry["sha256"]
            == hashlib.sha256(Path(entry["path"]).read_bytes()).hexdigest()
        )

    # Each topic ZIM is a bundle artifact with lane provenance.
    zim_entry = next(
        a for a in bundle["artifacts"] if "khan_academy_es_biology" in a["path"]
    )
    assert "khan-es" in zim_entry["provenance"]


def test_khan_es_selector_miss_fails_loudly(tmp_path):
    # Review Focus 2: a topic selector that matches zero nodes in the
    # channel database is a loud StageError naming the selector — never a
    # silently empty ZIM.
    from compendium import pipeline
    from compendium.manifest import Source
    from compendium.pipeline import StageError

    db_path = _build_khan_es_channel_db(
        tmp_path / "cache" / "khan-es" / KHAN_ES_DB_NAME
    )
    conn = sqlite3.connect(db_path)
    conn.execute("DELETE FROM content_contentnode WHERE id IN ('algebra1', 'vid-es-f')")
    conn.commit()
    conn.close()

    sources = [
        Source(
            name="khan-es-algebra-1",
            title="Khan Academy (ES) — Álgebra I",
            license="cc-by-nc-sa-4.0",
            url="https://es.khanacademy.org/math/algebra",
            languages=["es"],
            tiers=[1, 2],
            fetch_method="http",
            expected_sha256=None,
            redistributable=True,
            payload="api",
        )
    ]
    with pytest.raises(StageError, match=r"Matemáticas/Álgebra I"):
        pipeline._stage_khan_es(
            sources,
            cache_root=tmp_path / "cache",
            media_root=tmp_path / "media",
            zims_dir=tmp_path / "zims",
            licenses_path=LICENSES,
            skip_fetch=True,
            skip_zim=False,
            transport=_khan_es_storage_transport(),
        )


# --- University pack, Task 4: appliance Kolibri payload -----------------------

UNIVERSITY_PEX_NAME = "kolibri-0.19.5.pex"
KOLIBRI_PEX_BYTES = b"#!/usr/bin/env python3\n# fake pinned pex for tests\n"

UNIVERSITY_KOLIBRI_YAML = f"""\

  - name: university-kolibri
    title: Kolibri Learning Platform 0.19.5 (pinned runtime)
    content_type: reference
    license: mit
    url: https://github.com/learningequality/kolibri/releases/download/v0.19.5/{UNIVERSITY_PEX_NAME}
    languages: [en]
    tiers: [1, 2]
    fetch_method: http
    payload: tool
    expected_sha256: null
    redistributable: true
    update_policy: pinned
"""


def _university_tool_source():
    from compendium.manifest import Source

    return Source(
        name="university-kolibri",
        title="Kolibri Learning Platform 0.19.5 (pinned runtime)",
        license="mit",
        url=(
            "https://github.com/learningequality/kolibri/releases/download/"
            f"v0.19.5/{UNIVERSITY_PEX_NAME}"
        ),
        languages=["en"],
        tiers=[1, 2],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        payload="tool",
    )


def _khan_lane_source(name):
    from compendium.manifest import Source

    lang = "es" if name.startswith("khan-es-") else "en"
    return Source(
        name=name,
        title=f"Khan Academy — {name}",
        license="cc-by-nc-sa-4.0",
        url="https://www.khanacademy.org/",
        languages=[lang],
        tiers=[1, 2],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        payload="api",
    )


@pytest.fixture
def university_content_dir(khan_content_dir, khan_es_content_dir):
    # Both khan fixtures extend the same content_dir (EN + ES sources,
    # cached channel dbs, staged media); the university stage adds the
    # tool source and the pinned pex already sitting in its cache spot.
    content, manifest_path = khan_content_dir
    manifest_path.write_text(manifest_path.read_text() + UNIVERSITY_KOLIBRI_YAML)
    pex = content / "university" / UNIVERSITY_PEX_NAME
    pex.parent.mkdir(parents=True)
    pex.write_bytes(KOLIBRI_PEX_BYTES)
    return content, manifest_path


def _channel_node_ids(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return {
            row[0] for row in conn.execute("SELECT id FROM content_contentnode")
        }
    finally:
        conn.close()


def test_university_stage_emits_filtered_channels_needed_lists_and_pex(
    university_content_dir, capsys
):
    from compendium.channel_emit import verify_channel_integrity

    content, manifest_path = university_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out
    university_lines = [line for line in out.splitlines() if "[university]" in line]
    assert any("dropped" in line for line in university_lines)

    university = content / "university"

    # Filtered, integrity-verified channel dbs: only CC BY-NC-SA content
    # (plus license-less topics) survives; partner and Special-Permissions
    # nodes never reach the appliance (ruling W3-R4).
    en_db = university / "channels" / KHAN_DB_NAME
    es_db = university / "channels" / KHAN_ES_DB_NAME
    for db in (en_db, es_db):
        assert db.is_file()
        verify_channel_integrity(db)
        conn = sqlite3.connect(db)
        licenses = {
            row[0] or "" for row in conn.execute(
                "SELECT DISTINCT license_name FROM content_contentnode"
            )
        }
        conn.close()
        assert licenses <= {"", "CC BY-NC-SA"}
    en_ids = _channel_node_ids(en_db)
    assert {"vid-a", "vid-b", "vid-c"} <= en_ids
    assert "vid-d" not in en_ids
    assert "ex-a" not in en_ids
    es_ids = _channel_node_ids(es_db)
    assert {"vid-es-a", "vid-es-c", "vid-es-e", "vid-es-f"} <= es_ids
    assert "vid-es-d" not in es_ids
    assert "ex-es-a" not in es_ids

    # Needed-checksum lists: sorted, one per line, exactly the checksums
    # the filtered channels still reference.
    needed_en = (university / "needed-en.txt").read_text().splitlines()
    assert needed_en == sorted(
        {
            _khan_md5(KHAN_MP4_A),
            KHAN_VTT_EN_CHECKSUM,
            _khan_md5(KHAN_MP4_B),
            _khan_md5(KHAN_MP4_C),
        }
    )
    needed_es = (university / "needed-es.txt").read_text().splitlines()
    assert needed_es == sorted(
        {
            _khan_md5(KHAN_ES_MP4_A),
            KHAN_VTT_EN_CHECKSUM,
            _khan_md5(KHAN_ES_MP4_C),
            _khan_md5(KHAN_ES_MP4_E),
            _khan_md5(KHAN_ES_MP4_F),
        }
    )

    # The pinned runtime rides the fetch cache; the sha256 is recorded in
    # the bundle manifest (backfilled into manifest.yaml at first live
    # fetch, Task 6).
    pex = university / UNIVERSITY_PEX_NAME
    assert pex.read_bytes() == KOLIBRI_PEX_BYTES

    # The import manifest maps every staged needed file to its Kolibri
    # storage relpath; the media trees are named for provisioning.
    manifest_lines = [
        line
        for line in (university / "import-manifest.tsv").read_text().splitlines()
        if not line.startswith("#")
    ]
    checksum_a = _khan_md5(KHAN_MP4_A)
    assert (
        f"media/khan/science-engineering-biology/{checksum_a}.mp4"
        f"\t{checksum_a[0]}/{checksum_a[1]}/{checksum_a}.mp4"
    ) in manifest_lines
    checksum_es = _khan_md5(KHAN_ES_MP4_F)
    assert any(
        line.endswith(f"\t{checksum_es[0]}/{checksum_es[1]}/{checksum_es}.mp4")
        and line.startswith("media/khan-es/")
        for line in manifest_lines
    )
    assert (university / "media-sources.txt").read_text() == (
        "media/khan\nmedia/khan-es\n"
    )

    # zims.json stays a content catalog: the tool payload is never
    # cataloged (same posture as the borden build input).
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    assert not any(
        "kolibri" in entry["name"] or "university" in entry["name"]
        for entry in catalog
    )

    # The payload is covered by the bundle manifest with real digests.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    pex_entry = next(a for a in bundle["artifacts"] if UNIVERSITY_PEX_NAME in a["path"])
    assert pex_entry["sha256"] == hashlib.sha256(KOLIBRI_PEX_BYTES).hexdigest()
    assert pex_entry.get("kind") not in ("zim", "media")
    channel_entry = next(
        a for a in bundle["artifacts"] if KHAN_DB_NAME in a["path"]
    )
    assert "channel" in channel_entry["provenance"]


def test_university_stage_skipped_without_tool_source(khan_content_dir):
    # No university-kolibri source -> the stage is inert and demands
    # nothing (not even the ES channel db).
    content, manifest_path = khan_content_dir
    assert run_without_skip_zim(content, manifest_path) == 0
    assert not (content / "university").exists()


def test_university_stage_missing_cached_channel_db_fails(tmp_path):
    # The stage reuses the khan lanes' fetch cache and never re-downloads:
    # a missing cached db is a loud StageError.
    from compendium import pipeline
    from compendium.pipeline import StageError

    _build_khan_channel_db(tmp_path / "cache" / "khan" / KHAN_DB_NAME)
    sources = [
        _university_tool_source(),
        _khan_lane_source("khan-biology"),
        _khan_lane_source("khan-es-biology"),
    ]
    with pytest.raises(StageError, match="c1f2b7e6"):
        pipeline._stage_university(
            sources,
            cache_root=tmp_path / "cache",
            content_dir=tmp_path,
            skip_fetch=True,
            skip_zim=False,
        )


def test_university_stage_skip_zim_skips(tmp_path):
    from compendium import pipeline

    assert (
        pipeline._stage_university(
            [_university_tool_source()],
            cache_root=tmp_path / "cache",
            content_dir=tmp_path,
            skip_fetch=True,
            skip_zim=True,
        )
        == []
    )


def test_university_stage_missing_pex_offline_fails(tmp_path):
    # Offline mode is strict for the runtime too: no staged pex, no
    # network -> loud StageError, never a silent download.
    from compendium import pipeline
    from compendium.pipeline import StageError

    _build_khan_channel_db(tmp_path / "cache" / "khan" / KHAN_DB_NAME)
    _build_khan_es_channel_db(tmp_path / "cache" / "khan-es" / KHAN_ES_DB_NAME)
    sources = [
        _university_tool_source(),
        _khan_lane_source("khan-biology"),
        _khan_lane_source("khan-es-biology"),
    ]
    with pytest.raises(StageError, match="skip-fetch"):
        pipeline._stage_university(
            sources,
            cache_root=tmp_path / "cache",
            content_dir=tmp_path,
            skip_fetch=True,
            skip_zim=False,
        )


def test_university_stage_missing_media_collected_not_fatal(tmp_path, capsys):
    # Media-budget cutoffs and stale-checksum 404s leave needed files
    # unstaged: the import manifest simply omits them (Kolibri shows the
    # lesson without that file), and the omission is logged.
    from compendium import pipeline

    _build_khan_channel_db(tmp_path / "cache" / "khan" / KHAN_DB_NAME)
    _build_khan_es_channel_db(tmp_path / "cache" / "khan-es" / KHAN_ES_DB_NAME)
    pex = tmp_path / "university" / UNIVERSITY_PEX_NAME
    pex.parent.mkdir(parents=True)
    pex.write_bytes(KOLIBRI_PEX_BYTES)
    # Only one EN media file is staged; everything else is missing.
    checksum_a = _khan_md5(KHAN_MP4_A)
    staged = tmp_path / "media" / "khan" / "science-engineering-biology"
    staged.mkdir(parents=True)
    (staged / f"{checksum_a}.mp4").write_bytes(KHAN_MP4_A)

    artifacts = pipeline._stage_university(
        [
            _university_tool_source(),
            _khan_lane_source("khan-biology"),
            _khan_lane_source("khan-es-biology"),
        ],
        cache_root=tmp_path / "cache",
        content_dir=tmp_path,
        skip_fetch=True,
        skip_zim=False,
    )
    out = capsys.readouterr().out
    assert "missing" in out

    manifest_lines = [
        line
        for line in (tmp_path / "university" / "import-manifest.tsv")
        .read_text()
        .splitlines()
        if not line.startswith("#")
    ]
    assert manifest_lines == [
        (
            f"media/khan/science-engineering-biology/{checksum_a}.mp4"
            f"\t{checksum_a[0]}/{checksum_a[1]}/{checksum_a}.mp4"
        )
    ]
    assert any(a["path"].name == "import-manifest.tsv" for a in artifacts)


# --- Content tranche 2, Task 5: LibreTexts Español audited lane --------------

LIBRETEXTS_SOURCE_YAML = """\

  - name: libretexts-microbiologia-es
    title: "LibreTexts Español: Microbiología (Sin límites)"
    payload: libretexts-book
    content_type: textbook
    license: cc-by-sa-4.0
    url: https://espanol.libretexts.org/Bookshelves/Biologia/Microbiologia/Libro%3A_Microbiolog%C3%ADa_(Sin_l%C3%ADmites)
    languages: [es]
    tiers: [2, 3]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""

LIBRETEXTS_COVER_URL = (
    "https://espanol.libretexts.org/Bookshelves/Biologia/Microbiologia/"
    "Libro%3A_Microbiolog%C3%ADa_(Sin_l%C3%ADmites)"
)
LIBRETEXTS_EXPORT_PDF = b"%PDF-1.7 fake whole-book export for the pipeline test"
LIBRETEXTS_EXPORT_SHA256 = hashlib.sha256(LIBRETEXTS_EXPORT_PDF).hexdigest()


def _libretexts_page_html(url: str, title: str, license_href: str) -> str:
    return f"""<!DOCTYPE html>
<html><head><title>{title}</title></head><body>
<div class="autoattribution"><p>This page titled
<a class="internal mt-self-link" href="{url}">{title}</a>
was last modified on Sat, 29 Oct 2022 23:38:48 GMT and is shared under a
<a rel="nofollow" href="{license_href}" target="_blank">CC</a> license and was
authored, remixed, and/or curated by LibreTexts. </p></div>
</body></html>
"""


LIBRETEXTS_PAGES = [
    (LIBRETEXTS_COVER_URL, "Libro: Microbiología (Sin límites)"),
    (f"{LIBRETEXTS_COVER_URL}/1%3A_Introducci%C3%B3n", "1: Introducción"),
    (f"{LIBRETEXTS_COVER_URL}/zz%3A_Back_Matter", "zz: Back Matter"),
]


@pytest.fixture
def libretexts_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + LIBRETEXTS_SOURCE_YAML)
    # A previous live run staged the audited page set + the export PDF, so
    # the zims stage works from cache under --skip-fetch.
    staged = content / "staging" / "libretexts-microbiologia-es"
    pages_dir = staged / "pages"
    pages_dir.mkdir(parents=True)
    index = []
    for i, (url, title) in enumerate(LIBRETEXTS_PAGES):
        name = f"{i:04d}.html"
        (pages_dir / name).write_text(
            _libretexts_page_html(
                url, title, "https://creativecommons.org/licenses/by-sa/4.0"
            )
        )
        index.append({"url": url, "title": title, "file": name})
    (pages_dir / "pages.jsonl").write_text(
        "".join(json.dumps(entry) + "\n" for entry in index)
    )
    (staged / "libretexts-microbiologia-es.pdf").write_bytes(LIBRETEXTS_EXPORT_PDF)
    return content, manifest_path


def _fake_build_pdf_zim(monkeypatch):
    built = {}

    def fake_build(pdf_paths, title, lang, out_path, **kwargs):
        built["pdf_paths"] = [Path(p) for p in pdf_paths]
        built["title"] = title
        built["lang"] = lang
        built["kwargs"] = kwargs
        built["out_path"] = Path(out_path)
        out_path = Path(out_path)
        out_path.write_bytes(b"fake built libretexts zim")
        return out_path

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)
    return built


def test_zims_stage_builds_libretexts_zim_after_audit_pass(
    libretexts_content_dir, monkeypatch, capsys
):
    content, manifest_path = libretexts_content_dir
    built = _fake_build_pdf_zim(monkeypatch)

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # ONE PDF ZIM, built from the staged export after the audit pass.
    assert [p.name for p in built["pdf_paths"]] == ["libretexts-microbiologia-es.pdf"]
    assert built["out_path"].name == "libretexts_microbiologia_es_2026-12.zim"
    assert built["out_path"].parent == content / "zims"
    assert built["title"] == "LibreTexts Español: Microbiología (Sin límites)"
    assert built["lang"] == "es"
    assert "libretexts-microbiologia-es" in out
    assert "audit" in out
    assert "cc-by-sa-4.0" in out

    # The audit census appears in the index attribution footer.
    assert "cc-by-sa-4.0" in built["kwargs"]["attribution"]

    # One zims.json entry (schema v3) for the built book ZIM.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    by_name = {entry["name"]: entry for entry in catalog}
    assert by_name["libretexts_microbiologia_es_2026-12"] == {
        "name": "libretexts_microbiologia_es_2026-12",
        "title": "LibreTexts Español: Microbiología (Sin límites)",
        "lang": "es",
        "tiers": [2, 3],
        "source": "libretexts-microbiologia-es",
        "license_name": "CC BY-SA 4.0",
        "type": "textbook",
        "kind": "zim",
    }

    # The bundle manifest records the built ZIM with provenance.
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    entries = [
        a for a in bundle["artifacts"] if "libretexts_microbiologia" in a["path"]
    ]
    assert len(entries) == 1
    assert "libretexts-microbiologia-es" in entries[0]["provenance"]


def test_zims_stage_no_zim_on_audit_failure(
    libretexts_content_dir, monkeypatch, capsys
):
    # The license filter before consumers, pinned end to end: one staged
    # page under a CC BY-NC-ND footer fails the audit loudly, and NO ZIM
    # is built (the ZIM build never runs).
    content, manifest_path = libretexts_content_dir
    built = _fake_build_pdf_zim(monkeypatch)
    pages_dir = content / "staging" / "libretexts-microbiologia-es" / "pages"
    index = (pages_dir / "pages.jsonl").read_text().splitlines()
    first = json.loads(index[1])
    (pages_dir / first["file"]).write_text(
        _libretexts_page_html(
            first["url"],
            "1: Introducción",
            "https://creativecommons.org/licenses/by-nc-nd/4.0",
        )
    )

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "1: Introducción" in err
    assert "cc-by-nc-nd-4.0" in err
    assert not built
    assert not (content / "zims" / "libretexts_microbiologia_es_2026-12.zim").exists()


def test_libretexts_skip_fetch_with_missing_staged_pages_fails(
    libretexts_content_dir, capsys
):
    # Offline mode is strict: without the staged audited page set the lane
    # fails loudly, never a download, never a silent skip.
    content, manifest_path = libretexts_content_dir
    shutil.rmtree(content / "staging" / "libretexts-microbiologia-es")

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "zims" in err
    assert "libretexts-microbiologia-es" in err


def test_libretexts_lane_fetches_pages_and_export_with_mock_transport(
    content_dir, monkeypatch, tmp_path
):
    # A live (mock-transport) run stages the page set + export through the
    # fetch machinery, audits, and builds — the OCW lane test pattern.
    import dataclasses

    import httpx

    from compendium.libretexts import EXPORT_API_BASE
    from compendium.manifest import load_licenses, load_manifest
    from compendium.pipeline import _build_libretexts_source_zims

    pages = {
        url: _libretexts_page_html(
            url, title, "https://creativecommons.org/licenses/by-sa/4.0"
        )
        for url, title in LIBRETEXTS_PAGES
    }
    # The cover links its children; BFS discovers the rest of the book.
    cover_url, children = LIBRETEXTS_PAGES[0][0], LIBRETEXTS_PAGES[1:]
    pages[cover_url] = pages[cover_url].replace(
        "</body>",
        "<ul>"
        + "".join(f'<li><a href="{url}">{title}</a></li>' for url, title in children)
        + "</ul></body>",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        if url == f"{EXPORT_API_BASE}/job":
            return httpx.Response(200, json={"data": {"id": "job-9"}})
        if url == f"{EXPORT_API_BASE}/job/job-9":
            return httpx.Response(
                200, json={"data": {"status": "finished", "bookID": "es-9"}}
            )
        if url == f"{EXPORT_API_BASE}/download/es-9/pdf":
            return httpx.Response(200, content=LIBRETEXTS_EXPORT_PDF)
        return httpx.Response(404, text="not found")

    def fake_build(pdf_paths, title, lang, out_path, **kw):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake zim")
        return out_path

    monkeypatch.setattr("compendium.zim.build_pdf_zim", fake_build)

    _, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + LIBRETEXTS_SOURCE_YAML)
    (source,) = [
        s
        for s in load_manifest(manifest_path, LICENSES)
        if s.name == "libretexts-microbiologia-es"
    ]

    record = _build_libretexts_source_zims(
        dataclasses.replace(
            source, sha256={"libretexts-microbiologia-es.pdf": LIBRETEXTS_EXPORT_SHA256}
        ),
        staging_root=tmp_path / "staging",
        zims_dir=tmp_path / "zims",
        license_map=load_licenses(LICENSES),
        skip_fetch=False,
        transport=httpx.MockTransport(handler),
    )

    assert record["path"].name == "libretexts_microbiologia_es_2026-12.zim"
    assert record["source"] == "libretexts-microbiologia-es"
    assert record["lang"] == "es"
    assert len(record["sha256"]) == 64
    staged = tmp_path / "staging" / "libretexts-microbiologia-es"
    assert (staged / "libretexts-microbiologia-es.pdf").is_file()
    assert (staged / "pages" / "pages.jsonl").is_file()
    (input_result,) = record["inputs"]
    assert input_result.sha256 == LIBRETEXTS_EXPORT_SHA256
    assert not input_result.from_cache


# --- Content tranche 2, Task 6: Sphere resources on-demand pack -------------

SPHERE_RESOURCES_URL = "https://spherestandards.org/resources"

SPHERE_SOURCE_YAML = """

  - name: sphere-resources
    title: "Sphere resources: humanitarian minimum standards (CC BY 4.0 subset)"
    payload: sphere-resource
    content_type: guideline
    license: cc-by-4.0
    urls:
      - "https://spherestandards.org/resources/sphere-for-assessments/#sphere-for-assessments.html"
      - "https://web.archive.org/web/20261022083707id_/https://spherestandards.org/resources/sphere-for-assessments/#sphere-for-assessments.html"
      - "https://sphere-standards-media.s3.eu-central-1.amazonaws.com/app/uploads/2018/10/20165903/sphere-for-assessments.pdf#sphere-for-assessments.pdf"
      - "https://web.archive.org/web/20261117225024id_/https://sphere-standards-media.s3.eu-central-1.amazonaws.com/app/uploads/2018/10/20165903/sphere-for-assessments.pdf#sphere-for-assessments.pdf"
      - "https://spherestandards.org/resources/inee-english/#inee-english.html"
      - "https://web.archive.org/web/20241009221051id_/https://spherestandards.org/resources/inee-english/#inee-english.html"
      - "https://spherestandards.org/wp-content/uploads/INEE-Minimum-Standards-2024-v2.2_EN.pdf#inee-english.pdf"
      - "https://web.archive.org/web/20241009221051id_/https://spherestandards.org/wp-content/uploads/INEE-Minimum-Standards-2024-v2.2_EN.pdf#inee-english.pdf"
      - "https://spherestandards.org/resources/handbook-2018/#sphere-handbook-2018.html"
      - "https://web.archive.org/web/20250722200849id_/https://spherestandards.org/resources/handbook-2018/#sphere-handbook-2018.html"
      - "https://spherestandards.org/wp-content/uploads/Sphere-Handbook-2018-EN.pdf#sphere-handbook-2018.pdf"
      - "https://web.archive.org/web/20250722200849id_/https://spherestandards.org/wp-content/uploads/Sphere-Handbook-2018-EN.pdf#sphere-handbook-2018.pdf"
    languages: [en]
    tiers: [1, 4]
    fetch_method: http
    expected_sha256: null
    redistributable: true
"""

SPHERE_ADMIT_PAGE = """<!DOCTYPE html>
<html><head><title>Sphere for Assessments - Sphere</title></head><body><main>
<h1 class="resource-hero-title">Sphere for Assessments</h1>
<aside><div class="resource-facts"><div class="resource-fact">
<p class="resource-fact-label">Published by</p>
<p class="resource-fact-value"><a href="https://spherestandards.org/">Sphere, ACAPS</a></p>
</div></div></aside>
</main></body></html>
"""

SPHERE_DROP_ND_PAGE = """<!DOCTYPE html>
<html><head><title>Minimum Standards for Education | Sphere</title></head><body>
<div class="resource">
<div class="resource__title">Minimum Standards for Education</div>
<div class="resource__providers"><p>By <a href="https://inee.org/">INEE</a></p></div>
</div></body></html>
"""

# The Handbook item page: Sphere provider (would admit on authorship
# alone) but an explicit all-rights-reserved statement drops it — the
# standing Handbook exclusion (ruling T2-R7) pinned end to end.
SPHERE_DROP_ARR_PAGE = """<!DOCTYPE html>
<html><head><title>The Sphere Handbook 2018 | Sphere</title></head><body>
<div class="resource">
<div class="resource__title">The Sphere Handbook 2018</div>
<div class="resource__providers"><p>By Sphere</p></div>
<div class="resource__short-description"><p>The Sphere Handbook 2018.
&copy; Sphere 2018. All rights reserved.</p></div>
</div></body></html>
"""

# (staged file, official item-page URL) — manifest order.
SPHERE_PAGE_FIXTURES = [
    (
        "sphere-for-assessments.html",
        f"{SPHERE_RESOURCES_URL}/sphere-for-assessments/",
        SPHERE_ADMIT_PAGE,
    ),
    (
        "inee-english.html",
        f"{SPHERE_RESOURCES_URL}/inee-english/",
        SPHERE_DROP_ND_PAGE,
    ),
    (
        "sphere-handbook-2018.html",
        f"{SPHERE_RESOURCES_URL}/handbook-2018/",
        SPHERE_DROP_ARR_PAGE,
    ),
]

SPHERE_PACK_FILE = b"%PDF-1.4 fake sphere-for-assessments pack payload"
SPHERE_PACK_SHA256 = hashlib.sha256(SPHERE_PACK_FILE).hexdigest()


@pytest.fixture
def sphere_content_dir(content_dir):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + SPHERE_SOURCE_YAML)
    # A previous live run staged the item pages + the one admitted pack
    # file, so the sphere stage works from cache under --skip-fetch.
    pages_dir = content / "staging" / "sphere-resources" / "pages"
    pages_dir.mkdir(parents=True)
    (pages_dir / "pages.jsonl").write_text(
        "".join(
            json.dumps({"url": url, "title": name, "file": name}) + "\n"
            for name, url, _html in SPHERE_PAGE_FIXTURES
        )
    )
    for name, _url, html in SPHERE_PAGE_FIXTURES:
        (pages_dir / name).write_text(html)
    pack = content / "humanitarian-standards"
    pack.mkdir()
    (pack / "sphere-for-assessments.pdf").write_bytes(SPHERE_PACK_FILE)
    return content, manifest_path


def test_sphere_stage_builds_pack_outside_core_bundle(sphere_content_dir, capsys):
    content, manifest_path = sphere_content_dir

    assert run_without_skip_zim(content, manifest_path) == 0
    out = capsys.readouterr().out

    # The per-item license filter ran before staging: admit / drop-nd /
    # drop-arr all logged with reasons.
    assert "sphere-resources: sphere-for-assessments: admit" in out
    assert "sphere-resources: inee-english: drop-nd" in out
    assert "sphere-resources: sphere-handbook-2018: drop-arr" in out
    assert "on-demand pack" in out

    # The admitted item landed in the pack artifact directory...
    pack = content / "humanitarian-standards"
    staged = pack / "sphere-for-assessments.pdf"
    assert staged.is_file()
    assert hashlib.sha256(staged.read_bytes()).hexdigest() == SPHERE_PACK_SHA256
    # ...with the per-item census in the pack index.
    index = json.loads((pack / "index.json").read_text())
    assert index["pack"] == "humanitarian-standards"
    assert [item["file"] for item in index["items"]] == ["sphere-for-assessments.pdf"]
    assert {d["verdict"] for d in index["dropped"]} == {"drop-nd", "drop-arr"}
    # Dropped items' files never staged.
    assert not (pack / "inee-english.pdf").exists()
    assert not (pack / "sphere-handbook-2018.pdf").exists()

    # ...and the pack is ABSENT from every core artifact surface: the
    # zims.json catalog, the zims directory, and the bundle manifest.
    catalog = json.loads((content / "zims" / "zims.json").read_text())
    assert all(
        entry["source"] != "sphere-resources" and "humanitarian" not in entry["name"]
        for entry in catalog
    )
    assert not list((content / "zims").glob("*sphere*"))
    bundle = json.loads((content / "bundle-manifest.json").read_text())
    assert all(
        "humanitarian-standards" not in artifact["path"]
        for artifact in bundle["artifacts"]
    )
    # The pack IS recorded in source versions (visibility, not bytes).
    assert any("sphere-resources" in name for name in bundle["source_versions"])


def test_sphere_stage_skip_fetch_with_missing_staged_pages_fails(
    content_dir, capsys
):
    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + SPHERE_SOURCE_YAML)

    assert run_without_skip_zim(content, manifest_path) == 1
    err = capsys.readouterr().err
    assert "sphere" in err
    assert "sphere-resources" in err


def test_sphere_stage_fetches_items_with_mock_transport(content_dir):
    # A live (mock-transport) run stages pages + files through the fetch
    # machinery, classifies before staging, and builds the pack — the
    # libretexts lane test pattern.
    import dataclasses

    import httpx

    from compendium.manifest import load_manifest
    from compendium.pipeline import _stage_sphere

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("#", 1)[0]
        requests.append(url)
        for name, page_url, html in SPHERE_PAGE_FIXTURES:
            if url == page_url:
                return httpx.Response(200, text=html)
        if url.rsplit("/", 1)[-1] == "sphere-for-assessments.pdf":
            return httpx.Response(200, content=SPHERE_PACK_FILE)
        return httpx.Response(404, text="not found")

    content, manifest_path = content_dir
    manifest_path.write_text(manifest_path.read_text() + SPHERE_SOURCE_YAML)
    (source,) = [
        s
        for s in load_manifest(manifest_path, LICENSES)
        if s.name == "sphere-resources"
    ]
    source = dataclasses.replace(
        source,
        sha256={"sphere-for-assessments.pdf": SPHERE_PACK_SHA256},
    )

    records = _stage_sphere(
        [source],
        staging_root=content / "staging",
        content_dir=content,
        skip_fetch=False,
        skip_zim=False,
        transport=httpx.MockTransport(handler),
    )

    (record,) = records
    assert record["source"] == "sphere-resources"
    assert record["status"] == "staged"
    assert record["bytes"] == len(SPHERE_PACK_FILE)
    pack = content / "humanitarian-standards"
    assert (pack / "sphere-for-assessments.pdf").is_file()
    index = json.loads((pack / "index.json").read_text())
    assert len(index["items"]) == 1
    assert len(index["dropped"]) == 2
    # The license filter before consumers: dropped items' FILES were
    # never requested (their pages were, to classify them).
    assert not [u for u in requests if u.rsplit("/", 1)[-1] in (
        "inee-english.pdf",
        "Sphere-Handbook-2018-EN.pdf",
    )]
