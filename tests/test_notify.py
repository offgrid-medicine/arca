"""arca-notify: one ``send()`` API, one durable SQLite dispatch queue,
OpenSMTPD LAN ingress bridged through an MDA pipe (notify pack, Task 5).

The binding review foci this file pins:

- **Review Focus 4 (MDA never crashes the queue):** malformed input — bad
  headers, empty body, oversize (> 1 MB) — produces a ``rejected`` queue
  row plus a stderr log line, the pipe exits 0 ALWAYS, and the NEXT valid
  message still enqueues.
- **Review Focus 5 (identity-absent notify):** an identity-user ``to`` is
  refused loudly — a structured 422 naming the missing identity pack —
  when the identity pack is absent (``identity_present=False`` models the
  installer's marker check); free-form addressing always works
  (200 + queued).

Tests never touch the network: the conftest kill-switch fails any real
socket, and the smtp consumer's transport is an injected callable (the
default smtplib transport is never exercised here).

The Task-4 wiring boundary is pinned too: ``make_channel_writer`` returns
exactly the ``channel_writer(person_id, email, phone)`` callable
arca-people invokes (see tests/test_people.py — keyword- and
positional-call compatible, ``None`` for an empty field).
"""

import email
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from compendium.notify import __main__ as notify_main
from compendium.notify import consumers, mda
from compendium.notify.app import create_app
from compendium.notify.channels import ChannelStore, make_channel_writer
from compendium.notify.queue import (
    BACKOFF_BASE_SECONDS,
    BACKOFF_CAP_SECONDS,
    MAX_ATTEMPTS,
    DispatchQueue,
)

VALID_MAIL = (
    b"From: emr@hospital.lan\r\n"
    b"To: nurse@hospital.lan\r\n"
    b"Subject: Appointment reminder\r\n"
    b"\r\n"
    b"Your appointment is tomorrow at 9am.\r\n"
)


@pytest.fixture
def queue(tmp_path):
    q = DispatchQueue(tmp_path / "queue.db")
    yield q
    q.close()


def rows(q, status=None):
    sql = "SELECT * FROM dispatch_queue"
    if status is not None:
        sql += " WHERE status = ?"
        return q._conn.execute(sql, (status,)).fetchall()
    return q._conn.execute(sql).fetchall()


# --- queue.py: rows, state machine, backoff, sweep --------------------------


def test_enqueue_persists_full_row(queue):
    row_id = queue.enqueue(
        to="nurse@hospital.lan", message="hello", urgency="urgent",
        channel="smtp",
    )
    (row,) = rows(queue)
    assert row["id"] == row_id
    assert row["to"] == "nurse@hospital.lan"
    assert row["message"] == "hello"
    assert row["urgency"] == "urgent"
    assert row["channel"] == "smtp"
    assert row["status"] == "pending"
    assert row["attempts"] == 0
    assert row["next_attempt"] <= time.time()
    assert row["created_at"] <= time.time()


def test_enqueue_rejects_bad_urgency_and_status(queue):
    with pytest.raises(ValueError):
        queue.enqueue(to="a", message="m", urgency="yesterday")
    with pytest.raises(ValueError):
        queue.enqueue(to="a", message="m", status="unknown")


def test_enqueue_wal_mode(tmp_path):
    db = tmp_path / "queue.db"
    q = DispatchQueue(db)
    assert q._conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    q.close()


def test_claim_due_is_atomic_pending_to_inflight(queue):
    first = queue.enqueue(to="a@hospital.lan", message="one")
    second = queue.enqueue(to="b@hospital.lan", message="two")
    claimed = queue.claim_due(10)
    assert [r["id"] for r in claimed] == [first, second]
    assert all(r["status"] == "inflight" for r in claimed)
    # claimed rows are gone from the pending pool ...
    assert queue.claim_due(10) == []
    # ... and a fresh claim with limit 0-style starvation order holds
    assert [r["status"] for r in rows(queue)] == ["inflight", "inflight"]


def test_claim_due_respects_next_attempt_and_limit(queue):
    now = time.time()
    late = queue.enqueue(to="late@hospital.lan", message="m",
                         next_attempt=now - 10)
    early = queue.enqueue(to="early@hospital.lan", message="m",
                          next_attempt=now + 1000)
    assert [r["id"] for r in queue.claim_due(1)] == [late]
    assert queue.claim_due(1) == []  # early row not due yet
    assert early in [r["id"] for r in
                     queue.claim_due(1, now=now + 2000)]


