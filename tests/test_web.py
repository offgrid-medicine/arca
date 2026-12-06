import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from compendium.dailymed import LabelDoc
from compendium.db import build_formulary_db
from compendium.eml import FormularyDrug
from compendium.web.app import (
    DISCLAIMER_EN,
    DISCLAIMER_ES,
    DISCLAIMER_VERSION,
    TRAINED_WARNING_EN,
    TRAINED_WARNING_ES,
    create_app,
    zim_metadata_from_dir,
    zim_names_from_dir,
)

WIKIPEDIA_ZIMS = [
    "wikipedia_en_medicine_maxi_2026-10",
    "wikipedia_es_medicine_maxi_2026-10",
]

SOURCE_VERSIONS = {"eeml": "23rd", "dailymed": "2026-12"}

ACETAMINOPHEN_ID = 1
OBSCUREDRUG_ID = 2
COMBO_DRUG_ID = 3


def make_drug(**overrides):
    drug = FormularyDrug(
        name_en="acetaminophen",
        name_es="paracetamol",
        section="1.1 Analgesics",
        atc_code=None,
        forms=["Oral > Solid: 500 mg tablet"],
        notes=None,
        translation_status="source-es",
    )
    for key, value in overrides.items():
        setattr(drug, key, value)
    return drug


def make_label(**overrides):
    label = LabelDoc(
        drug_name="acetaminophen",
        setid="setid-1",
        sections={
            "indications_and_usage": "Relief of mild to moderate pain.",
            "warnings": "Severe liver damage may occur.",
        },
        source_url="https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/setid-1.xml",
    )
    for key, value in overrides.items():
        setattr(label, key, value)
    return label


@pytest.fixture
def db_path(tmp_path):
    drugs = [
        make_drug(),
        make_drug(
            name_en="obscuredrug",
            name_es=None,
            section="6.2 Antibacterials",
            forms=[],
            notes="WHO note.",
            translation_status="missing-es",
        ),
        make_drug(
            name_en="amoxicillin + clavulanic acid",
            name_es="amoxicilina + ácido clavulánico",
            section="6.2 Antibacterials",
            forms=[],
            notes=None,
            translation_status="source-es",
        ),
    ]
    path = tmp_path / "formulary.db"
    build_formulary_db(drugs, [make_label()], path, SOURCE_VERSIONS)
    return path


@pytest.fixture
def client(db_path):
    return TestClient(
        create_app(
            db_path,
            kiwix_base_url="http://localhost:8080",
            zim_names=WIKIPEDIA_ZIMS,
        )
    )


def test_hub_lists_five_audience_tiers(client):
    en = client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    for tier in ("L0", "L1", "L2", "L3", "L4"):
        assert tier in en.text
    assert "Public &amp; first aid" in en.text
    assert "Physician / pharmacist" in en.text
    assert "lang=es" in en.text  # language toggle

    es = client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    for tier in ("L0", "L1", "L2", "L3", "L4"):
        assert tier in es.text
    assert "Público y primeros auxilios" in es.text
    assert "lang=en" in es.text

    # cards link into kiwix (via the configurable base URL) and the formulary
    assert "http://localhost:8080/viewer#" in en.text
    assert "/formulary?lang=en" in en.text
    assert "http://localhost:8080/viewer#" in es.text
    assert "/formulary?lang=es" in es.text


