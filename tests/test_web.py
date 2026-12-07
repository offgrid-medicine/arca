import importlib
import os
import re
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

import compendium.web.app as web_app_module
from compendium.dailymed import LabelDoc
from compendium.db import build_formulary_db
from compendium.eml import FormularyDrug
from compendium.web import __main__ as web_main
from compendium.web.app import (
    DISCLAIMER_EN,
    DISCLAIMER_ES,
    DISCLAIMER_VERSION,
    TRAINED_WARNING_EN,
    TRAINED_WARNING_ES,
    create_app,
    kiwix_search,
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
PAIN_RELIEF_ID = 4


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
        # Name contains "relief", which also appears in acetaminophen's
        # label text — used to assert name hits rank before section hits.
        make_drug(
            name_en="pain relief drops",
            name_es=None,
            section="1.1 Analgesics",
            forms=[],
            notes=None,
            translation_status="missing-es",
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


def test_hub_is_search_first_with_school_cards_and_no_tier_columns(schools_client):
    en = schools_client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    # Search-first: the home page's primary form GETs the unified search.
    assert 'action="/search"' in en.text
    assert 'name="q"' in en.text
    # Four school cards, each with its Task 7 progress hooks: a data-school
    # attribute and a progress placeholder hidden without JS.
    for sid in ("chw", "nurse-tech", "clinical", "admin"):
        assert f'data-school="{sid}"' in en.text
        assert f'href="/schools/{sid}?lang=en"' in en.text
    assert 'class="school-progress js-required" hidden' in en.text
    # Continue strip container: present for Task 7, hidden without JS.
    assert (
        '<section id="continue-strip" class="continue-strip js-required" hidden>'
        in en.text
    )
    # Tools row: formulary + library browse.
    assert 'href="/formulary?lang=en"' in en.text
    assert 'href="/library?lang=en"' in en.text
    # Tier columns are gone from the home context.
    assert 'id="tier-L' not in en.text
    assert "Public &amp; first aid" not in en.text
    assert "Administration / operations" not in en.text

    es = schools_client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    assert "Escuela clinical" in es.text
    assert "Público y primeros auxilios" not in es.text


def test_hub_renders_complete_in_spanish(schools_client):
    # The Spanish home must render fully translated — a missing es STRINGS
    # entry would raise KeyError and 500 the page.
    es = schools_client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    assert 'action="/search"' in es.text
    assert "Buscar" in es.text
    assert "Escuelas" in es.text
    assert "Herramientas" in es.text


def test_strings_have_full_en_es_parity():
    from compendium.web.app import STRINGS

    for key, entry in STRINGS.items():
        assert set(entry) == {"en", "es"}, f"STRINGS[{key!r}] lacks en/es parity"
        assert entry["en"].strip() and entry["es"].strip(), key


def nav_of(page_text: str) -> str:
    # The nav lives inside the unified site-chrome header (hub chrome
    # Task 1); extract the header block first so later <nav> elements on
    # the page can't confuse the match.
    header_start = page_text.index('<header id="arca-topbar" class="site-chrome">')
    header = page_text[header_start : page_text.index("</header>", header_start)]
    start = header.index("<nav>")
    return header[start : header.index("</nav>", start)]


def test_persistent_nav_on_all_hub_pages_with_active_state(schools_client):
    pages = {
        "/": None,
        "/search": "search",
        "/schools": "schools",
        "/schools/clinical": "schools",
        "/library": "library",
        "/formulary": "formulary",
        f"/drug/{ACETAMINOPHEN_ID}": "formulary",
    }
    for path, section in pages.items():
        page = schools_client.get(path, params={"lang": "en"})
        assert page.status_code == 200, path
        nav = nav_of(page.text)
        for href in (
            "/search?lang=en",
            "/schools?lang=en",
            "/library?lang=en",
            "/formulary?lang=en",
        ):
            assert f'href="{href}"' in nav, (path, href)
        # The language toggle sits next to the nav in the unified header
        # (hub chrome Task 1) and preserves the current page.
        header = topbar_of(page.text)
        assert f'href="{path}?lang=es"' in header, path
        # Exactly the current section's link carries the active state.
        actives = re.findall(r'class="active" aria-current="page"', nav)
        if section is None:
            assert actives == [], path
        else:
            assert len(actives) == 1, path
            assert (
                f'href="/{section}?lang=en" class="active" aria-current="page"' in nav
            )

    es_nav = nav_of(schools_client.get("/schools", params={"lang": "es"}).text)
    for label in ("Buscar", "Escuelas", "Biblioteca", "Formulario"):
        assert label in es_nav


def test_hub_links_only_provided_zims(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=["who_guidelines_en_2026-12"],
    )
    page = TestClient(app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'href="/content/who_guidelines_en_2026-12/"' in page.text
    assert "wikipedia_en_medicine" not in page.text


def test_hub_without_zims_renders_no_kiwix_links(db_path):
    app = create_app(db_path, kiwix_base_url="http://localhost:8080")
    page = TestClient(app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert "/content/" not in page.text
    # the formulary link is always there
    assert "/formulary?lang=en" in page.text


def test_tiers_for_zim_from_catalog_meta_not_name_prefix():
    # Tier tags (library page, Task 6) are driven by zims.json (schema v3)
    # tiers, which the pipeline copies from each source's manifest `tiers` —
    # never by the ZIM's name. A ZIM with NO catalog entry belongs to EVERY
    # tier (loud, never hidden).
    from compendium.web.app import TIER_IDS, _tiers_for_zim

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
        "publichealth_cdc_principles_epidemiology_en_2026-12": {
            "title": "CDC Principles of Epidemiology (SS1978)",
            "lang": "en",
            "tiers": [3, 4],
        },
    }
    assert _tiers_for_zim("wikipedia_en_medicine_maxi_2026-10", zim_meta) == set(
        TIER_IDS
    )
    assert _tiers_for_zim("who_guidelines_en_2026-12", zim_meta) == {"L1", "L2"}
    assert _tiers_for_zim(
        "publichealth_cdc_principles_epidemiology_en_2026-12", zim_meta
    ) == {"L3", "L4"}
    # No meta, garbage tiers, or out-of-range tiers -> every tier.
    assert _tiers_for_zim("mystery_bundle_en_2026-12", zim_meta) == set(TIER_IDS)
    assert _tiers_for_zim("x", {"x": {"tiers": "nope"}}) == set(TIER_IDS)
    assert _tiers_for_zim("x", {"x": {"tiers": [9]}}) == set(TIER_IDS)


def test_hub_zim_links_prefer_page_language(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=list(reversed(WIKIPEDIA_ZIMS)),
    )
    client = TestClient(app)
    # With all languages shown, the page language still sorts first.
    en = client.get("/", params={"lang": "en", "all_langs": "1"}).text
    assert en.index("wikipedia_en_medicine") < en.index("wikipedia_es_medicine")
    es = client.get("/", params={"lang": "es", "all_langs": "1"}).text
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
                    # schema v3 entry: type/kind present.
                    "name": "who_guidelines_en_2026-12",
                    "title": "WHO Guidelines (English)",
                    "lang": "en",
                    "tiers": [2, 3, 4],
                    "source": "who-guidelines-en",
                    "license_name": "CC BY-NC-SA 3.0 IGO",
                    "type": "guideline",
                    "kind": "zim",
                },
                {
                    # media collection: catalog-only, no *.zim on disk.
                    "name": "media/khan_health_es",
                    "title": "Khan Academy Health (Spanish)",
                    "lang": "es",
                    "tiers": [1, 2],
                    "source": "khan-health-es",
                    "license_name": "CC BY-NC-SA 4.0",
                    "type": "course",
                    "kind": "media",
                },
                {
                    # schema v2 entry (current on-disk data/zims): no
                    # type/kind — still understood.
                    "name": "v2_entry_en_2026-12",
                    "title": "V2 Entry",
                    "lang": "en",
                    "tiers": [3],
                },
                {
                    # schema v1 entry (older bundles): still understood.
                    "name": "legacy_v1_entry",
                    "title": "Legacy",
                    "lang": "es",
                },
                {
                    # garbage kind is dropped, never trusted.
                    "name": "garbage_kind_en_2026-12",
                    "title": "Garbage",
                    "lang": "en",
                    "kind": "hologram",
                },
            ]
        )
    )
    meta = zim_metadata_from_dir(tmp_path)
    assert meta["who_guidelines_en_2026-12"] == {
        "title": "WHO Guidelines (English)",
        "lang": "en",
        "tiers": [2, 3, 4],
        "type": "guideline",
        "kind": "zim",
    }
    assert meta["media/khan_health_es"] == {
        "title": "Khan Academy Health (Spanish)",
        "lang": "es",
        "tiers": [1, 2],
        "type": "course",
        "kind": "media",
    }
    # v2 entries carry no type/kind; v1 entries carry no tiers either. Both
    # render (library facets them under "other", all tiers when absent).
    assert meta["v2_entry_en_2026-12"] == {
        "title": "V2 Entry",
        "lang": "en",
        "tiers": [3],
        "type": None,
        "kind": None,
    }
    assert meta["legacy_v1_entry"] == {
        "title": "Legacy",
        "lang": "es",
        "tiers": None,
        "type": None,
        "kind": None,
    }
    assert meta["garbage_kind_en_2026-12"]["kind"] is None
    # No zims.json -> empty metadata (hub falls back to slugs).
    assert zim_metadata_from_dir(tmp_path / "missing") == {}


LANG_LAYER_ZIMS = [
    "who_guidelines_en_2026-12",
    "who_guidelines_es_2026-12",
    "ted_mul_medicine_2026-09",
]
LANG_LAYER_META = {
    "who_guidelines_en_2026-12": {
        "title": "WHO Guidelines (English)",
        "lang": "en",
    },
    "who_guidelines_es_2026-12": {
        "title": "WHO Guidelines (Spanish)",
        "lang": "es",
    },
    # ted_mul_medicine_2026-09: no catalog entry; its name tokens carry no
    # en/es code, so it counts as bilingual/unknown and is always visible.
}