def test_ack_marks_dispatched(queue):
    row_id = queue.enqueue(to="a@hospital.lan", message="m")
    (claimed,) = queue.claim_due(1)
    queue.ack(claimed["id"])
    (row,) = rows(queue)
    assert row["status"] == "dispatched"
    assert row["id"] == row_id


def test_retry_backoff_is_exponential_base_60_cap_1h(queue):
    row_id = queue.enqueue(to="a@hospital.lan", message="m")
    now = 1_000_000.0
    expected = []
    backoff = BACKOFF_BASE_SECONDS
    while True:
        expected.append(min(backoff, BACKOFF_CAP_SECONDS))
        if expected[-1] == BACKOFF_CAP_SECONDS:
            break
        backoff *= 2
    for attempt, delay in enumerate(expected, start=1):
        queue.retry(row_id, now=now)
        (row,) = rows(queue)
        assert row["attempts"] == attempt, f"attempt {attempt}"
        assert row["next_attempt"] == pytest.approx(now + delay)
        assert row["status"] == "pending"
        queue._conn.execute(
            "UPDATE dispatch_queue SET status='inflight' WHERE id=?",
            (row_id,),
        )
        queue._conn.commit()
    # 8th failure exhausts the attempts budget -> failed, no next_attempt
    queue.retry(row_id, now=now)
    (row,) = rows(queue)
    assert row["attempts"] == MAX_ATTEMPTS
    assert row["status"] == "failed"
    assert len(expected) == MAX_ATTEMPTS - 1


def test_startup_sweep_resets_stale_inflight(tmp_path):
    db = tmp_path / "queue.db"
    q1 = DispatchQueue(db)
    row_id = q1.enqueue(to="a@hospital.lan", message="m")
    (claimed,) = q1.claim_due(1)
    assert claimed["id"] == row_id
    # crash before ack: a new DispatchQueue (service restart) sweeps the
    # stale inflight row back to pending and redelivers it
    q1._conn.close()
    q2 = DispatchQueue(db)  # startup sweep runs in __init__
    try:
        (redelivered,) = q2.claim_due(1)
        assert redelivered["id"] == row_id
        assert redelivered["status"] == "inflight"
    finally:
        q2.close()


def test_crash_mid_dispatch_redelivers_after_sweep(tmp_path):
    db = tmp_path / "queue.db"
    q1 = DispatchQueue(db)
    row_id = q1.enqueue(to="a@hospital.lan", message="m")
    (claimed,) = q1.claim_due(1)
    assert claimed["id"] == row_id
    q1._conn.close()  # simulated crash: claimed, never acked
    q2 = DispatchQueue(db)  # startup sweep runs in __init__
    try:
        (redelivered,) = q2.claim_due(1)
        assert redelivered["id"] == row_id
        assert redelivered["status"] == "inflight"
    finally:
        q2.close()


def test_requeue_sets_backoff_without_burning_attempts(queue):
    queue.enqueue(to="a@hospital.lan", message="m",
                  channel="gsm-sms")
    (claimed,) = queue.claim_due(1)
    queue.requeue(claimed["id"], delay_seconds=300, now=500.0)
    (row,) = rows(queue)
    assert row["status"] == "pending"
    assert row["attempts"] == 0  # inert requeue does not consume attempts
    assert row["next_attempt"] == pytest.approx(800.0)


# --- channels.py: the Task-4 writer boundary --------------------------------


def test_upsert_and_resolve(tmp_path):
    store = ChannelStore(tmp_path / "queue.db")
    try:
        assert store.resolve("alice") is None
        store.upsert_channel("alice", email="alice@hospital.lan",
                             phone="+1-555-0100")
        store.upsert_channel("alice", email="alice@elsewhere.lan")
        # a partial upsert must not clobber the other channel
        assert store.resolve("alice") == {
            "person_id": "alice",
            "email": "alice@elsewhere.lan",
            "phone": "+1-555-0100",
            "meshtastic": None,
        }
    finally:
        store.close()


