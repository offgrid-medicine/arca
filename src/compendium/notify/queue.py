"""The durable SQLite dispatch queue behind arca-notify.

One queue file (WAL) carries every outbound notification as a row with a
small state machine::

    pending -> inflight -> dispatched          (success)
    pending -> inflight -> pending (backoff)   (transient failure, retried)
    ... until attempts reach MAX_ATTEMPTS -> failed
    pending -> rejected                        (refused: WAN gate, MDA)

Crash-during-dispatch is safe: a row claimed (inflight) but never acked is
swept back to pending on startup, so a killed dispatcher redelivers it.

Backoff is exponential, base 60 s, capped at 1 h; the 8th failed attempt
marks the row failed (a dead letter an operator can inspect, not a silent
drop).
"""

import logging
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("compendium.notify")

DEFAULT_QUEUE_DB = "/var/lib/arca-notify/queue.db"

URGENCIES = ("info", "normal", "urgent")
STATUSES = ("pending", "inflight", "dispatched", "failed", "rejected")

BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 3600
MAX_ATTEMPTS = 8

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatch_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    "to" TEXT NOT NULL,
    message TEXT NOT NULL,
    urgency TEXT NOT NULL CHECK (urgency IN ('info', 'normal', 'urgent')),
    channel TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('pending', 'inflight', 'dispatched', 'failed', 'rejected')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dispatch_due
    ON dispatch_queue (status, next_attempt);
"""


class DispatchQueue:
    """A SQLite WAL dispatch queue. One instance per process; safe to
    reopen (the startup sweep reconciles crash-stale rows)."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: the FastAPI app serves /send from
        # the anyio worker thread while the installer-side writers (the
        # MDA pipe, the people service) use their own connections — one
        # connection per process is serialized by this lock instead.
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), timeout=30,
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self.sweep()

    def enqueue(self, to, message, urgency="normal", channel="smtp",
                status="pending", next_attempt=None):
        """Append a row. ``next_attempt`` defaults to now (immediately
        claimable). Returns the row id."""
        if urgency not in URGENCIES:
            raise ValueError(f"urgency must be one of {URGENCIES}")
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        now = time.time()
        if next_attempt is None:
            next_attempt = now
        with self._lock:
            cur = self._conn.execute(
                'INSERT INTO dispatch_queue ("to", message, urgency, channel, '
                "status, attempts, next_attempt, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (to, message, urgency, channel, status, next_attempt, now),
            )
            self._conn.commit()
        return cur.lastrowid

    def reject(self, to, message, urgency="normal", channel="smtp"):
        """Append a row that is already refused (MDA rejects, WAN gate):
        auditable, never retried."""
        return self.enqueue(to, message, urgency=urgency, channel=channel,
                            status="rejected")

    def claim_due(self, limit, now=None):
        """Atomically flip up to ``limit`` due pending rows to inflight
        and return them (oldest first). A single UPDATE ... RETURNING
        under BEGIN IMMEDIATE is the claim: two dispatchers cannot claim
        the same row."""
        now = time.time() if now is None else now
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    "UPDATE dispatch_queue SET status = 'inflight' WHERE id IN ("
                    "SELECT id FROM dispatch_queue "
                    "WHERE status = 'pending' AND next_attempt <= ? "
                    "ORDER BY id LIMIT ?) RETURNING *",
                    (now, limit),
                ).fetchall()
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return rows

    def get(self, row_id):
        row = self._conn.execute(
            "SELECT * FROM dispatch_queue WHERE id = ?", (row_id,)
        ).fetchone()
        return row

    def ack(self, row_id):
        """The consumer delivered the row."""
        self.finish(row_id, "dispatched")

    def finish(self, row_id, status):
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        with self._lock:
            self._conn.execute(
                "UPDATE dispatch_queue SET status = ? WHERE id = ?",
                (status, row_id),
            )
            self._conn.commit()

    def retry(self, row_id, now=None):
        """Record a failed delivery attempt: exponential backoff off the
        attempt count (60 s base, 1 h cap); the 8th attempt fails the row.
        A failed row is not retried further — it is a dead letter."""
        now = time.time() if now is None else now
        row = self.get(row_id)
        attempts = row["attempts"] + 1
        with self._lock:
            if attempts >= MAX_ATTEMPTS:
                self._conn.execute(
                    "UPDATE dispatch_queue SET status = 'failed', attempts = ? "
                    "WHERE id = ?",
                    (attempts, row_id),
                )
                self._conn.commit()
                log.warning(
                    "row %s exhausted %s attempts; marking failed",
                    row_id, attempts,
                )
                return
            delay = min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1),
                        BACKOFF_CAP_SECONDS)
            self._conn.execute(
                "UPDATE dispatch_queue SET status = 'pending', attempts = ?, "
                "next_attempt = ? WHERE id = ?",
                (attempts, now + delay, row_id),
            )
            self._conn.commit()

    def requeue(self, row_id, delay_seconds, now=None):
        """Put a claimed row back for later WITHOUT burning an attempt —
        the inert-transport posture for gsm-sms/meshtastic rows."""
        now = time.time() if now is None else now
        with self._lock:
            self._conn.execute(
                "UPDATE dispatch_queue SET status = 'pending', "
                "next_attempt = ? WHERE id = ?",
                (now + delay_seconds, row_id),
            )
            self._conn.commit()

    def sweep(self):
        """Startup reconciliation: rows left inflight by a crash
        (claimed, never acked) return to pending so they redeliver."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE dispatch_queue SET status = 'pending' "
                "WHERE status = 'inflight'"
            )
            self._conn.commit()
        if cur.rowcount:
            log.warning(
                "swept %s stale inflight row(s) back to pending",
                cur.rowcount,
            )
        return cur.rowcount

    def close(self):
        self._conn.close()
