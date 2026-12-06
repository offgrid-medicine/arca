"""Khan Academy channel extract lane tests (wave 3, Task 3, ruling W3-R4).

The channel sqlite fixtures are tiny synthetic databases built in-test by
:func:`build_channel_db` (3 topics, 5 content nodes mirroring the real
``content_contentnode`` / ``content_file`` schema verified against the
live channel v5 database), plus one real recorded storage file: the
English WebVTT subtitle ``8222b9b9654b120c0d6a55feb13c494d.vtt`` fetched
from ``studio.learningequality.org`` on 2026-12-06 (its md5 IS its
Kolibri checksum). All "downloads" go through ``httpx.MockTransport`` —
no test touches the network.
"""

import hashlib
import sqlite3
from pathlib import Path

import httpx
import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "khan"

BASE_URL = "https://studio.test/content/storage"

FETCH_DATE = "2026-12-06"

NOTICE = "All Khan Academy content is available for free at www.khanacademy.org"

PLACEHOLDER = (
    "Video stored on this appliance — playback arrives with the media-serving update."
)

# Download payloads; a file's Kolibri checksum IS the md5 of its bytes,
# so fixture checksums are computed from these payloads.
MP4_A = b"\x00\x00\x00\x18ftypmp42 red blood cells lecture"
MP4_B = b"\x00\x00\x00\x18ftypmp42 white blood cells lecture"
MP4_C = b"\x00\x00\x00\x18ftypmp42 counting lecture"
MP4_D = b"\x00\x00\x00\x18ftypmp42 partner lecture"
THUMB_A = b"\x89PNG\r\n\x1a\n thumbnail"
PERSEUS_E = b'{"question": "practice"}'
VTT_ES = b"WEBVTT\n\n00:00.000 --> 00:01.000\nContemos de diez en diez\n"

VTT_EN = (FIXTURES / "8222b9b9654b120c0d6a55feb13c494d.vtt").read_bytes()
VTT_EN_CHECKSUM = "8222b9b9654b120c0d6a55feb13c494d"
assert hashlib.md5(VTT_EN).hexdigest() == VTT_EN_CHECKSUM


def md5hex(payload: bytes) -> str:
    return hashlib.md5(payload).hexdigest()