def test_make_channel_writer_matches_the_people_callable(tmp_path):
    """The writer arca-people calls is channel_writer(person_id, email,
    phone) — positional or keyword, None for an empty field (Task 4
    passes ``email or None``). The real writer must accept exactly that."""
    writer = make_channel_writer(tmp_path / "queue.db")
    store = ChannelStore(tmp_path / "queue.db")
    try:
        writer("alice", "alice@hospital.lan", None)  # positional
        writer(person_id="bob", email=None,
               phone="+1-555-0199")  # keyword
        assert store.resolve("alice")["email"] == "alice@hospital.lan"
        assert store.resolve("alice")["phone"] is None
        assert store.resolve("bob")["email"] is None
        assert store.resolve("bob")["phone"] == "+1-555-0199"
    finally:
        store.close()


def test_channel_writer_writes_into_the_dispatch_queue_db(tmp_path):
    """T4 wiring: one db file carries both the dispatch queue and the
    channel table, so the installer's --queue-db path serves both."""
    db = tmp_path / "queue.db"
    make_channel_writer(db)("alice", "alice@hospital.lan", None)
    q = DispatchQueue(db)
    try:
        q.enqueue(to="alice@hospital.lan", message="m")
        assert len(rows(q)) == 1
        assert ChannelStore(db).resolve("alice")["email"] == \
            "alice@hospital.lan"
    finally:
        q.close()


def test_people_service_wires_the_real_writer_when_the_queue_exists(
    tmp_path,
):
    """The T4 -> T5 boundary end to end: arca-people's
    build_channel_writer returns the real notify writer once the queue
    db exists, and None (the people page's 'absent' note) before the
    notify pack has installed anything."""
    from compendium.people.__main__ import build_channel_writer

    missing = tmp_path / "no-such" / "queue.db"
    assert build_channel_writer(missing) is None

    db = tmp_path / "queue.db"
    DispatchQueue(db).close()  # create the schema, simulating an install
    writer = build_channel_writer(db)
    writer("alice", "alice@hospital.lan", "+1-555-0100")
    assert ChannelStore(db).resolve("alice") == {
        "person_id": "alice",
        "email": "alice@hospital.lan",
        "phone": "+1-555-0100",
        "meshtastic": None,
    }


def test_people_entrypoint_uses_the_notify_bridge():
    """Pinned at the source level (grep discipline, like the install
    tests): the arca-people entry point passes the notify bridge into
    create_app — the Task 4 placeholder is gone."""
    people_main = Path(notify_main.__file__).parent.parent / "people" \
        / "__main__.py"
    source = people_main.read_text(encoding="utf-8")
    assert "channel_writer=build_channel_writer(args.queue_db)" in source
    assert "T5 (arca-notify) wires the real writer" not in source
    assert "--queue-db" in source


# --- app.py: POST /send ------------------------------------------------------


def make_client(tmp_path, identity_present):
    db = tmp_path / "queue.db"
    app = create_app(
        queue_db_path=db,
        identity_present=identity_present,
    )
    return TestClient(app), DispatchQueue(db)


def test_send_free_form_email_always_works(tmp_path):
    client, q = make_client(tmp_path, identity_present=False)
    try:
        response = client.post("/send", json={
            "to": "patient@example.com", "message": "Reminder",
            "urgency": "normal",
        })
        assert response.status_code == 200
        assert response.json()["queued"] is True
        (row,) = rows(q, status="pending")
        assert row["to"] == "patient@example.com"
        assert row["channel"] == "smtp"
        assert row["urgency"] == "normal"
    finally:
        q.close()


def test_send_free_form_phone_is_queued_for_the_sms_transport(tmp_path):
    client, q = make_client(tmp_path, identity_present=False)
    try:
        response = client.post("/send", json={
            "to": "+1-555-0142", "message": "Reminder",
        })
        assert response.status_code == 200
        (row,) = rows(q, status="pending")
        assert row["channel"] == "gsm-sms"
    finally:
        q.close()


def test_send_identity_user_refused_loudly_when_identity_absent(tmp_path):
    client, q = make_client(tmp_path, identity_present=False)
    try:
        response = client.post("/send", json={
            "to": "alice", "message": "Reminder",
        })
        assert response.status_code == 422
        body = response.json()
        assert body["error"]["code"] == "identity_pack_absent"
        assert "identity" in body["error"]["missing_pack"]
        # nothing was queued
        assert rows(q) == []
    finally:
        q.close()


