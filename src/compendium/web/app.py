"""Bilingual (EN/ES) hub and formulary web service.

Serves the search-first landing hub (unified search box, school cards,
language-layered library list, tools row), the schools, the unified
search, the faceted library browse page, and the formulary UI. Built
for an offline LAN appliance: nothing references an external host — CSS
is local, and encyclopedia content is served through the hub's own
``/content/`` reverse proxy to the localhost-bound kiwix-serve
(``kiwix_base_url`` is the server-side proxy target, never a
client-facing origin). All UI copy lives in :data:`STRINGS`; the medical
disclaimer renders in both languages on every page, and drug/label pages
additionally carry the trained-personnel warning.

The optional University destination (``university_url``) is the one
deliberate exception to same-origin serving: the Task 5 spike rejected a
``/learn/`` subpath proxy (Kolibri serves zip lesson content from a
separate alternate-origin port that a single-origin proxy cannot
capture), so Kolibri binds the appliance LAN and the hub links out — a
card + nav entry (rendered only when enabled) and a ``/learn/`` 302 to
Kolibri on the host the client is already talking to. The card is static
markup with no upstream check, so a down Kolibri never breaks the hub.

The optional Administration destination (``people_url``, identity pack)
mirrors that pattern exactly: the arca-people service is a SEPARATE
OIDC-fronted app on :8084 — the hub stays login-free forever — linked by
a card + nav entry (rendered only when enabled) and an ``/admin/`` 302 to
the people service on the request's host.

kiwix cross-ZIM fulltext search is queried server-side at kiwix's
ROOT-level ``/search`` endpoint (never proxied through ``/content/``).
Contract verified live against the shipped kiwix-tools 3.8.2 build on
2026-12-06 (preview VM and a local kiwix-serve over ``data/zims``):
``/search?pattern=<q>&books.name=<b1>&books.name=<b2>...`` — repeated
``books.name`` per book, one request per LANGUAGE group (kiwix rejects
mixed-language multi-ZIM requests; the legacy ``content`` param silently
searches only the first book). Result markup: result items are
``div.results > ul > li``, each carrying ``a[href]`` (title; href is
``/content/<book>/<path>``, occasionally with the kiwix origin prefixed),
``cite`` (snippet with ``<b>`` highlight markers), ``div.book-title``
(``from <source title>``) and ``div.informations`` (word count). The
selector used by :func:`kiwix_search` is ``div.results li``; a recorded
page lives at ``tests/fixtures/web/kiwix_search_paracetamol.html``.
"""

import json
import os
import re
import sqlite3
from contextlib import closing
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx
from bs4 import BeautifulSoup, NavigableString
from fastapi import FastAPI, Request
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from compendium import reader as reader_mod
from compendium.curriculum import (
    Curriculum,
    load_curriculum,
    validate_curriculum,
)

DISCLAIMER_VERSION = "1.0"

DISCLAIMER_EN = (
    "This compendium is an offline reference work. It does not replace "
    "professional medical judgment, diagnosis, or treatment. Always verify "
    "doses, indications, and contraindications against current local "
    "protocols and the product label before administering any "
    "medication."
)
DISCLAIMER_ES = (
    "Este compendio es una obra de referencia sin conexión. No sustituye "
    "el juicio médico profesional, el diagnóstico ni el tratamiento. "
    "Verifique siempre las dosis, indicaciones y contraindicaciones con "
    "los protocolos locales vigentes y la etiqueta del fabricante antes "
    "de administrar cualquier medicamento."
)
TRAINED_WARNING_EN = (
    "Warning: this page contains clinical information intended for trained "
    "health personnel. Do not use it to self-diagnose or self-medicate."
)
TRAINED_WARNING_ES = (
    "Advertencia: esta página contiene información clínica destinada a "
    "personal sanitario capacitado. No la utilice para autodiagnosticarse "
    "ni automedicarse."
)

LANGS = ("en", "es")

TIER_IDS = ("L0", "L1", "L2", "L3", "L4")

# Library facet vocabulary (schema v3 `type`); order is the facet display
# order. Membership must match manifest.CONTENT_TYPES — pinned by a test.
# Entries with no/unknown type (schema v2 catalogs, hand-copied ZIMs)
# facet under the pseudo-type "other".
CONTENT_TYPE_IDS = (
    "encyclopedia",
    "textbook",
    "guideline",
    "course",
    "talks",
    "reference",
    "formulary",
)

# Cap on HTML buffered for top-bar injection: larger pages stream through
# unmodified rather than sitting whole in appliance memory.
MAX_INJECT_BYTES = 10 * 1024 * 1024

# kiwix-serve gets explicit connect/read bounds so a wedged upstream turns
# into the hub's 502 page instead of a hung request.
KIWIX_PROXY_TIMEOUT = httpx.Timeout(connect=10.0, read=10.0, write=10.0, pool=10.0)

# The unified search page waits on kiwix inline, so its bound is tighter:
# a slow upstream degrades to the formulary-only page within 5 seconds.
KIWIX_SEARCH_TIMEOUT = httpx.Timeout(connect=5.0, read=5.0, write=5.0, pool=5.0)

# Framing/encoding headers describe the upstream hop, not the (possibly
# re-injected) body the hub sends to the client.
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "transfer-encoding",
        "te",
        "trailer",
        "upgrade",
        "content-encoding",
        "content-length",
    }
)

_BODY_TAG_RE = re.compile(rb"<body[^>]*>", re.IGNORECASE)


def _inject_topbar(html: bytes, bar_html: str) -> bytes:
    """Insert ``bar_html`` right after the first ``<body...>`` tag.

    Pages without a ``<body>`` tag are served unmodified — a page the
    injection cannot place is better served bare than mangled.
    """
    match = _BODY_TAG_RE.search(html)
    if match is None:
        return html
    return html[: match.end()] + bar_html.encode("utf-8") + html[match.end() :]


def _rewrite_location(location: str, kiwix_base_url: str) -> str:
    """Keep upstream redirects on the hub.

    kiwix 302s retired paths (e.g. ``/A/<title>``) at its own origin;
    stripping the kiwix origin turns an absolute Location back into the
    same-origin ``/content/...`` path the hub serves.
    """
    prefix = kiwix_base_url.rstrip("/")
    if location.startswith(prefix + "/"):
        return location[len(prefix) :]
    return location


def _tiers_for_zim(name: str, zim_meta: dict[str, dict]) -> set[str]:
    """Audience tiers for a ZIM, from the zims.json catalog (schema v3).

    The catalog's ``tiers`` are copied from each source's manifest entry —
    the single source of truth. A ZIM with no catalog entry (hand-copied,
    older bundle, new source family) renders under EVERY tier with its raw
    name so new content is loud, never unreachable.
    """
    tiers = (zim_meta.get(name) or {}).get("tiers")
    if isinstance(tiers, list):
        ids = {f"L{t}" for t in tiers if isinstance(t, int)} & set(TIER_IDS)
        if ids:
            return ids
    return set(TIER_IDS)


