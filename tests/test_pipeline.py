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
