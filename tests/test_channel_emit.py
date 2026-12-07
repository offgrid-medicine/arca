"""Filtered-channel emitter tests (university pack, Task 2 — ruling W3-R4).

The channel sqlite fixtures are tiny synthetic databases built in-test by
:func:`build_channel_db`, mirroring the real ``content_contentnode`` /
``content_file`` schema verified against the live channel databases (topics
carry NULL/'' licenses; redistributable content carries exactly
``CC BY-NC-SA``; exercises carry College Board ``Special Permissions``).
The emitter copies the sqlite and DELETEs — it never CREATEs tables — so
the fixtures create only the two tables the emitter touches. No test
touches the network.
"""

import hashlib
import re
import sqlite3
from pathlib import Path

import pytest

# Fixture payloads; a file's Kolibri checksum IS the md5 of its bytes.
MP4_ADD = b"\x00\x00\x00\x18ftypmp42 adding video"
MP4_ND = b"\x00\x00\x00\x18ftypmp42 no-derivatives video"
MP4_ALG = b"\x00\x00\x00\x18ftypmp42 algebra video"
MP4_BIO = b"\x00\x00\x00\x18ftypmp42 biology video"
PERSEUS = b'{"question": "practice"}'


def md5hex(payload: bytes) -> str:
    return hashlib.md5(payload).hexdigest()