def test_hub_links_only_provided_zims(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=["who_guidelines_en_2026-12"],
    )
    page = TestClient(app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert "http://localhost:8080/viewer#who_guidelines_en_2026-12" in page.text
    assert "wikipedia_en_medicine" not in page.text


def test_hub_without_zims_renders_no_kiwix_links(db_path):
    app = create_app(db_path, kiwix_base_url="http://localhost:8080")
    page = TestClient(app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert "/viewer#" not in page.text
    # the formulary link is always there
    assert "/formulary?lang=en" in page.text


def tier_cards(page_text: str) -> dict[str, str]:
    cards = {}
    for tier in ("L0", "L1", "L2", "L3", "L4"):
        match = re.search(
            rf'<section class="tier-card" id="tier-{tier}">(.*?)</section>',
            page_text,
            re.DOTALL,
        )
        assert match, f"no card for {tier}"
        cards[tier] = match.group(1)
    return cards


def test_hub_tier_mapping_from_zim_meta_not_name_prefix(db_path):
    # Hub tier chips are driven by zims.json (schema v2) tiers, which the
    # pipeline copies from each source's manifest `tiers` — never by the
    # ZIM's name. A ZIM whose meta declares tiers the old prefix map would
    # not have chosen must appear exactly under its declared tiers, and a
    # ZIM with NO catalog entry renders under EVERY tier with its raw name
    # (loud, never hidden).
    zims = [
        "wikipedia_en_medicine_maxi_2026-10",
        "who_guidelines_en_2026-12",
        "openstax_microbiology_en_2026-12",
        "publichealth_cdc_principles_epidemiology_en_2026-12",
        "mystery_bundle_en_2026-12",
    ]
    zim_meta = {
        "wikipedia_en_medicine_maxi_2026-10": {
            "title": "Wikipedia Medicine (English)",
            "lang": "en",
            "tiers": [0, 1, 2, 3, 4],
        },
        # Deliberately NOT the old prefix mapping (L2-L4): meta wins.
        "who_guidelines_en_2026-12": {
            "title": "WHO Guidelines (English)",
            "lang": "en",
            "tiers": [1, 2],
        },
        "openstax_microbiology_en_2026-12": {
            "title": "OpenStax Microbiology",
            "lang": "en",
            "tiers": [2, 3],
        },
        "publichealth_cdc_principles_epidemiology_en_2026-12": {
            "title": "CDC Principles of Epidemiology (SS1978)",
            "lang": "en",
            "tiers": [3, 4],
        },
        # mystery_bundle_en_2026-12: no catalog entry at all.
    }
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=zims,
        zim_meta=zim_meta,
    )
    page = TestClient(app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    cards = tier_cards(page.text)

    for tier in ("L0", "L1", "L2", "L3", "L4"):
        assert "wikipedia_en_medicine_maxi_2026-10" in cards[tier]
        # No meta -> every tier, raw slug as link text (loud, not hidden).
        assert ">mystery_bundle_en_2026-12</a>" in cards[tier]
    for tier in ("L1", "L2"):
        assert "who_guidelines_en_2026-12" in cards[tier]
    for tier in ("L0", "L3", "L4"):
        assert "who_guidelines_en_2026-12" not in cards[tier]
    for tier in ("L2", "L3"):
        assert "openstax_microbiology_en_2026-12" in cards[tier]
    for tier in ("L0", "L1", "L4"):
        assert "openstax_microbiology_en_2026-12" not in cards[tier]
    for tier in ("L3", "L4"):
        assert "publichealth_cdc_principles_epidemiology_en_2026-12" in cards[tier]
    for tier in ("L0", "L1", "L2"):
        assert "publichealth_cdc_principles_epidemiology_en_2026-12" not in cards[tier]


def test_hub_zim_links_prefer_page_language(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=list(reversed(WIKIPEDIA_ZIMS)),
    )
    client = TestClient(app)
    en = client.get("/", params={"lang": "en"}).text
    assert en.index("wikipedia_en_medicine") < en.index("wikipedia_es_medicine")
    es = client.get("/", params={"lang": "es"}).text
    assert es.index("wikipedia_es_medicine") < es.index("wikipedia_en_medicine")


def test_zim_names_from_dir(tmp_path):
    (tmp_path / "b_bundle.zim").write_bytes(b"z")
    (tmp_path / "a_bundle.zim").write_bytes(b"z")
    (tmp_path / "notes.txt").write_text("not a zim")
    assert zim_names_from_dir(tmp_path) == ["a_bundle", "b_bundle"]
    assert zim_names_from_dir(tmp_path / "missing") == []


def test_zim_metadata_from_dir_reads_zims_json(tmp_path):
    import json

    (tmp_path / "who_guidelines_en_2026-12.zim").write_bytes(b"z")
    (tmp_path / "legacy_v1_entry.zim").write_bytes(b"z")
    (tmp_path / "zims.json").write_text(
        json.dumps(
            [
                {
                    "name": "who_guidelines_en_2026-12",
                    "title": "WHO Guidelines (English)",
                    "lang": "en",
                    "tiers": [2, 3, 4],
                    "source": "who-guidelines-en",
                    "license_name": "CC BY-NC-SA 3.0 IGO",
                },
                {
                    # schema v1 entry (older bundles): still understood.
                    "name": "legacy_v1_entry",
                    "title": "Legacy",
                    "lang": "es",
                },
            ]
        )
    )
    meta = zim_metadata_from_dir(tmp_path)
    assert meta["who_guidelines_en_2026-12"] == {
        "title": "WHO Guidelines (English)",
        "lang": "en",
        "tiers": [2, 3, 4],
    }
    # v1 entries carry no tiers; the hub renders them under every tier.
    assert meta["legacy_v1_entry"] == {"title": "Legacy", "lang": "es", "tiers": None}
    # No zims.json -> empty metadata (hub falls back to slugs).
    assert zim_metadata_from_dir(tmp_path / "missing") == {}


def test_hub_shows_titles_and_english_only_marker(db_path):
    import json

    zims_dir = db_path.parent / "zims"
    zims_dir.mkdir()
    for name in ("who_guidelines_en_2026-12", "who_guidelines_es_2026-12"):
        (zims_dir / f"{name}.zim").write_bytes(b"z")
    (zims_dir / "zims.json").write_text(
        json.dumps(
            [
                {
                    "name": "who_guidelines_en_2026-12",
                    "title": "WHO Guidelines (English)",
                    "lang": "en",
                },
                {
                    "name": "who_guidelines_es_2026-12",
                    "title": "WHO Guidelines (Spanish)",
                    "lang": "es",
                },
            ]
        )
    )
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=zim_names_from_dir(zims_dir),
        zim_meta=zim_metadata_from_dir(zims_dir),
    )
    client = TestClient(app)

    def list_item(page_text: str, title: str) -> str:
        match = re.search(
            rf"<li><a href=\"[^\"]*\">{re.escape(title)}</a>.*?</li>",
            page_text,
            re.DOTALL,
        )
        assert match, f"no hub link for {title}"
        return match.group(0)

    es = client.get("/", params={"lang": "es"}).text
    # Human titles, not raw slugs, as link text.
    assert ">WHO Guidelines (English)</a>" in es
    assert ">who_guidelines_en_2026-12</a>" not in es
    # The EN-only ZIM carries a visible marker on the Spanish page.
    assert "(solo en inglés)" in list_item(es, "WHO Guidelines (English)")
    # The Spanish ZIM gets no marker on the Spanish page.
    assert "(solo en inglés)" not in list_item(es, "WHO Guidelines (Spanish)")

    en = client.get("/", params={"lang": "en"}).text
    # English page: the ES ZIM is marked instead.
    assert "(Spanish only)" in list_item(en, "WHO Guidelines (Spanish)")
    assert "(English only)" not in list_item(en, "WHO Guidelines (English)")


def test_hub_without_zims_json_falls_back_to_slugs(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=["who_guidelines_en_2026-12"],
    )
    page = TestClient(app).get("/", params={"lang": "es"})
    # No catalog: the raw slug is the link text, but the language embedded
    # in the wave-1 filename still drives the English-only marker.
    assert ">who_guidelines_en_2026-12</a>" in page.text
    slug_link = page.text.index(">who_guidelines_en_2026-12</a>")
    assert "(solo en inglés)" in page.text[slug_link : slug_link + 200]


def test_search_matches_en_and_es(client):
    # EN query hits the English name
    en = client.get("/api/drugs", params={"q": "acetaminophen", "lang": "en"})
    assert en.status_code == 200
    hits = en.json()
    assert hits[0]["name"] == "acetaminophen"
    assert hits[0]["id"] == ACETAMINOPHEN_ID
    assert hits[0]["translation_status"] == "source-es"

    # ES query hits the same drug through its Spanish name
    es = client.get("/api/drugs", params={"q": "paracetamol", "lang": "es"})
    assert es.status_code == 200
    hits_es = es.json()
    assert hits_es[0]["name"] == "paracetamol"
    assert hits_es[0]["id"] == ACETAMINOPHEN_ID

    # HTML search page renders results server-side too
    page = client.get("/formulary", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text
    assert "acetaminophen" in page.text


def test_missing_es_label_visible(client):
    en = client.get("/formulary", params={"q": "obscuredrug", "lang": "en"})
    assert "No verified Spanish name" in en.text
    assert "badge-missing-es" in en.text

    es = client.get("/formulary", params={"q": "obscuredrug", "lang": "es"})
    assert "Nombre en español no disponible" in es.text
    assert "badge-missing-es" in es.text

    # badge also visible on the drug detail page, both languages
    detail_en = client.get(f"/drug/{OBSCUREDRUG_ID}", params={"lang": "en"})
    assert "No verified Spanish name" in detail_en.text
    detail_es = client.get(f"/drug/{OBSCUREDRUG_ID}", params={"lang": "es"})
    assert "Nombre en español no disponible" in detail_es.text

    # source-es drugs get their own badge
    source_es = client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "en"})
    assert "badge-source-es" in source_es.text


