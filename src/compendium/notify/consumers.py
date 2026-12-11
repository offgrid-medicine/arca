"""Queue consumers: smtp now, gsm-sms and meshtastic inert.

Each consumer handles claimed rows for one channel:

- **smtp** relays through the appliance's own OpenSMTPD submission port
  (localhost:587). The WAN gate binds here, not in the MTA: while
  ``wan_relay`` is false (the default), a recipient domain that is not in
  ``local_domains`` (the appliance's own domains, from the pack config)
  becomes a ``rejected`` row plus a log line — never a relay attempt. An
  appliance that relays to arbitrary external addresses is an open-relay
  risk, so relaying out is deployer-gated in BOTH places (this gate and
  the commented-out relay action in smtpd.conf) and off by default.
- **gsm-sms / meshtastic** are defined transports without hardware: the
  consumer logs and requeues with backoff, so urgent rows for a future
  modem stay alive in the queue instead of failing. The routing policy
  (urgent -> SMS once it exists) is config surface, inert until the
  transports land.

The smtp transport is an injectable callable ``(to, message) -> None``;
the default speaks smtplib to localhost:587. Tests inject a stub — the
suite never touches the network.
"""

import logging
import smtplib
import tomllib
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

log = logging.getLogger("compendium.notify")

INERT_CHANNELS = ("gsm-sms", "meshtastic")


@dataclass(frozen=True)
class NotifyConfig:
    """The notify pack config (/etc/arca/notify.toml shape)."""

    wan_relay: bool = False
    local_domains: tuple[str, ...] = ()
    relay_host: str = "127.0.0.1"
    relay_port: int = 587
    inert_requeue_seconds: int = 300
    # Routing policy for transports that do not exist yet: once a GSM
    # modem or the comms pack lands, urgent rows fan out to SMS and the
    # mesh becomes the offline fallback. Present now (config surface),
    # inert until then.
    routing_policy: tuple[str, ...] = ("urgent: gsm-sms",
                                       "fallback: meshtastic")


def load_config(path=None) -> NotifyConfig:
    """Read the pack config; missing file -> all defaults (WAN gate on,
    no local domains)."""
    if path is None:
        return NotifyConfig()
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return NotifyConfig(
        wan_relay=bool(data.get("wan_relay", False)),
        local_domains=tuple(str(d).lower()
                            for d in data.get("local_domains", ())),
        relay_host=str(data.get("relay_host", "127.0.0.1")),
        relay_port=int(data.get("relay_port", 587)),
        inert_requeue_seconds=int(data.get("inert_requeue_seconds", 300)),
    )


def build_rfc822(to, message) -> "EmailMessage":
    """Build a valid RFC822 message for one queue row: the recipient
    becomes the To: header (IN-R4(d): a bare payload with no headers is
    not submittable mail), the row's text is the body. EmailMessage
    MIME-encodes non-ASCII text (accented Spanish bodies are common —
    this must never raise UnicodeEncodeError) and the transport submits
    the serialized form."""
    msg = EmailMessage()
    msg["To"] = to
    msg["From"] = "arca-notify@localhost"
    msg["Subject"] = "arca-notify message"
    msg.set_content(message)
    return msg


def make_smtp_transport(host, port):
    """The default smtp relay: submit back into the appliance's own
    OpenSMTPD on localhost:587 (store-and-forward posture — the queue is
    the audit trail, the MTA owns delivery and its spool/retry).

    The envelope sender is NULL (MAIL FROM:<>): T7 live verify — with a
    concrete sender (arca-notify@localhost) a failed LAN delivery makes
    the MTA bounce to that address, localhost always resolves to the
    appliance itself, and the bounce self-delivers into port 25 and spins
    until OpenSMTPD's loop detection kills it (observed live: "Routing
    loop detected"). A null sender cannot be bounced — failed LAN
    deliveries die in the MTA's spool with the queue row already
    'dispatched', and the operator's path is the spool, not a bounce
    storm. (The header From: stays arca-notify@localhost — headers are
    for humans, the envelope is for the MTA.)"""

    def transport(to, message):
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.sendmail("", [to], message.as_bytes())

    return transport


def dispatch_row(row, queue, config, smtp_transport=None) -> str:
    """Handle one claimed row. Returns the outcome: 'dispatched',
    'rejected', 'retrying', or 'requeued'. Never raises for expected
    failure shapes — the row always lands in a terminal/queued state."""
    channel = row["channel"]
    if channel == "smtp":
        return _dispatch_smtp(row, queue, config, smtp_transport)
    if channel in INERT_CHANNELS:
        log.info(
            "channel %r is inert (transport not installed yet); requeueing "
            "row %s with backoff (routing policy: %s)",
            channel, row["id"], "; ".join(config.routing_policy),
        )
        queue.requeue(row["id"],
                      delay_seconds=config.inert_requeue_seconds)
        return "requeued"
    log.warning("unknown channel %r; rejecting row %s", channel, row["id"])
    queue.finish(row["id"], "rejected")
    return "rejected"


def _dispatch_smtp(row, queue, config, smtp_transport):
    to = row["to"]
    domain = to.rsplit("@", 1)[-1].strip().lower() if "@" in to else ""
    if not config.wan_relay and domain not in config.local_domains:
        log.warning(
            "WAN relay is disabled (wan_relay = false); refusing external "
            "recipient domain %r for row %s — rejected, not relayed",
            domain, row["id"],
        )
        queue.finish(row["id"], "rejected")
        return "rejected"
    transport = smtp_transport or make_smtp_transport(config.relay_host,
                                                      config.relay_port)
    try:
        transport(to, build_rfc822(to, row["message"]))
    except Exception:
        log.warning(
            "smtp relay via %s:%s failed for row %s; retry with backoff",
            config.relay_host, config.relay_port, row["id"], exc_info=True,
        )
        queue.retry(row["id"])
        return "retrying"
    queue.ack(row["id"])
    return "dispatched"


def dispatch_pending(queue, config, limit=50, smtp_transport=None) -> dict:
    """Claim up to ``limit`` due rows and dispatch each. Returns a count
    per outcome."""
    outcomes = {}
    for row in queue.claim_due(limit):
        result = dispatch_row(row, queue, config,
                              smtp_transport=smtp_transport)
        outcomes[result] = outcomes.get(result, 0) + 1
    return outcomes
