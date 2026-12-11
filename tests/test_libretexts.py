"""Offline tests for the LibreTexts Español audited lane (tranche 2, Task 5).

Fixture exports are saved page sets built in-test (the tranche-2 plan's
step-1 fixture matrix): uniform allowlisted footers admit with a census,
one mixed footer rejects loudly naming the page, a missing/unparseable
footer rejects loudly, and an export fetch 404 rejects loudly. Pipeline
dispatch (payload ``libretexts-book``), including the no-ZIM-on-audit-
failure pin, is covered in tests/test_pipeline.py. No test touches the
network (MockTransport only).
"""

import hashlib
import json

import httpx
import pytest

from compendium.fetch import FetchError
from compendium.libretexts import (
    ADMIT_LICENSES,
    EXPORT_API_BASE,
    AuditResult,
    LibreTextsLicenseError,
    Page,
    audit_book_license,
    extract_page_license,
    fetch_book_export_pdf,
    load_staged_pages,
    parse_book_tree,
    stage_book_pages,
)

COVER_URL = (
    "https://espanol.libretexts.org/Bookshelves/Biologia/Microbiologia/"
    "Libro%3A_Microbiolog%C3%ADa_(Sin_l%C3%ADmites)"
)


def page_html(url: str, title: str, license_href: str | None, license_text: str | None) -> str:
    """A fixture MindTouch page carrying the real autoattribution footer."""
    if license_href is not None:
        license_html = (
            f'<a rel="nofollow" href="{license_href}" target="_blank">'
            f"{license_text}</a>"
        )
    else:
        license_html = license_text or ""
    return f"""<!DOCTYPE html>
<html><head><title>{title}</title></head><body>
<div id="content"><p>Contenido de {title}.</p></div>
<hr class="autoattribution-divider" /><div class="autoattribution"><p>This page
titled <a target="_blank" class="internal mt-self-link"
href="{url}"
rel="internal">{title}</a> was last modified on Sat, 29 Oct 2022 23:38:48 GMT
and is shared under a {license_html} license and was authored, remixed,
and/or curated by <a rel="nofollow" target="_blank"
href="https://lumenlearning.com/">Boundless (now LumenLearning)</a>. </p></div>
</body></html>
"""


BY_SA = ("https://creativecommons.org/licenses/by-sa/4.0", "CC BY-SA  4.0")


def fixture_pages() -> dict[str, str]:
    """A small fixture book: the cover plus three children."""
    cover = f"""<!DOCTYPE html>
<html><head><title>Libro: Microbiología (Sin límites)</title></head><body>
<ul class="mt-page-tree">
<li><a href="{COVER_URL}/1%3A_Introducci%C3%B3n">1: Introducción</a></li>
<li><a href="{COVER_URL}/2%3A_Qu%C3%ADmica">2: Química</a></li>
<li><a href="{COVER_URL}/zz%3A_Back_Matter">zz: Back Matter</a></li>
</ul>
<hr class="autoattribution-divider" /><div class="autoattribution"><p>This page
titled <a target="_blank" class="internal mt-self-link" href="{COVER_URL}"
rel="internal">Libro: Microbiología (Sin límites)</a> was last modified on
Wed, 09 Nov 2022 01:33:29 GMT and is shared under a
<a rel="nofollow" href="https://creativecommons.org/licenses/by-sa/4.0"
target="_blank">CC BY-SA  4.0</a> license and was authored, remixed, and/or
curated by <a rel="nofollow" target="_blank"
href="https://libretexts.org/">LibreTexts</a>. </p></div>
</body></html>
"""
    return {
        COVER_URL: cover,
        f"{COVER_URL}/1%3A_Introducci%C3%B3n": page_html(
            f"{COVER_URL}/1%3A_Introducci%C3%B3n", "1: Introducción", *BY_SA
        ),
        f"{COVER_URL}/2%3A_Qu%C3%ADmica": page_html(
            f"{COVER_URL}/2%3A_Qu%C3%ADmica", "2: Química", *BY_SA
        ),
        f"{COVER_URL}/zz%3A_Back_Matter": page_html(
            f"{COVER_URL}/zz%3A_Back_Matter", "zz: Back Matter", *BY_SA
        ),
    }


# --- audit_book_license: the plan's step-1 fixture matrix --------------------