def test_hub_language_layer_hides_other_languages_by_default(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=LANG_LAYER_ZIMS,
        zim_meta=LANG_LAYER_META,
    )
    client = TestClient(app)

    en = client.get("/", params={"lang": "en"}).text
    assert "who_guidelines_en_2026-12" in en
    # Bilingual/unknown-language sources are never filtered out.
    assert "ted_mul_medicine_2026-09" in en
    # The Spanish-only source is one click away, not on the page.
    assert "who_guidelines_es_2026-12" not in en
    assert 'href="/?lang=en&amp;all_langs=1"' in en

    widened = client.get("/", params={"lang": "en", "all_langs": "1"}).text
    assert "who_guidelines_es_2026-12" in widened
    # Current-language sources still sort first.
    assert widened.index("who_guidelines_en_2026-12") < widened.index(
        "who_guidelines_es_2026-12"
    )
    # The toggle offers the way back to the filtered view.
    assert 'class="langs-toggle" href="/?lang=en"' in widened

    es = client.get("/", params={"lang": "es"}).text
    assert "who_guidelines_es_2026-12" in es
    assert "who_guidelines_en_2026-12" not in es
    assert 'href="/?lang=es&amp;all_langs=1"' in es


def test_hub_language_badges_replace_prose_markers(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=LANG_LAYER_ZIMS,
        zim_meta=LANG_LAYER_META,
    )
    client = TestClient(app)

    en = client.get("/", params={"lang": "en", "all_langs": "1"}).text
    assert "(Spanish only)" not in en
    assert "(English only)" not in en
    assert re.search(
        r'WHO Guidelines \(Spanish\)</a> <span class="badge badge-lang">ES</span>', en
    )
    assert re.search(
        r'WHO Guidelines \(English\)</a> <span class="badge badge-lang">EN</span>', en
    )

    es = client.get("/", params={"lang": "es", "all_langs": "1"}).text
    assert "(solo en inglés)" not in es
    assert "(solo en español)" not in es
    assert re.search(
        r'WHO Guidelines \(English\)</a> <span class="badge badge-lang">EN</span>', es
    )


def test_hub_shows_catalog_titles_not_slugs(db_path):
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
    es = TestClient(app).get("/", params={"lang": "es", "all_langs": "1"}).text
    # Human titles, not raw slugs, as link text.
    assert ">WHO Guidelines (English)</a>" in es
    assert ">who_guidelines_en_2026-12</a>" not in es


def test_hub_without_zims_json_falls_back_to_slugs(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=["who_guidelines_en_2026-12"],
    )
    client = TestClient(app)
    # No catalog: the wave-1 filename language token still drives the
    # language layer — the EN ZIM is hidden on the Spanish home by default…
    es = client.get("/", params={"lang": "es"}).text
    assert "who_guidelines_en_2026-12" not in es
    # …and appears behind all_langs with the raw slug as link text plus an
    # EN badge (loud, never unreachable).
    widened = client.get("/", params={"lang": "es", "all_langs": "1"}).text
    assert re.search(
        r'>who_guidelines_en_2026-12</a> <span class="badge badge-lang">EN</span>',
        widened,
    )


# --- Library browse page (hub-ux Task 6) -----------------------------------

LIBRARY_V3_CATALOG = [
    {
        "name": "wikipedia_en_medicine_maxi_2026-10",
        "title": "Wikipedia Medicine (English)",
        "lang": "en",
        "tiers": [0, 1, 2, 3, 4],
        "source": "wikipedia-medicine-en",
        "license_name": "CC BY-SA 4.0",
        "type": "encyclopedia",
        "kind": "zim",
    },
    {
        "name": "who_guidelines_en_2026-12",
        "title": "WHO Guidelines (English)",
        "lang": "en",
        "tiers": [1, 2],
        "source": "who-guidelines-en",
        "license_name": "CC BY-NC-SA 3.0 IGO",
        "type": "guideline",
        "kind": "zim",
    },
    {
        "name": "who_guidelines_es_2026-12",
        "title": "WHO Guidelines (Spanish)",
        "lang": "es",
        "tiers": [1, 2],
        "source": "who-guidelines-es",
        "license_name": "CC BY-NC-SA 3.0 IGO",
        "type": "guideline",
        "kind": "zim",
    },
    {
        # Media collection: catalog-only entry (no *.zim on disk).
        "name": "media/khan_health_es",
        "title": "Khan Academy Health (Spanish)",
        "lang": "es",
        "tiers": [1, 2],
        "source": "khan-health-es",
        "license_name": "CC BY-NC-SA 4.0",
        "type": "course",
        "kind": "media",
    },
]


def make_library_client(db_path, catalog, zim_file_names):
    import json

    zims_dir = db_path.parent / "zims"
    zims_dir.mkdir(exist_ok=True)
    for name in zim_file_names:
        (zims_dir / f"{name}.zim").write_bytes(b"z")
    if catalog is not None:
        (zims_dir / "zims.json").write_text(json.dumps(catalog))
    return TestClient(
        create_app(
            db_path,
            kiwix_base_url="http://localhost:8080",
            zim_names=zim_names_from_dir(zims_dir),
            zim_meta=zim_metadata_from_dir(zims_dir),
        )
    )


@pytest.fixture
def library_client(db_path):
    return make_library_client(
        db_path,
        LIBRARY_V3_CATALOG,
        [
            "wikipedia_en_medicine_maxi_2026-10",
            "who_guidelines_en_2026-12",
            "who_guidelines_es_2026-12",
        ],
    )


def test_library_renders_cards_from_v3_catalog(library_client):
    page = library_client.get("/library", params={"lang": "en"})
    assert page.status_code == 200
    # Cards: catalog title, type badge, language badge, tier tags.
    assert "Wikipedia Medicine (English)" in page.text
    assert '<span class="badge badge-type">Encyclopedia</span>' in page.text
    assert '<span class="badge badge-lang">EN</span>' in page.text
    assert '<span class="badge tier-tag">L0</span>' in page.text
    assert '<span class="badge tier-tag">L4</span>' in page.text
    # ZIM cards link into the wrapped reading view.
    assert 'href="/content/wikipedia_en_medicine_maxi_2026-10/"' in page.text
    assert 'href="/content/who_guidelines_en_2026-12/"' in page.text
    # Nav active state.
    nav = nav_of(page.text)
    assert 'href="/library?lang=en" class="active" aria-current="page"' in nav

    # Spanish page renders fully translated (v3 catalog, es source visible).
    es = library_client.get("/library", params={"lang": "es"})
    assert es.status_code == 200
    assert "WHO Guidelines (Spanish)" in es.text
    assert '<span class="badge badge-type">Guía</span>' in es.text
    assert '<span class="badge badge-type">Curso</span>' in es.text


def test_library_language_layer_matches_hub(library_client):
    # Default: other single-language sources hidden, one click away.
    en = library_client.get("/library", params={"lang": "en"}).text
    assert "who_guidelines_es_2026-12" not in en
    assert "media/khan_health_es" not in en
    assert 'href="/library?lang=en&amp;all_langs=1"' in en

    widened = library_client.get(
        "/library", params={"lang": "en", "all_langs": "1"}
    ).text
    assert "WHO Guidelines (Spanish)" in widened
    # Page language still sorts first.
    assert widened.index("Wikipedia Medicine (English)") < widened.index(
        "WHO Guidelines (Spanish)"
    )
    assert 'class="langs-toggle" href="/library?lang=en"' in widened


def test_library_type_filter(library_client):
    page = library_client.get(
        "/library", params={"lang": "en", "all_langs": "1", "type": "guideline"}
    )
    assert page.status_code == 200
    assert "WHO Guidelines (English)" in page.text
    assert "WHO Guidelines (Spanish)" in page.text
    assert "Wikipedia Medicine (English)" not in page.text
    assert "Khan Academy Health (Spanish)" not in page.text
    # Tier tags come from the catalog entry: L1/L2, not every tier.
    assert '<span class="badge tier-tag">L1</span>' in page.text
    assert '<span class="badge tier-tag">L2</span>' in page.text
    assert '<span class="badge tier-tag">L0</span>' not in page.text
    assert '<span class="badge tier-tag">L3</span>' not in page.text

    # Unknown type values are clamped to "all", never a 500.
    clamped = library_client.get(
        "/library", params={"lang": "en", "all_langs": "1", "type": "bogus"}
    )
    assert clamped.status_code == 200
    assert "Wikipedia Medicine (English)" in clamped.text

    # A valid type with no visible entries is a plain-language empty state.
    empty = library_client.get("/library", params={"lang": "en", "type": "talks"})
    assert empty.status_code == 200
    assert "No sources match this filter" in empty.text


def test_library_media_card_is_unlinked_and_badged(library_client):
    es = library_client.get("/library", params={"lang": "es"})
    assert es.status_code == 200
    assert "Khan Academy Health (Spanish)" in es.text
    # Media cards never link anywhere — playback is a future update.
    assert "/content/media/" not in es.text
    assert "La reproducción llegará en una actualización futura" in es.text

    en = library_client.get("/library", params={"lang": "en", "all_langs": "1"})
    assert "Khan Academy Health (Spanish)" in en.text
    assert "/content/media/" not in en.text
    assert "Playback arrives with a future update" in en.text


def test_library_facet_links_compose_with_lang_and_all_langs(library_client):
    page = library_client.get("/library", params={"lang": "es", "all_langs": "1"})
    assert page.status_code == 200
    # Type facet links preserve lang and all_langs.
    assert 'href="/library?lang=es&amp;type=guideline&amp;all_langs=1"' in page.text
    assert 'href="/library?lang=es&amp;type=encyclopedia&amp;all_langs=1"' in page.text
    # Facets list only types present in the visible set.
    assert "type=talks" not in page.text
    assert "type=textbook" not in page.text

    # The language toggle preserves the active type facet.
    typed = library_client.get("/library", params={"lang": "en", "type": "guideline"})
    assert 'href="/library?type=guideline&amp;lang=es"' in typed.text
    # The widen/narrow language link preserves the active type facet too.
    assert 'href="/library?lang=en&amp;type=guideline&amp;all_langs=1"' in typed.text


