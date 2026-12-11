"""Offline tests for the Sphere resources harvest lane (tranche 2, Task 6).

Fixture item pages are built in-test across the plan's mandatory matrix —
admit (CC BY 4.0 per the site's "Unless otherwise stated" grant, signalled
by Sphere authorship), drop-ND (third-party resource, CC BY-NC-ND 4.0 per
the site's third-party default), drop-ARR (all-rights-reserved statement),
and ambiguous (no authorship signal, no license statement — never admit).
The pack harvest pins classification BEFORE staging (dropped items' files
are never fetched), the B4 caps (~20 items / ~150 MB), the offline
(--skip-fetch) strictness, and the pack artifact layout. Pipeline dispatch
(payload ``sphere-resource``), including the ABSENT-from-core-zims pin, is
covered in tests/test_pipeline.py. No test touches the network
(MockTransport only).
"""

import hashlib
import json

import httpx
import pytest

from compendium.fetch import FetchError
from compendium.sphere import (
    PACK_NAME,
    SPHERE_MAX_BYTES,
    SPHERE_MAX_ITEMS,
    HarvestResult,
    ItemPage,
    SphereError,
    classify_item,
    extract_download_hrefs,
    group_item_urls,
    harvest_items,
    load_staged_item_pages,
    stage_item_pages,
)

PAGE_URL = "https://spherestandards.org/resources/sphere-for-assessments/"
FILE_URL = (
    "https://sphere-standards-media.s3.eu-central-1.amazonaws.com/"
    "app/uploads/2018/10/20165903/sphere-for-assessments.pdf"
)
FILE_BYTES = b"%PDF-1.4 fake sphere-for-assessments payload"
FILE_SHA256 = hashlib.sha256(FILE_BYTES).hexdigest()


def new_layout_html(author: str, data_view_url: str | None = None) -> str:
    """The 2026 layout: "Published by" fact + a data-view-url PDF button."""
    view = (
        f'<a class="button view-popup" href="#popup-resource-view" '
        f'data-view-url="{data_view_url}" uk-toggle>View PDF</a>'
        if data_view_url
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en-US"><head><title>Sphere for Assessments - Sphere</title>
<script type="application/ld+json">{{"@context":"https://schema.org","@type":"WebPage",
"name":"Sphere for Assessments","datePublished":"2018-10-16T08:54:27+00:00",
"author":{{"@type":"Person","@id":"https://spherestandards.org/#/schema/Person/x",
"name":"{author}"}}]}}</script></head>
<body><main>
<section class="resource-hero"><h1 class="resource-hero-title">Sphere for Assessments</h1>
<div class="resource-hero-cta">{view}</div></section>
<aside class="resource-sidebar"><div class="resource-details-card"><div class="resource-facts">
<div class="resource-fact"><p class="resource-fact-label">Published by</p>
<p class="resource-fact-value"><a href="https://spherestandards.org/" rel="noopener">{author}</a></p></div>
</div></div></aside>
</main></body></html>
"""


def old_layout_html(provider: str | None, pdf_href: str | None = None) -> str:
    """The pre-2026 layout: resource__providers "By X" + a download href."""
    providers = (
        f'<div class="resource__providers"><p>By <a href="https://example.org/">'
        f"{provider}</a></p></div>"
        if provider is not None
        else ""
    )
    button = (
        f'<a href="{pdf_href}" class="btn btn-default btn-download" download>Download</a>'
        if pdf_href
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en-US"><head><title>The Sphere emergency training toolkit | Sphere</title></head>
<body><div class="resource" resource-id="12">
<div class="resource__title">The Sphere emergency training toolkit</div>
<div class="resource__short-info"><span class="info-lang">English</span></div>
{providers}
<div class="resource__short-description"><p>Training toolkit.</p></div>
<div class="resource__link">{button}</div>
</div></body></html>
"""


# --- classify_item: the plan's step-1 fixture matrix --------------------------


def test_classify_admits_sphere_authored_new_layout():
    page = ItemPage(
        url=PAGE_URL, title="Sphere for Assessments", html=new_layout_html("Sphere", FILE_URL)
    )
    assert classify_item(page) == "admit"