def test_send_unknown_person_refused_when_identity_present(tmp_path):
    client, q = make_client(tmp_path, identity_present=True)
    try:
        response = client.post("/send", json={
            "to": "nobody", "message": "Reminder",
        })
        assert response.status_code == 422
        body = response.json()
        assert body["error"]["code"] == "person_unknown"
        assert "nobody" in body["error"]["person"]
        assert rows(q) == []
    finally:
        q.close()


def test_send_known_person_resolves_via_channel_table(tmp_path):
    db = tmp_path / "queue.db"
    ChannelStore(db).upsert_channel("alice", email="alice@hospital.lan",
                                    phone="+1-555-0100")
    app = create_app(queue_db_path=db, identity_present=True)
    client = TestClient(app)
    response = client.post("/send", json={
        "to": "alice", "message": "Reminder", "urgency": "urgent",
    })
    assert response.status_code == 200
    q = DispatchQueue(db)
    try:
        queued = {(r["to"], r["channel"]) for r in rows(q, "pending")}
        assert queued == {
            ("alice@hospital.lan", "smtp"),
            ("+1-555-0100", "gsm-sms"),
        }
        assert all(r["urgency"] == "urgent" for r in rows(q, "pending"))
    finally:
        q.close()


def test_send_validates_payload(tmp_path):
    client, q = make_client(tmp_path, identity_present=False)
    try:
        assert client.post("/send", json={
            "to": "a@b.lan", "message": "m", "urgency": "yesterday",
        }).status_code == 422
        assert client.post("/send", json={"to": "a@b.lan"}).status_code == 422
        assert client.post("/send", json={
            "to": "not an address at all!!", "message": "m",
        }).status_code == 422
        assert rows(q) == []
    finally:
        q.close()


def test_port_guard_notify_is_8085_never_8083():
    """Global Constraints: arca-notify is 8085; 8083 is Kolibri's
    ZIP_CONTENT_PORT. The constant is documented where it lives (same
    guard shape as tests/test_people.py)."""
    assert notify_main.DEFAULT_PORT == 8085
    assert notify_main.DEFAULT_PORT != 8083
    source = Path(notify_main.__file__).read_text(encoding="utf-8")
    assert "ZIP_CONTENT_PORT" in source
    assert "8083" in source


# --- consumers.py: WAN gate, inert transports --------------------------------


def make_config(**overrides):
    base = {"wan_relay": False, "local_domains": ("hospital.lan",)}
    base.update(overrides)
    return consumers.NotifyConfig(**base)


def claim_one(queue):
    (row,) = queue.claim_due(1)
    return row


def test_smtp_consumer_relays_local_domain_via_transport(tmp_path):
    q = DispatchQueue(tmp_path / "queue.db")
    sent = []
    try:
        row_id = q.enqueue(to="nurse@hospital.lan", message="m")
        row = claim_one(q)
        outcome = consumers.dispatch_row(
            row, q, make_config(),
            smtp_transport=lambda to, msg: sent.append((to, msg)),
        )
        assert outcome == "dispatched"
        assert rows(q)[0]["status"] == "dispatched"
        assert rows(q)[0]["id"] == row_id
    finally:
        q.close()
    # IN-R4(d): the submitted payload is valid RFC822 with a To: header
    # matching the row — a bare body would bounce (or loop) at the MTA.
    (to, payload), = sent
    assert to == "nurse@hospital.lan"
    parsed = email.message_from_string(payload.as_string(), policy=email.policy.default)
    assert parsed.get("To") == "nurse@hospital.lan"
    assert "m" in parsed.get_content()


def test_smtp_consumer_builds_valid_rfc822_with_matching_to(tmp_path):
    """The dispatch-loop seam test for ruling IN-R4: whatever transport
    is injected receives an EmailMessage that round-trips as RFC822 and
    addresses the row's recipient."""
    q = DispatchQueue(tmp_path / "queue.db")
    sent = []
    try:
        q.enqueue(to="someone@hospital.lan",
                  message="hello")
        row = claim_one(q)
        consumers.dispatch_row(
            row, q, make_config(),
            smtp_transport=lambda to, msg: sent.append((to, msg)),
        )
    finally:
        q.close()
    (_, payload), = sent
    serialized = payload.as_string()
    parsed = email.message_from_string(serialized, policy=email.policy.default)
    assert parsed.get("To") == "someone@hospital.lan"
    assert parsed.get("From")
    assert parsed.get("Subject")
    assert "hello" in parsed.get_content()