def test_language_toggle_preserves_query_with_special_characters(client):
    # '+' and '&' in a search query must survive the language toggle:
    # the toggle URL has to URL-encode q, not paste it raw.
    q = "amoxicillin + clavulanic acid"
    page = client.get("/formulary", params={"q": q, "lang": "en"})
    assert page.status_code == 200
    assert f"/drug/{COMBO_DRUG_ID}" in page.text

    match = re.search(r'href="(/formulary\?[^"]*)"', page.text)
    assert match, "no language toggle link on the search page"
    toggle = match.group(1).replace("&amp;", "&")
    assert "%2B" in toggle, f"query not URL-encoded in toggle URL: {toggle}"

    followed = client.get(toggle)
    assert followed.status_code == 200
    assert f"/drug/{COMBO_DRUG_ID}" in followed.text


def test_drug_page_shows_disclaimer_and_trained_warning(client):
    for lang in ("en", "es"):
        page = client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": lang})
        assert page.status_code == 200
        assert DISCLAIMER_EN in page.text
        assert DISCLAIMER_ES in page.text
        assert TRAINED_WARNING_EN in page.text
        assert TRAINED_WARNING_ES in page.text
        assert DISCLAIMER_VERSION in page.text


def test_every_page_has_source_and_build_metadata(client, db_path):
    conn = sqlite3.connect(db_path)
    built_at = conn.execute("SELECT value FROM meta WHERE key = 'built_at'").fetchone()[
        0
    ]
    conn.close()

    pages = [
        client.get("/", params={"lang": "en"}),
        client.get("/", params={"lang": "es"}),
        client.get("/formulary", params={"q": "paracetamol", "lang": "en"}),
        client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "en"}),
        client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "es"}),
        client.get("/drug/999"),
    ]
    for page in pages:
        assert "eeml" in page.text
        assert "23rd" in page.text
        assert "dailymed" in page.text
        assert "2026-12" in page.text
        assert built_at in page.text
        assert DISCLAIMER_VERSION in page.text
        assert DISCLAIMER_EN in page.text
        assert DISCLAIMER_ES in page.text


