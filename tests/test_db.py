import json
import sqlite3

from compendium.dailymed import LabelDoc
from compendium.db import DEFAULT_DISCLAIMER_VERSION, build_formulary_db
from compendium.eml import FormularyDrug

SOURCE_VERSIONS = {"eeml": "23rd", "dailymed": "2026-12"}


def make_drug(**overrides):
    drug = FormularyDrug(
        name_en="amoxicillin",
        name_es="amoxicilina",
        section="6.2 Antibacterials",
        atc_code=None,
        forms=["Oral > Solid: 250 mg capsule", "Oral > Liquid: 125 mg/5 ml powder"],
        notes=None,
        translation_status="source-es",
    )
    for key, value in overrides.items():
        setattr(drug, key, value)
    return drug


def make_label(**overrides):
    label = LabelDoc(
        drug_name="amoxicillin",
        setid="setid-1",
        sections={
            "indications_and_usage": "Treatment of bacterial infections.",
            "pregnancy": "Pregnancy Category B.",
        },
        source_url="https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/setid-1.xml",
    )
    for key, value in overrides.items():
        setattr(label, key, value)
    return label


def build(tmp_path, drugs, labels, **kwargs):
    db_path = tmp_path / "formulary.db"
    build_formulary_db(drugs, labels, db_path, SOURCE_VERSIONS, **kwargs)
    return db_path


def test_builds_schema_and_rows(tmp_path):
    drugs = [
        make_drug(),
        make_drug(section="22.2 Other antibacterials"),  # same name, second section
        make_drug(name_en="paracetamol", name_es=None, translation_status="missing-es"),
    ]
    db_path = build(tmp_path, drugs, [make_label()])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        "SELECT * FROM drugs WHERE name_en = 'amoxicillin' ORDER BY eml_section"
    ).fetchall()
    assert len(rows) == 2  # one row per (name, section); no UNIQUE on name_en
    assert rows[0]["eml_section"] == "22.2 Other antibacterials"
    assert rows[1]["eml_section"] == "6.2 Antibacterials"
    assert rows[1]["name_es"] == "amoxicilina"
    assert rows[1]["atc_code"] is None
    assert rows[1]["notes"] is None
    # forms round-trip as a JSON list
    assert json.loads(rows[1]["forms"]) == [
        "Oral > Solid: 250 mg capsule",
        "Oral > Liquid: 125 mg/5 ml powder",
    ]

    # Label rows link to every drug row of the matching normalized name,
    # so a query by any drug id finds the label.
    label_rows = conn.execute(
        "SELECT ls.section, ls.text_en, ls.source_url, d.name_en "
        "FROM label_sections ls JOIN drugs d ON d.id = ls.drug_id "
        "ORDER BY d.eml_section, ls.section"
    ).fetchall()
    assert len(label_rows) == 4  # 2 sections x 2 amoxicillin drug rows
    assert {row["name_en"] for row in label_rows} == {"amoxicillin"}
    assert {row["section"] for row in label_rows} == {
        "indications_and_usage",
        "pregnancy",
    }
    by_key = {(row["name_en"], row["section"]): row for row in label_rows}
    assert (
        "bacterial infections"
        in by_key[("amoxicillin", "indications_and_usage")]["text_en"]
    )
    assert "Category B" in by_key[("amoxicillin", "pregnancy")]["text_en"]
    assert by_key[("amoxicillin", "pregnancy")]["source_url"].endswith(
        "/spls/setid-1.xml"
    )

    # paracetamol has no label: no label rows for it
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM label_sections ls "
            "JOIN drugs d ON d.id = ls.drug_id WHERE d.name_en = 'paracetamol'"
        ).fetchone()[0]
        == 0
    )

    # indexes exist
    indexes = {row[1] for row in conn.execute("PRAGMA index_list(drugs)").fetchall()}
    assert any("name_en" in name for name in indexes)
    assert any("name_es" in name for name in indexes)
    conn.close()


def test_fts_index_covers_names_and_label_section_text(tmp_path):
    drugs = [make_drug(name_en="amlodipine", name_es="amlodipino")]
    label = make_label(
        drug_name="amlodipine",
        sections={"indications_and_usage": "For the treatment of hypertension."},
    )
    db_path = build(tmp_path, drugs, [label])

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert "formulary_fts" in tables

    def match(query):
        return [
            (row["drug_id"], row["kind"], row["section"])
            for row in conn.execute(
                "SELECT drug_id, kind, section FROM formulary_fts "
                "WHERE formulary_fts MATCH ?",
                (query,),
            )
        ]

    # English and Spanish names are indexed as drug rows.
    assert match('"amlodipine"') == [(1, "drug", None)]
    assert match('"amlodipino"') == [(1, "drug", None)]
    # Label-section text is searchable even though no drug name contains
    # the term ("what treats X" works offline).
    assert match('"hypertension"') == [(1, "section", "indications_and_usage")]
    # Section text does not bleed into the drug-name rows.
    assert all(kind == "section" for _, kind, _ in match('"treatment"'))
    conn.close()


def test_meta_records_versions(tmp_path):
    db_path = build(tmp_path, [make_drug()], [make_label()], labels_failed=["xyz"])

    conn = sqlite3.connect(db_path)
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()

    assert meta["built_at"]  # ISO timestamp
    assert "T" in meta["built_at"]
    assert meta["disclaimer_version"] == DEFAULT_DISCLAIMER_VERSION
    assert meta["source:eeml"] == "23rd"
    assert meta["source:dailymed"] == "2026-12"
    assert json.loads(meta["labels_failed"]) == ["xyz"]


def test_unmatched_translation_status_persisted(tmp_path):
    drugs = [
        make_drug(
            name_en="obscuredrug",
            name_es=None,
            notes="WHO note.",
            translation_status="missing-es",
        )
    ]
    db_path = build(tmp_path, drugs, [])

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT name_es, notes, translation_status FROM drugs "
        "WHERE name_en = 'obscuredrug'"
    ).fetchone()
    conn.close()

    assert row == (None, "WHO note.", "missing-es")


def test_empty_section_labels_store_no_rows(tmp_path):
    label = make_label(sections={})
    db_path = build(tmp_path, [make_drug()], [label])

    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM label_sections").fetchone()[0]
    conn.close()
    assert count == 0


def test_labels_failed_defaults_to_empty_list(tmp_path):
    db_path = build(tmp_path, [make_drug()], [])

    conn = sqlite3.connect(db_path)
    meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    conn.close()
    assert json.loads(meta["labels_failed"]) == []