def test_smtp_consumer_dispatches_non_ascii_message_text(tmp_path):
    """Important 3: accented Spanish text must dispatch, not raise
    UnicodeEncodeError. The payload is MIME-encoded UTF-8 and the text
    survives the round trip."""
    q = DispatchQueue(tmp_path / "queue.db")
    sent = []
    try:
        q.enqueue(to="nurse@hospital.lan",
                  message="Recordatorio: mañana a las 9am.")
        row = claim_one(q)
        outcome = consumers.dispatch_row(
            row, q, make_config(),
            smtp_transport=lambda to, msg: sent.append((to, msg)),
        )
        assert outcome == "dispatched"
    finally:
        q.close()
    (_, payload), = sent
    parsed = email.message_from_string(payload.as_string(), policy=email.policy.default)
    assert "mañana" in parsed.get_content()


def test_wan_gate_rejects_external_domain_and_logs(tmp_path, caplog):
    q = DispatchQueue(tmp_path / "queue.db")
    sent = []
    try:
        q.enqueue(to="someone@gmail.com", message="m")
        row = claim_one(q)
        with caplog.at_level("WARNING", logger="compendium.notify"):
            outcome = consumers.dispatch_row(
                row, q, make_config(),
                smtp_transport=lambda to, msg: sent.append((to, msg)),
            )
        assert outcome == "rejected"
        assert sent == []  # nothing left the appliance
        (stored,) = rows(q)
        assert stored["status"] == "rejected"
        assert any("gmail.com" in rec.message and "wan" in rec.message.lower()
                   for rec in caplog.records)
    finally:
        q.close()


def test_wan_gate_open_relays_external_domain(tmp_path):
    q = DispatchQueue(tmp_path / "queue.db")
    sent = []
    try:
        q.enqueue(to="someone@gmail.com", message="m")
        row = claim_one(q)
        outcome = consumers.dispatch_row(
            row, q, make_config(wan_relay=True),
            smtp_transport=lambda to, msg: sent.append((to, msg)),
        )
        assert outcome == "dispatched"
        assert sent[0][0] == "someone@gmail.com"
        parsed = email.message_from_string(sent[0][1].as_string(), policy=email.policy.default)
        assert parsed.get("To") == "someone@gmail.com"
    finally:
        q.close()


def test_smtp_failure_requeues_with_backoff(tmp_path, caplog):
    q = DispatchQueue(tmp_path / "queue.db")
    try:
        q.enqueue(to="nurse@hospital.lan", message="m")
        row = claim_one(q)
        with caplog.at_level("WARNING", logger="compendium.notify"):
            outcome = consumers.dispatch_row(
                row, q, make_config(),
                smtp_transport=lambda to, msg: (_ for _ in ())
                .throw(ConnectionRefusedError("smtpd down")),
            )
        assert outcome == "retrying"
        (stored,) = rows(q)
        assert stored["status"] == "pending"
        assert stored["attempts"] == 1
        assert stored["next_attempt"] > time.time()
    finally:
        q.close()


@pytest.mark.parametrize("channel", ["gsm-sms", "meshtastic"])
def test_inert_consumers_log_and_requeue_with_backoff(tmp_path, caplog,
                                                      channel):
    q = DispatchQueue(tmp_path / "queue.db")
    try:
        q.enqueue(to="+1-555-0100", message="m", channel=channel)
        row = claim_one(q)
        with caplog.at_level("INFO", logger="compendium.notify"):
            outcome = consumers.dispatch_row(row, q, make_config())
        assert outcome == "requeued"
        (stored,) = rows(q)
        assert stored["status"] == "pending"
        assert stored["attempts"] == 0
        assert stored["next_attempt"] > time.time()
        assert any(channel in rec.message and "inert" in rec.message
                   for rec in caplog.records)
    finally:
        q.close()


def test_dispatch_pending_processes_all_due_rows(tmp_path):
    q = DispatchQueue(tmp_path / "queue.db")
    try:
        q.enqueue(to="a@hospital.lan", message="one")
        q.enqueue(to="+1-555-0100", message="two", channel="gsm-sms")
        q.enqueue(to="ext@example.com", message="three")
        outcomes = consumers.dispatch_pending(
            q, make_config(), limit=10,
            smtp_transport=lambda to, msg: None,
        )
        assert outcomes == {"dispatched": 1, "rejected": 1, "requeued": 1}
    finally:
        q.close()


