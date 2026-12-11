"""The channel-address table arca-notify resolves people through.

notify keeps its OWN table (person_id -> email/phone/meshtastic) rather
than extending the Kanidm schema: the stock Kanidm person has no phone
field, and the queue should read its addresses from where it lives. The
people page (arca-people, Task 4) writes through the ``channel_writer``
callable; ``make_channel_writer`` is the real implementation behind that
boundary — signature-compatible with what arca-people invokes:
``writer(person_id, email, phone)``, positionally or by keyword, ``None``
for an empty field.

``person_id`` is the Kanidm person name (the same name the people page
uses in its URLs and the directory API) — notify never owns person
records, it only mirrors contact channels for them.
"""

import sqlite3
import threading
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (
    person_id TEXT PRIMARY KEY,
    email TEXT,
    phone TEXT,
    meshtastic TEXT,
    updated_at REAL NOT NULL
);
"""


class ChannelStore:
    """Channel-address rows, in the same SQLite file as the dispatch
    queue (one db per pack install; see DispatchQueue)."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False + lock: /send resolves channels on the
        # anyio worker thread while the people service writes on its own
        # process/thread — one connection per process, serialized here.
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), timeout=30,
                                     check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def upsert_channel(self, person_id, email=None, phone=None,
                       meshtastic=None):
        """Insert or update a person's channels. ``None`` means "not
        provided": a partial upsert never clobbers a channel the caller
        did not pass (the people page saves email and phone together
        today, but the boundary must not depend on that)."""
        if email is None and phone is None and meshtastic is None:
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO channels (person_id, email, phone, meshtastic, "
                "updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(person_id) DO UPDATE SET "
                "email = COALESCE(excluded.email, email), "
                "phone = COALESCE(excluded.phone, phone), "
                "meshtastic = COALESCE(excluded.meshtastic, meshtastic), "
                "updated_at = excluded.updated_at",
                (person_id, email, phone, meshtastic, time.time()),
            )
            self._conn.commit()

    def resolve(self, person_id):
        """The person's channels, or None when the person is unknown."""
        with self._lock:
            row = self._conn.execute(
                "SELECT person_id, email, phone, meshtastic FROM channels "
                "WHERE person_id = ?",
                (person_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def close(self):
        self._conn.close()


def make_channel_writer(queue_db_path):
    """The ``channel_writer`` callable arca-people wires (Task 4):
    ``writer(person_id, email, phone) -> None``, upserting into the
    channel table of the given dispatch-queue db. ``person_id`` is the
    Kanidm person name. Writer failures propagate so the people page can
    surface its "channel=error" state — the person save itself never
    depends on this writer (arca-people catches)."""
    store = ChannelStore(queue_db_path)

    def channel_writer(person_id, email=None, phone=None):
        store.upsert_channel(person_id, email=email, phone=phone)

    return channel_writer