def zim_names_from_dir(zims_dir: Path) -> list[str]:
    """Derive the servable ZIM set from ``*.zim`` files in ``zims_dir``."""
    zims_dir = Path(zims_dir)
    if not zims_dir.is_dir():
        return []
    return sorted(path.stem for path in zims_dir.glob("*.zim"))


def zim_metadata_from_dir(zims_dir: Path) -> dict[str, dict]:
    """ZIM display metadata from the pipeline's ``zims.json`` catalog.

    Schema v3 entries carry ``title``, ``lang``, ``tiers`` (audience
    tier integers from the manifest), ``type`` (the source's
    ``content_type``), and ``kind`` (``zim`` | ``media``); v2 entries
    (no type/kind) and v1 entries (title/lang only) are still
    understood — their ZIMs render under every tier when ``tiers`` is
    absent. When the file
    is absent (hand-copied ZIMs, older bundles) the hub falls back to the
    raw slug and renders no language badge.
    """
    zims_dir = Path(zims_dir)
    catalog = zims_dir / "zims.json"
    if not catalog.is_file():
        return {}
    try:
        entries = json.loads(catalog.read_text())
    except (OSError, ValueError):
        return {}
    meta = {}
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            tiers = entry.get("tiers")
            kind = entry.get("kind")
            meta[entry["name"]] = {
                "title": entry.get("title") or entry["name"],
                "lang": entry.get("lang"),
                "tiers": tiers if isinstance(tiers, list) else None,
                "type": entry.get("type"),
                "kind": kind if kind in ("zim", "media") else None,
            }
    return meta


LABEL_SECTION_KEYS = (
    "indications_and_usage",
    "dosage_and_administration",
    "warnings",
    "contraindications",
    "pregnancy",
    "pediatric_use",
    "geriatric_use",
)