def test_library_empty_catalog_renders_plain_language_state(db_path):
    client = make_library_client(db_path, catalog=None, zim_file_names=[])
    en = client.get("/library", params={"lang": "en"})
    assert en.status_code == 200
    assert "no library installed" in en.text
    nav = nav_of(en.text)
    assert 'href="/library?lang=en" class="active" aria-current="page"' in nav

    es = client.get("/library", params={"lang": "es"})
    assert es.status_code == 200
    assert "biblioteca instalada" in es.text


def test_library_tolerates_v2_catalog(db_path):
    # The on-disk data/zims/zims.json is still schema v2 until Task 9
    # regenerates it: no type/kind keys. Every card must still render —
    # faceted under "other", treated as a ZIM, never a 500.
    v2_catalog = [
        {
            "name": "who_guidelines_en_2026-12",
            "title": "WHO Guidelines (English)",
            "lang": "en",
            "tiers": [1, 2],
            "source": "who-guidelines-en",
            "license_name": "CC BY-NC-SA 3.0 IGO",
        }
    ]
    client = make_library_client(
        db_path,
        v2_catalog,
        ["who_guidelines_en_2026-12", "hand_copied_en_2026-12"],
    )
    page = client.get("/library", params={"lang": "en"})
    assert page.status_code == 200
    assert '<span class="badge badge-type">Other</span>' in page.text
    assert 'href="/content/who_guidelines_en_2026-12/"' in page.text
    # A hand-copied ZIM with no catalog entry stays loud: slug title,
    # every tier, "other" type.
    assert 'href="/content/hand_copied_en_2026-12/"' in page.text
    assert '<span class="badge tier-tag">L0</span>' in page.text
    # The "other" facet exists and filters; absent types do not appear.
    assert 'href="/library?lang=en&amp;type=other"' in page.text
    assert "type=encyclopedia" not in page.text
    filtered = client.get("/library", params={"lang": "en", "type": "other"})
    assert filtered.status_code == 200
    assert "WHO Guidelines (English)" in filtered.text
    es = client.get("/library", params={"lang": "es", "all_langs": "1"})
    assert '<span class="badge badge-type">Otros</span>' in es.text


def test_library_content_type_ids_match_manifest():
    from compendium.manifest import CONTENT_TYPES
    from compendium.web.app import CONTENT_TYPE_IDS

    assert set(CONTENT_TYPE_IDS) == CONTENT_TYPES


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


def test_search_result_shape(client):
    hits = client.get("/api/drugs", params={"q": "acetaminophen"}).json()
    assert hits, "expected a name hit"
    assert set(hits[0]) == {"id", "name", "translation_status", "snippet", "section"}
    # A pure name hit carries no label snippet/section.
    assert hits[0]["snippet"] is None
    assert hits[0]["section"] is None


def test_search_finds_drug_by_label_section_text(client):
    # "liver damage" appears only in acetaminophen's warnings section —
    # no drug name contains it ("what treats X" style query).
    hits = client.get("/api/drugs", params={"q": "liver damage", "lang": "en"}).json()
    assert [hit["id"] for hit in hits] == [ACETAMINOPHEN_ID]
    hit = hits[0]
    assert hit["name"] == "acetaminophen"
    assert hit["section"] == "warnings"
    assert "<b>liver</b>" in hit["snippet"]  # FTS5 snippet() highlight markers
    assert "<b>damage</b>" in hit["snippet"]


def test_search_ranks_name_hits_before_section_hits(client):
    # "relief" is a token in the drug name "pain relief drops" AND in
    # acetaminophen's label text ("Relief of mild to moderate pain.").
    hits = client.get("/api/drugs", params={"q": "relief", "lang": "en"}).json()
    ids = [hit["id"] for hit in hits]
    assert PAIN_RELIEF_ID in ids
    assert ACETAMINOPHEN_ID in ids
    assert ids.index(PAIN_RELIEF_ID) < ids.index(ACETAMINOPHEN_ID)
    by_id = {hit["id"]: hit for hit in hits}
    assert by_id[PAIN_RELIEF_ID]["section"] is None  # name hit
    assert by_id[ACETAMINOPHEN_ID]["section"] == "indications_and_usage"


def test_search_matches_partial_last_token(client):
    # Type-ahead: the final query token prefix-matches ("parac" -> paracetamol).
    hits = client.get("/api/drugs", params={"q": "parac", "lang": "es"}).json()
    assert hits[0]["id"] == ACETAMINOPHEN_ID
    assert hits[0]["name"] == "paracetamol"


def test_search_falls_back_to_like_without_fts_table(db_path):
    # A pre-FTS database (no formulary_fts table) still searches via LIKE.
    conn = sqlite3.connect(db_path)
    conn.execute("DROP TABLE formulary_fts")
    conn.commit()
    conn.close()
    client = TestClient(create_app(db_path))
    hits = client.get("/api/drugs", params={"q": "paracetamol", "lang": "en"}).json()
    assert hits[0]["id"] == ACETAMINOPHEN_ID
    assert hits[0]["name"] == "acetaminophen"
    assert hits[0]["snippet"] is None
    assert hits[0]["section"] is None
    page = client.get("/formulary", params={"q": "obscuredrug", "lang": "en"})
    assert page.status_code == 200
    assert f"/drug/{OBSCUREDRUG_ID}" in page.text


def test_hostile_fts_input_returns_200_never_500(client):
    for q in ('AND ( " NEAR', '" OR OR (', "NEAR/3", "*", '"""', "a AND b OR"):
        api = client.get("/api/drugs", params={"q": q, "lang": "en"})
        assert api.status_code == 200, q
        assert isinstance(api.json(), list)
        page = client.get("/formulary", params={"q": q, "lang": "en"})
        assert page.status_code == 200, q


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

    match = re.search(r'href="(/formulary\?[^"]*lang=es[^"]*)"', page.text)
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
    # Items link into the wrapped reading view and the formulary.
    assert 'href="/content/who_training_en_2026-12/"' in page.text
    assert 'href="/content/who_training_es_2026-12/"' in page.text
    assert "/formulary?lang=en" in page.text
    # Standard disclaimers render on the page.
    assert DISCLAIMER_EN in page.text
    assert DISCLAIMER_ES in page.text


def test_school_page_badges_item_languages(schools_client):
    es = schools_client.get("/schools/clinical", params={"lang": "es"})
    assert es.status_code == 200
    # Language badges replace the old "(solo en inglés)" prose markers.
    assert "(solo en inglés)" not in es.text
    assert "(solo en español)" not in es.text
    assert '<span class="badge badge-lang">EN</span>' in es.text
    assert '<span class="badge badge-lang">ES</span>' in es.text

    en = schools_client.get("/schools/clinical", params={"lang": "en"})
    assert "(English only)" not in en.text
    assert "(Spanish only)" not in en.text
    assert '<span class="badge badge-lang">ES</span>' in en.text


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


# --- Anonymous per-device progress (hub-ux Task 7) --------------------------
#
# Progress lives ONLY in the browser's localStorage under the versioned key
# "arca.progress.v1" (schema {"<school_id>": {"<module_index>": true}}); the
# last-touched school is the sibling key "arca.progress.v1.last". The server
# renders the hooks (data attributes, hidden js-required placeholders) and
# i18n templates; progress.js does the rest client-side with zero network
# calls. Browser behavior is exercised live in Task 8's Playwright pass.


def test_school_page_emits_module_checkboxes_with_progress_hooks(schools_client):
    page = schools_client.get("/schools/clinical", params={"lang": "en"})
    assert page.status_code == 200
    # One checkbox per module (4 in the fixture curriculum), each carrying
    # the localStorage contract coordinates; hidden without JS.
    checkboxes = re.findall(
        r'<input type="checkbox" class="module-check-input"'
        r' data-school="clinical" data-module="(\d+)">',
        page.text,
    )
    assert checkboxes == ["1", "2", "3", "4"]
    assert page.text.count('class="module-check js-required" hidden') == 4
    assert "Mark complete" in page.text
    # Per-school progress bar placeholder (data-bar opts into the <progress>
    # element), hidden without JS, carrying the i18n template.
    assert (
        '<p class="school-progress js-required" hidden data-school="clinical"'
        ' data-bar data-progress-template="{pct}% complete"></p>' in page.text
    )

    es = schools_client.get("/schools/clinical", params={"lang": "es"})
    assert es.status_code == 200
    assert "Marcar completado" in es.text
    assert 'data-progress-template="{pct}% completado"' in es.text


def test_hub_cards_carry_module_lists_and_continue_strip_labels(schools_client):
    en = schools_client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    # Each school card embeds its module list (index n, anchor id, page-
    # language title) so the continue strip can link to the first
    # incomplete module without any server round-trip.
    match = re.search(r'data-school="chw" data-modules=\'([^\']+)\'', en.text)
    assert match, "school card lacks data-modules"
    import json

    modules = json.loads(match.group(1))
    assert [m["n"] for m in modules] == [1, 2, 3, 4]
    assert modules[0]["id"] == "chw-m1"
    assert modules[0]["t"]
    # Card placeholders and the continue strip carry their i18n templates.
    assert 'data-progress-template="{pct}% complete"' in en.text
    assert 'data-continue-label="Continue"' in en.text

    es = schools_client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    assert 'data-progress-template="{pct}% completado"' in es.text
    assert 'data-continue-label="Continuar"' in es.text


def test_progress_js_served_and_referenced_with_defer(schools_client):
    response = schools_client.get("/static/progress.js")
    assert response.status_code == 200
    for path in ("/", "/schools/clinical"):
        page = schools_client.get(path, params={"lang": "en"})
        assert page.status_code == 200
        assert '<script src="/static/progress.js" defer></script>' in page.text


def test_progress_js_never_touches_the_network():
    # Privacy guard: progress is per-device only. Any network primitive in
    # this file could silently sync learner data off the appliance, so the
    # ban is static and absolute (no fetch, no XHR, no beacon, no socket).
    source = (
        Path(web_app_module.__file__).parent / "static" / "progress.js"
    ).read_text()
    for primitive in (
        "fetch(",
        "XMLHttpRequest",
        "sendBeacon",
        "WebSocket",
        "http://",
        "https://",
    ):
        assert primitive not in source, f"network primitive {primitive} in progress.js"
    # The brief caps progress.js at 150 lines (vanilla, no dependencies).
    assert len(source.splitlines()) < 150