def build_channel_db(path: Path) -> Path:
    """Build a tiny synthetic Kolibri channel database.

    Tree (MPTT values mirror the real schema; ``load_channel`` walks
    ``parent_id``):

    - root (topic, level 0) "Khan Academy (Test)"
      - "Science & Engineering" (topic)
        - "Biology" (topic)
          - vid-a "Red blood cells" (video, CC BY-NC-SA) — mp4 + en/es vtt
            + thumbnail, with a DUPLICATE content_file row for the mp4
          - vid-b "White blood cells" (video, CC BY-NC-SA) — mp4
          - vid-d "Partner video" (video, CC BY-NC-ND) — mp4
      - "Math" (topic)
        - vid-c "Counting with small numbers" (video, CC BY-NC-SA) — mp4
        - ex-a "Practice exercise" (exercise, Special Permissions) — perseus
    """
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE content_contentnode (
            id char(32) NOT NULL PRIMARY KEY,
            license_name varchar(50),
            title varchar(200) NOT NULL,
            description text,
            kind varchar(200) NOT NULL,
            parent_id char(32),
            tree_id integer NOT NULL,
            lft integer NOT NULL,
            rght integer NOT NULL,
            level integer NOT NULL
        );
        CREATE TABLE content_file (
            id char(32) NOT NULL PRIMARY KEY,
            checksum varchar(400) NOT NULL,
            extension varchar(40) NOT NULL,
            file_size integer,
            preset varchar(150) NOT NULL,
            contentnode_id char(32) NOT NULL,
            lang_id varchar(14)
        );
        """
    )
    nodes = [
        # id, license, title, description, kind, parent, lft, rght, level
        ("root", "", "Khan Academy (Test)", None, "topic", None, 1, 18, 0),
        ("sci", "", "Science & Engineering", None, "topic", "root", 2, 11, 1),
        ("bio", "", "Biology", None, "topic", "sci", 3, 10, 2),
        (
            "vid-a",
            "CC BY-NC-SA",
            "Red blood cells",
            (
                "Learn about [red blood cells]"
                "(https://www.khanacademy.org/science/biology)"
                " and how they carry oxygen.\n\nA second paragraph."
            ),
            "video",
            "bio",
            4,
            5,
            3,
        ),
        (
            "vid-b",
            "CC BY-NC-SA",
            "White blood cells",
            "Immune defenders.",
            "video",
            "bio",
            6,
            7,
            3,
        ),
        (
            "vid-d",
            "CC BY-NC-ND",
            "Partner video",
            "No-derivatives partner content.",
            "video",
            "bio",
            8,
            9,
            3,
        ),
        ("math", "", "Math", None, "topic", "root", 12, 17, 1),
        (
            "vid-c",
            "CC BY-NC-SA",
            "Counting with small numbers",
            "Counting basics.",
            "video",
            "math",
            13,
            14,
            3,
        ),
        (
            "ex-a",
            "Special Permissions",
            "Practice exercise",
            "College Board practice.",
            "exercise",
            "math",
            15,
            16,
            3,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_contentnode (id, license_name, title, description,"
        " kind, parent_id, tree_id, lft, rght, level)"
        " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        nodes,
    )
    files = [
        # id, checksum, extension, size, preset, node, lang
        ("f1", md5hex(MP4_A), "mp4", len(MP4_A), "low_res_video", "vid-a", None),
        # Duplicate row for the same file (real channels have these).
        ("f2", md5hex(MP4_A), "mp4", len(MP4_A), "low_res_video", "vid-a", None),
        ("f3", VTT_EN_CHECKSUM, "vtt", len(VTT_EN), "video_subtitle", "vid-a", "en"),
        ("f4", md5hex(VTT_ES), "vtt", len(VTT_ES), "video_subtitle", "vid-a", "es"),
        ("f5", md5hex(THUMB_A), "png", len(THUMB_A), "video_thumbnail", "vid-a", None),
        ("f6", md5hex(MP4_B), "mp4", len(MP4_B), "low_res_video", "vid-b", None),
        ("f7", md5hex(MP4_D), "mp4", len(MP4_D), "low_res_video", "vid-d", None),
        ("f8", md5hex(MP4_C), "mp4", len(MP4_C), "low_res_video", "vid-c", None),
        (
            "f9",
            md5hex(PERSEUS_E),
            "perseus",
            len(PERSEUS_E),
            "exercise",
            "ex-a",
            None,
        ),
    ]
    conn.executemany(
        "INSERT INTO content_file (id, checksum, extension, file_size, preset,"
        " contentnode_id, lang_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        files,
    )
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def channel_db(tmp_path):
    return build_channel_db(tmp_path / "channel.sqlite3")


@pytest.fixture
def nodes(channel_db):
    from compendium.khan import load_channel

    return load_channel(channel_db)


def by_id(nodes, node_id):
    return next(node for node in nodes if node.node_id == node_id)


def make_transport(payloads, missing=()):
    """Mock the Studio storage endpoint: /content/storage/<c1>/<c2>/<file>."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        name = request.url.path.rsplit("/", 1)[-1]
        if name in missing:
            return httpx.Response(404)
        if name in payloads:
            return httpx.Response(200, content=payloads[name])
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    transport.requests = requests
    return transport


def default_payloads():
    return {
        f"{md5hex(MP4_A)}.mp4": MP4_A,
        f"{md5hex(MP4_B)}.mp4": MP4_B,
        f"{md5hex(MP4_C)}.mp4": MP4_C,
        f"{md5hex(MP4_D)}.mp4": MP4_D,
        f"{md5hex(THUMB_A)}.png": THUMB_A,
        f"{md5hex(PERSEUS_E)}.perseus": PERSEUS_E,
        f"{md5hex(VTT_ES)}.vtt": VTT_ES,
        f"{VTT_EN_CHECKSUM}.vtt": VTT_EN,
    }


def exploding_transport(request):
    raise AssertionError(f"unexpected network hit: {request.url}")


# --- load_channel -------------------------------------------------------------