def test_load_config_defaults_and_file(tmp_path):
    """wan_relay defaults false; local_domains come from the pack config
    file the installer renders (/etc/arca/notify.toml shape)."""
    assert consumers.load_config(None).wan_relay is False
    assert consumers.load_config(None).local_domains == ()
    cfg = tmp_path / "notify.toml"
    cfg.write_text(
        'wan_relay = false\nlocal_domains = ["hospital.lan", "arca.site"]\n',
        encoding="utf-8",
    )
    loaded = consumers.load_config(cfg)
    assert loaded.wan_relay is False
    assert loaded.local_domains == ("hospital.lan", "arca.site")


# --- mda.py: OpenSMTPD pipe, Review Focus 4 ---------------------------------


def make_mda_queue(tmp_path):
    return DispatchQueue(tmp_path / f"mda-{time.time_ns()}.db")


def test_mda_valid_mail_enqueues_smtp_row(tmp_path):
    q = make_mda_queue(tmp_path)
    try:
        assert mda.process_message(VALID_MAIL, q) == "queued"
        (row,) = rows(q)
        assert row["status"] == "pending"
        assert row["channel"] == "smtp"
        assert row["to"] == "nurse@hospital.lan"
        assert "Appointment reminder" in row["message"]
        assert "tomorrow at 9am" in row["message"]
    finally:
        q.close()


@pytest.mark.parametrize("data", [
    b"this is not a mail message at all\r\n",
    b"From: nobody\r\n\r\nno to header here\r\n",
    (b"To: nurse@hospital.lan\r\nFrom: emr@hospital.lan\r\n"
     b"Subject: empty\r\n\r\n"),
])
def test_mda_malformed_input_is_rejected_not_raised(tmp_path, data, caplog):
    q = make_mda_queue(tmp_path)
    try:
        with caplog.at_level("WARNING", logger="compendium.notify.mda"):
            assert mda.process_message(data, q) == "rejected"
        (row,) = rows(q)
        assert row["status"] == "rejected"
        assert any("reject" in rec.message.lower() for rec in caplog.records)
    finally:
        q.close()


def test_mda_oversize_message_is_rejected(tmp_path):
    q = make_mda_queue(tmp_path)
    try:
        big = (b"From: emr@hospital.lan\r\nTo: nurse@hospital.lan\r\n"
               b"Subject: big\r\n\r\n" + b"x" * (mda.MAX_MESSAGE_BYTES + 1))
        assert len(big) > mda.MAX_MESSAGE_BYTES
        assert mda.process_message(big, q) == "rejected"
        assert rows(q)[0]["status"] == "rejected"
    finally:
        q.close()


def test_mda_exactly_1mb_is_accepted(tmp_path):
    q = make_mda_queue(tmp_path)
    try:
        header = (b"From: emr@hospital.lan\r\nTo: nurse@hospital.lan\r\n"
                  b"\r\n")
        body = b"x" * (mda.MAX_MESSAGE_BYTES - len(header))
        assert mda.process_message(header + body, q) == "queued"
    finally:
        q.close()


def test_mda_next_valid_mail_still_enqueues_after_rejection(tmp_path):
    """Review Focus 4, the binding half: a rejected message must not
    poison the pipe — the NEXT valid message still enqueues."""
    q = make_mda_queue(tmp_path)
    try:
        assert mda.process_message(b"garbage\r\n", q) == "rejected"
        assert mda.process_message(VALID_MAIL, q) == "queued"
        statuses = [r["status"] for r in rows(q)]
        assert statuses == ["rejected", "pending"]
    finally:
        q.close()


def test_mda_utf8_body_is_queued_as_text(tmp_path):
    """Important 3, ingress side: a properly declared UTF-8 body decodes
    to str; the queued message carries the accented text."""
    mail = (
        "From: emr@hospital.lan\r\n"
        "To: nurse@hospital.lan\r\n"
        "Subject: Recordatorio\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Su cita es mañana a las 9am.\r\n"
    ).encode()
    q = make_mda_queue(tmp_path)
    try:
        assert mda.process_message(mail, q) == "queued"
        (row,) = rows(q)
        assert "mañana" in row["message"]
        assert "Recordatorio" in row["message"]
    finally:
        q.close()


