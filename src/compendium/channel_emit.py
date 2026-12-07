"""License-filtered Kolibri channel emitter (university pack, Task 2).

The appliance's Kolibri import must never see non-redistributable nodes
(ruling W3-R4: Khan's exercises are College Board "Special Permissions";
partner videos are "CC BY-NC-ND"). This module produces a channel sqlite
Kolibri can import directly: it copies the Studio channel database and
DELETES from the copy — it never CREATEs tables, so every other table in
the real channel schema rides along untouched — keeping:

- every topic (``kind == 'topic'``) inside a selected subtree, plus every
  topic on the path from the root down to kept content (topics carry
  NULL/'' licenses and are containers, not content), and
- within selected subtrees, only content nodes licensed exactly
  ``CC BY-NC-SA`` (``khan.REDISTRIBUTABLE_LICENSE`` — THE compliance
  filter, unconditional: no code path emits anything else).

Selectors are ``/``-joined title paths from the root's children down
("Math/Arithmetic", "Ciencia/Lecciones de biología"), matched
case-insensitively at ``/`` segment boundaries exactly like
``khan.select_topics``; a selector matching zero nodes is a loud
:class:`ChannelEmitError` naming it (Review Focus 2), never a silently
empty course. A failed emit removes the partial destination so a broken
database can never ship.

After pruning, MPTT ``lft``/``rght`` are rebuilt per ``tree_id`` by DFS
from each root with children ordered by old ``lft`` (deterministic —
ruling UP-R2), and :func:`verify_channel_integrity` re-checks the result
before the report is returned: no dangling ``content_file`` rows, unique
``(tree_id, lft)``, stored numbering identical to a recomputed DFS, and
no non-CC-BY-NC-SA licensed node remaining.
"""

import logging
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from compendium import khan

logger = logging.getLogger(__name__)


class ChannelEmitError(Exception):
    """A filtered-channel emit or integrity-verification failure."""


@dataclass
class EmitReport:
    kept_nodes: int
    dropped_nodes: int
    needed_checksums: list[str]  # sorted, deduped


@dataclass
class _Node:
    node_id: str
    title: str
    kind: str
    parent_id: str | None
    tree_id: int
    lft: int
    rght: int
    license_name: str


def emit_filtered_channel(
    src_db: Path, selectors: list[str], dest_db: Path
) -> EmitReport:
    """Copy ``src_db`` to ``dest_db`` minus every non-shippable node.

    See the module docstring for the keep/drop rules. Raises
    :class:`ChannelEmitError` (and removes the partial ``dest_db``) when a
    selector matches nothing or the pruned database fails
    :func:`verify_channel_integrity` — a broken filtered channel fails the
    emit loudly, never ships.
    """
    src_db = Path(src_db)
    dest_db = Path(dest_db)
    if not src_db.is_file():
        raise ChannelEmitError(f"channel database not found: {src_db}")
    shutil.copyfile(src_db, dest_db)
    try:
        conn = sqlite3.connect(dest_db)
        try:
            nodes = _load_nodes(conn)
            keep = _select_kept(nodes, selectors, src_db)
            _delete_dropped(conn, keep)
            _rebuild_mptt(conn)
            needed = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT checksum FROM content_file ORDER BY checksum"
                )
            ]
            conn.commit()
        finally:
            conn.close()
        verify_channel_integrity(dest_db)
    except BaseException:
        dest_db.unlink(missing_ok=True)
        raise
    report = EmitReport(
        kept_nodes=len(keep),
        dropped_nodes=len(nodes) - len(keep),
        needed_checksums=needed,
    )
    logger.info(
        "channel_emit: kept %d node(s), dropped %d, %d checksum(s) needed -> %s",
        report.kept_nodes,
        report.dropped_nodes,
        len(report.needed_checksums),
        dest_db,
    )
    return report