def test_classify_admits_sphere_authored_old_layout():
    page = ItemPage(
        url="https://spherestandards.org/resources/the-sphere-emergency-training-toolkit/",
        title="The Sphere emergency training toolkit",
        html=old_layout_html("Sphere", "https://www.spherestandards.org/wp-content/uploads/toolkit.zip"),
    )
    assert classify_item(page) == "admit"


def test_classify_jsonld_author_alone_is_not_a_signal():
    # Probed 2026-12-11: the JSON-LD "author" is "Sphere" on EVERY page,
    # including visibly third-party resources (CPMS, CaLP) — a lone
    # JSON-LD author with no visible provider block is ambiguous, never
    # an admission signal.
    html = new_layout_html("Sphere").replace(
        '<p class="resource-fact-label">Published by</p>', '<p class="resource-fact-label">Details</p>'
    )
    page = ItemPage(url=PAGE_URL, title="Mystery resource", html=html)
    assert classify_item(page) == "drop-ambiguous"


def test_classify_explicit_cc_by_statement_admits_even_without_provider():
    html = old_layout_html(None) + (
        '<p>This resource is licensed under '
        '<a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>.</p>'
    )
    page = ItemPage(url=PAGE_URL, title="Mystery resource", html=html)
    assert classify_item(page) == "admit"


def test_classify_third_party_provider_is_drop_nd():
    page = ItemPage(
        url="https://spherestandards.org/resources/inee-english/",
        title="Minimum Standards for Education",
        html=old_layout_html("INEE", "https://spherestandards.org/wp-content/uploads/inee.pdf"),
    )
    assert classify_item(page) == "drop-nd"


def test_classify_third_party_jsonld_author_is_drop_nd():
    page = ItemPage(url=PAGE_URL, title="QAS in Action", html=new_layout_html("CHS Alliance"))
    assert classify_item(page) == "drop-nd"


def test_classify_third_party_published_by_is_drop_nd():
    page = ItemPage(
        url=PAGE_URL, title="QAS in Action", html=new_layout_html("CHS Alliance")
    )
    assert classify_item(page) == "drop-nd"


def test_classify_explicit_nc_nd_statement_is_drop_nd():
    html = new_layout_html("Sphere") + (
        '<p>Unless otherwise stated, third-party resources are released under the '
        '<a href="https://creativecommons.org/licenses/by-nc-nd/4.0/">CC BY-NC-ND 4.0</a> '
        "license.</p>"
    )
    page = ItemPage(url=PAGE_URL, title="Third party thing", html=html)
    assert classify_item(page) == "drop-nd"


def test_classify_all_rights_reserved_is_drop_arr():
    html = new_layout_html("Sphere") + (
        "<p>The Sphere Handbook 2018. \u00a9 Sphere 2018. All rights reserved.</p>"
    )
    page = ItemPage(url=PAGE_URL, title="Sphere Handbook 2018", html=html)
    assert classify_item(page) == "drop-arr"


def test_classify_spanish_provider_page_is_admitted():
    # ES item pages declare authorship in Spanish: "Por Esfera" = "By
    # Sphere" (probed live 2026-12-11 on es/recursos).
    html = old_layout_html(None).replace(
        '<div class="resource__short-info">',
        '<div class="resource__providers"><p>Por <a href="https://spherestandards.org/">Esfera</a></p></div>'
        '<div class="resource__short-info">',
    )
    page = ItemPage(url=PAGE_URL, title="Ficha temática", html=html)
    assert classify_item(page) == "admit"


def test_classify_no_signal_is_drop_ambiguous():
    page = ItemPage(url=PAGE_URL, title="Bare page", html=old_layout_html(None))
    assert classify_item(page) == "drop-ambiguous"


# --- page helpers --------------------------------------------------------------


def test_extract_download_hrefs_new_layout_data_view_url():
    hrefs = extract_download_hrefs(new_layout_html("Sphere", FILE_URL), PAGE_URL)
    assert hrefs == [FILE_URL]


def test_extract_download_hrefs_old_layout_pdf_link():
    pdf = "https://www.spherestandards.org/wp-content/uploads/toolkit.zip"
    hrefs = extract_download_hrefs(old_layout_html("Sphere", pdf), PAGE_URL)
    assert hrefs == [pdf]