# --- Dev server: env-driven factory and --reload flag (hub-ux Task 0) -----
#
# uvicorn's --reload spawns a fresh interpreter per reload, so the app must
# be rebuildable from an import string: compendium.web.dev:app reads ARCA_*
# env vars (exported from the CLI args by __main__'s --reload branch).

DEV_ENV_VARS = (
    "ARCA_DB",
    "ARCA_ZIMS_DIR",
    "ARCA_KIWIX_URL",
    "ARCA_CURRICULUM",
    "ARCA_UNIVERSITY_URL",
    "ARCA_PEOPLE_URL",
)


def load_dev_module(monkeypatch, **env):
    for var in DEV_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    for var, value in env.items():
        monkeypatch.setenv(var, value)
    sys.modules.pop("compendium.web.dev", None)
    return importlib.import_module("compendium.web.dev")


def test_dev_factory_requires_arca_db(monkeypatch):
    monkeypatch.delenv("ARCA_DB", raising=False)
    sys.modules.pop("compendium.web.dev", None)
    with pytest.raises(RuntimeError, match="ARCA_DB"):
        importlib.import_module("compendium.web.dev")


def test_dev_factory_builds_app_from_env(
    monkeypatch, db_path, tmp_path, curriculum_path
):
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    for name in SCHOOL_ZIMS:
        (zims_dir / f"{name}.zim").write_bytes(b"z")
    dev = load_dev_module(
        monkeypatch,
        ARCA_DB=str(db_path),
        ARCA_ZIMS_DIR=str(zims_dir),
        ARCA_KIWIX_URL="http://127.0.0.1:9999",
        ARCA_CURRICULUM=str(curriculum_path),
    )
    client = TestClient(dev.app)

    page = client.get("/", params={"lang": "en"})
    assert page.status_code == 200
    # ZIM links point into the wrapped reading view; the ZIM set comes from
    # ARCA_ZIMS_DIR (ARCA_KIWIX_URL is the server-side proxy target). The
    # Spanish ZIM sits behind the language layer's all_langs toggle.
    assert 'href="/content/who_training_en_2026-12/"' in page.text
    widened = client.get("/", params={"lang": "en", "all_langs": "1"})
    assert 'href="/content/who_training_es_2026-12/"' in widened.text
    # ARCA_DB's formulary answers searches.
    hits = client.get("/api/drugs", params={"q": "paracetamol", "lang": "en"}).json()
    assert hits[0]["id"] == ACETAMINOPHEN_ID
    # ARCA_CURRICULUM loads the schools layer.
    schools = client.get("/schools", params={"lang": "en"})
    assert schools.status_code == 200
    assert "clinical school" in schools.text


def test_dev_factory_without_kiwix_url_still_serves_content_links(
    monkeypatch, db_path, tmp_path
):
    # ARCA_KIWIX_URL only retargets the server-side proxy; hub links are
    # same-origin /content/ URLs either way.
    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    (zims_dir / "some_bundle_en_2026-12.zim").write_bytes(b"z")
    dev = load_dev_module(
        monkeypatch, ARCA_DB=str(db_path), ARCA_ZIMS_DIR=str(zims_dir)
    )
    page = TestClient(dev.app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'href="/content/some_bundle_en_2026-12/"' in page.text


def run_main(monkeypatch, argv, clear_env=True):
    """Run compendium.web.__main__.main with uvicorn.run intercepted."""
    calls = {}

    def fake_run(app, **kwargs):
        calls["app"] = app
        calls.update(kwargs)

    if clear_env:
        for var in DEV_ENV_VARS:
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setattr(sys, "argv", argv)
    web_main.main()
    return calls


def test_reload_flag_runs_uvicorn_against_dev_import_string(
    monkeypatch, db_path, tmp_path, curriculum_path
):
    import compendium.web.app as web_app

    zims_dir = tmp_path / "zims"
    zims_dir.mkdir()
    monkeypatch.chdir(tmp_path)  # no ./curriculum.yaml fallback in play
    calls = run_main(
        monkeypatch,
        [
            "compendium.web",
            "--db",
            str(db_path),
            "--port",
            "8090",
            "--host",
            "127.0.0.1",
            "--zims-dir",
            str(zims_dir),
            "--kiwix-base-url",
            "http://127.0.0.1:8080",
            "--curriculum",
            str(curriculum_path),
            "--reload",
        ],
    )
    # uvicorn runs the import string with the reloader watching the web
    # package (templates/ and static/ included), never an app instance.
    assert calls["app"] == "compendium.web.dev:app"
    assert calls["reload"] is True
    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == 8090
    reload_dirs = [Path(d).resolve() for d in calls["reload_dirs"]]
    assert Path(web_app.__file__).resolve().parent in reload_dirs
    # uvicorn's reload filter defaults to *.py; templates and CSS must be
    # watched too.
    assert "*.html" in calls["reload_includes"]
    assert "*.css" in calls["reload_includes"]
    # The CLI args reach the reload subprocess as ARCA_* env vars.
    assert os.environ["ARCA_DB"] == str(db_path)
    assert os.environ["ARCA_ZIMS_DIR"] == str(zims_dir)
    assert os.environ["ARCA_KIWIX_URL"] == "http://127.0.0.1:8080"
    assert os.environ["ARCA_CURRICULUM"] == str(curriculum_path)


def test_reload_flag_exports_default_curriculum_when_present(
    monkeypatch, db_path, tmp_path
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "curriculum.yaml").write_text("schools: []\n")
    run_main(monkeypatch, ["compendium.web", "--db", str(db_path), "--reload"])
    assert os.environ["ARCA_CURRICULUM"] == "curriculum.yaml"
    assert "ARCA_ZIMS_DIR" not in os.environ


def test_db_falls_back_to_arca_db_env_var(monkeypatch, db_path, tmp_path):
    # The runbook's dev line sets ARCA_DB in the environment instead of
    # passing --db.
    monkeypatch.chdir(tmp_path)
    for var in DEV_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ARCA_DB", str(db_path))
    calls = run_main(
        monkeypatch,
        ["compendium.web", "--reload", "--port", "8090"],
        clear_env=False,
    )
    assert calls["app"] == "compendium.web.dev:app"
    assert os.environ["ARCA_DB"] == str(db_path)


def test_missing_db_and_env_is_a_cli_error(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["compendium.web", "--reload"])
    for var in DEV_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(SystemExit):
        web_main.main()


def test_without_reload_behavior_is_unchanged(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)  # no ./curriculum.yaml fallback in play
    calls = run_main(
        monkeypatch,
        [
            "compendium.web",
            "--db",
            str(db_path),
            "--port",
            "8081",
            "--host",
            "127.0.0.1",
        ],
    )
    # The app is built in-process and passed to uvicorn directly — no
    # import string, no reloader, no env mutation.
    assert isinstance(calls["app"], FastAPI)
    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == 8081
    assert "reload" not in calls
    assert "reload_dirs" not in calls
    for var in DEV_ENV_VARS:
        assert var not in os.environ


# --- Kiwix proxy + wrapped reading view (hub-ux Task 3) --------------------
#
# kiwix-serve binds localhost on the appliance; the hub's /content/ proxy is
# the only reading path. Upstream is stubbed with httpx.MockTransport (the
# suite's socket kill-switch forbids real connections).

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4

ARTICLE_PATH = "/content/wikipedia_en_medicine_maxi_2026-10/Paracetamol"
ARTICLE_BODY_TAG = '<body class="article mw-body" dir="ltr">'
ARTICLE_HTML = (
    b"<!DOCTYPE html><html><head><title>Paracetamol</title></head>"
    + ARTICLE_BODY_TAG.encode()
    + b"<h1>Paracetamol</h1><p>Article body text.</p></body></html>"
)


def kiwix_stub(request: httpx.Request) -> httpx.Response:
    """Stand-in for kiwix-serve behind the hub's /content/ proxy."""
    path = request.url.path
    if path == ARTICLE_PATH:
        return httpx.Response(
            200,
            content=ARTICLE_HTML,
            headers={"content-type": "text/html; charset=utf-8"},
        )
    if path == "/content/book/figure.png":
        return httpx.Response(
            200, content=PNG_BYTES, headers={"content-type": "image/png"}
        )
    if path == "/content/book/no-body-tag":
        return httpx.Response(
            200,
            content=b"<html><p>fragment without a body tag</p></html>",
            headers={"content-type": "text/html"},
        )
    if path == "/content/book/big-page":
        return httpx.Response(
            200,
            content=b"<html><body>" + b"x" * 4096 + b"</body></html>",
            headers={"content-type": "text/html"},
        )
    if path == "/content/book/old-style":
        # kiwix 302s retired paths (e.g. /A/<title>) at its own origin; the
        # proxy must keep the redirect on the hub.
        return httpx.Response(
            302, headers={"location": "http://localhost:8080/content/book/Target"}
        )
    if path == "/content/book/echo-query":
        return httpx.Response(
            200,
            content=request.url.query,
            headers={"content-type": "text/plain"},
        )
    if path == "/content/down":
        raise httpx.ConnectError("connection refused")
    return httpx.Response(
        404,
        content=b"<html><body><p>kiwix: not found</p></body></html>",
        headers={"content-type": "text/html"},
    )


@pytest.fixture
def proxy_client(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=WIKIPEDIA_ZIMS,
        kiwix_transport=httpx.MockTransport(kiwix_stub),
    )
    return TestClient(app)


def topbar_of(page_text: str) -> str:
    start = page_text.index('<header id="arca-topbar" class="site-chrome">')
    return page_text[start : page_text.index("</header>", start)]


def test_proxy_injects_topbar_once_right_after_body(proxy_client):
    page = proxy_client.get(ARTICLE_PATH)
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.text.count('id="arca-topbar"') == 1
    body_end = page.text.index(ARTICLE_BODY_TAG) + len(ARTICLE_BODY_TAG)
    assert page.text[body_end:].startswith('<header id="arca-topbar" class="site-chrome">')
    # Article content survives the injection.
    assert "<h1>Paracetamol</h1>" in page.text

    bar = topbar_of(page.text)
    # Site title links home; nav covers the hub sections.
    assert 'href="/?lang=en"' in bar
    for href in (
        "/search?lang=en",
        "/schools?lang=en",
        "/library?lang=en",
        "/formulary?lang=en",
    ):
        assert f'href="{href}"' in bar
    # Offline rule: the injected bar references no external host.
    assert "http://" not in bar
    assert "https://" not in bar


def test_proxy_topbar_is_bilingual_and_toggle_preserves_path(proxy_client):
    es = proxy_client.get(ARTICLE_PATH, params={"lang": "es"})
    assert es.status_code == 200
    bar = topbar_of(es.text)
    assert "Escuelas" in bar
    assert "Biblioteca" in bar
    # The toggle swaps the language on the SAME content path.
    assert f'href="{ARTICLE_PATH}?lang=en"' in bar

    en = proxy_client.get(ARTICLE_PATH)
    bar_en = topbar_of(en.text)
    assert "Schools" in bar_en
    assert "Library" in bar_en
    assert f'href="{ARTICLE_PATH}?lang=es"' in bar_en


def test_proxy_html_without_body_served_unmodified(proxy_client):
    page = proxy_client.get("/content/book/no-body-tag")
    assert page.status_code == 200
    assert page.content == b"<html><p>fragment without a body tag</p></html>"


def test_proxy_binary_streams_byte_identical(proxy_client):
    page = proxy_client.get("/content/book/figure.png")
    assert page.status_code == 200
    assert page.content == PNG_BYTES
    assert page.headers["content-type"] == "image/png"
    assert b"arca-topbar" not in page.content


def test_proxy_passes_upstream_404_through(proxy_client):
    page = proxy_client.get("/content/book/missing")
    assert page.status_code == 404
    assert "kiwix: not found" in page.text


def test_proxy_redirects_stay_under_the_hub(proxy_client):
    page = proxy_client.get("/content/book/old-style", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/content/book/Target"


def test_proxy_forwards_the_query_string(proxy_client):
    page = proxy_client.get(
        "/content/book/echo-query", params={"pattern": "fever", "content": "book"}
    )
    assert page.status_code == 200
    assert "pattern=fever" in page.text
    assert "content=book" in page.text


def test_proxy_oversized_html_streams_unmodified(proxy_client, monkeypatch):
    # Pages over the injection cap are streamed through untouched instead of
    # being buffered whole in memory.
    monkeypatch.setattr(web_app_module, "MAX_INJECT_BYTES", 128)
    page = proxy_client.get("/content/book/big-page")
    assert page.status_code == 200
    assert page.content == b"<html><body>" + b"x" * 4096 + b"</body></html>"


def test_proxy_upstream_down_is_a_bilingual_502(proxy_client):
    page = proxy_client.get("/content/down")
    assert page.status_code == 502
    assert "library server is not responding" in page.text
    assert "servidor de la biblioteca no responde" in page.text
    assert 'href="/"' in page.text  # link home


# --- Proxy path handling: quoting + scope guard (Task 3 review fix) --------
#
# Starlette hands the route a percent-DECODED path; interpolating it raw into
# the upstream URL lets httpx re-parse '?'/'#' as query/fragment delimiters
# and normalize dot-segments out of the /content/ scope. The proxy must
# re-quote per segment and refuse dot-segments outright.


@pytest.fixture
def recording_proxy(db_path):
    """Proxy app whose stub upstream records the exact raw path it receives."""
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path)
        return httpx.Response(
            200, content=b"ok", headers={"content-type": "text/plain"}
        )

    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(handler),
    )
    return TestClient(app), seen