def _census_pages():
    return [
        Page(
            url=f"{COVER_URL}/1%3A_{i}",
            title=f"1.{i}: Página",
            html=page_html(f"{COVER_URL}/1%3A_{i}", f"1.{i}: Página", *BY_SA),
        )
        for i in range(3)
    ]


def test_audit_admits_uniform_allowlisted_footers_with_census():
    result = audit_book_license(_census_pages())
    assert isinstance(result, AuditResult)
    assert result.pages == 3
    assert result.census == {
        "cc-by-sa-4.0": ["1.0: Página", "1.1: Página", "1.2: Página"]
    }
    assert result.summary() == "3 pages: 3× cc-by-sa-4.0"


def test_audit_rejects_mixed_cc_by_nc_nd_page_naming_it():
    bad = Page(
        url=f"{COVER_URL}/2%3A_Qu%C3%ADmica",
        title="2: Química",
        html=page_html(
            f"{COVER_URL}/2%3A_Qu%C3%ADmica",
            "2: Química",
            "https://creativecommons.org/licenses/by-nc-nd/4.0",
            "CC BY-NC-ND  4.0",
        ),
    )
    good = Page(
        url=f"{COVER_URL}/1%3A_X",
        title="1: X",
        html=page_html(f"{COVER_URL}/1%3A_X", "1: X", *BY_SA),
    )
    with pytest.raises(LibreTextsLicenseError) as excinfo:
        audit_book_license([good, bad])
    message = str(excinfo.value)
    assert "2: Química" in message
    assert "cc-by-nc-nd-4.0" in message


def test_audit_rejects_missing_footer_naming_the_page():
    bad = Page(
        url=f"{COVER_URL}/3%3A_Microscop%C3%ADa",
        title="3: Microscopía",
        html="<html><body><p>Sin pie de licencia.</p></body></html>",
    )
    good = Page(
        url=f"{COVER_URL}/1%3A_X",
        title="1: X",
        html=page_html(f"{COVER_URL}/1%3A_X", "1: X", *BY_SA),
    )
    with pytest.raises(LibreTextsLicenseError) as excinfo:
        audit_book_license([good, bad])
    assert "3: Microscopía" in str(excinfo.value)
    assert "no license footer" in str(excinfo.value)


def test_audit_rejects_unparseable_footer_text():
    bad = Page(
        url=f"{COVER_URL}/4%3A_X",
        title="4: X",
        html=page_html(f"{COVER_URL}/4%3A_X", "4: X", None, "not licensed"),
    )
    with pytest.raises(LibreTextsLicenseError) as excinfo:
        audit_book_license([bad])
    assert "4: X" in str(excinfo.value)
    assert "not licensed" in str(excinfo.value)


def test_audit_rejects_not_declared_empty_href_anchor():
    # Live-observed 2026-12-10 on Microbiología (Sin límites) 15.3A/15.3B:
    # the footer license is an EMPTY-HREF anchor whose text is
    # "not declared" — the audit must name the page and the statement.
    bad_html = f"""<!DOCTYPE html>
<html><head><title>15.3A: Anatomía del Ojo</title></head><body>
<div class="autoattribution"><p><a target="_blank" class="internal mt-self-link"
href="{COVER_URL}/15%3A_Enfermedades/15.3A%3A_Anatom%C3%ADa_del_Ojo"
rel="internal">15.3A: Anatomía del Ojo</a> is shared under a
<a rel="nofollow" href="" target="_blank">not declared  </a>  license and was
authored, remixed, and/or curated by LibreTexts.</p></div>
</body></html>
"""
    bad = Page(url=f"{COVER_URL}/15.3A", title="15.3A: Anatomía del Ojo", html=bad_html)
    with pytest.raises(LibreTextsLicenseError) as excinfo:
        audit_book_license([bad])
    assert "15.3A: Anatomía del Ojo" in str(excinfo.value)
    assert "not declared" in str(excinfo.value)


def test_audit_rejects_no_footer_sentence():
    # Live-observed 2026-12-10 on the book's Licensing/Index/Glossary
    # pages: no autoattribution sentence at all.
    bad = Page(
        url=f"{COVER_URL}/zz%3A_Back_Matter/10%3A_Index",
        title="Index",
        html=(
            "<html><head><title>Index</title></head>"
            "<body><p>Index content.</p></body></html>"
        ),
    )
    with pytest.raises(LibreTextsLicenseError) as excinfo:
        audit_book_license([bad])
    assert "Index" in str(excinfo.value)
    assert "no license footer" in str(excinfo.value)