STRINGS: dict[str, dict[str, str]] = {
    "site_title": {"en": "Medical Compendium", "es": "Compendio Médico"},
    "hub_heading": {
        "en": "Choose your starting point",
        "es": "Elija su punto de partida",
    },
    "hub_intro": {
        "en": "Everything works without internet. Search medicines and the "
        "offline library, or follow a guided school for your role.",
        "es": "Todo funciona sin internet. Busque medicamentos y en la "
        "biblioteca sin conexión, o siga una escuela guiada para su rol.",
    },
    "continue_heading": {
        "en": "Continue where you left off",
        "es": "Continúe donde lo dejó",
    },
    # Task 7 progress UI: rendered into data attributes, consumed by
    # progress.js. {pct} is the percent placeholder progress.js substitutes.
    "continue_label": {"en": "Continue", "es": "Continuar"},
    "progress_complete": {"en": "{pct}% complete", "es": "{pct}% completado"},
    "mark_complete": {"en": "Mark complete", "es": "Marcar completado"},
    "tools_heading": {"en": "Tools", "es": "Herramientas"},
    "browse_library": {
        "en": "Browse the library",
        "es": "Explorar la biblioteca",
    },
    "show_all_langs": {
        "en": "Show all languages",
        "es": "Mostrar todos los idiomas",
    },
    "hide_other_langs": {
        "en": "Hide other languages",
        "es": "Ocultar otros idiomas",
    },
    "card_formulary_link": {
        "en": "Search the formulary",
        "es": "Buscar en el formulario",
    },
    "formulary_title": {
        "en": "Formulary search",
        "es": "Búsqueda en el formulario",
    },
    "search_placeholder": {
        "en": "Search by drug name (English or Spanish)…",
        "es": "Buscar por nombre de medicamento (inglés o español)…",
    },
    "search_button": {"en": "Search", "es": "Buscar"},
    "no_results": {
        "en": "No matching drugs.",
        "es": "No hay medicamentos coincidentes.",
    },
    "badge_source_es": {
        "en": "Spanish name from source",
        "es": "Nombre en español de la fuente",
    },
    "badge_missing_es": {
        "en": "No verified Spanish name",
        "es": "Nombre en español no disponible",
    },
    "drug_not_found": {
        "en": "Drug not found.",
        "es": "Medicamento no encontrado.",
    },
    "no_label_text": {
        "en": "No label text available for this drug.",
        "es": "No hay texto de etiqueta disponible para este medicamento.",
    },
    "label_heading": {
        "en": "Label information (DailyMed, in English)",
        "es": "Información de etiqueta (DailyMed, en inglés)",
    },
    "sources_heading": {"en": "Content sources", "es": "Fuentes de contenido"},
    "built_at_label": {"en": "Built", "es": "Generado"},
    "disclaimer_version_label": {
        "en": "Disclaimer version",
        "es": "Versión del aviso",
    },
    "forms_heading": {"en": "Forms", "es": "Formas"},
    "notes_heading": {"en": "Notes", "es": "Notas"},
    "atc_label": {"en": "ATC code", "es": "Código ATC"},
    "eml_section_label": {
        "en": "WHO EML section",
        "es": "Sección de la lista OMS",
    },
    "section_indications_and_usage": {
        "en": "Indications and usage",
        "es": "Indicaciones y uso",
    },
    "section_dosage_and_administration": {
        "en": "Dosage and administration",
        "es": "Dosificación y administración",
    },
    "section_warnings": {"en": "Warnings", "es": "Advertencias"},
    "section_contraindications": {
        "en": "Contraindications",
        "es": "Contraindicaciones",
    },
    "section_pregnancy": {"en": "Pregnancy", "es": "Embarazo"},
    "section_pediatric_use": {"en": "Pediatric use", "es": "Uso pediátrico"},
    "section_geriatric_use": {"en": "Geriatric use", "es": "Uso geriátrico"},
    "trained_warning_heading": {
        "en": "Trained personnel only",
        "es": "Solo personal capacitado",
    },
    "back_to_search": {"en": "Back to search", "es": "Volver a la búsqueda"},
    "back_to_hub": {"en": "Home", "es": "Inicio"},
    "schools_nav": {"en": "Schools", "es": "Escuelas"},
    "schools_heading": {
        "en": "Schools — guided learning paths",
        "es": "Escuelas — rutas de aprendizaje guiadas",
    },
    "schools_intro": {
        "en": "Sequenced learning paths for each role, built from the "
        "offline library. Work through the modules in order; each one "
        "assumes the concepts of the ones before it.",
        "es": "Rutas de aprendizaje secuenciadas para cada rol, creadas "
        "a partir de la biblioteca sin conexión. Trabaje los módulos en "
        "orden; cada uno supone los conceptos de los anteriores.",
    },
    "level_label": {"en": "Level", "es": "Nivel"},
    "module_label": {"en": "Module", "es": "Módulo"},
    "view_path": {
        "en": "View learning path",
        "es": "Ver ruta de aprendizaje",
    },
    "checklist_heading": {
        "en": "Competency checklist — supervisor sign-off",
        "es": "Lista de competencias — validación del supervisor",
    },
    "checklist_intro": {
        "en": "A supervisor observes each competency in practice and signs "
        "it off before you move to the next module.",
        "es": "Un supervisor observa cada competencia en la práctica y la "
        "valida antes de que pase al siguiente módulo.",
    },
    "back_to_schools": {
        "en": "All schools",
        "es": "Todas las escuelas",
    },
    "school_not_found": {
        "en": "School not found.",
        "es": "Escuela no encontrada.",
    },
    "item_kind_formulary": {"en": "Formulary", "es": "Formulario"},
    "nav_search": {"en": "Search", "es": "Buscar"},
    "nav_library": {"en": "Library", "es": "Biblioteca"},
    "nav_formulary": {"en": "Formulary", "es": "Formulario"},
    "nav_university": {"en": "University", "es": "Universidad"},
    "nav_menu": {"en": "Menu", "es": "Menú"},
    "university_card_title": {"en": "Khan Academy", "es": "Khan Academy"},
    "university_card_desc": {
        "en": "Video lessons and exercises in English and Spanish — "
        "fully offline, no internet needed.",
        "es": "Lecciones en vídeo y ejercicios en inglés y español — "
        "totalmente sin conexión, sin necesidad de internet.",
    },
    "university_card_link": {
        "en": "Open the university",
        "es": "Abrir la universidad",
    },
    "people_card_title": {"en": "Administration", "es": "Administración"},
    "people_card_desc": {
        "en": "Sign in to manage people, groups, and notifications "
        "— for site administrators.",
        "es": "Inicie sesión para administrar personas, grupos y "
        "notificaciones — para administradores del sitio.",
    },
    "people_card_link": {
        "en": "Open the admin console",
        "es": "Abrir la consola de administración",
    },
    "nav_administration": {"en": "Administration", "es": "Administración"},
    "library_down_heading": {
        "en": "The library server is not responding",
        "es": "El servidor de la biblioteca no responde",
    },
    "library_down_body": {
        "en": "The offline encyclopedia did not answer. It may still be "
        "starting up — try again in a minute.",
        "es": "La enciclopedia sin conexión no respondió. Puede que aún se "
        "esté iniciando; inténtelo de nuevo en un minuto.",
    },
    "search_title": {"en": "Search", "es": "Buscar"},
    "search_heading": {
        "en": "Search the compendium",
        "es": "Buscar en el compendio",
    },
    "unified_search_placeholder": {
        "en": "Search medicines and the offline library…",
        "es": "Busque medicamentos y en la biblioteca sin conexión…",
    },
    "search_tip_formulary": {
        "en": "Search medicines by name (English or Spanish) or by symptom "
        "to find doses and warnings in the formulary.",
        "es": "Busque medicamentos por nombre (inglés o español) o por "
        "síntoma para encontrar dosis y advertencias en el formulario.",
    },
    "search_tip_library": {
        "en": "The same box searches the whole offline library — "
        "encyclopedias, guidelines, and textbooks — full text.",
        "es": "La misma caja busca en toda la biblioteca sin conexión — "
        "enciclopedias, guías y libros de texto — en todo el texto.",
    },
    "search_formulary_heading": {
        "en": "Formulary (medicines)",
        "es": "Formulario (medicamentos)",
    },
    "library_results_heading": {
        "en": "Offline library",
        "es": "Biblioteca sin conexión",
    },
    "no_library_results": {
        "en": "No matching library articles.",
        "es": "No hay artículos coincidentes en la biblioteca.",
    },
    "library_search_down": {
        "en": "The offline library search is unavailable right now — only "
        "formulary results are shown. Try again in a minute.",
        "es": "La búsqueda en la biblioteca no está disponible en este "
        "momento; solo se muestran resultados del formulario. Inténtelo de "
        "nuevo en un minuto.",
    },
    "no_library_notice": {
        "en": "This appliance has no offline library installed — only "
        "formulary results are shown.",
        "es": "Este equipo no tiene una biblioteca sin conexión instalada; "
        "solo se muestran resultados del formulario.",
    },
    "library_heading": {"en": "Library", "es": "Biblioteca"},
    "library_intro": {
        "en": "Every source in the offline collection. Filter by content "
        "type or language; everything works without internet.",
        "es": "Todas las fuentes de la colección sin conexión. Filtre por "
        "tipo de contenido o idioma; todo funciona sin internet.",
    },
    "library_empty": {
        "en": "This appliance has no library installed yet. Sources will "
        "appear here once content is added.",
        "es": "Este equipo aún no tiene una biblioteca instalada. Las "
        "fuentes aparecerán aquí cuando se añada contenido.",
    },
    "library_filter_empty": {
        "en": "No sources match this filter.",
        "es": "Ninguna fuente coincide con este filtro.",
    },
    "facet_all_types": {"en": "All types", "es": "Todos los tipos"},
    "type_encyclopedia": {"en": "Encyclopedia", "es": "Enciclopedia"},
    "type_textbook": {"en": "Textbook", "es": "Libro de texto"},
    "type_guideline": {"en": "Guideline", "es": "Guía"},
    "type_course": {"en": "Course", "es": "Curso"},
    "type_talks": {"en": "Talks", "es": "Charlas"},
    "type_reference": {"en": "Reference", "es": "Referencia"},
    "type_formulary": {"en": "Formulary", "es": "Formulario"},
    "type_other": {"en": "Other", "es": "Otros"},
    "media_badge": {
        "en": "Playback arrives with a future update",
        "es": "La reproducción llegará en una actualización futura",
    },
    # Reader chrome (reader wave Task 4): the embedded PDF/EPUB viewer has
    # its own topbar/sidebar chrome (no kiwix-injected bar on reader pages).
    "reader_back": {"en": "Back to the book", "es": "Volver al libro"},
    "reader_sidebar_toggle": {"en": "Contents", "es": "Contenido"},
    "reader_sidebar_close": {"en": "Close contents", "es": "Cerrar contenido"},
    "reader_download": {"en": "Download", "es": "Descargar"},
    "reader_theme_toggle": {"en": "Theme", "es": "Tema"},
    "reader_theme_light": {"en": "Light", "es": "Claro"},
    "reader_theme_dark": {"en": "Dark", "es": "Oscuro"},
    "reader_theme_system": {"en": "System", "es": "Sistema"},
    "reader_zoom_in": {"en": "Zoom in", "es": "Acercar"},
    "reader_zoom_out": {"en": "Zoom out", "es": "Alejar"},
    "reader_prev": {"en": "Previous page", "es": "Página anterior"},
    "reader_next": {"en": "Next page", "es": "Página siguiente"},
    "reader_loading": {"en": "Loading document…", "es": "Cargando documento…"},
    "reader_load_error": {
        "en": "The document could not be loaded.",
        "es": "No se pudo cargar el documento.",
    },
    "reader_js_required": {
        "en": "The embedded reader needs JavaScript — use the download "
        "link instead.",
        "es": "El lector integrado necesita JavaScript; use el enlace de "
        "descarga.",
    },
}


def _clamp_lang(lang: str) -> str:
    return lang if lang in LANGS else "en"


def _other_lang(lang: str) -> str:
    return "es" if lang == "en" else "en"


def _zim_language(name: str, zim_meta: dict[str, dict]) -> str | None:
    """Language of a ZIM from the catalog, else from its name tokens.

    Fallback for ZIMs without catalog metadata: the wave-1 naming
    convention embeds the language code as an underscore-separated token
    (wikipedia_en_medicine_..., who_guidelines_es_...).
    """
    meta = zim_meta.get(name)
    if meta and meta.get("lang"):
        return meta["lang"]
    for part in name.split("_"):
        if part in LANGS:
            return part
    return None