def test_proxy_requotes_question_mark_in_article_title(recording_proxy):
    # Wikipedia allows '?' in titles; it must reach kiwix as %3F, not
    # truncate the path into a query string.
    client, seen = recording_proxy
    page = client.get("/content/book/What%3F")
    assert page.status_code == 200
    assert seen == [b"/content/book/What%3F"]


def test_proxy_requotes_hash_in_article_title(recording_proxy):
    client, seen = recording_proxy
    page = client.get("/content/book/C%23")
    assert page.status_code == 200
    assert seen == [b"/content/book/C%23"]


def test_proxy_requotes_spaces_and_unicode_titles(recording_proxy):
    client, seen = recording_proxy
    page = client.get("/content/book/Neumonía atípica")
    assert page.status_code == 200
    assert seen == [b"/content/book/Neumon%C3%ADa%20at%C3%ADpica"]


def test_proxy_rejects_dot_segments_without_calling_upstream(recording_proxy):
    # A path that needs dot-segments is never a legitimate kiwix article
    # path; decoded OR percent-encoded, it must 404 at the hub with the
    # upstream never called (scope escape: /content/../search would
    # normalize to kiwix's root /search). Literal ".." URLs are normalized
    # client-side before they reach the app — since Task 4 that lands on
    # the hub's own /search page (asserted below); the percent-encoded
    # forms are what actually exercise the hub's guard.
    client, seen = recording_proxy
    for url in (
        "/content/%2E%2E/search",
        "/content/a/../../b",
        "/content/a/%2E%2E/%2E%2E/b",
        "/content/%2E/book",
    ):
        page = client.get(url)
        assert page.status_code == 404, url
    assert seen == []


def test_literal_dot_segment_normalizes_to_the_hub_search_page(recording_proxy):
    # The client resolves /content/../search to /search before the request
    # leaves, so what arrives is an ordinary GET of the hub's unified
    # search page — never a proxied call to kiwix's root /search.
    client, seen = recording_proxy
    page = client.get("/content/../search")
    assert page.status_code == 200
    assert 'action="/search"' in page.text  # hub search landing, not kiwix
    assert seen == []


# --- Unified search: formulary FTS5 + cross-ZIM fulltext (hub-ux Task 4) ---
#
# kiwix_search talks to kiwix's ROOT-level /search endpoint server-side
# (never proxied through /content/); the upstream contract is pinned by the
# recorded fixture tests/fixtures/web/kiwix_search_paracetamol.html, captured
# live on 2026-12-06 from the shipped kiwix-tools 3.8.2 build (repeated
# books.name params — the legacy `content` param only searches its first
# occurrence, verified live; see the app module docstring).

KIWIX_SEARCH_FIXTURE = (
    Path(__file__).parent / "fixtures" / "web" / "kiwix_search_paracetamol.html"
)
SEARCH_BOOKS = ["mdwiki_en_all_maxi_2025-11", "medlineplus_en_2026-12"]
SEARCH_ZIM_META = {
    "mdwiki_en_all_maxi_2025-11": {
        "title": "MDWiki Medical Encyclopedia",
        "lang": "en",
        "tiers": [2, 3],
    },
    "medlineplus_en_2026-12": {
        "title": "MedlinePlus (English)",
        "lang": "en",
        "tiers": [0, 1],
    },
}


