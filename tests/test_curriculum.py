"""Curriculum loading and validation, plus the repo-level guarantee that
``curriculum.yaml`` stays in sync with the shipped ZIM inventory."""

import json
from pathlib import Path

import pytest

from compendium.curriculum import (
    CurriculumError,
    load_curriculum,
    validate_curriculum,
)
from compendium.manifest import load_manifest
from compendium.pipeline import zim_filename

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"

ZIM_NAMES = {
    "medlineplus_en_2026-12",
    "medlineplus_es_2026-12",
    "wikibooks_es_all_maxi_2026-10",
    "who_training_es_2026-12",
}

# Content tranche 2 (2026-12): every admitted core source of the wave must
# be wired into the curriculum. Dropped/rejected sources of the wave are
# deliberately absent (who-hospital-safety-index, IS-800.d/IS-3/IS-360,
# libretexts microbiologia, sphere) — never reference them.
TRANCHE2_SOURCES = [
    "who-ipc-outbreak-toolkit",
    "who-ipc-outbreak-toolkit-es",
    "paho-es-admin",
    "who-wash-fit-2e",
    "who-wash-fit-2e-es",
    "who-quality-immunization-2022",
    "who-quality-immunization-2022-es",
    "who-laboratory-biosafety-manual-4e",
    "who-laboratory-biosafety-manual-4e-es",
    "nih-biosafety-monograph-2015",
    "fema-is-288a-en",
    "fema-is-703b-en",
    "fema-is-75-en",
    "fema-is-505-en",
    "fema-is-909-en",
    "fema-is-909-es",
    "ready-gov-household-en",
    "ready-gov-household-es",
    "ready-gov-hazards-en",
    "ready-gov-hazards-es",
    "fema-nrf",
]


def test_load_valid_curriculum():
    curriculum = load_curriculum(FIXTURES / "curriculum-valid.yaml")
    assert len(curriculum.schools) == 1
    school = curriculum.schools[0]
    assert school.id == "chw"
    assert school.level == 1
    assert school.title["es"] == "Escuela de agente comunitario de salud"
    assert len(school.modules) == 4
    module = school.modules[0]
    assert module.id == "health-basics"
    assert [item.kind for item in module.items] == ["zim", "formulary"]
    assert module.items[0].ref == "medlineplus_es_2026-12"
    assert module.items[0].note["en"].startswith("Read the health topics")
    assert len(module.checklist) == 1
    assert module.checklist[0]["es"].startswith("Explica")


def test_validate_valid_curriculum_passes():
    curriculum = load_curriculum(FIXTURES / "curriculum-valid.yaml")
    validate_curriculum(curriculum, ZIM_NAMES)


def test_unknown_zim_ref_raises_naming_the_ref():
    curriculum = load_curriculum(FIXTURES / "curriculum-unknown-zim.yaml")
    with pytest.raises(CurriculumError, match="no_such_zim_2026-12"):
        validate_curriculum(curriculum, ZIM_NAMES)


def test_missing_es_field_raises():
    curriculum = load_curriculum(FIXTURES / "curriculum-missing-es.yaml")
    with pytest.raises(CurriculumError, match="es"):
        validate_curriculum(curriculum, ZIM_NAMES)


def test_empty_checklist_raises():
    curriculum = load_curriculum(FIXTURES / "curriculum-empty-checklist.yaml")
    with pytest.raises(CurriculumError, match="checklist"):
        validate_curriculum(curriculum, ZIM_NAMES)


def test_duplicate_module_id_raises():
    curriculum = load_curriculum(FIXTURES / "curriculum-duplicate-id.yaml")
    with pytest.raises(CurriculumError, match="health-basics"):
        validate_curriculum(curriculum, ZIM_NAMES)


def test_module_count_outside_4_to_6_raises():
    curriculum = load_curriculum(FIXTURES / "curriculum-module-count.yaml")
    with pytest.raises(CurriculumError, match="chw"):
        validate_curriculum(curriculum, ZIM_NAMES)


def test_load_missing_file_raises_curriculum_error():
    with pytest.raises(CurriculumError):
        load_curriculum(FIXTURES / "curriculum-does-not-exist.yaml")


def test_repo_curriculum_validates_against_shipped_zims():
    """The repo's curriculum.yaml must resolve every zim ref against the
    authoritative data/zims/zims.json inventory."""
    zims_json = REPO_ROOT / "data" / "zims" / "zims.json"
    if not zims_json.is_file():
        # zims.json is pipeline output (gitignored): a fresh clone has no
        # inventory to validate against until the pipeline runs.
        pytest.skip("data/zims/zims.json not built — run the pipeline first")
    zim_names = {entry["name"] for entry in json.loads(zims_json.read_text())}
    curriculum = load_curriculum(REPO_ROOT / "curriculum.yaml")
    validate_curriculum(curriculum, zim_names)

    # The four schools, sequenced by level.
    assert [school.id for school in curriculum.schools] == [
        "chw",
        "nurse-tech",
        "clinical",
        "admin",
    ]
    assert [school.level for school in curriculum.schools] == [1, 2, 3, 4]
    for school in curriculum.schools:
        assert 4 <= len(school.modules) <= 6
        for module in school.modules:
            assert module.checklist, f"{module.id} needs a checklist"


def test_repo_curriculum_wires_every_tranche2_zim():
    """Each content-tranche-2 core ZIM (name derived from the manifest the
    same way the pipeline's zims.json catalog derives it) must be referenced
    by at least one curriculum item — the wave is not wired until every
    shipped ZIM has a learning path."""
    sources = {
        s.name: s
        for s in load_manifest(REPO_ROOT / "manifest.yaml", REPO_ROOT / "licenses.yaml")
    }
    missing = [name for name in TRANCHE2_SOURCES if name not in sources]
    assert not missing, f"tranche-2 sources absent from manifest: {missing}"
    expected = {zim_filename(sources[name]).removesuffix(".zim") for name in TRANCHE2_SOURCES}

    curriculum = load_curriculum(REPO_ROOT / "curriculum.yaml")
    refs = {
        item.ref
        for school in curriculum.schools
        for module in school.modules
        for item in module.items
        if item.kind == "zim"
    }
    unwired = expected - refs
    assert not unwired, (
        f"tranche-2 ZIMs not wired into curriculum.yaml: {sorted(unwired)}"
    )


def test_repo_curriculum_has_no_identical_en_es_fields():
    """Copy-paste guard: an `en` value must never duplicate its `es`
    counterpart (a Spanish note pasted into the English field)."""
    curriculum = load_curriculum(REPO_ROOT / "curriculum.yaml")

    def assert_distinct(where, value):
        en, es = value.get("en"), value.get("es")
        assert isinstance(en, str) and isinstance(es, str), (
            f"{where}: missing en/es text"
        )
        assert en.strip() != es.strip(), f"{where}: identical en/es text"

    for school in curriculum.schools:
        assert_distinct(f"school {school.id} title", school.title)
        assert_distinct(f"school {school.id} summary", school.summary)
        for module in school.modules:
            where = f"school {school.id}, module {module.id}"
            assert_distinct(f"{where} title", module.title)
            assert_distinct(f"{where} summary", module.summary)
            for item in module.items:
                assert_distinct(f"{where} item {item.ref} note", item.note)
            for i, entry in enumerate(module.checklist, start=1):
                assert_distinct(f"{where} checklist item {i}", entry)