def test_load_channel_reads_nodes_files_licenses(channel_db):
    from compendium.khan import load_channel

    nodes = load_channel(channel_db)

    # Topic nodes are containers, not content: only the 5 video/exercise
    # nodes load, in tree order.
    assert [node.node_id for node in nodes] == [
        "vid-a",
        "vid-b",
        "vid-d",
        "vid-c",
        "ex-a",
    ]
    vid_a = by_id(nodes, "vid-a")
    assert vid_a.title == "Red blood cells"
    assert vid_a.kind == "video"
    assert vid_a.license_name == "CC BY-NC-SA"
    # topic_path joins the topic titles from the top-level topic down to
    # the node's parent (the level-0 channel root is not a topic).
    assert vid_a.topic_path == "Science & Engineering/Biology"
    assert by_id(nodes, "vid-c").topic_path == "Math"
    assert by_id(nodes, "ex-a").license_name == "Special Permissions"

    # Files attach to their node, deduplicated by checksum (the fixture
    # has a duplicate content_file row for vid-a's mp4).
    checksums = [f.checksum for f in vid_a.files]
    assert len(checksums) == len(set(checksums))
    mp4 = next(f for f in vid_a.files if f.extension == "mp4")
    assert mp4.checksum == md5hex(MP4_A)
    assert mp4.size == len(MP4_A)
    # Kolibri storage layout: single-char directories from the checksum.
    assert (
        mp4.storage_relpath == f"{mp4.checksum[0]}/{mp4.checksum[1]}/{mp4.checksum}.mp4"
    )
    subtitle = next(f for f in vid_a.files if f.extension == "vtt" and f.lang == "en")
    assert subtitle.checksum == VTT_EN_CHECKSUM


def test_load_channel_missing_db_fails_loudly(tmp_path):
    from compendium.khan import KhanError, load_channel

    with pytest.raises(KhanError, match="channel"):
        load_channel(tmp_path / "absent.sqlite3")


def build_db_with_file(path: Path, checksum: str, extension: str) -> Path:
    """Minimal channel db: root topic, one CC video, one file row."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE content_contentnode (
            id char(32) NOT NULL PRIMARY KEY,
            license_name varchar(50),
            title varchar(200) NOT NULL,
            description text,
            kind varchar(200) NOT NULL,
            parent_id char(32),
            tree_id integer NOT NULL,
            lft integer NOT NULL,
            rght integer NOT NULL,
            level integer NOT NULL
        );
        CREATE TABLE content_file (
            id char(32) NOT NULL PRIMARY KEY,
            checksum varchar(400) NOT NULL,
            extension varchar(40) NOT NULL,
            file_size integer,
            preset varchar(150) NOT NULL,
            contentnode_id char(32) NOT NULL,
            lang_id varchar(14)
        );
        """
    )
    conn.execute(
        "INSERT INTO content_contentnode VALUES"
        " ('root', '', 'Root', NULL, 'topic', NULL, 1, 1, 4, 0)"
    )
    conn.execute(
        "INSERT INTO content_contentnode VALUES"
        " ('vid-x', 'CC BY-NC-SA', 'Victim video', '', 'video', 'root', 1, 2, 3, 1)"
    )
    conn.execute(
        "INSERT INTO content_file VALUES"
        f" ('f1', '{checksum}', '{extension}', 10, 'video_subtitle', 'vid-x', 'en')"
    )
    conn.commit()
    conn.close()
    return path


def test_load_channel_rejects_traversal_checksum(tmp_path):
    # Checksums/extensions are db-controlled strings that flow into
    # filesystem paths on BOTH the download and the render read path;
    # validation happens once, at load time, naming the offending node.
    from compendium.khan import KhanError, load_channel

    db = build_db_with_file(tmp_path / "c.sqlite3", "../../etc/passwd", "vtt")
    with pytest.raises(KhanError, match="vid-x"):
        load_channel(db)


def test_load_channel_rejects_short_checksum(tmp_path):
    from compendium.khan import KhanError, load_channel

    for bad in ("abc", ""):
        db = build_db_with_file(tmp_path / f"c{len(bad)}.sqlite3", bad, "vtt")
        with pytest.raises(KhanError, match="vid-x"):
            load_channel(db)  # KhanError, never a bare IndexError