def test_no_external_urls_in_rendered_html(client):
    url_re = re.compile(r"https?://[^\s\"'<>]+")
    pages = [
        client.get("/", params={"lang": "en"}),
        client.get("/", params={"lang": "es"}),
        client.get("/formulary", params={"lang": "en"}),
        client.get("/formulary", params={"q": "paracetamol", "lang": "es"}),
        client.get("/api/drugs", params={"q": "paracetamol", "lang": "es"}),
        client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "en"}),
        client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "es"}),
        client.get(f"/drug/{OBSCUREDRUG_ID}", params={"lang": "en"}),
        client.get("/drug/999"),
    ]
    for page in pages:
        for url in url_re.findall(page.text):
            host = re.sub(r"^https?://", "", url).split("/")[0].split(":")[0]
            assert host in {"localhost", "127.0.0.1"}, (
                f"external URL {url} in {page.url}"
            )


def test_drug_without_label_shows_no_label_message(client):
    en = client.get(f"/drug/{OBSCUREDRUG_ID}", params={"lang": "en"})
    assert "No label text available" in en.text
    es = client.get(f"/drug/{OBSCUREDRUG_ID}", params={"lang": "es"})
    assert "texto de etiqueta" in es.text


def test_drug_page_renders_label_sections_and_fields(client):
    page = client.get(f"/drug/{ACETAMINOPHEN_ID}", params={"lang": "en"})
    assert "Indications and usage" in page.text
    assert "Relief of mild to moderate pain." in page.text
    assert "Warnings" in page.text
    assert "Severe liver damage may occur." in page.text
    assert "1.1 Analgesics" in page.text
    assert "Oral &gt; Solid: 500 mg tablet" in page.text
    assert "paracetamol" in page.text  # Spanish name shown alongside English


