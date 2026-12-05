from pathlib import Path

import httpx
import pytest

from compendium.hesperian import HESPERIAN_TITLES, fetch_hesperian
from compendium.zim import ZimToolError, build_pdf_zim


def make_pdfs(tmp_path, names):
    paths = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(f"%PDF-1.4 fake {name}".encode())
        paths.append(path)
    return paths


def test_missing_zimwriterfs_raises_with_instructions(monkeypatch, tmp_path):
    monkeypatch.setattr("compendium.zim.shutil.which", lambda name: None)
    pdfs = make_pdfs(tmp_path, ["en_wtnd_2025_01.pdf"])
    out_path = tmp_path / "out" / "hesperian_en.zim"

    with pytest.raises(ZimToolError) as excinfo:
        build_pdf_zim(pdfs, "Where There Is No Doctor", "en", out_path)

    message = str(excinfo.value)
    assert "zimwriterfs" in message
    assert "https://download.openzim.org/release/zimwriterfs/" in message
    # The failure happens before any work: no staging, no output directory.
    assert not out_path.parent.exists()


def run_build_with_fake_tool(monkeypatch, tmp_path, pdfs, title, lang, out_path):
    monkeypatch.setattr(
        "compendium.zim.shutil.which", lambda name: "/usr/bin/zimwriterfs"
    )
    captured = {}

    def fake_run(cmd, check):
        captured["cmd"] = cmd
        content_dir = Path(cmd[-2])
        captured["index_html"] = (content_dir / "index.html").read_text()
        captured["staged"] = sorted(p.name for p in content_dir.iterdir())

    monkeypatch.setattr("compendium.zim.subprocess.run", fake_run)
    result = build_pdf_zim(pdfs, title, lang, out_path)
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
    assert "hesperian-free-distribution" in html
    assert "https://hesperian.org/free-downloads/" in html
    # Every PDF is staged next to the index page inside the ZIM.
    assert captured["staged"] == sorted(["index.html"] + [p.name for p in pdfs])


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


def test_fetch_hesperian_downloads_every_title_pdf(tmp_path):
    paths = fetch_hesperian(
        tmp_path, transport=httpx.MockTransport(hesperian_transport)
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