def search_stub(seen: list | None = None):
    """Stub kiwix-serve root-level /search with the recorded fixture."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path == "/search":
            return httpx.Response(
                200,
                content=KIWIX_SEARCH_FIXTURE.read_bytes(),
                headers={"content-type": "text/html; charset=utf-8"},
            )
        return httpx.Response(404, content=b"kiwix: not found")

    return handler


def test_kiwix_search_parses_recorded_results():
    transport = httpx.MockTransport(search_stub())
    with httpx.Client(transport=transport) as client:
        hits = kiwix_search(
            client, "http://kiwix.internal:8080", SEARCH_BOOKS, "paracetamol"
        )
    assert len(hits) == 25  # one fixture page (kiwix pageLength default 25)
    first = hits[0]
    assert first["title"] == "Paracetamol"
    assert first["url"] == "/content/mdwiki_en_all_maxi_2025-11/Paracetamol"
    assert first["book"] == "mdwiki_en_all_maxi_2025-11"
    assert "<b>Paracetamol</b>" in first["snippet"]
    # Every result is a hub-servable /content/ path; the snippet is raw text
    # plus <b> markers only (no other markup leaks out of the <cite>).
    for hit in hits:
        assert hit["url"].startswith("/content/")
        assert "<cite>" not in hit["snippet"]
        assert "<div" not in hit["snippet"]


def test_kiwix_search_builds_repeated_books_name_params():
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(search_stub(seen))
    with httpx.Client(transport=transport) as client:
        kiwix_search(client, "http://kiwix.internal:8080", SEARCH_BOOKS, "fever")
    assert len(seen) == 1  # same-language books share one request
    request = seen[0]
    # Root-level /search (NOT under /content/), pattern + one repeated
    # books.name param per book. The legacy `content` param is single-ZIM
    # only (kiwix silently searches just the first) and must not be used.
    assert request.url.path == "/search"
    assert request.url.params["pattern"] == "fever"
    assert request.url.params.get_list("books.name") == SEARCH_BOOKS
    assert "content" not in request.url.params
    assert int(request.url.params["pageLength"]) > 0


def test_kiwix_search_fans_out_one_request_per_language():
    # kiwix rejects mixed-language multi-ZIM searches, so en and es books
    # go in separate requests; a book whose language cannot be determined
    # from its name (ted_mul_*) is searched alone.
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(search_stub(seen))
    books = [
        "mdwiki_en_all_maxi_2025-11",
        "wikipedia_es_medicine_maxi_2026-10",
        "statpearls_en_all_2026-12",
        "ted_mul_medicine_2026-09",
    ]
    with httpx.Client(transport=transport) as client:
        kiwix_search(client, "http://kiwix.internal:8080", books, "fever")
    assert len(seen) == 3
    groups = [request.url.params.get_list("books.name") for request in seen]
    assert [
        "mdwiki_en_all_maxi_2025-11",
        "statpearls_en_all_2026-12",
    ] in groups
    assert ["wikipedia_es_medicine_maxi_2026-10"] in groups
    assert ["ted_mul_medicine_2026-09"] in groups
    for request in seen:
        assert request.url.path == "/search"


def test_kiwix_search_rejected_group_falls_back_to_per_book():
    # A 400 for a multi-book group (bad language metadata, book missing
    # from kiwix's library) degrades to single-book searches; a book kiwix
    # still refuses is skipped, and kiwix_search does not raise.
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(request.url.params.get_list("books.name")) > 1:
            return httpx.Response(400, content=b"<title>Invalid request</title>")
        if "refused" in request.url.params["books.name"][0]:
            return httpx.Response(400, content=b"<title>Invalid request</title>")
        return httpx.Response(
            200,
            content=KIWIX_SEARCH_FIXTURE.read_bytes(),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    books = [
        "mdwiki_en_all_maxi_2025-11",
        "refused_en_book_2026-12",
        "medlineplus_en_2026-12",
    ]
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hits = kiwix_search(client, "http://kiwix.internal:8080", books, "paracetamol")
    # 1 group request + 3 per-book retries (the refused book skipped).
    assert len(seen) == 4
    assert hits  # results from the books kiwix did accept
    assert all(hit["url"].startswith("/content/") for hit in hits)


def test_kiwix_search_skips_books_kiwix_refuses():
    # A single-book group that kiwix 400s (e.g. a ZIM with no fulltext
    # index, like the ted_mul bundles) is skipped — it must not mark the
    # whole library down.
    def handler(request: httpx.Request) -> httpx.Response:
        if "ted_mul" in request.url.params["books.name"][0]:
            return httpx.Response(400, content=b"<title>Invalid request</title>")
        return httpx.Response(
            200,
            content=KIWIX_SEARCH_FIXTURE.read_bytes(),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    books = ["mdwiki_en_all_maxi_2025-11", "ted_mul_medicine_2026-09"]
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hits = kiwix_search(client, "http://kiwix.internal:8080", books, "paracetamol")
    assert hits
    assert all(hit["url"].startswith("/content/") for hit in hits)


def test_kiwix_search_limit_maps_to_page_length():
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(search_stub(seen))
    with httpx.Client(transport=transport) as client:
        kiwix_search(
            client, "http://kiwix.internal:8080", SEARCH_BOOKS, "fever", limit=5
        )
    assert seen[0].url.params["pageLength"] == "5"


def test_kiwix_search_strips_kiwix_origin_from_result_urls():
    html = (
        b'<html><body><div class="results"><ul><li>'
        b'<a href="http://kiwix.internal:8080/content/book/Article">Article</a>'
        b"<cite>some <b>text</b></cite>"
        b'<div class="book-title">from Book</div>'
        b"</li></ul></div></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=html, headers={"content-type": "text/html"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hits = kiwix_search(client, "http://kiwix.internal:8080", ["book"], "q")
    assert hits[0]["url"] == "/content/book/Article"


def test_kiwix_search_no_books_or_blank_query_makes_no_request():
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(search_stub(seen))
    with httpx.Client(transport=transport) as client:
        assert kiwix_search(client, "http://kiwix.internal:8080", [], "fever") == []
        assert (
            kiwix_search(client, "http://kiwix.internal:8080", SEARCH_BOOKS, "  ") == []
        )
    # A book-selector-less /search is a 400 upstream — never attempted.
    assert seen == []


def test_kiwix_search_upstream_error_raises_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(httpx.HTTPError),
    ):
        kiwix_search(client, "http://kiwix.internal:8080", SEARCH_BOOKS, "fever")


@pytest.fixture
def unified_client(db_path):
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(search_stub()),
    )
    return TestClient(app)


def test_search_page_renders_formulary_and_library_sections(unified_client):
    page = unified_client.get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    # Formulary FTS section: drug link + name hit.
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text
    assert "acetaminophen" in page.text
    # Library section: hub-rewritten /content/ URLs, source title, lang badge.
    assert "/content/mdwiki_en_all_maxi_2025-11/Paracetamol" in page.text
    assert "MDWiki Medical Encyclopedia" in page.text
    assert "<b>Paracetamol</b>" in page.text  # highlight markers survive
    # Formulary hits render before library hits.
    assert page.text.index("acetaminophen") < page.text.index(
        "/content/mdwiki_en_all_maxi_2025-11/Paracetamol"
    )


def test_search_page_formulary_snippet_highlight_markers(unified_client):
    # "liver damage" hits only the warnings section text; the section hit
    # carries the highlighted snippet and its section link.
    page = unified_client.get("/search", params={"q": "liver damage", "lang": "en"})
    assert page.status_code == 200
    assert "<b>liver</b>" in page.text
    assert "Warnings" in page.text


def test_search_page_is_bilingual(unified_client):
    es = unified_client.get("/search", params={"q": "paracetamol", "lang": "es"})
    assert es.status_code == 200
    assert "paracetamol" in es.text
    assert "Formulario" in es.text
    assert "Biblioteca" in es.text
    # Language toggle preserves the query.
    match = re.search(r'href="(/search\?[^"]*lang=en[^"]*)"', es.text)
    assert match, "no language toggle link on the unified search page"
    toggle = match.group(1).replace("&amp;", "&")
    assert "lang=en" in toggle
    assert "q=paracetamol" in toggle


def test_search_page_empty_query_renders_landing_without_upstream_call(db_path):
    seen: list[httpx.Request] = []
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(search_stub(seen)),
    )
    client = TestClient(app)
    for lang, tip in (("en", "Search medicines"), ("es", "Busque medicamentos")):
        page = client.get("/search", params={"q": "", "lang": lang})
        assert page.status_code == 200
        assert 'action="/search"' in page.text
        assert tip in page.text
    assert seen == []  # landing page never touches the upstream


def test_search_page_kiwix_down_renders_formulary_with_notice(db_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(handler),
    )
    client = TestClient(app)
    page = client.get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    # Formulary section still renders; the library section degrades to a
    # plain-language notice instead of an error page.
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text
    assert "library search is unavailable" in page.text
    assert "/content/mdwiki" not in page.text

    es = client.get("/search", params={"q": "paracetamol", "lang": "es"})
    assert es.status_code == 200
    assert "búsqueda en la biblioteca no está disponible" in es.text


def test_search_page_kiwix_timeout_renders_formulary_with_notice(db_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        kiwix_transport=httpx.MockTransport(handler),
    )
    page = TestClient(app).get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text
    assert "library search is unavailable" in page.text


def test_search_page_bare_appliance_formulary_only_with_notice(db_path):
    # Zero-ZIM catalog: no upstream exists to call; the page says so.
    seen: list[httpx.Request] = []
    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        kiwix_transport=httpx.MockTransport(search_stub(seen)),
    )
    client = TestClient(app)
    page = client.get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text
    assert "no offline library installed" in page.text
    assert seen == []

    es = client.get("/search", params={"q": "paracetamol", "lang": "es"})
    assert "biblioteca sin conexión instalada" in es.text


def test_search_page_hostile_queries_return_200(unified_client):
    for q in (
        'AND ( " NEAR',
        "<script>alert(1)</script>",
        "%27%20OR%201=1--",
        "a" * 500,
        "??? &&& |||",
        "ñöé 中文",
    ):
        page = unified_client.get("/search", params={"q": q, "lang": "en"})
        assert page.status_code == 200, q


def test_search_page_escapes_html_in_formulary_section_text(tmp_path):
    # Snippet safety (Task 2 review ruling): the FTS snippet is raw source
    # text + <b> markers; the template must escape everything and restore
    # only the markers — a <script> in label text must never render as HTML.
    drugs = [
        make_drug(
            name_en="scripttest drug",
            name_es=None,
            translation_status="missing-es",
        )
    ]
    labels = [
        make_label(
            drug_name="scripttest drug",
            sections={
                "warnings": "Severe <script>alert(1)</script> liver damage may occur."
            },
        )
    ]
    db = tmp_path / "formulary.db"
    build_formulary_db(drugs, labels, db, SOURCE_VERSIONS)
    app = create_app(
        db,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(search_stub()),
    )
    page = TestClient(app).get("/search", params={"q": "liver damage", "lang": "en"})
    assert page.status_code == 200
    assert "<b>liver</b>" in page.text  # markers restored
    assert "&lt;script&gt;" in page.text  # source text escaped
    assert "<script>" not in page.text


def test_search_page_no_external_urls(unified_client):
    url_re = re.compile(r"https?://[^\s\"'<>]+")
    for lang in ("en", "es"):
        page = unified_client.get("/search", params={"q": "paracetamol", "lang": lang})
        for url in url_re.findall(page.text):
            host = re.sub(r"^https?://", "", url).split("/")[0].split(":")[0]
            assert host in {"localhost", "127.0.0.1"}, f"external URL {url}"


# --- Design tokens + unified styles (hub-ux Task 8) -------------------------
#
# tokens.css is the single source of truth (CSS custom properties); style.css
# (hub pages) and content.css (injected into proxied kiwix reading pages)
# both consume it via var(--arca-...). content.css is ADDITIVE on foreign
# ZIM pages: element selectors + inherited properties only, no layout
# overrides, no !important — a ZIM keeps its own layout and gains our
# type/colors. The #arca-topbar block is exempt (it styles our own element).
# Everything is local: no stylesheet may reference an external URL.

STATIC_DIR = Path(web_app_module.__file__).parent / "static"


def read_static(name: str) -> str:
    return (STATIC_DIR / name).read_text()


def css_rules(css: str) -> list[tuple[str, str]]:
    """(selector, declarations) pairs from a stylesheet.

    Comments are stripped; rules inside @media blocks surface individually
    (the at-rule prelude is not a selector and never matches the pattern).
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    return [
        (match.group(1).strip(), match.group(2))
        for match in re.finditer(r"([^{}@]+)\{([^{}]*)\}", css)
    ]


def test_no_external_urls_in_any_stylesheet():
    sheets = sorted(STATIC_DIR.glob("*.css"))
    assert {sheet.name for sheet in sheets} >= {
        "tokens.css",
        "content.css",
        "style.css",
    }
    for sheet in sheets:
        assert "http" not in sheet.read_text().lower(), sheet.name