@pytest.mark.parametrize("content_type,body", [
    # latin-1 bytes claiming to be utf-8: undecodable -> degrades
    ("text/plain; charset=utf-8", "mañana".encode("latin-1")),
    # a charset name that does not exist: degrades the same way
    ("text/plain; charset=x-bogus-charset", b"ma\xf1ana"),
])
def test_mda_lying_charset_degrades_never_crashes(tmp_path, content_type,
                                                  body):
    """A part whose charset lies (latin-1 bytes claiming utf-8, or a
    bogus charset name) must still enqueue — degraded with replacement
    characters — never crash the pipe nor lose the whole message."""
    mail = (
        "From: emr@hospital.lan\r\n"
        "To: nurse@hospital.lan\r\n"
        f"Content-Type: {content_type}\r\n"
        "\r\n"
    ).encode() + body + b"\r\n"
    q = make_mda_queue(tmp_path)
    try:
        assert mda.process_message(mail, q) == "queued"
        (row,) = rows(q)
        assert row["status"] == "pending"
        assert "ma" in row["message"]  # text survives, degraded
    finally:
        q.close()


def test_mda_rejected_row_records_sender_and_size_not_body(tmp_path):
    """Minor 5: a rejected row carries the From address and byte size
    where cheaply parseable — audit context, never the body."""
    data = (b"From: emr@hospital.lan\r\n"
            b"To: nurse@hospital.lan\r\n"
            b"Subject: empty\r\n\r\n")  # empty body -> rejected
    q = make_mda_queue(tmp_path)
    try:
        assert mda.process_message(data, q) == "rejected"
        (row,) = rows(q)
        assert row["status"] == "rejected"
        assert "emr@hospital.lan" in row["message"]
        assert f"{len(data)} bytes" in row["message"]
        assert "Subject" not in row["message"]  # no content stored
    finally:
        q.close()


def run_mda(tmp_path, data):
    env = dict(os.environ)
    env["ARCA_NOTIFY_QUEUE"] = str(tmp_path / "pipe.db")
    return subprocess.run(
        [sys.executable, "-m", "compendium.notify.mda"],
        input=data, capture_output=True, env=env, timeout=30, check=False,
    )


def test_mda_pipe_exit_zero_and_stderr_on_malformed(tmp_path):
    result = run_mda(tmp_path, b"not mail\r\n")
    assert result.returncode == 0  # ALWAYS, so smtpd keeps piping to us
    assert result.stderr.strip() != b""
    q = DispatchQueue(tmp_path / "pipe.db")
    try:
        assert rows(q)[0]["status"] == "rejected"
    finally:
        q.close()


def test_mda_pipe_exit_zero_and_enqueues_on_valid(tmp_path):
    result = run_mda(tmp_path, VALID_MAIL)
    assert result.returncode == 0
    q = DispatchQueue(tmp_path / "pipe.db")
    try:
        (row,) = rows(q)
        assert row["status"] == "pending"
        assert row["channel"] == "smtp"
    finally:
        q.close()


def test_smtp_transport_uses_a_null_envelope_sender(monkeypatch):
    # T7 LIVE VERIFY: with a concrete envelope sender (arca-notify@...)
    # a failed LAN delivery makes the MTA bounce to that address; on the
    # appliance localhost always resolves to itself and the bounce
    # self-delivers into port 25, spinning until the MTA's loop
    # detection kills it (observed live: "Routing loop detected"). A
    # null sender (MAIL FROM:<>) cannot be bounced — the header From:
    # stays human-facing, the envelope is for the MTA.
    from compendium.notify import consumers

    sent = {}

    class _FakeSMTP:
        def __init__(self, host, port, timeout=0):
            sent["target"] = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def sendmail(self, from_addr, to_addrs, msg):
            sent["from"] = from_addr
            sent["to"] = to_addrs
            sent["msg"] = msg

    monkeypatch.setattr(consumers.smtplib, "SMTP", _FakeSMTP)
    transport = consumers.make_smtp_transport("127.0.0.1", 587)
    transport("nurse@hospital.lan", consumers.build_rfc822(
        "nurse@hospital.lan", "hello"))
    assert sent["from"] == ""
    assert sent["to"] == ["nurse@hospital.lan"]
    assert b"From: arca-notify@localhost" in sent["msg"]