def test_unknown_drug_returns_html_404(client):
    page = client.get("/drug/999")
    assert page.status_code == 404
    assert "not found" in page.text.lower()


def test_api_empty_query_returns_empty_list(client):
    response = client.get("/api/drugs", params={"q": "", "lang": "en"})
    assert response.status_code == 200
    assert response.json() == []


# --- Schools: bilingual sequenced learning paths -------------------------

SCHOOL_ZIMS = [
    "who_training_en_2026-12",
    "who_training_es_2026-12",
]

SCHOOL_ZIM_META = {
    "who_training_en_2026-12": {
        "title": "WHO Training (English)",
        "lang": "en",
        "tiers": [1, 2, 3],
    },
    "who_training_es_2026-12": {
        "title": "WHO Training (Español)",
        "lang": "es",
        "tiers": [1, 2, 3],
    },
}


def schools_curriculum_dict():
    def zim_item(ref, en, es):
        return {"kind": "zim", "ref": ref, "note": {"en": en, "es": es}}

    def module(mid):
        return {
            "id": mid,
            "title": {"en": f"Module {mid} title", "es": f"Título del módulo {mid}"},
            "summary": {
                "en": f"Summary of module {mid}.",
                "es": f"Resumen del módulo {mid}.",
            },
            "items": [
                zim_item(
                    "who_training_es_2026-12",
                    "Work through the Spanish IMCI materials.",
                    "Trabaje con los materiales de AIEPI en español.",
                ),
                zim_item(
                    "who_training_en_2026-12",
                    "Work through the English IMCI materials.",
                    "Trabaje con los materiales de AIEPI en inglés.",
                ),
                {
                    "kind": "formulary",
                    "ref": "formulary",
                    "note": {
                        "en": "Look up a medicine in the formulary.",
                        "es": "Busque un medicamento en el formulario.",
                    },
                },
            ],
            "checklist": [
                {
                    "en": "Performs the task under direct supervision.",
                    "es": "Realiza la tarea bajo supervisión directa.",
                },
                {
                    "en": "Explains the key danger signs to the supervisor.",
                    "es": "Explica los signos de peligro clave al supervisor.",
                },
            ],
        }

    schools = []
    for sid, level in (("chw", 1), ("nurse-tech", 2), ("clinical", 3), ("admin", 4)):
        schools.append(
            {
                "id": sid,
                "level": level,
                "title": {"en": f"{sid} school", "es": f"Escuela {sid}"},
                "summary": {
                    "en": f"Learning path for {sid}.",
                    "es": f"Ruta de aprendizaje para {sid}.",
                },
                "modules": [module(f"{sid}-m{i}") for i in range(1, 5)],
            }
        )
    return {"schools": schools}


