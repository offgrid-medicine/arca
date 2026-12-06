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