def _visible_zims(
    zim_names: list[str],
    zim_meta: dict[str, dict],
    lang: str,
    include_all: bool,
) -> list[dict]:
    """Library entries for the page's language layer.

    By default (``include_all=False``) only the page language plus
    bilingual/unknown-language sources are listed; single-language sources
    in the other language stay one click away behind ``?all_langs=1`` —
    badged, never silently gone. ZIMs without catalog metadata keep their
    raw slug as title (loud, never unreachable). Entries carry their
    language for the EN/ES badge and sort page-language-first, then
    alphabetically.
    """
    entries = []
    for name in zim_names:
        zim_lang = _zim_language(name, zim_meta)
        other_language = zim_lang in LANGS and zim_lang != lang
        if other_language and not include_all:
            continue
        entries.append(
            {
                "name": name,
                "title": zim_meta.get(name, {}).get("title") or name,
                "url": f"/content/{name}/",
                "lang": zim_lang,
            }
        )
    entries.sort(key=lambda e: (e["lang"] in LANGS and e["lang"] != lang, e["name"]))
    return entries


def _library_cards(
    zim_names: list[str],
    zim_meta: dict[str, dict],
    lang: str,
    include_all: bool,
) -> list[dict]:
    """Library browse cards: every catalog entry plus every servable ZIM.

    The card set is the union of the zims.json catalog and the on-disk
    *.zim set, so media collections (catalog-only ``media/<slug>`` names,
    no ZIM) appear and hand-copied ZIMs without a catalog entry stay
    reachable. Schema v2/v1 entries (no ``type``/``kind``) facet under
    ``"other"`` and are treated as ZIMs; an unrecognized ``kind`` is never
    trusted. Same language layer as the hub list (``_visible_zims``):
    other single-language sources appear only with ``include_all``.
    Media cards carry no URL — playback arrives with a future update.
    """
    cards = []
    for name in sorted(set(zim_names) | set(zim_meta)):
        zim_lang = _zim_language(name, zim_meta)
        if zim_lang in LANGS and zim_lang != lang and not include_all:
            continue
        meta = zim_meta.get(name) or {}
        kind = meta.get("kind") if meta.get("kind") in ("zim", "media") else "zim"
        ctype = meta.get("type")
        if ctype not in CONTENT_TYPE_IDS:
            ctype = "other"
        cards.append(
            {
                "name": name,
                "title": meta.get("title") or name,
                "kind": kind,
                "type": ctype,
                "lang": zim_lang,
                "tiers": sorted(_tiers_for_zim(name, zim_meta)),
                "url": f"/content/{name}/" if kind == "zim" else None,
            }
        )
    cards.sort(
        key=lambda c: (
            c["lang"] in LANGS and c["lang"] != lang,
            c["title"].lower(),
            c["name"],
        )
    )
    return cards


def _display_name(row: sqlite3.Row, lang: str) -> str:
    if lang == "es" and row["name_es"]:
        return row["name_es"]
    return row["name_en"]


def _group_library_hits(hits: list[dict], zim_meta: dict[str, dict]) -> list[dict]:
    """Group kiwix hits by source book, in first-appearance order.

    Each group carries the catalog title plus its language for the badge;
    catalog entries may be schema v2 (no type/kind) or absent entirely, so
    every key is tolerated missing (slug as title, name-token language
    fallback).
    """
    groups: dict[str, dict] = {}
    for hit in hits:
        group = groups.get(hit["book"])
        if group is None:
            meta = zim_meta.get(hit["book"]) or {}
            group = groups[hit["book"]] = {
                "book": hit["book"],
                "title": meta.get("title") or hit["book"],
                "lang": _zim_language(hit["book"], zim_meta),
                "hits": [],
            }
        group["hits"].append(hit)
    return list(groups.values())


def _fts_match_query(q: str) -> str:
    """Sanitize free text into an FTS5 MATCH expression.

    Every whitespace token becomes a double-quoted literal joined as an
    implicit AND, so FTS operators (AND/OR/NOT/NEAR) and punctuation lose
    their special meaning. Tokens with no alphanumeric character are
    dropped; the last token gets a prefix ``*`` so type-ahead searches
    ("parac" -> paracetamol) still match.
    """
    tokens = [token for token in (raw.replace('"', "") for raw in q.split()) if token]
    tokens = [token for token in tokens if any(ch.isalnum() for ch in token)]
    if not tokens:
        return ""
    quoted = [f'"{token}"' for token in tokens]
    quoted[-1] += "*"
    return " ".join(quoted)


def _search_like(conn: sqlite3.Connection, q: str, lang: str) -> list[dict]:
    like = f"%{q.strip()}%"
    rows = conn.execute(
        "SELECT id, name_en, name_es, translation_status FROM drugs "
        "WHERE name_en LIKE ? OR name_es LIKE ? "
        "ORDER BY name_en LIMIT 50",
        (like, like),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "name": _display_name(row, lang),
            "translation_status": row["translation_status"],
            "snippet": None,
            "section": None,
        }
        for row in rows
    ]