def verify_channel_integrity(db: Path) -> None:
    """Raise :class:`ChannelEmitError` unless ``db`` is a shippable channel.

    Checks: no ``content_file.contentnode_id`` without a node; every
    node's ``(tree_id, lft)`` unique; stored ``lft``/``rght`` identical to
    a DFS recomputation over parent nesting (children in stored-``lft``
    order); and no licensed node other than ``CC BY-NC-SA`` remains
    (topics with NULL/'' licenses are containers and allowed).
    """
    db = Path(db)
    if not db.is_file():
        raise ChannelEmitError(f"channel database not found: {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        nodes = _load_nodes(conn)
        dangling = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT contentnode_id FROM content_file"
                " WHERE contentnode_id NOT IN (SELECT id FROM content_contentnode)"
            )
        ]
        duplicated = conn.execute(
            "SELECT tree_id, lft, COUNT(*) FROM content_contentnode"
            " GROUP BY tree_id, lft HAVING COUNT(*) > 1"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ChannelEmitError(f"channel database {db} is unreadable: {exc}") from exc
    finally:
        conn.close()
    if dangling:
        raise ChannelEmitError(
            f"channel database {db}: {len(dangling)} content_file row(s)"
            f" reference missing nodes (e.g. contentnode_id {dangling[0]!r})"
        )
    if duplicated:
        tree_id, lft, count = duplicated[0]
        raise ChannelEmitError(
            f"channel database {db}: (tree_id, lft) ({tree_id}, {lft}) is"
            f" shared by {count} nodes — MPTT numbering is not unique"
        )
    for node in nodes:
        if node.license_name == khan.REDISTRIBUTABLE_LICENSE:
            continue
        if node.kind == "topic" and node.license_name == "":
            continue
        raise ChannelEmitError(
            f"channel database {db}: node {node.node_id} ({node.title!r},"
            f" kind {node.kind!r}) carries license {node.license_name!r} —"
            f" only {khan.REDISTRIBUTABLE_LICENSE!r} content may ship"
        )
    computed = _compute_mptt(nodes)
    by_id = {node.node_id: node for node in nodes}
    for node_id, (lft, rght) in computed.items():
        node = by_id[node_id]
        if (node.lft, node.rght) != (lft, rght):
            raise ChannelEmitError(
                f"channel database {db}: node {node_id} stores"
                f" lft/rght ({node.lft}, {node.rght}) but its parent nesting"
                f" recomputes to ({lft}, {rght}) — MPTT is inconsistent"
            )
    unreachable = set(by_id) - set(computed)
    if unreachable:
        raise ChannelEmitError(
            f"channel database {db}: {len(unreachable)} node(s) are not"
            f" reachable from any tree root (e.g. {min(unreachable)!r})"
            " — parent chain is broken"
        )


def _load_nodes(conn: sqlite3.Connection) -> list[_Node]:
    try:
        rows = conn.execute(
            "SELECT id, title, kind, parent_id, tree_id, lft, rght, license_name"
            " FROM content_contentnode ORDER BY tree_id, lft"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ChannelEmitError(f"channel database is unreadable: {exc}") from exc
    return [
        _Node(
            node_id=node_id,
            title=title or "",
            kind=kind,
            parent_id=parent_id,
            tree_id=tree_id,
            lft=lft,
            rght=rght,
            license_name=license_name or "",
        )
        for node_id, title, kind, parent_id, tree_id, lft, rght, license_name in rows
    ]


def _select_kept(
    nodes: list[_Node], selectors: list[str], src_db: Path
) -> set[str]:
    """Node ids that survive the selector + license filter."""
    clean = [
        (raw, raw.strip().strip("/").lower()) for raw in selectors if raw.strip()
    ]
    titles = {node.node_id: (node.title, node.parent_id) for node in nodes}
    paths = {node.node_id: _selection_path(node, titles) for node in nodes}

    def matches(node_id: str, selector: str) -> bool:
        path = paths[node_id].lower()
        return path == selector or path.startswith(selector + "/")

    if clean:
        for raw, selector in clean:
            if not any(matches(node.node_id, selector) for node in nodes):
                raise ChannelEmitError(
                    f"selector {raw!r} matched no nodes in channel database"
                    f" {src_db} — the channel's topics may have been renamed"
                    " upstream; refusing to emit a silently empty course"
                )
        selected = [
            node
            for node in nodes
            if any(matches(node.node_id, selector) for _, selector in clean)
        ]
    else:
        selected = list(nodes)  # empty selection = whole channel (khan semantics)

    by_id = {node.node_id: node for node in nodes}
    keep = {
        node.node_id
        for node in selected
        if node.kind == "topic" or node.license_name == khan.REDISTRIBUTABLE_LICENSE
    }
    # Every topic on the path from the root down to kept content stays, so
    # the kept nodes remain reachable in the topic tree.
    for node_id in list(keep):
        current = by_id[node_id].parent_id
        while current is not None and current in by_id and current not in keep:
            parent = by_id[current]
            if (
                parent.kind != "topic"
                and parent.license_name != khan.REDISTRIBUTABLE_LICENSE
            ):
                break
            keep.add(current)
            current = parent.parent_id
    return keep


def _selection_path(node: _Node, titles: dict) -> str:
    """The node's selector path: ``/``-joined topic titles from the root's
    children down (the level-0 channel root is omitted), same semantics as
    ``khan.select_topics`` — a topic's own title is included, a content
    node's path ends at its parent topic.
    """
    base = khan._topic_path(node.node_id, titles)
    if node.kind == "topic" and node.parent_id is not None:
        return f"{base}/{node.title}" if base else node.title
    return base


def _delete_dropped(conn: sqlite3.Connection, keep: set[str]) -> None:
    conn.execute("CREATE TEMP TABLE kept_ids (id TEXT PRIMARY KEY)")
    try:
        conn.executemany("INSERT INTO kept_ids VALUES (?)", [(i,) for i in keep])
        # Files first (the NOT IN also sweeps rows whose node never
        # existed — dangling rows must never ship), then the nodes.
        conn.execute(
            "DELETE FROM content_file"
            " WHERE contentnode_id NOT IN (SELECT id FROM kept_ids)"
        )
        conn.execute(
            "DELETE FROM content_contentnode WHERE id NOT IN (SELECT id FROM kept_ids)"
        )
    finally:
        conn.execute("DROP TABLE kept_ids")


def _compute_mptt(nodes: list[_Node]) -> dict[str, tuple[int, int]]:
    """Recompute MPTT lft/rght per tree: DFS from each root, children in
    stored-lft order (deterministic — ruling UP-R2). Nodes not reachable
    from a root are absent from the result.
    """
    children: dict[tuple[int, str], list[tuple[int, str]]] = {}
    roots: list[tuple[int, int, str]] = []
    for node in nodes:
        if node.parent_id is None:
            roots.append((node.tree_id, node.lft, node.node_id))
        else:
            children.setdefault((node.tree_id, node.parent_id), []).append(
                (node.lft, node.node_id)
            )
    for siblings in children.values():
        siblings.sort()
    roots.sort()
    counters: dict[int, int] = {}
    computed: dict[str, tuple[int, int]] = {}

    def visit(tree_id: int, node_id: str) -> None:
        lft = counters[tree_id]
        counters[tree_id] += 1
        for _, child_id in children.get((tree_id, node_id), []):
            visit(tree_id, child_id)
        rght = counters[tree_id]
        counters[tree_id] += 1
        computed[node_id] = (lft, rght)

    for tree_id, _, root_id in roots:
        counters.setdefault(tree_id, 1)
        visit(tree_id, root_id)
    return computed


def _rebuild_mptt(conn: sqlite3.Connection) -> None:
    computed = _compute_mptt(_load_nodes(conn))
    conn.executemany(
        "UPDATE content_contentnode SET lft = ?, rght = ? WHERE id = ?",
        [(lft, rght, node_id) for node_id, (lft, rght) in computed.items()],
    )
