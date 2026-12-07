"""arca-notify-mda: the OpenSMTPD pipe that bridges LAN mail into the
dispatch queue (EMR-originated mail is first-class queue traffic).

OpenSMTPD hands the accepted message's RFC822 bytes on stdin; this pipe
parses them with the stdlib ``email`` package and enqueues a
``channel=smtp`` row. One rejected message must never stall ingress:
Review Focus 4 (binding) — malformed input (bad headers, empty body,
oversize) becomes a ``rejected`` queue row plus a stderr log line, the
pipe exits 0 ALWAYS (a non-zero exit would make smtpd treat the pipe as
broken and retry the message forever), and the NEXT valid message still
enqueues.

The 1 MB cap bounds what one pipe invocation must buffer; oversize mail
is rejected the same way as malformed mail.

Envelope note: the queue row's recipient is the message's To: header —
the right audit identity for EMR reminder mail, which is addressed in
the headers it generates. OpenSMTPD's pipe action DOES expose the
envelope (argv expansion, e.g. ``%{recipient}``); using the header is a
deliberate choice today, with envelope-recipient fidelity recorded as a
follow-up (multi-recipient mail then resolves per-recipient rows).
"""

import email
import email.policy
import logging
import os
import sys

from .queue import DEFAULT_QUEUE_DB, DispatchQueue

log = logging.getLogger("compendium.notify.mda")

MAX_MESSAGE_BYTES = 1024 * 1024


class MessageRejected(ValueError):
    """The pipe input is not acceptable queue traffic."""


def parse_message(data: bytes):
    """RFC822 bytes -> (recipient, message text). Raises
    MessageRejected for every malformed shape; never raises otherwise."""
    if not data.strip():
        raise MessageRejected("empty message")
    if len(data) > MAX_MESSAGE_BYTES:
        raise MessageRejected(
            f"message is {len(data)} bytes, over the "
            f"{MAX_MESSAGE_BYTES}-byte pipe cap"
        )
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
        to = (msg.get("To") or "").strip()
        sender = (msg.get("From") or "").strip()
        if not to:
            raise MessageRejected("missing To: header")
        if not sender:
            raise MessageRejected("missing From: header")
        body_part = msg.get_body(preferencelist=("plain", "html"))
        if body_part is not None:
            try:
                body = body_part.get_content()
            except (LookupError, UnicodeDecodeError, ValueError):
                # Unknown or lying charset: keep the text, lose nothing
                # to a decode failure — normalize at this boundary.
                payload = body_part.get_payload(decode=True) or b""
                body = payload.decode("utf-8", errors="replace")
        else:
            payload = msg.get_payload()
            body = payload if isinstance(payload, str) else ""
        if not body.strip():
            raise MessageRejected("empty body")
        subject = (msg.get("Subject") or "").strip()
    except MessageRejected:
        raise
    except Exception as exc:
        raise MessageRejected(f"unparseable RFC822: {exc}") from exc
    text = f"{subject}\n\n{body}" if subject else body
    return to, text


def process_message(data: bytes, queue) -> str:
    """Enqueue one pipe message. NEVER raises (Review Focus 4): rejected
    input still lands as a rejected row plus a stderr log line. Returns
    'queued' or 'rejected'."""
    try:
        to, text = parse_message(data)
        queue.enqueue(to=to, message=text, urgency="normal", channel="smtp")
        return "queued"
    except MessageRejected as exc:
        _record_rejection(queue, str(exc), sender=_parse_from(data),
                          size=len(data))
        return "rejected"
    except Exception:
        log.exception("unexpected error handling message; rejecting")
        _record_rejection(queue, "internal error", sender=_parse_from(data),
                          size=len(data))
        return "rejected"


def _parse_from(data):
    """The sender address where it is cheaply parseable — for rejected
    rows only, and never the body: enough context to audit a refusal
    without storing message content."""
    try:
        head = email.message_from_bytes(data[:65536],
                                        policy=email.policy.default)
        return (head.get("From") or "").strip()
    except (email.errors.MessageError, LookupError, ValueError):
        return ""


def _record_rejection(queue, reason, sender="", size=0):
    context = f"[rejected by arca-notify-mda: {reason}; " \
              f"from={sender or 'unknown'}; {size} bytes]"
    try:
        queue.reject(to="", message=context, channel="smtp")
    except Exception:
        # The queue itself is unreachable: the log line is all we have.
        log.exception("could not write the rejected row")
    log.warning("rejected message: %s", reason)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="arca-notify-mda: %(levelname)s: %(message)s",
        force=True,
    )
    queue = DispatchQueue(os.environ.get("ARCA_NOTIFY_QUEUE",
                                         DEFAULT_QUEUE_DB))
    try:
        # +1 so an exactly-at-cap message still parses and only true
        # oversize input is rejected.
        data = sys.stdin.buffer.read(MAX_MESSAGE_BYTES + 1)
        process_message(data, queue)
    except Exception:
        # The one thing that must never happen is a non-zero exit: smtpd
        # would treat the pipe as failed and retry forever. Log and
        # exit 0 so the NEXT valid message still gets through.
        log.exception("fatal error; exiting 0 so smtpd keeps piping to us")
    finally:
        queue.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