# --- group_item_urls: page candidates vs file candidates -----------------------


def _sphere_source(urls):

    from compendium.manifest import Source

    return Source(
        name="sphere-resources",
        license="cc-by-4.0",
        url=urls[0],
        languages=["en"],
        tiers=[1, 4],
        fetch_method="http",
        expected_sha256=None,
        redistributable=True,
        urls=list(urls),
        payload="sphere-resource",
    )


PAIR_URLS = [
    f"{PAGE_URL}#sphere-for-assessments.html",
    f"https://web.archive.org/web/20261022083707id_/{PAGE_URL}#sphere-for-assessments.html",
    f"{FILE_URL}#sphere-for-assessments.pdf",
]


def test_group_item_urls_splits_pages_and_files_by_fragment():
    pages, files = group_item_urls(_sphere_source(PAIR_URLS))
    assert list(pages) == ["sphere-for-assessments.html"]
    assert pages["sphere-for-assessments.html"] == PAIR_URLS[:2]
    assert list(files) == ["sphere-for-assessments.pdf"]
    assert files["sphere-for-assessments.pdf"] == [PAIR_URLS[2]]


# --- harvest: classification BEFORE staging, caps, pack layout -----------------


def _handler(pages: dict[str, str], files: dict[str, bytes], requests: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        # Fragments never leave the client (httpx keeps them on the URL
        # object); match and record without the fragment.
        url = str(request.url).split("#", 1)[0]
        requests.append(url)
        if url in pages:
            return httpx.Response(200, text=pages[url])
        for name, content in files.items():
            if url.rsplit("/", 1)[-1] == name:
                return httpx.Response(200, content=content)
        return httpx.Response(404, text="not found")

    return handler


THREE_ITEMS = [
    (
        "sphere-for-assessments",
        "admit",
        new_layout_html("Sphere", None),
        "sphere-for-assessments.pdf",
        FILE_BYTES,
    ),
    (
        "inee-english",
        "drop-nd",
        old_layout_html("INEE", None),
        "inee-english.pdf",
        b"%PDF-1.4 fake INEE payload",
    ),
    (
        "sphere-handbook-2018",
        "drop-arr",
        new_layout_html("Sphere") + "<p>All rights reserved.</p>",
        "sphere-handbook-2018.pdf",
        b"%PDF-1.4 fake handbook payload",
    ),
]


def _harvest_urls(items):
    urls = []
    for slug, _verdict, _html, fname, _content in items:
        page_url = (
            f"https://spherestandards.org/resources/{slug}/"
            if not slug.startswith("sphere-handbook")
            else "https://spherestandards.org/resources/handbook-2018/"
        )
        urls.append(f"{page_url}#{slug}.html")
        urls.append(f"https://sphere-standards-media.s3.eu-central-1.amazonaws.com/{fname}#{fname}")
    return urls


def test_harvest_classifies_before_staging_and_builds_pack(tmp_path):
    requests: list[str] = []
    pages = {}
    files = {}
    for slug, _verdict, html, fname, content in THREE_ITEMS:
        page_url = {
            "sphere_for_assessments": "https://spherestandards.org/resources/sphere-for-assessments/",
            "inee_english": "https://spherestandards.org/resources/inee-english/",
            "sphere_handbook_2018": "https://spherestandards.org/resources/handbook-2018/",
        }[slug.replace("-", "_")]
        # The file href lives on the page; the manifest file candidate is its pair.
        html = html.replace(
            "</main>", f'<a data-view-url="https://sphere-standards-media.s3.eu-central-1.amazonaws.com/{fname}">x</a></main>'
        ).replace("</body>", f'<a href="https://sphere-standards-media.s3.eu-central-1.amazonaws.com/{fname}">y</a></body>')
        pages[page_url] = html
        files[fname] = content
    transport = httpx.MockTransport(_handler(pages, files, requests))

    source = _sphere_source(_harvest_urls(THREE_ITEMS))
    result = harvest_items(
        source,
        pack_dir=tmp_path / PACK_NAME,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
    )

    assert isinstance(result, HarvestResult)
    by_slug = {o.slug: o for o in result.outcomes}
    assert by_slug["sphere-for-assessments"].verdict == "admit"
    assert by_slug["inee-english"].verdict == "drop-nd"
    assert by_slug["sphere-handbook-2018"].verdict == "drop-arr"

    # ONLY the admitted item's file was ever fetched (license filter before
    # consumers): the two dropped items' files were never requested.
    file_requests = [u for u in requests if ".pdf" in u and "resources/" not in u]
    assert file_requests == [
        "https://sphere-standards-media.s3.eu-central-1.amazonaws.com/sphere-for-assessments.pdf"
    ]

    # The pack artifact holds the admitted file + an index with the census.
    pack = tmp_path / PACK_NAME
    staged = pack / "sphere-for-assessments.pdf"
    assert staged.is_file()
    assert hashlib.sha256(staged.read_bytes()).hexdigest() == FILE_SHA256
    assert not (pack / "inee-english.pdf").exists()
    index = json.loads((pack / "index.json").read_text())
    assert index["pack"] == PACK_NAME
    assert index["grant"].startswith("Unless otherwise stated")
    (item,) = index["items"]
    assert item["file"] == "sphere-for-assessments.pdf"
    assert item["sha256"] == FILE_SHA256
    assert len(index["dropped"]) == 2
    assert {d["verdict"] for d in index["dropped"]} == {"drop-nd", "drop-arr"}

    # The sha256 pin is verified on the staged file.
    pinned = _sphere_source(_harvest_urls(THREE_ITEMS))
    pinned.sha256 = {"sphere-for-assessments.pdf": FILE_SHA256}
    result2 = harvest_items(
        pinned,
        pack_dir=tmp_path / PACK_NAME,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
    )
    assert result2.staged[0].sha256 == FILE_SHA256


def test_harvest_wayback_fallback_when_official_page_blocked(tmp_path):
    requests: list[str] = []
    wayback_page = (
        "https://web.archive.org/web/20261022083707id_/"
        "https://spherestandards.org/resources/sphere-for-assessments/"
    )
    pages = {wayback_page: new_layout_html("Sphere", None)}
    files = {"sphere-for-assessments.pdf": FILE_BYTES}
    transport = httpx.MockTransport(_handler(pages, files, requests))
    source = _sphere_source(PAIR_URLS)

    result = harvest_items(
        source,
        pack_dir=tmp_path / PACK_NAME,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
    )
    assert result.outcomes[0].verdict == "admit"
    # Official page 404'd (handler has no record of it); the Wayback pin served.
    assert wayback_page in requests
    assert (tmp_path / PACK_NAME / "sphere-for-assessments.pdf").is_file()


def test_harvest_item_cap_stops_cleanly(tmp_path):
    requests: list[str] = []
    items = []
    for i in range(SPHERE_MAX_ITEMS + 2):
        slug = f"sphere-resource-{i:02d}"
        items.append((slug, "admit", new_layout_html("Sphere"), f"{slug}.pdf", FILE_BYTES))
    pages, files = {}, {}
    for slug, _v, html, fname, _c in items:
        pages[f"https://spherestandards.org/resources/{slug}/"] = html
        files[fname] = FILE_BYTES
    transport = httpx.MockTransport(_handler(pages, files, requests))

    result = harvest_items(
        _sphere_source(_harvest_urls(items)),
        pack_dir=tmp_path / PACK_NAME,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
        max_items=SPHERE_MAX_ITEMS,
    )
    assert len(result.staged) == SPHERE_MAX_ITEMS
    admitted = [o for o in result.outcomes if o.verdict == "admit"]
    assert len(admitted) == SPHERE_MAX_ITEMS + 2 - 2  # capped: last two not staged
    capped = [o for o in result.outcomes if o.verdict == "drop-nd" and "cap" in o.reason]
    assert len(capped) == 2


def test_harvest_bytes_cap_cuts_cache_warm_items_cleanly(tmp_path):
    # On a cache-warm run the staged size is known before the admission
    # decision, so the byte cap cuts cleanly (recorded, in priority
    # order); an uncached item whose fetch would overrun the cap is
    # downloaded, dropped, and recorded
    # (test_harvest_bytes_cap_cuts_cold_items_after_fetch).
    big = b"%PDF-1.4 " + b"x" * 100
    items = [
        ("sphere-a", new_layout_html("Sphere"), "sphere-a.pdf"),
        ("sphere-b", new_layout_html("Sphere"), "sphere-b.pdf"),
    ]
    pack = tmp_path / PACK_NAME
    pack.mkdir(parents=True)
    for _slug, _html, fname in items:
        (pack / fname).write_bytes(big)
    requests: list[str] = []
    pages = {f"https://spherestandards.org/resources/{slug}/": html for slug, html, _f in items}
    transport = httpx.MockTransport(_handler(pages, {}, requests))

    result = harvest_items(
        _sphere_source(_harvest_urls([(s, "admit", h, f, b"") for s, h, f in items])),
        pack_dir=pack,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
        max_bytes=2 * len(big) - 1,  # room for exactly one file
    )
    assert len(result.staged) == 1
    assert result.staged[0].path.name == "sphere-a.pdf"
    assert result.staged[0].from_cache
    assert not [u for u in requests if u.rsplit("/", 1)[-1] == "sphere-b.pdf"]
    capped = [o for o in result.outcomes if "cap" in o.reason]
    assert len(capped) == 1 and capped[0].slug == "sphere-b"


def test_harvest_bytes_cap_cuts_cold_items_after_fetch(tmp_path):
    # A cold item's size is unknowable before its fetch (pre-fetch size
    # metadata is never trusted): the over-cap file downloads, is dropped
    # before landing in the pack, and the cut is recorded.
    pages = {"https://spherestandards.org/resources/sphere-a/": new_layout_html("Sphere")}
    transport = httpx.MockTransport(_handler(pages, {"sphere-a.pdf": FILE_BYTES}, []))
    source = _sphere_source(_harvest_urls([("sphere-a", "admit", "", "sphere-a.pdf", b"")]))
    result = harvest_items(
        source,
        pack_dir=tmp_path / PACK_NAME,
        pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
        transport=transport,
        max_bytes=1,
    )
    assert result.staged == []
    assert not (tmp_path / PACK_NAME / "sphere-a.pdf").exists()
    (outcome,) = result.outcomes
    assert outcome.verdict == "drop-nd"
    assert "byte cap" in outcome.reason


def test_harvest_offline_replays_recorded_cap_cut(tmp_path):
    # A previous live run cut an item at the byte cap: its file was never
    # staged. An offline rebuild replays the cut from the pack index
    # instead of failing on the missing file.
    pages_dir = tmp_path / "staging" / "sphere-resources" / "pages"
    pages_dir.mkdir(parents=True)
    pack = tmp_path / PACK_NAME
    pack.mkdir()
    (pages_dir / "sphere-for-assessments.html").write_text(new_layout_html("Sphere"))
    (pack / "sphere-for-assessments.pdf").write_bytes(FILE_BYTES)
    (pages_dir / "pages.jsonl").write_text(
        json.dumps(
            {
                "url": "https://spherestandards.org/resources/sphere-for-assessments/",
                "title": "Sphere for Assessments",
                "file": "sphere-for-assessments.html",
            }
        )
        + "\n"
        + json.dumps(
            {
                "url": "https://spherestandards.org/resources/sphere-microlearning-assets/",
                "title": "Sphere microlearning assets",
                "file": "sphere-microlearning-assets.html",
            }
        )
        + "\n"
    )
    (pages_dir / "sphere-microlearning-assets.html").write_text(
        new_layout_html("Sphere")
    )
    (pack / "index.json").write_text(
        json.dumps(
            {
                "pack": PACK_NAME,
                "items": [{"slug": "sphere-for-assessments"}],
                "dropped": [
                    {
                        "slug": "sphere-microlearning-assets",
                        "verdict": "drop-nd",
                        "reason": "harvest byte cap (150000000) reached",
                    }
                ],
            }
        )
    )
    source = _sphere_source(
        _harvest_urls(
            [
                ("sphere-for-assessments", "admit", "", "sphere-for-assessments.pdf", b""),
                ("sphere-microlearning-assets", "admit", "", "sphere-microlearning-assets.zip", b""),
            ]
        )
    )
    result = harvest_items(
        source,
        pack_dir=pack,
        pages_dir=pages_dir,
        skip_fetch=True,
    )
    assert [o.verdict for o in result.outcomes] == ["admit", "drop-nd"]
    assert "cap" in result.outcomes[1].reason


def test_harvest_offline_rebuilds_from_staged_pages_and_files(tmp_path):
    # A previous live run staged everything; offline harvest re-classifies
    # the staged pages and reuses the staged pack files.
    requests: list[str] = []
    pages_dir = tmp_path / "staging" / "sphere-resources" / "pages"
    pack = tmp_path / PACK_NAME
    pages_dir.mkdir(parents=True)
    pack.mkdir(parents=True)
    urls = _harvest_urls(THREE_ITEMS[:2])
    page_urls = [u for u in urls if u.endswith(".html")]
    (pages_dir / "sphere-for-assessments.html").write_text(new_layout_html("Sphere"))
    (pages_dir / "inee-english.html").write_text(old_layout_html("INEE"))
    (pages_dir / "pages.jsonl").write_text(
        "".join(
            json.dumps({"url": u, "title": u.split("/")[-2]}) + "\n" for u in page_urls
        )
    )
    (pack / "sphere-for-assessments.pdf").write_bytes(FILE_BYTES)

    result = harvest_items(
        _sphere_source(urls),
        pack_dir=pack,
        pages_dir=pages_dir,
        skip_fetch=True,
    )
    assert [o.verdict for o in result.outcomes] == ["admit", "drop-nd"]
    assert result.staged[0].from_cache
    assert not requests  # no network at all


def test_harvest_offline_missing_staged_pages_fails_loudly(tmp_path):
    with pytest.raises(SphereError, match="staged"):
        harvest_items(
            _sphere_source(PAIR_URLS),
            pack_dir=tmp_path / PACK_NAME,
            pages_dir=tmp_path / "missing-pages",
            skip_fetch=True,
        )


def test_harvest_offline_missing_staged_file_fails_loudly(tmp_path):
    pages_dir = tmp_path / "staging" / "sphere-resources" / "pages"
    pages_dir.mkdir(parents=True)
    page_url = PAIR_URLS[0]
    (pages_dir / "sphere-for-assessments.html").write_text(new_layout_html("Sphere"))
    (pages_dir / "pages.jsonl").write_text(
        json.dumps({"url": page_url, "title": "Sphere for Assessments"}) + "\n"
    )
    with pytest.raises(SphereError, match="sphere-for-assessments.pdf"):
        harvest_items(
            _sphere_source(PAIR_URLS),
            pack_dir=tmp_path / PACK_NAME,
            pages_dir=pages_dir,
            skip_fetch=True,
        )


def test_harvest_pin_mismatch_is_loud(tmp_path):
    requests: list[str] = []
    pages = {"https://spherestandards.org/resources/sphere-for-assessments/": new_layout_html("Sphere")}
    transport = httpx.MockTransport(_handler(pages, {"sphere-for-assessments.pdf": FILE_BYTES}, requests))
    source = _sphere_source(PAIR_URLS)
    source.sha256 = {"sphere-for-assessments.pdf": "0" * 64}
    with pytest.raises(FetchError, match="pin mismatch"):
        harvest_items(
            source,
            pack_dir=tmp_path / PACK_NAME,
            pages_dir=tmp_path / "staging" / "sphere-resources" / "pages",
            transport=transport,
        )


def test_stage_item_pages_roundtrip(tmp_path):
    requests: list[str] = []
    pages = {"https://spherestandards.org/resources/sphere-for-assessments/": new_layout_html("Sphere")}
    transport = httpx.MockTransport(_handler(pages, {}, requests))
    source = _sphere_source(PAIR_URLS)
    staged = stage_item_pages(source, tmp_path / "pages", transport=transport)
    assert [p.url for p in staged] == ["https://spherestandards.org/resources/sphere-for-assessments/"]
    # A second run is cache-only.
    requests.clear()
    again = stage_item_pages(source, tmp_path / "pages", transport=transport)
    assert again[0].title == staged[0].title
    assert not requests
    loaded = load_staged_item_pages(tmp_path / "pages")
    assert loaded[0].html == staged[0].html


def test_constants_match_the_spec_cap():
    assert SPHERE_MAX_ITEMS == 20
    assert SPHERE_MAX_BYTES == 150_000_000
    assert PACK_NAME == "humanitarian-standards"
