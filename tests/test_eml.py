from pathlib import Path

import pytest

from compendium.eml import (
    EmlEntry,
    EmlParseError,
    merge_eml,
    parse_eeml,
)

FIXTURE = Path(__file__).parent / "fixtures" / "eeml_sample.html"

ES_MAP = {
    "amoxicillin": "amoxicilina",
    "paracetamol": "paracetamol",
    "amlodipine": "amlodipina",
    "abacavir": "abacavir",
    "amikacin": "Amikacina",
}


def parse_fixture():
    return parse_eeml(FIXTURE, min_entries=1)


def test_parse_extracts_entries():
    entries = parse_fixture()
    assert len(entries) == 16

    abacavir = next(e for e in entries if e.name == "abacavir")
    assert abacavir.section == (
        "Antiretrovirals > Nucleoside/Nucleotide reverse transcriptase inhibitors"
    )
    assert abacavir.forms == ["Oral > Solid: 300 mg tablet (as sulfate)"]
    assert abacavir.atc_code is None
    assert abacavir.notes is None

    # Names are lowercased INNs, including parenthetical synonyms.
    assert any(e.name == "paracetamol (acetaminophen)" for e in entries)

    # Multiple dosage forms listed for one section.
    amikacin_access = next(
        e
        for e in entries
        if e.name == "amikacin" and e.section == "Access group antibiotics"
    )
    assert len(amikacin_access.forms) == 3
    assert all("vial" in form for form in amikacin_access.forms)

    # Combination product keeps its full INN combination name.
    combo = next(e for e in entries if e.name == "amoxicillin + clavulanic acid")
    assert combo.section == "Access group antibiotics"
    assert any("500 mg (as sodium salt) + 100 mg" in form for form in combo.forms)

    # An entry whose formulation list is a note, not a dosage form.
    bcg = next(e for e in entries if e.name == "bcg vaccine")
    assert bcg.forms == []
    assert bcg.notes == (
        "All vaccines should comply with the WHO requirements for biological "
        "substances."
    )

    # Medicines listed under several sections yield one entry per section.
    amikacin_sections = {e.section for e in entries if e.name == "amikacin"}
    assert amikacin_sections == {
        "Ophthalmological preparations > Anti-infective agents",
        "Access group antibiotics",
        "Antituberculosis medicines",
    }


def test_parse_too_few_entries_raises(tmp_path):
    empty = tmp_path / "empty.html"
    empty.write_text("")
    with pytest.raises(EmlParseError):
        parse_eeml(empty)

    garbled = tmp_path / "garbled.html"
    garbled.write_text("<html><body><p>not an eEML page</p></body></html>")
    with pytest.raises(EmlParseError):
        parse_eeml(garbled)

    # A structurally valid page below the 400-entry floor fails loudly,
    # so an eEML layout change cannot silently shrink the formulary.
    with pytest.raises(EmlParseError, match="400"):
        parse_eeml(FIXTURE)


def test_merge_marks_translation_status():
    drugs = merge_eml(parse_fixture(), ES_MAP)

    assert len(drugs) == 16  # no drug is ever dropped
    by_name = {}
    for drug in drugs:
        by_name.setdefault(drug.name_en, drug)

    abacavir = by_name["abacavir"]
    assert abacavir.name_es == "abacavir"
    assert abacavir.translation_status == "source-es"
    assert abacavir.section == by_name["abacavir"].section

    amikacin = by_name["amikacin"]
    assert amikacin.name_es == "Amikacina"
    assert amikacin.translation_status == "source-es"

    for name in (
        "amoxicillin + clavulanic acid",
        "oral rehydration salts",
        "bcg vaccine",
        "paracetamol (acetaminophen)",
    ):
        drug = by_name[name]
        assert drug.name_es is None
        assert drug.translation_status == "missing-es"


def test_merge_normalizes_names():
    entries = [
        EmlEntry(
            name="  Abacavir ",
            section="Antiretrovirals",
            atc_code=None,
            forms=["Oral > Solid: 300 mg tablet"],
            notes=None,
        ),
        EmlEntry(
            name="AMIKACIN",
            section="Access group antibiotics",
            atc_code=None,
            forms=[],
            notes=None,
        ),
    ]
    es_map = {"abacavir ": "abacavir", " Amikacin": "Amikacina"}

    drugs = merge_eml(entries, es_map)

    assert [d.name_es for d in drugs] == ["abacavir", "Amikacina"]
    assert all(d.translation_status == "source-es" for d in drugs)