def test_tokens_css_defines_the_design_system():
    tokens = read_static("tokens.css")
    # Palette (the existing hub blue stays the primary), type scale,
    # spacing scale, radii — all as :root custom properties.
    for token in (
        "--arca-color-primary",
        "--arca-color-ink",
        "--arca-color-paper",
        "--arca-font-family",
        "--arca-text-sm",
        "--arca-text-base",
        "--arca-text-lg",
        "--arca-space-1",
        "--arca-space-2",
        "--arca-space-3",
        "--arca-space-4",
        "--arca-radius-sm",
        "--arca-radius-md",
    ):
        assert re.search(rf"{re.escape(token)}\s*:", tokens), token
    # Declared once, in :root, and nowhere redefined downstream.
    assert tokens.count("--arca-color-primary:") == 1


def test_hub_and_content_stylesheets_consume_tokens():
    # Single source of truth: both stylesheets read the tokens, and neither
    # redeclares them (a redefinition would fork the palette).
    for name in ("style.css", "content.css"):
        css = read_static(name)
        assert "var(--arca-" in css, name
        assert not re.search(r"--arca-[\w-]+\s*:", css), name


def is_topbar_scoped(selector: str) -> bool:
    """True only when EVERY comma-separated part targets #arca-topbar.

    A mixed selector list like ``#arca-topbar a, body`` also styles ZIM
    content, so it must not ride the top-bar exemption.
    """
    parts = [part.strip() for part in selector.split(",")]
    return bool(selector.strip()) and all("#arca-topbar" in part for part in parts)


def layout_override_violations(css: str) -> list[str]:
    """Layout properties (position/float/display) on non-top-bar selectors."""
    violations = []
    for selector, body in css_rules(css):
        if is_topbar_scoped(selector):
            continue
        for prop in ("position", "float", "display"):
            if re.search(rf"(?<![-\w]){prop}\s*:", body):
                violations.append(f"layout property {prop!r} on {selector!r}")
    return violations


def scope_violations(css: str) -> list[str]:
    """Non-top-bar selectors that are not bare elements (class/id selectors)."""
    violations = []
    for selector, _body in css_rules(css):
        if is_topbar_scoped(selector):
            continue
        if "." in selector or "#" in selector:
            violations.append(selector)
    return violations


def test_content_css_is_additive_only():
    # The reading-page payload must never fight a ZIM's own layout:
    # no !important anywhere, and no layout properties on any selector
    # that is not our own #arca-topbar element.
    css = read_static("content.css")
    assert "!important" not in re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    assert css_rules(css)  # the parser actually sees rules
    assert layout_override_violations(css) == []


def test_content_css_styles_are_scoped_to_the_topbar_or_elements():
    # Selectors in content.css are bare elements (h1, p, a, ...) or scoped
    # to #arca-topbar; no class/id selectors that could collide with a
    # ZIM page's own classes.
    assert scope_violations(read_static("content.css")) == []


def test_additive_guards_reject_mixed_comma_selectors():
    # Guard of the guards: a selector list mixing the bar with page content
    # must NOT be exempted — every comma part has to target #arca-topbar.
    sneaky_layout = "#arca-topbar a, body { display: flex; position: fixed; }"
    assert layout_override_violations(sneaky_layout)
    sneaky_scope = "#arca-topbar a, .mw-content { color: red; }"
    assert scope_violations(sneaky_scope)
    # A genuinely bar-only selector list stays exempt.
    legit = "#arca-topbar a, #arca-topbar nav { display: flex; }"
    assert layout_override_violations(legit) == []
    assert scope_violations(legit) == []


def test_style_css_has_responsive_and_print_rules():
    css = read_static("style.css")
    assert "@media print" in css
    assert re.search(r"@media[^{]*max-width:\s*800px", css)
    assert re.search(r"@media[^{]*max-width:\s*480px", css)


def test_hub_pages_link_tokens_before_style(client):
    page = client.get("/")
    assert page.status_code == 200
    tokens_at = page.text.index('href="/static/tokens.css"')
    style_at = page.text.index('href="/static/style.css"')
    assert tokens_at < style_at
    for path in ("/static/tokens.css", "/static/content.css", "/static/style.css"):
        response = client.get(path)
        assert response.status_code == 200, path


def test_school_cards_use_honest_card_classes(schools_client):
    # The school grid was named .tier-cards/.tier-card although schools are
    # not tiers; renamed to .card-grid/.card (markup and CSS together).
    for path in ("/", "/schools"):
        page = schools_client.get(path)
        assert page.status_code == 200, path
        assert "tier-card" not in page.text, path
        assert 'class="card-grid' in page.text, path
        assert 'class="card school-card"' in page.text, path


def test_hub_search_input_has_no_autofocus(client):
    # autofocus on the hub search yanks keyboard/screen-reader focus past
    # the nav on every home visit; removed (Task 5 review note).
    page = client.get("/")
    assert page.status_code == 200
    assert "autofocus" not in page.text


def test_proxy_injects_content_styles_exactly_once(proxy_client):
    page = proxy_client.get(ARTICLE_PATH)
    assert page.status_code == 200
    # Tokens + content.css ride the top-bar injection point, exactly once.
    assert page.text.count("--arca-color-primary:") == 1
    assert page.text.count("<style") == 1
    # The bar's own styles live in the shared payload now, not in the
    # template: the injected block styles #arca-topbar and the page type.
    style_at = page.text.index("<style")
    payload = page.text[style_at : page.text.index("</style>", style_at)]
    assert "#arca-topbar" in payload
    assert "var(--arca-font-family)" in payload
    # Payload placement: right after <body>, bar first, then the style.
    body_end = page.text.index(ARTICLE_BODY_TAG) + len(ARTICLE_BODY_TAG)
    assert page.text[body_end:].startswith('<header id="arca-topbar" class="site-chrome">')
    assert page.text.index("<style", body_end) < page.text.index("</style>", body_end)


def test_proxy_payload_is_offline_and_language_independent(proxy_client):
    en = proxy_client.get(ARTICLE_PATH)
    es = proxy_client.get(ARTICLE_PATH, params={"lang": "es"})
    for page in (en, es):
        style_at = page.text.index("<style")
        payload = page.text[style_at : page.text.index("</style>", style_at)]
        assert "http" not in payload.lower()

    # The CSS payload is identical in both languages (only the bar copy
    # differs) — it is built once at startup, not per request.
    def payload_of(text: str) -> str:
        start = text.index("<style")
        return text[start : text.index("</style>", start)]

    assert payload_of(en.text) == payload_of(es.text)


# --- Final-review fix wave --------------------------------------------------
#
# Whole-branch review findings: per-book fallback must not swallow 5xx
# (merge gate), a missing formulary db must never 500 the hub, kiwix result
# URLs keep their #fragment, and reading pages hide the top bar in print.


def test_kiwix_search_fallback_reraises_non_400():
    # Finding 1: inside the per-book fallback, a book that 500s means kiwix
    # is unhealthy — that must propagate (route -> kiwix_down), not be
    # silently skipped into "no matching library articles".
    def handler(request: httpx.Request) -> httpx.Response:
        books = request.url.params.get_list("books.name")
        if len(books) > 1:
            return httpx.Response(400, content=b"<title>Invalid request</title>")
        if "sick" in books[0]:
            return httpx.Response(500, content=b"boom")
        return httpx.Response(
            200,
            content=KIWIX_SEARCH_FIXTURE.read_bytes(),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    books = ["mdwiki_en_all_maxi_2025-11", "sick_en_book_2026-12"]
    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(httpx.HTTPError),
    ):
        kiwix_search(client, "http://kiwix.internal:8080", books, "paracetamol")


def test_search_page_kiwix_500_in_fallback_shows_down_notice(db_path):
    # Finding 1, route level: group 400s, then a book 500s -> the page shows
    # the kiwix-down notice, never a silent empty-results library section.
    def handler(request: httpx.Request) -> httpx.Response:
        if len(request.url.params.get_list("books.name")) > 1:
            return httpx.Response(400, content=b"<title>Invalid request</title>")
        return httpx.Response(500, content=b"boom")

    app = create_app(
        db_path,
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(handler),
    )
    page = TestClient(app).get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    assert "library search is unavailable" in page.text
    assert f"/drug/{ACETAMINOPHEN_ID}" in page.text  # formulary still renders
    assert "No matching library articles" not in page.text


def test_pages_render_without_a_formulary_db(tmp_path):
    # Finding 2: bare-appliance provisioning window — no db file yet. Every
    # hub page renders with empty sources/results instead of a 500.
    app = create_app(
        tmp_path / "missing.db",
        kiwix_base_url="http://localhost:8080",
        zim_names=SEARCH_BOOKS,
        zim_meta=SEARCH_ZIM_META,
        kiwix_transport=httpx.MockTransport(search_stub()),
    )
    client = TestClient(app)
    for route in ("/", "/search", "/library", "/schools", "/formulary"):
        page = client.get(route, params={"lang": "en"})
        assert page.status_code == 200, route
    # Searching works too: library hits render, formulary section is empty.
    page = client.get("/search", params={"q": "paracetamol", "lang": "en"})
    assert page.status_code == 200
    assert "/content/mdwiki_en_all_maxi_2025-11/Paracetamol" in page.text
    # The footer's build metadata falls back instead of crashing.
    assert "unknown" in page.text
    # The API answers with an empty JSON list.
    api = client.get("/api/drugs", params={"q": "paracetamol", "lang": "en"})
    assert api.status_code == 200
    assert api.json() == []
    # A drug page is a plain not-found, not a crash.
    detail = client.get("/drug/1", params={"lang": "en"})
    assert detail.status_code == 404


