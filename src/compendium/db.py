"""Build the offline formulary SQLite database.

One ``drugs`` row is written per :class:`~compendium.eml.FormularyDrug`,
i.e. per (name, eEML section) pair — the same ``name_en`` legitimately
appears on several rows and carries no UNIQUE constraint. Label sections
are joined to drugs on the normalized (lowercased, whitespace-collapsed)
English name and linked to *every* drug row of that name, so a query by
any single drug id finds its label. Labels with no extracted sections
(image-only SPLs) store no rows. Build failures from the DailyMed fetch
are recorded in ``meta`` under ``labels_failed`` as a JSON list.

``formulary_fts`` is an FTS5 index populated alongside the tables: one
``kind='drug'`` row per drug (English + Spanish names) and one
``kind='section'`` row per label-section row (section key + text), so
name lookups and "what treats X" section-text queries both work offline.
Databases built before this table existed are still served — the web
layer falls back to LIKE when the table is absent.
"""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from compendium.dailymed import LabelDoc
from compendium.eml import FormularyDrug

DEFAULT_DISCLAIMER_VERSION = "1.0"

_SCHEMA = (
    """
    CREATE TABLE drugs (
        id INTEGER PRIMARY KEY,
        name_en TEXT NOT NULL,
        name_es TEXT,
        atc_code TEXT,
        eml_section TEXT,
        forms TEXT,
        notes TEXT,
        translation_status TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_drugs_name_en ON drugs(name_en)",
    "CREATE INDEX idx_drugs_name_es ON drugs(name_es)",
    """
    CREATE TABLE label_sections (
        drug_id INTEGER REFERENCES drugs(id),
        section TEXT,
        text_en TEXT,
        source_url TEXT
    )
    """,
    """
    CREATE VIRTUAL TABLE formulary_fts USING fts5(
        name_en,
        name_es,
        section,
        section_text,
        drug_id UNINDEXED,
        kind UNINDEXED
    )
    """,
    """
    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    """,
)


def _normalize(name: str) -> str:
    return " ".join(name.lower().split())


def build_formulary_db(
    drugs: list[FormularyDrug],
    labels: list[LabelDoc],
    db_path: Path,
    source_versions: dict[str, str],
    labels_failed: list[str] | None = None,
) -> None:
    """Write the formulary database in a single transaction (WAL mode)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        with conn:
            for statement in _SCHEMA:
                conn.execute(statement)
            drug_ids = _insert_drugs(conn, drugs)
            _insert_labels(conn, labels, drug_ids)
            _insert_meta(conn, source_versions, labels_failed)
    finally:
        conn.close()


def _insert_drugs(
    conn: sqlite3.Connection, drugs: list[FormularyDrug]
) -> dict[str, list[int]]:
    """Insert drug rows; return normalized name -> list of row ids."""
    drug_ids: dict[str, list[int]] = {}
    for drug in drugs:
        cursor = conn.execute(
            "INSERT INTO drugs "
            "(name_en, name_es, atc_code, eml_section, forms, notes, "
            "translation_status) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                drug.name_en,
                drug.name_es,
                drug.atc_code,
                drug.section,
                json.dumps(drug.forms),
                drug.notes,
                drug.translation_status,
            ),
        )
        drug_ids.setdefault(_normalize(drug.name_en), []).append(cursor.lastrowid)
        conn.execute(
            "INSERT INTO formulary_fts (name_en, name_es, drug_id, kind)"
            " VALUES (?, ?, ?, 'drug')",
            (drug.name_en, drug.name_es or "", cursor.lastrowid),
        )
    return drug_ids


def _insert_labels(
    conn: sqlite3.Connection,
    labels: list[LabelDoc],
    drug_ids: dict[str, list[int]],
) -> None:
    for label in labels:
        ids = drug_ids.get(_normalize(label.drug_name), [])
        for section, text in label.sections.items():
            for drug_id in ids:
                conn.execute(
                    "INSERT INTO label_sections (drug_id, section, text_en, source_url)"
                    " VALUES (?, ?, ?, ?)",
                    (drug_id, section, text, label.source_url),
                )
                conn.execute(
                    "INSERT INTO formulary_fts (section, section_text, drug_id, kind)"
                    " VALUES (?, ?, ?, 'section')",
                    (section, text, drug_id),
                )


def _insert_meta(
    conn: sqlite3.Connection,
    source_versions: dict[str, str],
    labels_failed: list[str] | None,
) -> None:
    rows = {
        "built_at": datetime.now(UTC).isoformat(),
        "disclaimer_version": DEFAULT_DISCLAIMER_VERSION,
        "labels_failed": json.dumps(labels_failed or []),
    }
    rows.update(
        {f"source:{name}": version for name, version in source_versions.items()}
    )
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", rows.items())
