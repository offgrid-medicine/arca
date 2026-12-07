from pathlib import Path

import httpx
import pytest

from compendium.fetch import FetchError
from compendium.hesperian import HESPERIAN_TITLES, fetch_hesperian
from compendium.manifest import ManifestError
from compendium.ocw_structure import CourseItem, CourseSection, CourseStructure
from compendium.zim import (
    ZimToolError,
    build_html_zim,
    build_pdf_zim,
    build_structured_zim,
    render_structured_index,
)


def make_pdfs(tmp_path, names):
    paths = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(f"%PDF-1.4 fake {name}".encode())
        paths.append(path)
    return paths


def test_missing_zimwriterfs_raises_with_instructions(monkeypatch, tmp_path):
    monkeypatch.setattr("compendium.zim.shutil.which", lambda name: None)
    monkeypatch.setattr("compendium.zim.DEFAULT_TOOLS_DIR", tmp_path / "no-tools")
    pdfs = make_pdfs(tmp_path, ["en_wtnd_2025_01.pdf"])
    out_path = tmp_path / "out" / "hesperian_en.zim"

    with pytest.raises(ZimToolError) as excinfo:
        build_pdf_zim(pdfs, "Where There Is No Doctor", "en", out_path)

    message = str(excinfo.value)
    assert "zimwriterfs" in message
    assert "https://download.openzim.org/release/zimwriterfs/" in message
    # The failure happens before any work: no staging, no output directory.
    assert not out_path.parent.exists()


def run_build_with_fake_tool(
    monkeypatch, tmp_path, pdfs, title, lang, out_path, **kwargs
):
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    monkeypatch.setattr("compendium.zim.DEFAULT_TOOLS_DIR", tmp_path / "no-tools")
    captured = {}

    def fake_run(cmd, check):
        captured["cmd"] = cmd
        content_dir = Path(cmd[-2])
        captured["index_html"] = (content_dir / "index.html").read_text()
        captured["staged"] = sorted(p.name for p in content_dir.iterdir())

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    result = build_pdf_zim(pdfs, title, lang, out_path, **kwargs)
    return result, captured


def test_index_html_lists_all_pdfs_and_license(monkeypatch, tmp_path):
    pdfs = make_pdfs(
        tmp_path,
        ["en_wtnd_2025_01.pdf", "en_wwhnd_2024_01.pdf", "en_midw_2026_01.pdf"],
    )
    _, captured = run_build_with_fake_tool(
        monkeypatch,
        tmp_path,
        pdfs,
        "Hesperian Health Guides",
        "en",
        tmp_path / "hesperian_en_2026-12.zim",
    )

    html = captured["index_html"]
    for pdf in pdfs:
        assert f'href="{pdf.name}"' in html
        assert pdf.stem in html
    # The footer states the actual Open Copyright Policy condition, not a
    # blanket redistribution grant.
    assert "https://hesperian.org/open-copyright-policy/" in html
    assert "non-commercial" in html
    assert "redistribution permission" in html
    # Every PDF is staged next to the index page and favicon inside the ZIM.
    assert captured["staged"] == sorted(
        ["favicon.png", "index.html"] + [p.name for p in pdfs]
    )


def test_build_invokes_zimwriterfs_with_lang_and_title(monkeypatch, tmp_path):
    pdfs = make_pdfs(tmp_path, ["es_wtnd_2017_01.pdf"])
    out_path = tmp_path / "hesperian_es_2026-12.zim"
    result, captured = run_build_with_fake_tool(
        monkeypatch, tmp_path, pdfs, "Donde no hay doctor", "es", out_path
    )

    cmd = captured["cmd"]
    assert cmd[0] == "/usr/bin/zimwriterfs"
    assert cmd[cmd.index("--language") + 1] == "spa"
    assert cmd[cmd.index("--title") + 1] == "Donde no hay doctor"
    assert cmd[cmd.index("--welcome") + 1] == "index.html"
    assert cmd[-1] == str(out_path)
    assert result == out_path