def test_kiwix_search_result_urls_keep_fragments():
    # Finding 4: deep-section hits must land on their #anchor, not page top.
    html = (
        b'<html><body><div class="results"><ul><li>'
        b'<a href="/content/book/Article#History">Article</a>'
        b"<cite>some <b>text</b></cite>"
        b"</li></ul></div></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=html, headers={"content-type": "text/html"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        hits = kiwix_search(client, "http://kiwix.internal:8080", ["book_en"], "q")
    assert hits[0]["url"] == "/content/book/Article#History"


def test_content_css_hides_topbar_when_printing():
    # Finding 5: reading pages never load style.css, so their print rule
    # must live in content.css (the #arca-topbar guard exemption covers it).
    css = read_static("content.css")
    assert re.search(
        r"@media print\s*\{\s*#arca-topbar\s*\{\s*display:\s*none;?\s*\}\s*\}", css
    )


# --- University destination: card + nav + /learn/ (university pack, Task 5) --
#
# Task 5 spike outcome (the spec's port fallback): Kolibri 0.19.x has a
# URL_PATH_PREFIX setting, but it is upstream-marked "not heavily tested"
# and Kolibri serves lesson (zip) content from a SEPARATE alternate-origin
# port (`kolibri start --zip-port` / ZIP_CONTENT_PORT) that a single-origin
# /learn/ subpath proxy cannot capture — so Kolibri binds the guest LAN on
# :8082 and the hub links out instead of proxying: a University card on the
# home page plus a nav entry (rendered only when --university-url is set),
# and /learn/ 302s to Kolibri on the host the client is already talking to.
# The card is static markup — no upstream check at render time — so a down
# Kolibri can never break the home page.

UNIVERSITY_URL = "http://127.0.0.1:8082"


@pytest.fixture
def university_client(db_path):
    return TestClient(
        create_app(
            db_path,
            kiwix_base_url="http://localhost:8080",
            zim_names=WIKIPEDIA_ZIMS,
            university_url=UNIVERSITY_URL,
        )
    )


def test_university_card_renders_bilingual_with_tokens(university_client):
    en = university_client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    # Same card idiom as the school cards: token-styled classes, no inline
    # styling, a same-origin /learn/ link (never the loopback upstream URL).
    assert 'class="card university-card"' in en.text
    assert "University" in en.text
    assert "Khan Academy" in en.text
    assert 'href="/learn/"' in en.text
    assert UNIVERSITY_URL not in en.text

    es = university_client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    assert 'class="card university-card"' in es.text
    assert "Universidad" in es.text
    assert 'href="/learn/"' in es.text


def test_university_nav_entry_when_enabled(university_client):
    nav = nav_of(university_client.get("/", params={"lang": "en"}).text)
    assert 'href="/learn/"' in nav
    assert "University" in nav
    es_nav = nav_of(university_client.get("/", params={"lang": "es"}).text)
    assert 'href="/learn/"' in es_nav
    assert "Universidad" in es_nav


def test_university_card_absent_when_not_enabled(client):
    # Default create_app (no --university-url): no card, no nav entry, and
    # /learn/ is a plain 404 — an appliance without the university pack is
    # unchanged.
    page = client.get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert "/learn/" not in page.text
    assert "University" not in page.text
    assert "/learn/" not in nav_of(page.text)
    missing = client.get("/learn/", follow_redirects=False)
    assert missing.status_code == 404


def test_learn_redirects_to_kolibri_on_the_request_host(university_client):
    # Kolibri binds the appliance LAN (spike fallback), so the redirect
    # target is the host the client is already talking to, on Kolibri's
    # port — never the server-side loopback upstream.
    response = university_client.get(
        "/learn/",
        headers={"host": "arca-appliance.local"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "http://arca-appliance.local:8082/"


def test_learn_redirect_uses_the_configured_port(db_path):
    app = create_app(db_path, university_url="http://127.0.0.1:9999")
    response = TestClient(app).get(
        "/learn/",
        headers={"host": "appliance.lan"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "http://appliance.lan:9999/"


def test_library_stays_open_with_the_university_card_enabled(university_client):
    # Review Focus 6 (binding): the university destination is an optional
    # add-on — every library page answers 200 directly, never a redirect
    # to any login, with the card enabled.
    for route in ("/", "/library", "/search", "/schools", "/formulary"):
        for lang in ("en", "es"):
            response = university_client.get(
                route, params={"lang": lang}, follow_redirects=False
            )
            assert response.status_code == 200, (route, lang)


def test_university_url_flag_enables_the_card(monkeypatch, db_path, tmp_path):
    # Bare --university-url enables the destination at the default
    # loopback upstream; an explicit value overrides it.
    monkeypatch.chdir(tmp_path)
    calls = run_main(
        monkeypatch,
        ["compendium.web", "--db", str(db_path), "--university-url"],
    )
    client = TestClient(calls["app"])
    page = client.get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'class="card university-card"' in page.text
    redirect = client.get(
        "/learn/", headers={"host": "appliance.lan"}, follow_redirects=False
    )
    assert redirect.headers["location"] == "http://appliance.lan:8082/"


def test_university_url_flag_accepts_an_explicit_url(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = run_main(
        monkeypatch,
        [
            "compendium.web",
            "--db",
            str(db_path),
            "--university-url",
            "http://127.0.0.1:9999",
        ],
    )
    redirect = TestClient(calls["app"]).get(
        "/learn/", headers={"host": "appliance.lan"}, follow_redirects=False
    )
    assert redirect.headers["location"] == "http://appliance.lan:9999/"


def test_reload_flag_exports_university_url(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)
    run_main(
        monkeypatch,
        ["compendium.web", "--db", str(db_path), "--reload", "--university-url"],
    )
    assert os.environ["ARCA_UNIVERSITY_URL"] == "http://127.0.0.1:8082"


def test_dev_factory_builds_university_from_env(monkeypatch, db_path):
    dev = load_dev_module(
        monkeypatch,
        ARCA_DB=str(db_path),
        ARCA_UNIVERSITY_URL="http://127.0.0.1:8082",
    )
    page = TestClient(dev.app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'class="card university-card"' in page.text


# --- People administration: card + nav + /admin/ (identity pack, Task 4) --------
#
# The arca-people admin service is a SEPARATE OIDC-fronted app on :8084; the
# hub stays login-free (Global Constraints: the library stays open). The hub
# only gains a card + nav entry, gated on --people-url exactly like the
# University card, and a /admin/ redirect that sends clients to the people
# service on the host they are already talking to — never a loopback origin
# in client-facing markup. Enablement on the appliance follows the identity
# installer's /etc/arca/identity-enabled marker via the hub unit's optional
# EnvironmentFile (tests/test_image_layout.py pins the unit side).

PEOPLE_URL = "http://127.0.0.1:8084"


@pytest.fixture
def people_client(db_path):
    return TestClient(
        create_app(
            db_path,
            kiwix_base_url="http://localhost:8080",
            zim_names=WIKIPEDIA_ZIMS,
            people_url=PEOPLE_URL,
        )
    )


def test_people_card_renders_bilingual_with_tokens(people_client):
    en = people_client.get("/", params={"lang": "en"})
    assert en.status_code == 200
    # Same card idiom as the university card: token-styled classes, a
    # same-origin /admin/ link (never the loopback upstream URL).
    assert 'class="card admin-card"' in en.text
    assert "Administration" in en.text
    assert 'href="/admin/"' in en.text
    assert PEOPLE_URL not in en.text

    es = people_client.get("/", params={"lang": "es"})
    assert es.status_code == 200
    assert 'class="card admin-card"' in es.text
    assert "Administración" in es.text
    assert 'href="/admin/"' in es.text


def test_people_nav_entry_when_enabled(people_client):
    nav = nav_of(people_client.get("/", params={"lang": "en"}).text)
    assert 'href="/admin/"' in nav
    assert "Administration" in nav
    es_nav = nav_of(people_client.get("/", params={"lang": "es"}).text)
    assert 'href="/admin/"' in es_nav
    assert "Administración" in es_nav


def test_people_card_absent_when_not_enabled(client):
    # Default create_app (no --people-url): no card, no nav entry, and
    # /admin/ is a plain 404 — an appliance without the identity pack is
    # unchanged.
    page = client.get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert "/admin/" not in page.text
    assert "Administration" not in page.text
    assert "/admin/" not in nav_of(page.text)
    missing = client.get("/admin/", follow_redirects=False)
    assert missing.status_code == 404


def test_admin_redirects_to_people_on_the_request_host(people_client):
    # arca-people binds the appliance LAN, so the redirect target is the
    # host the client is already talking to, on the people port — never
    # the server-side loopback upstream.
    response = people_client.get(
        "/admin/",
        headers={"host": "arca-appliance.local"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "http://arca-appliance.local:8084/"


def test_admin_redirect_uses_the_configured_port(db_path):
    app = create_app(db_path, people_url="http://127.0.0.1:9999")
    response = TestClient(app).get(
        "/admin/",
        headers={"host": "appliance.lan"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "http://appliance.lan:9999/"


def test_library_stays_open_with_the_people_card_enabled(people_client):
    # Review Focus (binding): the people destination is an optional add-on —
    # every library page answers 200 directly, never a redirect to any
    # login, with the card enabled.
    for route in ("/", "/library", "/search", "/schools", "/formulary"):
        for lang in ("en", "es"):
            response = people_client.get(
                route, params={"lang": lang}, follow_redirects=False
            )
            assert response.status_code == 200, (route, lang)


def test_people_url_flag_enables_the_card(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)
    calls = run_main(
        monkeypatch,
        ["compendium.web", "--db", str(db_path), "--people-url"],
    )
    client = TestClient(calls["app"])
    page = client.get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'class="card admin-card"' in page.text
    redirect = client.get(
        "/admin/", headers={"host": "appliance.lan"}, follow_redirects=False
    )
    assert redirect.headers["location"] == "http://appliance.lan:8084/"


def test_people_url_flag_accepts_an_explicit_url(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)
    run_main(
        monkeypatch,
        [
            "compendium.web",
            "--db",
            str(db_path),
            "--people-url",
            "http://127.0.0.1:9999",
        ],
    )


def test_reload_flag_exports_people_url(monkeypatch, db_path, tmp_path):
    monkeypatch.chdir(tmp_path)
    run_main(
        monkeypatch,
        ["compendium.web", "--db", str(db_path), "--reload", "--people-url"],
    )
    assert os.environ["ARCA_PEOPLE_URL"] == "http://127.0.0.1:8084"


def test_dev_factory_builds_people_from_env(monkeypatch, db_path):
    dev = load_dev_module(
        monkeypatch,
        ARCA_DB=str(db_path),
        ARCA_PEOPLE_URL="http://127.0.0.1:8084",
    )
    page = TestClient(dev.app).get("/", params={"lang": "en"})
    assert page.status_code == 200
    assert 'class="card admin-card"' in page.text