def test_load_channel_rejects_bad_extension(tmp_path):
    from compendium.khan import KhanError, load_channel

    db = build_db_with_file(tmp_path / "c.sqlite3", "a" * 32, "ssh/id_rsa")
    with pytest.raises(KhanError, match="vid-x"):
        load_channel(db)


# --- select_topics ------------------------------------------------------------


def test_select_topics_subtree_match(nodes):
    from compendium.khan import select_topics

    # A top-level topic selects its whole subtree, case-insensitively.
    selected = select_topics(nodes, ["science & engineering"])
    assert [node.node_id for node in selected] == ["vid-a", "vid-b", "vid-d"]
    assert [
        node.node_id for node in select_topics(nodes, ["SCIENCE & ENGINEERING"])
    ] == [
        "vid-a",
        "vid-b",
        "vid-d",
    ]
    # A deeper path selects that subtree only.
    selected = select_topics(nodes, ["science & engineering/biology"])
    assert [node.node_id for node in selected] == ["vid-a", "vid-b", "vid-d"]
    assert [node.node_id for node in select_topics(nodes, ["math"])] == [
        "vid-c",
        "ex-a",
    ]
    # Prefix matches stop at segment boundaries: "science" is not the
    # topic "Science & Engineering".
    assert select_topics(nodes, ["science"]) == []
    # Multiple selectors union; an empty selector list selects everything.
    selected = select_topics(nodes, ["math", "science & engineering/biology"])
    assert [node.node_id for node in selected] == [
        "vid-a",
        "vid-b",
        "vid-d",
        "vid-c",
        "ex-a",
    ]
    assert select_topics(nodes, []) == list(nodes)


# --- filter_redistributable ----------------------------------------------------


def test_filter_redistributable_drops_partner_content(nodes, caplog):
    from compendium.khan import filter_redistributable

    with caplog.at_level("INFO", logger="compendium.khan"):
        kept, dropped_count = filter_redistributable(nodes)

    assert [node.node_id for node in kept] == ["vid-a", "vid-b", "vid-c"]
    assert dropped_count == 2
    # The partner (CC BY-NC-ND) video and the Special Permissions exercise
    # are NEVER returned, and the drop is logged.
    assert "vid-d" not in {node.node_id for node in kept}
    assert "ex-a" not in {node.node_id for node in kept}
    assert "2" in caplog.text


# --- render_lessons ------------------------------------------------------------


def render_default(nodes, **kwargs):
    from compendium.khan import filter_redistributable, render_lessons

    kept, _ = filter_redistributable(nodes)
    return render_lessons(kept, fetch_date=FETCH_DATE, **kwargs)


def test_render_lessons_video_placeholder_not_link(nodes):
    pages = render_default(nodes)
    page = next(p for p in pages if p.path == "lessons/vid-a.html")

    assert PLACEHOLDER in page.html
    # Offline rule: no <video> tag, no hyperlinks of any kind — the video
    # reference is a static placeholder block.
    assert "<video" not in page.html
    assert "href" not in page.html
    assert "<a " not in page.html
    assert "http" not in page.html
    # The description's markdown link is unwrapped to its anchor text.
    assert "red blood cells" in page.html
    assert "khanacademy.org/science" not in page.html
    assert "A second paragraph." in page.html


def test_render_lessons_mandatory_notice_verbatim(nodes):
    pages = render_default(nodes)

    assert pages
    for page in pages:
        assert page.path.startswith("lessons/")
        assert page.path.endswith(".html")
        # The mandatory notice ships verbatim, as plain text (never a
        # hyperlink), with the license and fetch date.
        assert NOTICE in page.html
        assert "CC BY-NC-SA 4.0" in page.html
        assert FETCH_DATE in page.html
        notice_at = page.html.index(NOTICE)
        assert "<a" not in page.html[notice_at - 200 : notice_at]