def test_zimwriterfs_found_in_tools_dir_before_path(
    monkeypatch, tmp_path
):  # zimwriterfs is not installed system-wide: the pipeline keeps a pinned
    # binary in data/tools/ and the lookup must prefer it over PATH.
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    tool = tools_dir / "zimwriterfs"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    captured = {}

    def fake_run(cmd, check):
        captured["cmd"] = cmd

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    pdfs = make_pdfs(tmp_path, ["doc.pdf"])
    build_pdf_zim(pdfs, "Doc", "en", tmp_path / "doc.zim", tools_dir=tools_dir)
    assert captured["cmd"][0] == str(tool)


def test_zimwriterfs_missing_from_tools_dir_falls_back_to_path(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    captured = {}

    def fake_run(cmd, check):
        captured["cmd"] = cmd

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    pdfs = make_pdfs(tmp_path, ["doc.pdf"])
    build_pdf_zim(
        pdfs, "Doc", "en", tmp_path / "doc.zim", tools_dir=tmp_path / "no-tools"
    )
    assert captured["cmd"][0] == "/usr/bin/zimwriterfs"


def test_custom_creator_and_attribution_replace_hesperian_footer(monkeypatch, tmp_path):
    # Non-Hesperian sources (WHO, OpenStax, FDA/CDC) must not ship ZIMs with
    # the Hesperian license footer: creator and attribution are per-source.
    pdfs = make_pdfs(tmp_path, ["who-basic-emergency-care-en.pdf"])
    _, captured = run_build_with_fake_tool(
        monkeypatch,
        tmp_path,
        pdfs,
        "WHO Guidelines (English)",
        "en",
        tmp_path / "who_guidelines_en_2026-12.zim",
        creator="World Health Organization",
        attribution="License: who-free-use — see manifest.yaml.",
    )
    html = captured["index_html"]
    assert "World Health Organization" in html
    assert "License: who-free-use" in html
    assert "Hesperian" not in html


EN_PAGE = """
<html><body>
<div id="wtnd">
  <h2>Where There Is No Doctor</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/en_wtnd_2025/en_wtnd_2025_fm.pdf">Front Matter</a></li>
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/en_wtnd_2025/en_wtnd_2025_01.pdf">1 Home cures</a></li>
  </ul>
</div>
<div id="wwhnd">
  <h2>Where Women Have No Doctor</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/en_wwhnd_2024/en_wwhnd_2024_fm.pdf">Front Matter</a></li>
  </ul>
</div>
<div id="midw">
  <h2>A Book for Midwives</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/en_midw_2026/en_midw_2026_fm.pdf">Front Matter</a></li>
  </ul>
</div>
</body></html>
"""

ES_PAGE = """
<html><body>
<div id="wtnd">
  <h2>Donde no hay doctor</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/es_wtnd_2017/es_wtnd_2017_fm.pdf">Portada</a></li>
  </ul>
</div>
<div id="wwhnd">
  <h2>Donde no hay doctor para mujeres</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/es_wwhnd_2024/es_wwhnd_2024_fm.pdf">Portada</a></li>
  </ul>
</div>
<div id="midw">
  <h2>Un libro para parteras</h2>
  <ul class="link-list">
    <li><a href="https://hesperian.org/wp-content/uploads/pdf/es_midw_2016/es_midw_2016_fmb.pdf">Portada</a></li>
  </ul>
</div>
</body></html>
"""


def hesperian_transport(request):
    url = str(request.url)
    if url.startswith("https://languages.hesperian.org/pages/en/pdf.html"):
        return httpx.Response(200, text=EN_PAGE)
    if url.startswith("https://languages.hesperian.org/pages/es/pdf.html"):
        return httpx.Response(200, text=ES_PAGE)
    if url.endswith(".pdf"):
        return httpx.Response(200, content=f"%PDF fake {url}".encode())
    raise AssertionError(f"unexpected request: {url}")


MANIFEST_YAML = """\
sources:
  - name: hesperian-guides
    license: hesperian-free-distribution
    url: https://hesperian.org/free-downloads/
    languages: [en, es]
    tiers: [1, 2]
    fetch_method: http
    expected_sha256: null
    redistributable: true
    placeholder: true
"""

LICENSES_YAML = """\
hesperian-free-distribution:
  spdx_or_url: https://hesperian.org/open-copyright-policy/
  redistribution: true
"""


def write_gate_files(tmp_path, licenses_text=LICENSES_YAML):
    manifest_path = tmp_path / "manifest.yaml"
    licenses_path = tmp_path / "licenses.yaml"
    manifest_path.write_text(MANIFEST_YAML)
    licenses_path.write_text(licenses_text)
    return manifest_path, licenses_path


def test_fetch_hesperian_downloads_every_title_pdf(tmp_path):
    manifest_path, licenses_path = write_gate_files(tmp_path)
    paths = fetch_hesperian(
        tmp_path,
        manifest_path,
        licenses_path,
        transport=httpx.MockTransport(hesperian_transport),
    )

    expected = [
        "hesperian-wtnd-en-en_wtnd_2025_fm.pdf",
        "hesperian-wtnd-en-en_wtnd_2025_01.pdf",
        "hesperian-wtnd-es-es_wtnd_2017_fm.pdf",
        "hesperian-wwhnd-en-en_wwhnd_2024_fm.pdf",
        "hesperian-wwhnd-es-es_wwhnd_2024_fm.pdf",
        "hesperian-midw-en-en_midw_2026_fm.pdf",
        "hesperian-midw-es-es_midw_2016_fmb.pdf",
    ]
    assert [p.name for p in paths] == expected
    for path in paths:
        assert path.read_bytes().startswith(b"%PDF")
    assert len(HESPERIAN_TITLES) == 6
    assert {(t["lang"]) for t in HESPERIAN_TITLES} == {"en", "es"}


def test_fetch_hesperian_unlisted_license_raises(tmp_path):
    # The license gate cannot be bypassed: dropping hesperian-free-distribution
    # from licenses.yaml stops the fetch before any network access.
    manifest_path, licenses_path = write_gate_files(
        tmp_path,
        licenses_text="""\
cc0-1.0:
  spdx_or_url: CC0-1.0
  redistribution: true
""",
    )

    def exploding_transport(request):
        raise AssertionError(f"network hit despite license gate: {request.url}")

    with pytest.raises(ManifestError, match="hesperian-free-distribution"):
        fetch_hesperian(
            tmp_path,
            manifest_path,
            licenses_path,
            transport=httpx.MockTransport(exploding_transport),
        )


def test_fetch_hesperian_section_without_pdfs_raises(tmp_path):
    # A found section that yields zero PDF links means the page layout
    # changed; fail loudly instead of silently shipping a missing title.
    page_without_midw_pdfs = EN_PAGE.replace(
        '<li><a href="https://hesperian.org/wp-content/uploads/pdf/en_midw_2026/en_midw_2026_fm.pdf">Front Matter</a></li>',
        "<li>Download links moved</li>",
    )

    def layout_changed_transport(request):
        url = str(request.url)
        if url.startswith("https://languages.hesperian.org/pages/en/pdf.html"):
            return httpx.Response(200, text=page_without_midw_pdfs)
        if url.startswith("https://languages.hesperian.org/pages/es/pdf.html"):
            return httpx.Response(200, text=ES_PAGE)
        if url.endswith(".pdf"):
            return httpx.Response(200, content=b"%PDF fake")
        raise AssertionError(f"unexpected request: {url}")

    manifest_path, licenses_path = write_gate_files(tmp_path)
    with pytest.raises(FetchError, match="A Book for Midwives") as excinfo:
        fetch_hesperian(
            tmp_path,
            manifest_path,
            licenses_path,
            transport=httpx.MockTransport(layout_changed_transport),
        )
    assert "https://languages.hesperian.org/pages/en/pdf.html" in str(excinfo.value)


# --- Task 3 (wave 2): HTML ZIMs via zimscraperlib ---------------------------


def make_pages():
    from compendium.medlineplus import HtmlPage

    return [
        HtmlPage(
            path="a1c.html",
            title="A1C",
            html="<html><body><h1>A1C</h1><p>A blood test.</p></body></html>",
        ),
        HtmlPage(
            path="eczema.html",
            title="Eczema",
            html="<html><body><h1>Eczema</h1><p>Itchy skin.</p></body></html>",
        ),
    ]


def zim_metadata(archive, name):
    value = archive.get_metadata(name)
    return value.decode() if isinstance(value, bytes) else value


def test_build_html_zim_creates_readable_zim(tmp_path):
    # The HTML lane uses zimscraperlib (no zimwriterfs): build a real ZIM
    # and read it back with libzim.
    from libzim.reader import Archive

    out = build_html_zim(
        name="medlineplus_en_2026-12",
        title="MedlinePlus (English)",
        lang="en",
        pages=make_pages(),
        attribution="Information from MedlinePlus.gov — fetched 2026-12-05.",
        license_name="Public domain (US government work)",
        out_dir=tmp_path,
    )
    assert out == tmp_path / "medlineplus_en_2026-12.zim"

    archive = Archive(out)
    page = bytes(archive.get_entry_by_path("a1c.html").get_item().content).decode()
    assert "<h1>A1C</h1>" in page

    index = bytes(archive.get_entry_by_path("index.html").get_item().content).decode()
    assert 'href="a1c.html"' in index
    assert 'href="eczema.html"' in index
    assert "A1C" in index and "Eczema" in index
    # The index footer carries the source attribution and license name.
    assert "Information from MedlinePlus.gov" in index
    assert "Public domain (US government work)" in index

    assert zim_metadata(archive, "Title") == "MedlinePlus (English)"
    assert zim_metadata(archive, "Language") == "eng"
    assert zim_metadata(archive, "License") == "Public domain (US government work)"
    assert zim_metadata(archive, "Name") == "medlineplus_en_2026-12"


def test_build_html_zim_spanish_language_metadata(tmp_path):
    from libzim.reader import Archive

    out = build_html_zim(
        name="medlineplus_es_2026-12",
        title="MedlinePlus (Español)",
        lang="es",
        pages=make_pages(),
        attribution="Information from MedlinePlus.gov — fetched 2026-12-05.",
        license_name="Public domain (US government work)",
        out_dir=tmp_path,
    )
    archive = Archive(out)
    assert zim_metadata(archive, "Language") == "spa"
    assert zim_metadata(archive, "Title") == "MedlinePlus (Español)"


# --- Content-quality Task 2: structured ZIMs (OCW courses, Borden book) -----


def make_structure():
    """Two sections exercising every item shape the builder must render.

    Deterministic numbering in section-then-item order gives the folded
    Lecture 1 transcript ``transcripts/1.html``, the standalone talk
    ``transcripts/2.html``, and the info pages ``pages/1.html`` /
    ``pages/2.html``.
    """
    return CourseStructure(
        title="Emergency Care Basics",
        description="",
        sections=[
            CourseSection(
                title="Lectures",
                items=[
                    CourseItem(
                        title="Lecture 1",
                        kind="pdf",
                        file="lec1.pdf",
                        text="hello transcript",
                    ),
                    CourseItem(title="Lecture 2", kind="pdf", file="lec2.pdf"),
                ],
            ),
            CourseSection(
                title="Extras",
                items=[
                    CourseItem(
                        title="Standalone talk",
                        kind="transcript",
                        file="talk.vtt",
                        text="talk text",
                    ),
                    CourseItem(
                        title="Syllabus",
                        kind="info",
                        text="Course policies.",
                    ),
                    CourseItem(
                        title="Dosing & <Safety>",
                        kind="info",
                        text="Read the label.",
                    ),
                ],
            ),
        ],
    )


def make_files_dir(tmp_path):
    files_dir = tmp_path / "files"
    files_dir.mkdir()
    for name in ["lec1.pdf", "lec2.pdf", "talk.vtt"]:
        (files_dir / name).write_bytes(f"%PDF-1.4 fake {name}".encode())
    return files_dir


def test_render_structured_index_sections_items_and_transcripts():
    html = render_structured_index(
        make_structure(),
        "Emergency Care Basics",
        "MIT OpenCourseWare",
        "License: CC BY-NC-SA 4.0.",
    )

    assert "<h1>Emergency Care Basics</h1>" in html
    # Sections render in structure order.
    assert html.index("<h2>Lectures</h2>") < html.index("<h2>Extras</h2>")
    # PDF items link their staged file with the item title as anchor.
    assert '<a href="lec1.pdf">Lecture 1</a>' in html
    assert '<a href="lec2.pdf">Lecture 2</a>' in html
    # A PDF with a folded transcript gets the transcript suffix.
    assert (
        '<a href="lec1.pdf">Lecture 1</a> — '
        '<a href="transcripts/1.html">transcript</a>' in html
    )
    assert "Lecture 2</a> —" not in html
    # Standalone transcripts and info items link their generated pages.
    assert '<a href="transcripts/2.html">Standalone talk</a>' in html
    assert '<a href="pages/1.html">Syllabus</a>' in html
    assert '<a href="pages/2.html">Dosing &amp; &lt;Safety&gt;</a>' in html
    # The footer carries the Source line (flat-lane shape) and the
    # caller's attribution paragraph.
    assert "<footer>" in html
    assert "<p>Source: MIT OpenCourseWare</p>" in html
    assert "License: CC BY-NC-SA 4.0." in html
    # Offline rule: no absolute external links in generated pages.
    assert 'href="http' not in html
    assert 'src="http' not in html


def run_structured_build_with_fake_tool(monkeypatch, tmp_path, structure, files_dir):
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    monkeypatch.setattr("compendium.zim.DEFAULT_TOOLS_DIR", tmp_path / "no-tools")
    captured = {}

    def fake_run(cmd, check):
        captured["cmd"] = cmd
        content_dir = Path(cmd[-2])
        captured["files"] = {
            str(p.relative_to(content_dir)): p.read_bytes()
            for p in content_dir.rglob("*")
            if p.is_file()
        }

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    out_path = tmp_path / "ocw_emergency_care_en_2026-12.zim"
    result = build_structured_zim(
        structure,
        files_dir,
        "Emergency Care Basics",
        "en",
        out_path,
        creator="MIT OpenCourseWare",
        attribution="Source: MIT OpenCourseWare, CC BY-NC-SA.",
    )
    return result, captured, out_path


def test_build_structured_zim_stages_files_and_generated_pages(
    monkeypatch, tmp_path
):
    structure = make_structure()
    files_dir = make_files_dir(tmp_path)
    result, captured, out_path = run_structured_build_with_fake_tool(
        monkeypatch, tmp_path, structure, files_dir
    )

    assert result == out_path
    assert sorted(captured["files"]) == [
        "favicon.png",
        "index.html",
        "lec1.pdf",
        "lec2.pdf",
        "pages/1.html",
        "pages/2.html",
        "talk.vtt",
        "transcripts/1.html",
        "transcripts/2.html",
    ]
    index = captured["files"]["index.html"].decode()
    assert "<h2>Lectures</h2>" in index
    assert '<a href="transcripts/1.html">transcript</a>' in index
    # The footer keeps the flat lane's Source line alongside attribution.
    assert "<p>Source: MIT OpenCourseWare</p>" in index
    # Staged item files are byte-identical copies from files_dir.
    assert captured["files"]["lec1.pdf"] == (files_dir / "lec1.pdf").read_bytes()
    # Generated pages carry the item's text and stay on-device.
    folded = captured["files"]["transcripts/1.html"].decode()
    assert "Lecture 1" in folded
    assert "hello transcript" in folded
    standalone = captured["files"]["transcripts/2.html"].decode()
    assert "Standalone talk" in standalone
    assert "talk text" in standalone
    info = captured["files"]["pages/1.html"].decode()
    assert "Syllabus" in info
    assert "Course policies." in info
    for name, content in captured["files"].items():
        if name.endswith(".html"):
            text = content.decode()
            assert 'href="http' not in text, name
            assert 'src="http' not in text, name

    cmd = captured["cmd"]
    assert cmd[0] == "/usr/bin/zimwriterfs"
    assert cmd[cmd.index("--language") + 1] == "eng"
    assert cmd[cmd.index("--title") + 1] == "Emergency Care Basics"
    assert cmd[cmd.index("--welcome") + 1] == "index.html"
    assert cmd[cmd.index("--creator") + 1] == "MIT OpenCourseWare"
    assert cmd[-1] == str(out_path)


def test_build_structured_zim_missing_item_file_raises(monkeypatch, tmp_path):
    # A structure item whose file is absent from files_dir fails loudly,
    # naming the missing file, instead of shipping a ZIM with dead links.
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    files_dir = make_files_dir(tmp_path)
    (files_dir / "lec2.pdf").unlink()

    with pytest.raises(ZimToolError, match="lec2\\.pdf"):
        build_structured_zim(
            make_structure(),
            files_dir,
            "Emergency Care Basics",
            "en",
            tmp_path / "out.zim",
            creator="MIT OpenCourseWare",
            attribution="Source: MIT OpenCourseWare, CC BY-NC-SA.",
        )


# --- Content-quality Task 5: link-audit guard on generated pages ------------


def test_build_pdf_zim_title_injection_is_neutralized(monkeypatch, tmp_path):
    # F1: a title carrying an external link renders escaped — inert text,
    # not an anchor — so the audit has nothing to flag and the build
    # proceeds. (External links reaching the audit through real hrefs are
    # covered by the html-lane injection test below.)
    pdfs = make_pdfs(tmp_path, ["doc.pdf"])
    _, captured = run_build_with_fake_tool(
        monkeypatch,
        tmp_path,
        pdfs,
        'Doc <a href="https://evil.example">x</a>',
        "en",
        tmp_path / "doc.zim",
    )
    html = captured["index_html"]
    assert 'href="https://evil.example"' not in html
    assert "&lt;a href=&quot;https://evil.example&quot;&gt;" in html


def test_attribution_footer_link_is_not_flagged(monkeypatch, tmp_path):
    # CQ-R4: the license-mandated attribution link in the footer (the
    # Hesperian policy page by default) is a deliberate, reviewed exception;
    # the audit scans generated pages with the footer stripped.
    pdfs = make_pdfs(tmp_path, ["doc.pdf"])
    _, captured = run_build_with_fake_tool(
        monkeypatch, tmp_path, pdfs, "Doc", "en", tmp_path / "doc.zim"
    )
    assert "https://hesperian.org/open-copyright-policy/" in captured["index_html"]


def test_build_html_zim_audits_generated_index(tmp_path):
    # An absolute URL sneaking into the generated index's hrefs (here via a
    # page path) fails the build before any ZIM file is written.
    from compendium.audit import ExternalLinkError
    from compendium.medlineplus import HtmlPage

    pages = [
        HtmlPage(
            path="https://evil.example/a1c.html",
            title="A1C",
            html="<html><body><h1>A1C</h1></body></html>",
        )
    ]
    with pytest.raises(ExternalLinkError, match="index.html"):
        build_html_zim(
            name="bad_en_2026-12",
            title="Bad",
            lang="en",
            pages=pages,
            attribution="Attribution.",
            license_name="License",
            out_dir=tmp_path,
        )
    assert not (tmp_path / "bad_en_2026-12.zim").exists()


def test_build_structured_zim_audits_every_generated_page(monkeypatch, tmp_path):
    # index.html, every transcripts/<n>.html and every pages/<n>.html the
    # builder generates is audited before it is written into the ZIM.
    audited = []
    monkeypatch.setattr(
        "compendium.zim.assert_no_external_links",
        lambda html, context: audited.append(context),
    )
    run_structured_build_with_fake_tool(
        monkeypatch, tmp_path, make_structure(), make_files_dir(tmp_path)
    )
    assert sorted(audited) == sorted(
        f"Emergency Care Basics — {page}"
        for page in [
            "index.html",
            "transcripts/1.html",
            "transcripts/2.html",
            "pages/1.html",
            "pages/2.html",
        ]
    )


# --- Final-review F1: escaped titles + trailing-footer-only exemption -------


def test_injected_footer_cannot_exempt_external_links():
    # Only the TRAILING footer (the one the renderers append before
    # </body></html>) is exempt from the audit. A <footer> injected earlier
    # in the page must not strip the audit's view of anything after it.
    from compendium.audit import ExternalLinkError
    from compendium.zim import _audit_generated_page

    html = (
        "<html><body>"
        '<footer><a href="https://evil.example/steal">s</a></footer>'
        "<p>content</p>"
        "<footer>\n    <p>Source: X</p>\n  </footer>\n</body>\n</html>\n"
    )
    with pytest.raises(ExternalLinkError, match="evil\\.example"):
        _audit_generated_page(html, "T", "index.html")


def test_trailing_attribution_footer_still_exempt():
    # The legitimate trailing attribution footer keeps its CQ-R4 exemption.
    from compendium.zim import _audit_generated_page

    html = (
        "<html><body><p>content</p>"
        '<footer>\n    <p><a href="https://hesperian.org/policy/">policy</a></p>'
        "\n  </footer>\n</body>\n</html>\n"
    )
    _audit_generated_page(html, "T", "index.html")  # no raise


def test_build_pdf_zim_escapes_title(monkeypatch, tmp_path):
    # Titles are config/upstream strings; they must render escaped in the
    # legacy flat renderer (render_structured_index already escapes).
    pdfs = make_pdfs(tmp_path, ["doc.pdf"])
    _, captured = run_build_with_fake_tool(
        monkeypatch,
        tmp_path,
        pdfs,
        "Doc <script>alert(1)</script>",
        "en",
        tmp_path / "doc.zim",
    )
    html = captured["index_html"]
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_build_html_zim_escapes_titles(tmp_path):
    # Both the ZIM title and upstream-controlled page titles (MedlinePlus /
    # CDC lanes) render escaped in the generated pages index.
    from libzim.reader import Archive

    from compendium.medlineplus import HtmlPage

    pages = [
        HtmlPage(
            path="a.html",
            title="A <script>alert(1)</script>",
            html="<html><body><p>x</p></body></html>",
        )
    ]
    out = build_html_zim(
        name="t_en_2026-12",
        title="T <b>bold</b>",
        lang="en",
        pages=pages,
        attribution="Attribution.",
        license_name="License",
        out_dir=tmp_path,
    )
    index = bytes(
        Archive(out).get_entry_by_path("index.html").get_item().content
    ).decode()
    assert "<script>" not in index
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in index
    assert "T &lt;b&gt;bold&lt;/b&gt;" in index


def test_build_html_zim_footer_injection_cannot_exempt_external_path(tmp_path):
    # The end-to-end bypass from the review: an upstream page title carrying
    # a <footer> tag must not exempt external links that follow it in the
    # generated index — the audit still fails the build. The injected title
    # sorts first so the greedy pre-fix strip would have swallowed the
    # external href of the second entry.
    from compendium.audit import ExternalLinkError
    from compendium.medlineplus import HtmlPage

    pages = [
        HtmlPage(
            path="safe.html",
            title="<footer></footer>",
            html="<html><body><p>x</p></body></html>",
        ),
        HtmlPage(
            path="https://evil.example/x.html",
            title="zzz external",
            html="<html><body><p>y</p></body></html>",
        ),
    ]
    with pytest.raises(ExternalLinkError, match="index.html"):
        build_html_zim(
            name="bad_en_2026-12",
            title="Bad",
            lang="en",
            pages=pages,
            attribution="Attribution.",
            license_name="License",
            out_dir=tmp_path,
        )
    assert not (tmp_path / "bad_en_2026-12.zim").exists()
