"""Wave-1 coverage docs tests (expanded sources wave 1, Task 5).

These tests pin the operator-facing documentation against what the wave-1
bundle actually ships (data/bundle-manifest.json) and against the license
and preservation policy recorded in manifest.yaml:

- docs/pilot-runbook.md names every wave-1 source in the library, states
  the non-commercial license condition for deployers, explains the
  preserved-government-sources mirror policy (with every timestamp pin
  used in this build), and lists the coverage gaps and placeholders.
- README.md is a real project intro: what ARCA is, quickstart pointers
  into the runbook, the license-gate philosophy, and a repo layout map.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNBOOK = REPO_ROOT / "docs" / "pilot-runbook.md"
README = REPO_ROOT / "README.md"


def test_runbook_names_every_wave1_library_source():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # Every artifact family in the wave-1 bundle manifest must be named in
    # the runbook's library section.
    for needle in (
        "openstax anatomy and physiology",
        "openstax microbiology",
        "openstax biology",
        "who guidelines",
        "bad bug book",
        "principles of epidemiology",
        "wikipedia",
        "formulary.db",
    ):
        assert needle in text, f"runbook does not name {needle!r}"

    # The WHO guideline titles inside the two bundled ZIMs.
    for needle in (
        "infection prevention and control",
        "basic emergency care",
        "managing complications in pregnancy and childbirth",
        "aware antibiotic book",
    ):
        assert needle in text, f"runbook does not name the WHO title {needle!r}"

    # Bundle totals from the wave-1 build (10 artifacts, ~3.35 GiB).
    assert "3.35 gib" in text
    assert "10 artifacts" in text or "ten artifacts" in text


def test_runbook_states_the_noncommercial_condition_for_deployers():
    text = RUNBOOK.read_text(encoding="utf-8")
    low = text.lower()

    # Both non-commercial license families present in the bundle.
    assert "CC BY-NC-SA 4.0" in text  # OpenStax
    assert "CC BY-NC-SA 3.0 IGO" in text  # WHO guidelines

    # The condition spelled out: attribution + share-alike + non-commercial.
    assert "non-commercial" in low
    assert "attribution" in low
    assert "share-alike" in low or "sharealike" in low

    # Deployer guidance: who may redistribute and who may not.
    assert "hospital" in low and "ngo" in low
    assert "commercial" in low and ("reseller" in low or "sell" in low)


def test_runbook_documents_the_mirror_policy():
    text = RUNBOOK.read_text(encoding="utf-8")
    low = text.lower()

    # The section itself.
    assert "preserved government sources" in low

    # Fallback-chain policy: official URL first, timestamp-pinned Wayback
    # `id_` capture (original bytes) after, hash-verified.
    assert "fallback" in low
    assert "wayback" in low
    assert "id_" in text
    assert "sha256" in low

    # The SS1978 story as the concrete example.
    assert "ss1978" in low
    assert "archive.cdc.gov" in text
    assert "404" in text
    assert "byte-identical" in low

    # Every mirror this build used, with its timestamp pin.
    assert "20251223221914" in text  # FDA Bad Bug Book Wayback pin
    assert "20230519060949" in text  # CDC SS1978 Wayback pin


def test_runbook_lists_wave1_placeholders_and_gaps():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    for needle in (
        "hesperian",
        "yellow book",
        "field epidemiology manual",
        "medlineplus",
        "html-only",
    ):
        assert needle in text, f"runbook coverage gaps do not mention {needle!r}"

    # The quantified formulary gaps from the validated run.
    assert "159" in text and "650" in text  # DailyMed unlabeled
    assert "248" in text and "805" in text  # missing-es rows


def test_readme_introduces_the_project():
    text = README.read_text(encoding="utf-8")
    low = text.lower()

    # What ARCA is, by name.
    assert "ARCA" in text
    assert "autonomous resilient care appliance" in low

    # Quickstart pointers into the runbook (pipeline, VM, Pi paths).
    assert "pilot-runbook.md" in text
    assert "pipeline" in low
    assert "vm" in low
    assert "pi" in low

    # The license-gate philosophy.
    assert "license gate" in low or "license-gate" in low
    assert "licenses.yaml" in text
    assert "manifest.yaml" in text

    # Repo layout map.
    for needle in ("src/", "image/", "docs/", "tests/"):
        assert needle in text, f"README layout map does not mention {needle!r}"


# --- Wave-2 coverage docs (sources wave 2, Task 8) -------------------------
#
# The wave-2 runbook section must name everything the wave-2 bundle ships,
# state the per-family license conditions plainly, carry the considered-and-
# excluded table with reasons, document the OPDS refresh path (with the
# collection-prefix rotations wave 2 actually hit), the 40G disk sizing,
# and the store-now-serve-later media lane.


def test_runbook_documents_the_wave2_library():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # The 11 Kiwix catalog ZIMs.
    for needle in (
        "borden",
        "fas",
        "nhs",
        "travelers' health",
        "mdwiki",
        "wikibooks",
        "wikivet",
        "medical sciences stack exchange",
        "ted",
    ):
        assert needle in text, f"runbook wave-2 section does not name {needle!r}"

    # The MedlinePlus XML lane (both languages, 2033 pages).
    assert "medlineplus" in text
    assert "2033" in text
    assert "1017" in text and "1016" in text

    # The CDC HTML scrape lane.
    assert "yellow book" in text
    assert "field epidemiology manual" in text
    assert "105" in text and "25 chapters" in text

    # The MIT OCW course lane.
    assert "mit ocw" in text or "mit opencourseware" in text
    assert "277 pdfs" in text

    # WHO/PAHO training PDFs.
    assert "who/paho" in text or "who training" in text
    assert "pen" in text and "anc" in text and "imci" in text

    # The OCW lecture-video media lane (stored, not yet served).
    assert "112 files" in text
    assert "7.94 gib" in text
    assert "data/media/" in text

    # The schools layer.
    assert "school" in text
    assert "four" in text or "4 " in text


def test_runbook_states_wave2_license_conditions_per_group():
    text = RUNBOOK.read_text(encoding="utf-8")

    # NC family: OpenStax, WHO/PAHO (with the IGO re-license condition),
    # MIT OCW, OpenLearn-if-shipped.
    assert "CC BY-NC-SA 4.0" in text
    assert "CC BY-NC-SA 3.0 IGO" in text
    assert "re-license" in text or "re-licensed" in text

    # ND-verbatim family: TED + WikiVet ship byte-verbatim.
    assert "CC BY-NC-ND" in text
    assert "byte-verbatim" in text.lower()

    # OGL attribution family: NHS.
    assert "Open Government Licence" in text or "OGL" in text

    # CC BY-SA share-alike family.
    assert "CC BY-SA" in text and "share-alike" in text.lower()

    # Public domain family.
    assert "public domain" in text.lower()


def test_runbook_has_wave2_exclusions_table_with_reasons():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # Excluded sources, each with a one-line reason.
    for needle in (
        "msf",
        "saylor",
        "khan",
        "openwho",
        "global health media",
        "medical aid films",
        "zimgit-medicine",
        "quickguidesformedicine",
        "urban prepper",
        "a.d.a.m.",
        "all rights reserved",
    ):
        assert needle in text, f"runbook exclusions do not mention {needle!r}"

    # The pre-2016 WHO/PAHO canon.
    for needle in ("imci 2014", "pocket book", "mhgap", "aiepi"):
        assert needle in text, f"runbook exclusions do not mention {needle!r}"

    # Deferred-with-verdicts.
    for needle in ("statpearls", "wikem", "wikivoyage", "libretexts"):
        assert needle in text, f"runbook deferrals do not mention {needle!r}"

    # The MSF permission email is drafted in §5 alongside Hesperian's.
    assert "msf" in text and "permission" in text


def test_runbook_has_opds_refresh_note_and_rotations():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    assert "opds.library.kiwix.org" in text
    assert "rot" in text  # dated URLs rot; OPDS is the refresh path

    # The three collection-prefix rotations wave 2 actually hit.
    assert "other/mdwiki" in text
    assert "other/wikivet" in text
    assert "zimit/nhs" in text


def test_runbook_documents_disk_sizing_and_media_serving_state():
    text = RUNBOOK.read_text(encoding="utf-8")

    # 40G VM disk + 40G image grow, with fresh-rebuild instructions.
    assert "40G" in text
    assert "IMAGE_GROW_SIZE" in text

    # Media lane state: stored, not yet served; browse data/media manually.
    low = text.lower()
    assert "not yet served" in low or "serve later" in low
    assert "data/media/" in text


def test_readme_reflects_the_wave2_library():
    text = README.read_text(encoding="utf-8").lower()

    # README's library summary no longer describes only the wave-1 bundle.
    assert "wave-2" in text or "wave 2" in text
    assert "34" in text  # 34 ZIMs in the wave-2 catalog


# --- Wave-3 coverage docs (sources wave 3, Task 10) -------------------------
#
# The wave-3 runbook section must name the three new sources (with WikEM's
# edition label), record the validated bundle total against the 64 GB
# budget, carry the per-source artifact table, and document the W3-R6
# update discovery (listing + meta4) and the daily timer. The stale
# OPDS-based refresh text is superseded: OPDS survives only as a
# historical note.


def test_runbook_documents_the_wave3_library():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # The three wave-3 sources, with WikEM's edition label wherever it
    # appears (staleness is a user-facing safety label, ruling W3-R5).
    assert "statpearls" in text
    assert "khan academy" in text
    assert "wikem" in text and "2020 edition" in text

    # Validated wave-3 bundle total against the 64 GB budget.
    assert "64 gb" in text
    assert "within" in text

    # The artifact table carries sha256 prefixes from bundle-manifest.json.
    assert "sha256" in text


def test_runbook_documents_wave3_update_discovery_and_timer():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # W3-R6 discovery: directory listing + .meta4 metalink, not OPDS.
    assert "listing" in text
    assert "meta4" in text
    assert "update_policy" in text and "pinned" in text

    # The operator surface: check/apply and the daily timer.
    assert "compendium.updates" in text
    assert "arca-update.timer" in text

    # OPDS is demoted to a historical note.
    assert "opds" in text and "historical" in text


def test_readme_reflects_the_wave3_library():
    text = README.read_text(encoding="utf-8").lower()

    assert "37" in text  # 37 ZIMs after wave 3
    assert "statpearls" in text
    assert "khan" in text
    assert "wikem" in text and "2020 edition" in text


# --- Hub-UX wave coverage docs (hub-ux wave, Task 9) ------------------------
#
# The hub-UX runbook section must document the new user-facing surfaces
# (unified search, faceted library, wrapped reading view, per-device
# progress) and the operator-facing changes (kiwix loopback-only, the
# removed 8080 forward, smoke through the hub proxy, zims.json schema
# v3). The smoke script itself is pinned against the proxy path: no
# direct-kiwix check may survive.

SMOKE = REPO_ROOT / "image" / "smoke-test.sh"


def test_runbook_documents_the_hub_ux_surfaces():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # The user-facing surfaces, by route.
    for needle in ("/search", "/library", "/content/", "/schools"):
        assert needle in text, f"runbook hub-UX section does not name {needle!r}"

    # Unified search: formulary FTS5 first, cross-ZIM library second.
    assert "unified search" in text
    assert "fts5" in text

    # Library facets keyed on the zims.json v3 type/kind fields.
    assert "facet" in text
    assert "schema v3" in text
    assert "content_type" in text

    # Per-device progress: localStorage, no server state.
    assert "localstorage" in text
    assert "arca.progress.v1" in text
    assert "no server state" in text


def test_runbook_states_the_kiwix_loopback_operator_notes():
    text = RUNBOOK.read_text(encoding="utf-8").lower()

    # kiwix-serve binds loopback; the hub proxy is the only reading path,
    # and the VM's 8080 host forward is gone.
    assert "loopback" in text
    assert "no 8080 forward" in text
    assert "/content/" in text

    # Smoke goes through the hub proxy and proves the injected top bar.
    assert "arca-topbar" in text


def test_smoke_test_goes_through_the_hub_proxy():
    text = SMOKE.read_text(encoding="utf-8")

    # Content checks go through the hub's /content/ proxy and assert the
    # injected hub top bar — the wrapped reading view, not bare kiwix.
    assert "/content/" in text
    assert "arca-topbar" in text

    # No direct-kiwix check survives: kiwix is loopback-only on the
    # appliance and the VM has no 8080 host forward anymore.
    assert ":8080" not in text


# --- Content tranche 1 coverage docs (2026-12-07, live rebuild) --------------
#
# The tranche-1 runbook section must name every new source family (FEMA
# Independent Study EN+ES, the WHO iris batch, the CDC batch, the OCW
# immunology course), record the validated post-rebuild bundle total
# against the 64 GB budget, and carry the tranche's considered-and-dropped
# entries with their reasons.


def test_runbook_documents_the_tranche1_library():
    text = RUNBOOK.read_text(encoding="utf-8")
    low = text.lower()

    # Source families.
    assert "fema" in low and "incident command system" in low
    assert "is-100" in low and "is-242" in low
    assert "managing epidemics" in low
    assert "emt" in low and "blue book" in low
    assert "community health worker" in low
    assert "emergency response guide" in low
    assert "bmbl" in low or "biosafety in microbiological" in low
    assert "immunology" in low

    # The validated post-rebuild total against the 64 GB budget.
    assert "33.6 gib" in low
    assert "64 gb" in low


def test_runbook_documents_tranche1_drops_with_reasons():
    text = RUNBOOK.read_text(encoding="utf-8")
    low = text.lower()

    # The OpenStax ES pair: dropped after the research citation was found
    # to be confabulated (no live source exists).
    assert "openstax" in low
    assert "nih" in low and "biosafety" in low
    assert "dropped" in low