def build_channel_db(path: Path) -> Path:
    """Build a tiny synthetic Kolibri channel database.

    Tree (valid MPTT; the emitter rebuilds lft/rght after pruning):

    - root (topic, license NULL) "Khan Academy (Test)"
      - "Math" (topic, license '')
        - "Arithmetic" (topic, license NULL)
          - vid-add "Adding" (video, CC BY-NC-SA) — mp4 (+ duplicate row)
          - ex-add "Practice" (exercise, Special Permissions) — perseus
          - vid-nd "Partner video" (video, CC BY-NC-ND) — mp4
        - "Algebra" (topic)
          - vid-alg "Intro to algebra" (video, CC BY-NC-SA) — mp4
      - "Science" (topic)
        - vid-bio "Cells" (video, CC BY-NC-SA) — mp4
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
        # id, license, title, kind, parent, lft, rght, level
        ("root", None, "Khan Academy (Test)", "topic", None, 1, 20, 0),
        ("math", "", "Math", "topic", "root", 2, 15, 1),
        ("arith", None, "Arithmetic", "topic", "math", 3, 10, 2),
        ("vid-add", "CC BY-NC-SA", "Adding", "video", "arith", 4, 5, 3),
        ("ex-add", "Special Permissions", "Practice", "exercise", "arith", 6, 7, 3),
        ("vid-nd", "CC BY-NC-ND", "Partner video", "video", "arith", 8, 9, 3),
        ("algebra", "", "Algebra", "topic", "math", 11, 14, 2),
        ("vid-alg", "CC BY-NC-SA", "Intro to algebra", "video", "algebra", 12, 13, 3),
        ("science", "", "Science", "topic", "root", 16, 19, 1),
        ("vid-bio", "CC BY-NC-SA", "Cells", "video", "science", 17, 18, 2),
    ]
    conn.executemany(
        "INSERT INTO content_contentnode (id, license_name, title, description,"
        " kind, parent_id, tree_id, lft, rght, level)"
        " VALUES (?, ?, ?, NULL, ?, ?, 1, ?, ?, ?)",
        nodes,
    )
    files = [
        # id, checksum, extension, size, preset, node, lang
        ("fa", md5hex(MP4_ADD), "mp4", len(MP4_ADD), "low_res_video", "vid-add", None),
        # Duplicate row for the same file (real channels have these).
        ("fa2", md5hex(MP4_ADD), "mp4", len(MP4_ADD), "low_res_video", "vid-add", None),
        ("fb", md5hex(PERSEUS), "perseus", len(PERSEUS), "exercise", "ex-add", None),
        ("fc", md5hex(MP4_ND), "mp4", len(MP4_ND), "low_res_video", "vid-nd", None),
        ("fd", md5hex(MP4_ALG), "mp4", len(MP4_ALG), "low_res_video", "vid-alg", None),
        ("fe", md5hex(MP4_BIO), "mp4", len(MP4_BIO), "low_res_video", "vid-bio", None),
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


def table_rows(db: Path, sql: str):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def node_ids(db: Path) -> set[str]:
    return {row[0] for row in table_rows(db, "SELECT id FROM content_contentnode")}


def mptt(db: Path) -> dict[str, tuple[int, int]]:
    return {
        row[0]: (row[1], row[2])
        for row in table_rows(db, "SELECT id, lft, rght FROM content_contentnode")
    }


# --- emit_filtered_channel ------------------------------------------------------


def test_emit_happy_path(channel_db, tmp_path):
    from compendium.channel_emit import emit_filtered_channel, verify_channel_integrity

    dest = tmp_path / "out" / "filtered.sqlite3"
    dest.parent.mkdir()
    report = emit_filtered_channel(channel_db, ["Math/Arithmetic"], dest)

    # Kept: the selected subtree's CC-BY-NC-SA video and every topic on the
    # path from the root down to it (topics carry NULL/'' licenses and are
    # kept regardless). Dropped: the Special-Permissions exercise, the
    # CC-BY-NC-ND video, and the whole out-of-selection subtree.
    assert node_ids(dest) == {"root", "math", "arith", "vid-add"}
    assert report.kept_nodes == 4
    assert report.dropped_nodes == 6
    # The source database is never modified.
    assert len(node_ids(channel_db)) == 10

    # needed_checksums: exactly the checksums still referenced, sorted and
    # deduplicated (the fixture carries a duplicate content_file row).
    assert report.needed_checksums == [md5hex(MP4_ADD)]
    file_nodes = table_rows(dest, "SELECT DISTINCT contentnode_id FROM content_file")
    assert [row[0] for row in file_nodes] == ["vid-add"]

    # MPTT rebuilt: a single gap-free DFS numbering, children in old-lft
    # order (deterministic — ruling UP-R2).
    assert mptt(dest) == {
        "root": (1, 8),
        "math": (2, 7),
        "arith": (3, 6),
        "vid-add": (4, 5),
    }
    verify_channel_integrity(dest)


def test_emit_selector_matching_nothing_fails_loudly(channel_db, tmp_path):
    from compendium.channel_emit import ChannelEmitError, emit_filtered_channel

    for selector in ("Math/Geometry", "Nonsense", "math/arith"):
        with pytest.raises(ChannelEmitError, match=re.escape(selector)):
            emit_filtered_channel(channel_db, [selector], tmp_path / "out.sqlite3")
        # A failed emit never leaves a partial database behind to ship.
        assert not (tmp_path / "out.sqlite3").exists()


def test_emit_drops_cc_by_nc_nd(channel_db, tmp_path):
    from compendium.channel_emit import emit_filtered_channel

    dest = tmp_path / "filtered.sqlite3"
    emit_filtered_channel(channel_db, ["Math/Arithmetic"], dest)

    # The CC BY-NC-ND video inside the selected subtree is dropped, and so
    # is its content_file row — only CC BY-NC-SA content ever ships.
    assert "vid-nd" not in node_ids(dest)
    assert md5hex(MP4_ND) not in {
        row[0] for row in table_rows(dest, "SELECT checksum FROM content_file")
    }


def test_emit_empty_selector_list_keeps_all_redistributable(channel_db, tmp_path):
    from compendium.channel_emit import emit_filtered_channel

    dest = tmp_path / "filtered.sqlite3"
    report = emit_filtered_channel(channel_db, [], dest)

    # Empty selection = whole channel (mirrors khan.select_topics): every
    # topic stays, non-CC-BY-NC-SA content still never ships.
    assert node_ids(dest) == {
        "root",
        "math",
        "arith",
        "vid-add",
        "algebra",
        "vid-alg",
        "science",
        "vid-bio",
    }
    assert report.dropped_nodes == 2
    assert report.needed_checksums == sorted(
        [md5hex(MP4_ADD), md5hex(MP4_ALG), md5hex(MP4_BIO)]
    )


def test_emit_deletes_dangling_file_rows(channel_db, tmp_path):
    from compendium.channel_emit import emit_filtered_channel

    conn = sqlite3.connect(channel_db)
    conn.execute(
        "INSERT INTO content_file VALUES"
        " ('ghost-file', ?, 'mp4', 10, 'low_res_video', 'ghost-node', NULL)",
        (md5hex(b"ghost"),),
    )
    conn.commit()
    conn.close()

    dest = tmp_path / "filtered.sqlite3"
    report = emit_filtered_channel(channel_db, ["Math/Arithmetic"], dest)

    assert "ghost-node" not in {
        row[0] for row in table_rows(dest, "SELECT contentnode_id FROM content_file")
    }
    assert md5hex(b"ghost") not in report.needed_checksums


def test_emit_missing_source_fails(tmp_path):
    from compendium.channel_emit import ChannelEmitError, emit_filtered_channel

    with pytest.raises(ChannelEmitError, match="not found"):
        emit_filtered_channel(tmp_path / "absent.sqlite3", ["Math"], tmp_path / "o")


# --- verify_channel_integrity ----------------------------------------------------


@pytest.fixture
def filtered_db(channel_db, tmp_path):
    """An emitted whole-channel db (valid MPTT, CC-BY-NC-SA content only)."""
    from compendium.channel_emit import emit_filtered_channel

    dest = tmp_path / "filtered.sqlite3"
    emit_filtered_channel(channel_db, [], dest)
    return dest


def test_verify_catches_dangling_file_row(filtered_db):
    from compendium.channel_emit import ChannelEmitError, verify_channel_integrity

    conn = sqlite3.connect(filtered_db)
    conn.execute(
        "INSERT INTO content_file VALUES"
        " ('dangling', ?, 'mp4', 10, 'low_res_video', 'no-such-node', NULL)",
        (md5hex(b"dangling"),),
    )
    conn.commit()
    conn.close()

    with pytest.raises(ChannelEmitError, match="no-such-node"):
        verify_channel_integrity(filtered_db)


def test_verify_catches_swapped_lft(filtered_db):
    from compendium.channel_emit import ChannelEmitError, verify_channel_integrity

    # Swap the lft of two siblings (arith <-> algebra) without touching
    # rght: the stored numbering no longer matches a DFS recomputation.
    conn = sqlite3.connect(filtered_db)
    conn.execute("UPDATE content_contentnode SET lft = 7 WHERE id = 'arith'")
    conn.execute("UPDATE content_contentnode SET lft = 3 WHERE id = 'algebra'")
    conn.commit()
    conn.close()

    with pytest.raises(ChannelEmitError, match="lft"):
        verify_channel_integrity(filtered_db)


def test_verify_catches_unlicensed_content(filtered_db):
    from compendium.channel_emit import ChannelEmitError, verify_channel_integrity

    conn = sqlite3.connect(filtered_db)
    conn.execute(
        "UPDATE content_contentnode SET license_name = 'Special Permissions'"
        " WHERE id = 'vid-add'"
    )
    conn.commit()
    conn.close()

    with pytest.raises(ChannelEmitError, match="vid-add"):
        verify_channel_integrity(filtered_db)


def test_verify_accepts_emitted_db(filtered_db):
    from compendium.channel_emit import verify_channel_integrity

    verify_channel_integrity(filtered_db)  # must not raise


# --- storage_relpath promotion ----------------------------------------------------


def test_storage_relpath_is_public():
    from compendium import khan

    checksum = md5hex(MP4_ADD)
    assert khan.storage_relpath(checksum, "mp4") == (
        f"{checksum[0]}/{checksum[1]}/{checksum}.mp4"
    )
    # The private alias stays for existing call sites.
    assert khan._storage_relpath is khan.storage_relpath