@pytest.fixture
def curriculum_path(tmp_path):
    import yaml

    path = tmp_path / "curriculum.yaml"
    path.write_text(yaml.safe_dump(schools_curriculum_dict(), allow_unicode=True))
    return path


@pytest.fixture
def schools_client(db_path, curriculum_path):
    return TestClient(
        create_app(
            db_path,
            kiwix_base_url="http://localhost:8080",
            zim_names=SCHOOL_ZIMS,
            zim_meta=SCHOOL_ZIM_META,
            curriculum_path=curriculum_path,
        )
    )


def test_schools_lists_four_schools_in_both_languages(schools_client):
    en = schools_client.get("/schools", params={"lang": "en"})
    assert en.status_code == 200
    for sid in ("chw", "nurse-tech", "clinical", "admin"):
        assert f'href="/schools/{sid}?lang=en"' in en.text
        assert f"{sid} school" in en.text
    assert "Level 1" in en.text
    assert "Level 4" in en.text

    es = schools_client.get("/schools", params={"lang": "es"})
    assert es.status_code == 200
    assert "Escuela clinical" in es.text
    assert "Nivel 3" in es.text
    assert 'href="/schools/admin?lang=es"' in es.text


def test_school_page_renders_modules_in_sequence_with_checklist_and_links(
    schools_client,
):
    page = schools_client.get("/schools/clinical", params={"lang": "en"})
    assert page.status_code == 200
    # Modules render numbered, in curriculum order.
    assert page.text.index("Module 1") < page.text.index("Module 2")
    assert page.text.index("Module 2") < page.text.index("Module 3")
    assert page.text.index("Module 3") < page.text.index("Module 4")
    # Competency checklist with supervisor sign-off framing.
    assert "Competency checklist" in page.text
    assert "supervisor" in page.text.lower()
    assert "Performs the task under direct supervision." in page.text
    # Items link into kiwix and the formulary.
    assert "http://localhost:8080/viewer#who_training_en_2026-12" in page.text
    assert "http://localhost:8080/viewer#who_training_es_2026-12" in page.text
    assert "/formulary?lang=en" in page.text
    # Standard disclaimers render on the page.
    assert DISCLAIMER_EN in page.text
    assert DISCLAIMER_ES in page.text


def test_school_page_marks_en_only_items_under_spanish(schools_client):
    es = schools_client.get("/schools/clinical", params={"lang": "es"})
    assert es.status_code == 200
    # The English ZIM carries the marker on the Spanish page.
    assert "(solo en inglés)" in es.text
    marker_at = es.text.index("(solo en inglés)")
    assert "who_training_en_2026-12" in es.text[:marker_at]
    # The Spanish ZIM gets no marker on the Spanish page.
    assert "(solo en español)" not in es.text

    en = schools_client.get("/schools/clinical", params={"lang": "en"})
    assert "(English only)" not in en.text
    assert "(Spanish only)" in en.text


def test_unknown_school_returns_404(schools_client):
    page = schools_client.get("/schools/no-such-school", params={"lang": "en"})
    assert page.status_code == 404


def test_hub_links_to_schools(schools_client):
    en = schools_client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    assert 'href="/schools?lang=en"' in en.text
    assert "clinical school" in en.text
    es = schools_client.get("/", params={"lang": "es"})
    assert 'href="/schools?lang=es"' in es.text
    assert "Escuela clinical" in es.text


def test_app_fails_loudly_on_invalid_curriculum(db_path, tmp_path):
    import yaml

    from compendium.curriculum import CurriculumError

    data = schools_curriculum_dict()
    data["schools"][0]["modules"][0]["items"][0]["ref"] = "no_such_zim_2026-12"
    path = tmp_path / "curriculum.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(CurriculumError, match="no_such_zim_2026-12"):
        create_app(
            db_path,
            zim_names=SCHOOL_ZIMS,
            zim_meta=SCHOOL_ZIM_META,
            curriculum_path=path,
        )