def test_render_lessons_includes_staged_transcript(nodes, tmp_path):
    from compendium.khan import filter_redistributable, render_lessons

    media_dir = tmp_path / "media"
    staged = (
        media_dir / "khan" / "science-engineering-biology" / f"{VTT_EN_CHECKSUM}.vtt"
    )
    staged.parent.mkdir(parents=True)
    staged.write_bytes(VTT_EN)

    kept, _ = filter_redistributable(nodes)
    pages = render_lessons(kept, fetch_date=FETCH_DATE, media_dir=media_dir)
    page = next(p for p in pages if p.path == "lessons/vid-a.html")

    # The WebVTT is parsed to plain text: cue text stays, the header and
    # timestamps go.
    assert "count by tens" in page.html
    assert "WEBVTT" not in page.html
    assert "-->" not in page.html
    # Pages without a staged subtitle render fine with no transcript.
    other = next(p for p in pages if p.path == "lessons/vid-b.html")
    assert "count by tens" not in other.html
    assert NOTICE in other.html


def test_render_lessons_without_media_dir_renders_no_transcript(nodes):
    pages = render_default(nodes)
    page = next(p for p in pages if p.path == "lessons/vid-a.html")
    assert "Transcript" not in page.html
    assert PLACEHOLDER in page.html


# --- download_files -------------------------------------------------------------


def test_download_files_stages_verified_files(nodes, tmp_path):
    from compendium.khan import download_files, filter_redistributable

    kept, _ = filter_redistributable(nodes)
    transport = make_transport(default_payloads())
    staged = download_files(kept, BASE_URL, tmp_path / "media", transport=transport)

    mp4_a = md5hex(MP4_A)
    expected = (
        tmp_path / "media" / "khan" / "science-engineering-biology" / f"{mp4_a}.mp4"
    )
    assert expected in staged
    assert expected.read_bytes() == MP4_A
    # Staged under the node's topic slug; subtitle lands beside the video.
    subtitle = (
        tmp_path
        / "media"
        / "khan"
        / "science-engineering-biology"
        / f"{VTT_EN_CHECKSUM}.vtt"
    )
    assert subtitle in staged
    assert subtitle.read_bytes() == VTT_EN
    # Deduped by checksum: vid-a's duplicate mp4 row downloads once.
    assert (
        transport.requests.count(f"/content/storage/{mp4_a[0]}/{mp4_a[1]}/{mp4_a}.mp4")
        == 1
    )
    # No .part files are left behind.
    assert not list((tmp_path / "media").rglob("*.part"))


def test_download_files_verifies_checksum(nodes, tmp_path):
    from compendium.khan import KhanError, download_files, filter_redistributable

    kept, _ = filter_redistributable(nodes)
    payloads = default_payloads()
    corrupt = f"{md5hex(MP4_B)}.mp4"
    payloads[corrupt] = b"corrupted in transit"

    with pytest.raises(KhanError) as excinfo:
        download_files(
            kept, BASE_URL, tmp_path / "media", transport=make_transport(payloads)
        )

    # The error names the file whose digest did not match.
    assert corrupt in str(excinfo.value)
    # The corrupt payload is not staged, not even as a .part leftover.
    assert not list((tmp_path / "media").rglob(f"*{corrupt}*"))


def test_download_files_cache_reuse(nodes, tmp_path):
    from compendium.khan import download_files, filter_redistributable

    kept, _ = filter_redistributable(nodes)
    first = download_files(
        kept, BASE_URL, tmp_path / "media", transport=make_transport(default_payloads())
    )
    # Re-run: staged files verify against their checksums and nothing is
    # fetched again.
    second = download_files(
        kept,
        BASE_URL,
        tmp_path / "media",
        transport=httpx.MockTransport(exploding_transport),
    )
    assert second == first
    assert all(path.is_file() for path in second)


def test_download_files_tolerates_stale_checksum_404(nodes, tmp_path, caplog):
    from compendium.khan import download_files, filter_redistributable

    kept, _ = filter_redistributable(nodes)
    # ~1/30 of real storage probes 404 on stale checksums: log and skip,
    # never abort the run.
    missing = {f"{md5hex(MP4_B)}.mp4"}
    with caplog.at_level("WARNING", logger="compendium.khan"):
        staged = download_files(
            kept,
            BASE_URL,
            tmp_path / "media",
            transport=make_transport(default_payloads(), missing=missing),
        )

    assert not [path for path in staged if md5hex(MP4_B) in path.name]
    assert (
        tmp_path
        / "media"
        / "khan"
        / "science-engineering-biology"
        / f"{md5hex(MP4_A)}.mp4"
    ).is_file()
    assert md5hex(MP4_B) in caplog.text