def test_audit_rejects_empty_page_set():
    with pytest.raises(LibreTextsLicenseError):
        audit_book_license([])


def test_admit_set_is_the_spec_allowlist():
    # The spec admits only cc-by-sa-4.0 / cc-by-4.0 / cc-by-nc-sa-4.0.
    assert ADMIT_LICENSES == {"cc-by-4.0", "cc-by-sa-4.0", "cc-by-nc-sa-4.0"}
    # licenses.yaml carries an allowlisted cc-by-nc-nd-4.0 (verbatim-only
    # posture) — the book gate must NOT admit it.
    page = Page(
        url=f"{COVER_URL}/5%3A_Y",
        title="5: Y",
        html=page_html(
            f"{COVER_URL}/5%3A_Y",
            "5: Y",
            "https://creativecommons.org/licenses/by-nc-nd/4.0",
            "CC BY-NC-ND  4.0",
        ),
    )
    with pytest.raises(LibreTextsLicenseError):
        audit_book_license([page])


def test_extract_page_license_normalizes_href_and_text():
    html = page_html(
        f"{COVER_URL}/1%3A_X", "1: X", "https://creativecommons.org/licenses/by/4.0", "CC BY  4.0"
    )
    assert extract_page_license(html) == "cc-by-4.0"
    # Href wins over a contradictory link text.
    html = page_html(
        f"{COVER_URL}/1%3A_X",
        "1: X",
        "https://creativecommons.org/licenses/by-nc-sa/4.0",
        "CC BY  4.0",
    )
    assert extract_page_license(html) == "cc-by-nc-sa-4.0"
    assert extract_page_license("<html><body>nothing</body></html>") is None


# --- page-tree enumeration (BFS over the book subtree) -----------------------


def test_parse_book_tree_keeps_only_book_children_sorted():
    cover = fixture_pages()[COVER_URL]
    assert parse_book_tree(cover, COVER_URL) == [
        f"{COVER_URL}/1%3A_Introducci%C3%B3n",
        f"{COVER_URL}/2%3A_Qu%C3%ADmica",
        f"{COVER_URL}/zz%3A_Back_Matter",
    ]


def test_parse_book_tree_drops_foreign_and_duplicate_links():
    cover = f"""<html><body>
<a href="{COVER_URL}/2%3A_B">2: B</a>
<a href="{COVER_URL}/1%3A_A#fragment">1: A</a>
<a href="https://espanol.libretexts.org/Bookshelves/Fisica/Otro">Otro libro</a>
<a href="https://bio.libretexts.org/Bookshelves/{COVER_URL.rsplit('/', 1)[-1]}/1%3A_X">otro host</a>
<a href="{COVER_URL}/2%3A_B">duplicado</a>
</body></html>"""
    assert parse_book_tree(cover, COVER_URL) == [
        f"{COVER_URL}/1%3A_A",
        f"{COVER_URL}/2%3A_B",
    ]


def test_stage_book_pages_bfs_with_mock_transport(tmp_path):
    fixture = fixture_pages()
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url in fixture:
            return httpx.Response(200, text=fixture[url])
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    pages_dir = tmp_path / "pages"
    pages = stage_book_pages(COVER_URL, pages_dir, transport=transport, delay=0)

    assert [p.url for p in pages] == list(fixture)
    assert "Libro: Microbiología (Sin límites)" in [p.title for p in pages]
    assert "1: Introducción" in [p.title for p in pages]
    # Cached: a second staging run makes no new requests.
    again = stage_book_pages(COVER_URL, pages_dir, transport=transport, delay=0)
    assert [p.url for p in again] == [p.url for p in pages]
    assert len(requested) == len(fixture)


def test_stage_book_pages_loud_on_page_404(tmp_path):
    fixture = fixture_pages()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("1%3A_Introducci%C3%B3n"):
            return httpx.Response(404, text="gone")
        if url in fixture:
            return httpx.Response(200, text=fixture[url])
        return httpx.Response(404, text="not found")

    with pytest.raises(FetchError) as excinfo:
        stage_book_pages(
            COVER_URL,
            tmp_path / "pages",
            transport=httpx.MockTransport(handler),
            delay=0,
        )
    assert "1%3A_Introducci" in str(excinfo.value)