def _search_fts(conn: sqlite3.Connection, match: str, lang: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT f.drug_id, f.kind, f.section,
               snippet(formulary_fts, 3, '<b>', '</b>', '…', 24) AS text_snippet,
               d.name_en, d.name_es, d.translation_status
        FROM formulary_fts f
        JOIN drugs d ON d.id = f.drug_id
        WHERE formulary_fts MATCH ?
        ORDER BY CASE f.kind WHEN 'drug' THEN 0 ELSE 1 END, rank
        LIMIT 50
        """,
        (match,),
    ).fetchall()
    results = []
    for row in rows:
        is_section = row["kind"] == "section"
        results.append(
            {
                "id": row["drug_id"],
                "name": _display_name(row, lang),
                "translation_status": row["translation_status"],
                "snippet": row["text_snippet"] if is_section else None,
                "section": row["section"] if is_section else None,
            }
        )
    return results


def search_formulary(conn: sqlite3.Connection, q: str, lang: str) -> list[dict]:
    """FTS5 search over drug names (EN+ES) and label-section text.

    Results are ranked name hits first, then section hits by FTS rank,
    capped at 50. Databases built before ``formulary_fts`` existed (and
    any FTS failure) fall back to the old LIKE-over-names query. A
    missing/empty database (bare appliance before provisioning) yields
    no hits instead of an error.
    """
    match = _fts_match_query(q)
    if match:
        try:
            return _search_fts(conn, match, lang)
        except sqlite3.OperationalError:
            pass  # pre-FTS database or any FTS failure: LIKE fallback
    try:
        return _search_like(conn, q, lang)
    except sqlite3.OperationalError:
        return []  # no drugs table at all: empty/missing database


def _highlight_markers(node) -> str:
    """Raw text of a kiwix ``<cite>`` keeping only ``<b>``/``</b>`` markers.

    Produces the same contract as the FTS5 snippet(): raw source text plus
    highlight markers, nothing else — any other tag kiwix (or a ZIM's
    article text) puts in the snippet is dropped, its text kept.
    """
    parts = []
    for child in node.children:
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif getattr(child, "name", None) == "b":
            parts.append(f"<b>{_highlight_markers(child)}</b>")
        else:
            parts.append(_highlight_markers(child))
    return "".join(parts)


def _result_url(href: str) -> str | None:
    """Rewrite a kiwix result href to the hub's same-origin ``/content/`` path.

    The upstream returns ``/content/<book>/<path>`` hrefs, sometimes with
    its own origin prefixed; anything that does not resolve to a
    ``/content/`` path cannot be served through the hub and is dropped.
    """
    parts = urlsplit(href)
    if not parts.path.startswith("/content/"):
        return None
    url = parts.path
    if parts.query:
        url += f"?{parts.query}"
    if parts.fragment:
        url += f"#{parts.fragment}"
    return url


def _parse_kiwix_results(html: str, limit: int) -> list[dict]:
    """Parse kiwix ``/search`` HTML (selector verified live — module docstring)."""
    soup = BeautifulSoup(html, "html.parser")
    results = []
    for item in soup.select("div.results li"):
        link = item.find("a", href=True)
        if link is None:
            continue
        url = _result_url(link["href"])
        if url is None:
            continue
        cite = item.find("cite")
        results.append(
            {
                "title": " ".join(link.get_text().split()),
                "url": url,
                "snippet": _highlight_markers(cite) if cite is not None else None,
                "book": url.split("/")[2],
            }
        )
        if len(results) >= limit:
            break
    return results


def _language_groups(books: list[str]) -> list[list[str]]:
    """Group books for kiwix multi-ZIM search requests.

    kiwix's ``/search`` requires every book in one request to share a
    language, so books are grouped by language. Only the wave-1 name-token
    convention is consulted here (no catalog access at this layer); books
    whose language cannot be determined are each searched in their own
    request, since two unknown-language books may still differ.
    """
    groups: dict[str, list[str]] = {}
    unknown: list[str] = []
    for book in books:
        lang = _zim_language(book, {})
        if lang is None:
            unknown.append(book)
        else:
            groups.setdefault(lang, []).append(book)
    return [*groups.values(), *([book] for book in unknown)]


def _search_group(
    client: httpx.Client, base_url: str, books: list[str], q: str, limit: int
) -> list[dict]:
    """One multi-ZIM ``/search`` request for a same-language book group.

    A 400 for a multi-book group (language metadata wrong, or a book kiwix
    does not have — kiwix rejects the whole request rather than searching
    the rest) degrades to per-book searches: a single book can never
    violate the same-language constraint, and a book kiwix refuses (400)
    is skipped rather than fatal. Any OTHER status means kiwix itself is
    unhealthy and propagates, exactly as in :func:`kiwix_search`'s outer
    handler — a 500ing upstream must surface as ``kiwix_down``, never as
    a silent empty-results page.
    """
    params = (
        [("pattern", q)]
        + [("books.name", book) for book in books]
        + [("pageLength", str(limit))]
    )
    response = client.get(f"{base_url}/search", params=params)
    if response.status_code == 400 and len(books) > 1:
        results = []
        for book in books:
            try:
                results.extend(_search_group(client, base_url, [book], q, limit))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 400:
                    raise
                continue
        return results
    response.raise_for_status()
    return _parse_kiwix_results(response.text, limit)


def kiwix_search(
    client: httpx.Client, base_url: str, books: list[str], q: str, *, limit: int = 30
) -> list[dict]:
    """Cross-ZIM fulltext search via kiwix's root-level ``/search``.

    Live-verified contract (kiwix-tools 3.8.2 / libkiwix 14.2.0, the
    shipped appliance build): ``/search?pattern=<q>&books.name=<b1>&
    books.name=<b2>...`` — repeated ``books.name`` per book. The legacy
    ``content`` param is single-ZIM only (kiwix silently searches just the
    FIRST one — the spike-pinned repeated-``content`` contract does not
    actually fan in), no book selector at all is a 400, and every book in
    one request must share a language, so books fan out as one request per
    language group (``_language_groups``).

    Results are parsed into ``{title, url, snippet, book}`` dicts with URLs
    rewritten to hub-servable ``/content/...`` paths, then interleaved
    round-robin across language groups (no relevance scores exist to merge
    on, and neither language should dominate the first page) and capped at
    ``limit``. An empty book set or blank query returns ``[]`` without a
    request. Transport failures and 5xx propagate as ``httpx.HTTPError`` —
    the route turns that into the ``kiwix_down`` degradation.
    """
    if not books or not q.strip():
        return []
    base_url = base_url.rstrip("/")
    per_group = []
    for group in _language_groups(books):
        try:
            per_group.append(_search_group(client, base_url, group, q, limit))
        except httpx.HTTPStatusError as exc:
            # A 400 means kiwix refused this book/group (e.g. no fulltext
            # index in the ZIM) — skip it; the rest of the library still
            # answers. Transport errors and 5xx mean kiwix itself is
            # unhealthy and propagate to the route's kiwix_down posture.
            if exc.response.status_code == 400:
                continue
            raise
    merged: list[dict] = []
    for interleaved in zip_longest(*per_group):
        merged.extend(hit for hit in interleaved if hit is not None)
    return merged[:limit]


def _snippet_html(raw: str) -> Markup:
    """Render a raw-text-plus-``<b>``-markers snippet as safe HTML.

    Everything is HTML-escaped first, then only the two highlight marker
    tags are restored — source text containing ``<script>`` (or any other
    markup) can never reach the page as live HTML.
    """
    escaped = str(escape(raw))
    return Markup(escaped.replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>"))


def create_app(
    db_path: Path,
    kiwix_base_url: str = "http://localhost:8080",
    zim_names: list[str] | None = None,
    zim_meta: dict[str, dict] | None = None,
    curriculum_path: Path | None = None,
    kiwix_transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    university_url: str | None = None,
    people_url: str | None = None,
) -> FastAPI:
    app = FastAPI(title="compendium-hub")
    db_path = Path(db_path)
    # kiwix_base_url is the SERVER-SIDE target of the /content/ proxy
    # (loopback on the appliance); clients only ever see same-origin
    # /content/ URLs. kiwix_transport exists so tests can stub the
    # upstream with httpx.MockTransport (no network in tests).
    kiwix_base_url = kiwix_base_url.rstrip("/")
    # Bundle-index nav cache (reader wave): app-owned so entries never
    # cross upstreams/transports (tests stub kiwix per app). Content is
    # immutable per boot, so entries live for the process lifetime; the
    # reader module decides what gets cached (failures are not).
    reader_nav_cache: dict = {}
    # university_url enables the University destination (Kolibri). It is
    # the server-side upstream the appliance runs (loopback); Kolibri
    # itself binds the appliance LAN (Task 5 spike's port fallback), so
    # /learn/ redirects clients to its scheme+port on the REQUEST's host
    # — clients never see the loopback origin.
    university_url = university_url.rstrip("/") if university_url else None
    university_parts = urlsplit(university_url) if university_url else None
    # people_url enables the Administration destination (the separate
    # arca-people OIDC service on :8084, identity pack). It is the
    # server-side upstream the appliance runs (loopback); /admin/
    # redirects clients to its scheme+port on the REQUEST's host, exactly
    # like /learn/ — the hub itself never calls it and stays login-free.
    people_url = people_url.rstrip("/") if people_url else None
    people_parts = urlsplit(people_url) if people_url else None
    # Library links go only to ZIMs actually present; with no set provided
    # (e.g. --zims-dir not given) no kiwix links are rendered at all.
    zim_names = list(zim_names or [])
    # Display metadata (human title, language, tiers) from the pipeline's
    # zims.json; ZIMs without an entry render their raw slug instead.
    zim_meta = dict(zim_meta or {})
    # Schools curriculum: loaded and validated at startup. An invalid file
    # raises CurriculumError here — the hub refuses to start with a broken
    # curriculum. ZIM refs are checked against the catalog when one is
    # available (zims.json names, else the servable *.zim set).
    curriculum: Curriculum | None = None
    if curriculum_path is not None:
        curriculum = load_curriculum(curriculum_path)
        known_zims = set(zim_meta) or set(zim_names)
        if known_zims:
            validate_curriculum(curriculum, known_zims)
    package_dir = Path(__file__).parent
    templates = Jinja2Templates(directory=package_dir / "templates")
    # The reading-page style payload (hub-ux Task 8): design tokens +
    # content.css concatenated once into a single inline <style> block that
    # rides the top-bar injection into every proxied page. Built at startup
    # because it is language-independent; tokens must ride along because
    # proxied pages never load the hub's /static stylesheets.
    injected_styles = (
        "<style>\n"
        + (package_dir / "static" / "tokens.css").read_text()
        + (package_dir / "static" / "content.css").read_text()
        + "</style>"
    )
    # Reader shell styles (reader wave Task 4): same single-inline-block
    # pattern as the reading-page payload — tokens.css + reader.css
    # concatenated once at startup. The reader page is hub-served, but
    # inlining keeps one pattern for "styles that belong to one page
    # surface" and costs nothing extra on a LAN appliance.
    reader_styles = (
        "<style>\n"
        + (package_dir / "static" / "tokens.css").read_text()
        + (package_dir / "static" / "reader.css").read_text()
        + "</style>"
    )
    # Snippets (formulary FTS and kiwix) are raw text + <b> markers; the
    # filter escapes everything and restores only the markers.
    templates.env.filters["highlight"] = _snippet_html
    app.mount(
        "/static",
        StaticFiles(directory=package_dir / "static"),
        name="static",
    )

    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def topbar_toggle_url(request: Request, lang: str) -> str:
        """Language toggle target: the current page + query, lang swapped.

        Shared by the base.html nav (via base_context) and the /content/
        top-bar injection, so the toggle preserves the full query string
        (search q, all_langs, ...) everywhere.
        """
        params = [
            (key, value)
            for key, value in request.query_params.multi_items()
            if key != "lang"
        ]
        params.append(("lang", _other_lang(lang)))
        return f"{request.url.path}?{urlencode(params)}"

    def base_context(
        request: Request,
        conn: sqlite3.Connection,
        lang: str,
        active_section: str | None = None,
    ) -> dict:
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta"))
        except sqlite3.OperationalError:
            # Missing/empty database (bare appliance before provisioning):
            # pages render with empty sources and "unknown" build metadata.
            meta = {}
        sources = [
            {"name": key.split(":", 1)[1], "version": value}
            for key, value in sorted(meta.items())
            if key.startswith("source:")
        ]
        return {
            "lang": lang,
            "t": lambda key: STRINGS[key][lang],
            "toggle_url": topbar_toggle_url(request, lang),
            "active": active_section,
            "university_enabled": university_url is not None,
            "people_enabled": people_url is not None,
            "sources": sources,
            "built_at": meta.get("built_at", "unknown"),
            "disclaimer_version": DISCLAIMER_VERSION,
            "disclaimer_en": DISCLAIMER_EN,
            "disclaimer_es": DISCLAIMER_ES,
            "trained_warning_en": TRAINED_WARNING_EN,
            "trained_warning_es": TRAINED_WARNING_ES,
        }

    @app.get("/", response_class=HTMLResponse)
    def hub(request: Request, lang: str = "en", all_langs: str = ""):
        lang = _clamp_lang(lang)
        include_all = all_langs not in ("", "0")
        library = _visible_zims(zim_names, zim_meta, lang, include_all)
        with closing(connect()) as conn:
            context = base_context(request, conn, lang)
        context.update(
            {
                "request": request,
                "schools": school_cards(lang),
                "library": library,
                "include_all_langs": include_all,
                "langs_toggle_url": (
                    f"/?lang={lang}" if include_all else f"/?lang={lang}&all_langs=1"
                ),
                # The widen/narrow link is noise when nothing is hidden.
                "show_langs_toggle": include_all or len(library) < len(zim_names),
            }
        )
        return templates.TemplateResponse(request, "hub.html", context)

    def school_cards(lang: str) -> list[dict]:
        if curriculum is None:
            return []
        return [
            {
                "id": school.id,
                "level": school.level,
                "title": school.title[lang],
                "summary": school.summary[lang],
                # Module index/anchor/title triples let progress.js build the
                # continue strip (first incomplete module) with no server
                # round-trip; rendered as the card's data-modules JSON.
                "modules": [
                    {"n": number, "id": module.id, "t": module.title[lang]}
                    for number, module in enumerate(school.modules, start=1)
                ],
            }
            for school in curriculum.schools
        ]

    def school_view(school, lang: str) -> dict:
        modules = []
        for number, module in enumerate(school.modules, start=1):
            items = []
            for item in module.items:
                if item.kind == "formulary":
                    items.append(
                        {
                            "title": STRINGS["item_kind_formulary"][lang],
                            "url": f"/formulary?lang={lang}",
                            "note": item.note[lang],
                            "lang": None,
                        }
                    )
                else:
                    items.append(
                        {
                            "title": zim_meta.get(item.ref, {}).get("title")
                            or item.ref,
                            "url": f"/content/{item.ref}/",
                            "note": item.note[lang],
                            "lang": _zim_language(item.ref, zim_meta),
                        }
                    )
            modules.append(
                {
                    "id": module.id,
                    "number": number,
                    "title": module.title[lang],
                    "summary": module.summary[lang],
                    "content_items": items,
                    "checklist": [entry[lang] for entry in module.checklist],
                }
            )
        return {
            "id": school.id,
            "level": school.level,
            "title": school.title[lang],
            "summary": school.summary[lang],
            "modules": modules,
        }

    @app.get("/schools", response_class=HTMLResponse)
    def schools(request: Request, lang: str = "en"):
        lang = _clamp_lang(lang)
        with closing(connect()) as conn:
            context = base_context(request, conn, lang, active_section="schools")
        context.update(
            {
                "request": request,
                "schools": school_cards(lang),
            }
        )
        return templates.TemplateResponse(request, "schools.html", context)

    @app.get("/schools/{school_id}", response_class=HTMLResponse)
    def school_detail(request: Request, school_id: str, lang: str = "en"):
        lang = _clamp_lang(lang)
        school = None
        if curriculum is not None:
            school = next((s for s in curriculum.schools if s.id == school_id), None)
        with closing(connect()) as conn:
            context = base_context(request, conn, lang, active_section="schools")
        context.update(
            {
                "request": request,
                "school": school_view(school, lang) if school else None,
            }
        )
        return templates.TemplateResponse(
            request, "school.html", context, status_code=200 if school else 404
        )

    @app.get("/library", response_class=HTMLResponse)
    def library(
        request: Request, lang: str = "en", type: str = "", all_langs: str = ""
    ):
        """Library browse page: every source as a card, faceted.

        Facets are plain link-lists (no JS): a content-type facet (only
        types present in the visible set are offered; v2/absent types
        facet under "other") and the hub's language layer
        (``all_langs``). Facet links preserve lang and each other; an
        unknown ``type`` clamps to "all". Media entries render badged and
        unlinked. An empty catalog gets a plain-language state, never a
        500.
        """
        lang = _clamp_lang(lang)
        include_all = all_langs not in ("", "0")
        active_type = type if type in (*CONTENT_TYPE_IDS, "other") else ""

        def library_url(type_id: str = "", all_on: bool = include_all) -> str:
            params = [("lang", lang)]
            if type_id:
                params.append(("type", type_id))
            if all_on:
                params.append(("all_langs", "1"))
            return f"/library?{urlencode(params)}"

        visible = _library_cards(zim_names, zim_meta, lang, include_all)
        total = len(set(zim_names) | set(zim_meta))
        present_types = [
            type_id
            for type_id in (*CONTENT_TYPE_IDS, "other")
            if any(card["type"] == type_id for card in visible)
        ]
        cards = [
            card for card in visible if not active_type or card["type"] == active_type
        ]
        with closing(connect()) as conn:
            context = base_context(request, conn, lang, active_section="library")
        context.update(
            {
                "request": request,
                "cards": cards,
                "catalog_empty": total == 0,
                "active_type": active_type,
                "all_types_url": library_url(),
                "type_facets": [
                    {
                        "id": type_id,
                        "label": STRINGS[f"type_{type_id}"][lang],
                        "url": library_url(type_id),
                        "active": type_id == active_type,
                    }
                    for type_id in present_types
                ],
                "include_all_langs": include_all,
                "langs_toggle_url": library_url(active_type, not include_all),
                "show_langs_toggle": include_all or len(visible) < total,
            }
        )
        return templates.TemplateResponse(request, "library.html", context)

    @app.get("/learn/")
    def university_redirect(request: Request):
        """Send the client to Kolibri on the appliance's LAN address.

        Kolibri binds the guest LAN (Task 5 spike's port fallback — a
        single-origin /learn/ proxy cannot capture its alternate-origin
        zip-content port), so the redirect reuses the scheme+port of the
        configured upstream on the HOST the client is already talking
        to. Kolibri down or still importing is the client's connection
        error on :8082 — the hub itself never calls upstream, so the
        home page is unaffected. Disabled (no --university-url) is a
        plain 404.
        """
        if university_parts is None:
            return Response(status_code=404)
        host = request.url.hostname or university_parts.hostname or "127.0.0.1"
        target = "{}://{}:{}/".format(
            university_parts.scheme or "http",
            host,
            university_parts.port or 8082,
        )
        return RedirectResponse(target, status_code=302)

    @app.get("/admin/")
    def people_redirect(request: Request):
        """Send the client to arca-people on the appliance's LAN address.

        The people service binds the appliance LAN (identity pack, port
        8084), so the redirect reuses the scheme+port of the configured
        upstream on the HOST the client is already talking to — mirroring
        /learn/. Disabled (no --people-url) is a plain 404, and the hub
        itself never proxies or logs in: the library stays open.
        """
        if people_parts is None:
            return Response(status_code=404)
        host = request.url.hostname or people_parts.hostname or "127.0.0.1"
        target = "{}://{}:{}/".format(
            people_parts.scheme or "http",
            host,
            people_parts.port or 8084,
        )
        return RedirectResponse(target, status_code=302)

    @app.get("/formulary", response_class=HTMLResponse)
    def formulary(request: Request, q: str = "", lang: str = "en"):
        lang = _clamp_lang(lang)
        results: list[dict] = []
        with closing(connect()) as conn:
            if q.strip():
                results = search_formulary(conn, q, lang)
            context = base_context(request, conn, lang, active_section="formulary")
        context.update(
            {
                "request": request,
                "q": q,
                "results": results,
            }
        )
        return templates.TemplateResponse(request, "search.html", context)

    @app.get("/search", response_class=HTMLResponse)
    def unified_search(request: Request, q: str = "", lang: str = "en"):
        """Unified search: formulary FTS5 first, cross-ZIM library second.

        Degradation posture: an empty q renders the search landing page;
        an unreachable/timing-out kiwix (or a bare appliance with no ZIM
        catalog) still renders the formulary section plus a plain-language
        notice — never an error page.
        """
        lang = _clamp_lang(lang)
        formulary_hits: list[dict] = []
        library_groups: list[dict] = []
        kiwix_down = False
        with closing(connect()) as conn:
            if q.strip():
                formulary_hits = search_formulary(conn, q, lang)
            context = base_context(request, conn, lang, active_section="search")
        for hit in formulary_hits:
            if hit["section"]:
                hit["section_label"] = STRINGS.get(f"section_{hit['section']}", {}).get(
                    lang, hit["section"].replace("_", " ")
                )
        if q.strip() and zim_names:
            try:
                with httpx.Client(
                    timeout=KIWIX_SEARCH_TIMEOUT, transport=kiwix_transport
                ) as client:
                    hits = kiwix_search(client, kiwix_base_url, zim_names, q)
            except httpx.HTTPError:
                kiwix_down = True
                hits = []
            library_groups = _group_library_hits(hits, zim_meta)
        context.update(
            {
                "request": request,
                "q": q,
                "formulary_hits": formulary_hits,
                "library_groups": library_groups,
                "kiwix_down": kiwix_down,
                "has_library": bool(zim_names),
            }
        )
        return templates.TemplateResponse(request, "unified_search.html", context)

    @app.get("/api/drugs")
    def api_drugs(q: str = "", lang: str = "en"):
        lang = _clamp_lang(lang)
        if not q.strip():
            return []
        with closing(connect()) as conn:
            return search_formulary(conn, q, lang)

    @app.get("/drug/{drug_id}", response_class=HTMLResponse)
    def drug_detail(request: Request, drug_id: int, lang: str = "en"):
        lang = _clamp_lang(lang)
        with closing(connect()) as conn:
            context = base_context(request, conn, lang, active_section="formulary")
            try:
                row = conn.execute(
                    "SELECT * FROM drugs WHERE id = ?", (drug_id,)
                ).fetchone()
            except sqlite3.OperationalError:
                row = None  # missing/empty database: nothing to find
            if row is None:
                context.update(
                    {
                        "request": request,
                        "drug": None,
                    }
                )
                return templates.TemplateResponse(
                    request, "drug.html", context, status_code=404
                )
            try:
                label_rows = conn.execute(
                    "SELECT section, text_en FROM label_sections WHERE drug_id = ?",
                    (drug_id,),
                ).fetchall()
            except sqlite3.OperationalError:
                label_rows = []  # partial database without label_sections
        order = {key: i for i, key in enumerate(LABEL_SECTION_KEYS)}
        label_rows = sorted(label_rows, key=lambda r: order.get(r["section"], 99))
        sections = [
            {
                "heading": STRINGS.get(f"section_{r['section']}", {}).get(
                    lang, r["section"].replace("_", " ")
                ),
                "text": r["text_en"],
            }
            for r in label_rows
        ]
        drug = {
            "id": row["id"],
            "name_en": row["name_en"],
            "name_es": row["name_es"],
            "atc_code": row["atc_code"],
            "eml_section": row["eml_section"],
            "forms": json.loads(row["forms"] or "[]"),
            "notes": row["notes"],
            "translation_status": row["translation_status"],
        }
        context.update(
            {
                "request": request,
                "drug": drug,
                "sections": sections,
            }
        )
        return templates.TemplateResponse(request, "drug.html", context)

    def injection_payload(request: Request, lang: str) -> str:
        # Everything the proxy inserts after <body>: the top bar, then the
        # shared style payload (built once above) — one injection point, so
        # reading pages need no <link> back to the hub and stay offline.
        # The bar renders the SAME _topbar.html as base.html with the same
        # context keys (hub chrome Task 1): a content page has no active
        # nav section, so `active` is None here.
        return (
            templates.get_template("_topbar.html").render(
                lang=lang,
                t=lambda key: STRINGS[key][lang],
                active=None,
                university_enabled=university_url is not None,
                people_enabled=people_url is not None,
                toggle_url=topbar_toggle_url(request, lang),
            )
            + injected_styles
        )

    @app.api_route("/content/{path:path}", methods=["GET", "HEAD"])
    async def kiwix_content(request: Request, path: str):
        """Reverse proxy to the localhost-bound kiwix-serve.

        Browser-like GETs for .pdf/.epub documents are intercepted first
        and get the reader shell instead (the reader loads the document
        from the same URL with ?raw=1, which falls through to this
        passthrough). For everything else: text/html responses get the hub
        top bar injected after <body>
        (buffered up to MAX_INJECT_BYTES; larger pages stream untouched);
        everything else streams through with the upstream content-type.
        Upstream errors pass through with their status; an unreachable
        upstream is the bilingual 502 page. Redirects are NOT followed —
        they pass through with the kiwix origin stripped from Location so
        they resolve back onto the hub.
        """
        lang = _clamp_lang(request.query_params.get("lang", "en"))
        # Starlette hands us the percent-DECODED path. Reject dot-segments
        # outright BEFORE anything else (final review fix): they are never
        # a legitimate article path, and letting the reader interception
        # run first would fetch the "book" index for a normalized-away
        # path, silently dropping the nav prefix filter (httpx normalizes
        # /content/../ to kiwix's root).
        if any(segment in (".", "..") for segment in path.split("/")):
            return Response(status_code=404)
        # Reader interception (reader wave): browser-like GETs for PDF/EPUB
        # documents get the embedded reader shell; everything else —
        # ?raw=1, HEAD, XHR/fetch — falls through to the untouched
        # passthrough below.
        if reader_mod.wants_reader(
            path,
            request.query_params,
            request.method,
            request.headers.get("accept", ""),
        ):
            # Bundle nav: the book's index page from the same kiwix
            # upstream (cached per book). Any failure degrades to an
            # empty nav — the shell always renders.
            nav = await reader_mod.load_book_nav(
                path,
                request.url.path,
                base_url=kiwix_base_url,
                transport=kiwix_transport,
                cache=reader_nav_cache,
            )
            context = reader_mod.build_reader_context(
                request.url.path, request.url.query, os.environ, nav=nav
            )
            context.update(
                {
                    "request": request,
                    "lang": lang,
                    "t": lambda key: STRINGS[key][lang],
                    "toggle_url": topbar_toggle_url(request, lang),
                    "reader_styles": reader_styles,
                    # Back link: the referring bundle page when the Referer
                    # is a same-origin page inside this book, else the
                    # bundle root (kiwix redirects it to the book page).
                    "back_url": reader_mod.referer_back_url(
                        request.headers.get("referer", ""),
                        path,
                        f"{request.url.scheme}://{request.url.netloc}",
                    )
                    or reader_mod.bundle_url(path),
                }
            )
            return templates.TemplateResponse(request, "reader.html", context)
        # Re-quote per segment so '?'/'#'/spaces/unicode in article titles
        # reach kiwix as data, not as URL delimiters.
        upstream_path = "/content/" + quote(path, safe="/")
        client = httpx.AsyncClient(
            base_url=kiwix_base_url,
            timeout=KIWIX_PROXY_TIMEOUT,
            transport=kiwix_transport,
        )
        try:
            upstream = await client.send(
                client.build_request(
                    "GET",
                    upstream_path,
                    params=request.query_params.multi_items(),
                ),
                stream=True,
            )
        except httpx.RequestError:
            await client.aclose()
            return templates.TemplateResponse(
                request,
                "library_down.html",
                {
                    "lang": lang,
                    "t_en": lambda key: STRINGS[key]["en"],
                    "t_es": lambda key: STRINGS[key]["es"],
                },
                status_code=502,
            )

        headers = {
            key.lower(): value
            for key, value in upstream.headers.items()
            if key.lower() not in _HOP_BY_HOP_HEADERS
        }
        if "location" in headers:
            headers["location"] = _rewrite_location(headers["location"], kiwix_base_url)

        async def close_upstream() -> None:
            await upstream.aclose()
            await client.aclose()

        # HEAD (never intercepted — wants_reader passes it through) gets the
        # upstream GET's status and headers with no body.
        if request.method == "HEAD":
            await close_upstream()
            return Response(status_code=upstream.status_code, headers=headers)

        media_type = upstream.headers.get("content-type", "")
        if media_type.split(";")[0].strip().lower() == "text/html":
            buffered = bytearray()
            oversized = False
            chunks = upstream.aiter_bytes()
            async for chunk in chunks:
                buffered.extend(chunk)
                if len(buffered) > MAX_INJECT_BYTES:
                    oversized = True
                    break
            if oversized:

                async def stream_buffered():
                    try:
                        yield bytes(buffered)
                        async for chunk in chunks:
                            yield chunk
                    finally:
                        await close_upstream()

                return StreamingResponse(
                    stream_buffered(),
                    status_code=upstream.status_code,
                    headers=headers,
                )
            body = _inject_topbar(bytes(buffered), injection_payload(request, lang))
            await close_upstream()
            return Response(body, status_code=upstream.status_code, headers=headers)

        async def stream_upstream():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await close_upstream()

        return StreamingResponse(
            stream_upstream(), status_code=upstream.status_code, headers=headers
        )

    return app