def test_load_staged_pages_prefers_html_self_link_titles(tmp_path):
    fixture = fixture_pages()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, text=fixture.get(str(request.url), "not found")
        )
    )
    pages_dir = tmp_path / "pages"
    staged = stage_book_pages(COVER_URL, pages_dir, transport=transport, delay=0)
    loaded = load_staged_pages(pages_dir)
    assert [p.url for p in loaded] == [p.url for p in staged]
    # Titles come from each page's own mt-self-link, not the index.
    assert [p.title for p in loaded] == [p.title for p in staged]


# --- whole-book export fetch (downloads.libretexts.org job API) --------------


def _export_handler(pdf_bytes: bytes, job_id: str = "job-1", book_id: str = "es-1"):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{EXPORT_API_BASE}/job" and request.method == "POST":
            return httpx.Response(200, json={"data": {"duplicate": False, "id": job_id}})
        if url == f"{EXPORT_API_BASE}/job/{job_id}":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "status": "finished",
                        "bookID": book_id,
                        "failureReason": None,
                    }
                },
            )
        if url == f"{EXPORT_API_BASE}/download/{book_id}/pdf":
            return httpx.Response(200, content=pdf_bytes)
        return httpx.Response(404, text="not found")

    return handler


def _export_source(**kwargs):
    from compendium.manifest import Source

    return Source(
        name="libretexts-test-es.pdf",
        license="cc-by-sa-4.0",
        url=COVER_URL,
        languages=["es"],
        tiers=[2],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        **kwargs,
    )


def test_fetch_book_export_pdf_job_flow_and_cache(tmp_path):
    pdf_bytes = b"%PDF-1.7 fake whole-book export"
    transport = httpx.MockTransport(_export_handler(pdf_bytes))
    source = _export_source(
        sha256={"libretexts-test-es.pdf": hashlib.sha256(pdf_bytes).hexdigest()}
    )
    result = fetch_book_export_pdf(source, tmp_path, transport=transport, poll_interval=0)
    assert result.path.name == "libretexts-test-es.pdf"
    assert result.path.read_bytes() == pdf_bytes
    assert result.sha256 == hashlib.sha256(pdf_bytes).hexdigest()
    assert not result.from_cache
    # Cache hit on rerun: no further requests leave the transport.
    cached = fetch_book_export_pdf(source, tmp_path, transport=transport, poll_interval=0)
    assert cached.from_cache
    assert cached.sha256 == result.sha256


def test_fetch_book_export_pdf_pin_mismatch_loud(tmp_path):
    pdf_bytes = b"%PDF-1.7 fake whole-book export"
    transport = httpx.MockTransport(_export_handler(pdf_bytes))
    source = _export_source(sha256={"libretexts-test-es.pdf": "0" * 64})
    with pytest.raises(FetchError) as excinfo:
        fetch_book_export_pdf(source, tmp_path, transport=transport, poll_interval=0)
    assert "pin mismatch" in str(excinfo.value)


def test_fetch_book_export_pdf_rejects_non_pdf(tmp_path):
    transport = httpx.MockTransport(_export_handler(b"<html>nope</html>"))
    with pytest.raises(FetchError) as excinfo:
        fetch_book_export_pdf(
            _export_source(), tmp_path, transport=transport, poll_interval=0
        )
    assert "PDF" in str(excinfo.value)


def test_fetch_book_export_pdf_404_loud_reject(tmp_path):
    # The plan's fixture matrix: an export fetch 404 rejects loudly.
    transport = httpx.MockTransport(lambda request: httpx.Response(404, text="gone"))
    with pytest.raises(FetchError) as excinfo:
        fetch_book_export_pdf(
            _export_source(), tmp_path, transport=transport, poll_interval=0
        )
    assert "404" in str(excinfo.value)


def test_fetch_book_export_pdf_failed_job_loud(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{EXPORT_API_BASE}/job":
            return httpx.Response(200, json={"data": {"id": "job-x"}})
        if url == f"{EXPORT_API_BASE}/job/job-x":
            return httpx.Response(
                200, json={"data": {"status": "failed", "failureReason": "boom"}}
            )
        return httpx.Response(404, text="not found")

    with pytest.raises(FetchError) as excinfo:
        fetch_book_export_pdf(
            _export_source(),
            tmp_path,
            transport=httpx.MockTransport(handler),
            poll_interval=0,
        )
    assert "boom" in str(excinfo.value)


def test_census_roundtrip_json():
    result = audit_book_license(_census_pages())
    assert AuditResult.from_json(result.to_json()).census == result.census
    assert json.loads(result.to_json())["pages"] == 3
