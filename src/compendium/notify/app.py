"""arca-notify: one ``send()`` API in front of the dispatch queue.

``POST /send {to, message, urgency}`` — the only endpoint packs call.

``to`` has two forms (design: "to semantics"):

1. an **identity user** (a Kanidm person name) — resolved through
   arca-notify's own channel table, written by the arca-people page.
   This form is refused LOUDLY when the identity pack is absent: a
   structured 422 naming the missing identity pack (Review Focus 5), so
   a caller learns it must use free-form addresses instead of silently
   mis-queueing. With identity present, an unknown person is likewise a
   structured 422 naming the person.
2. a **free-form address** (email or phone) — always accepted, identity
   present or not; patients live in the EMR, not the IdP, so most
   reminder recipients are free-form. The channel is inferred (email ->
   smtp, phone -> gsm-sms, the latter landing on the inert transport).

The library stays open: the app carries no authentication of its own;
the trusted-LAN posture is the appliance's (the MTA's ingress posture is
documented in smtpd.conf.tmpl).
"""

import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .channels import ChannelStore
from .queue import URGENCIES, DispatchQueue

log = logging.getLogger("compendium.notify")

#: A bare phone number: optional leading +, digits with common
#: separators. Anything else that is not an email address and not a
#: person name is unrouteable.
_PHONE_RE = re.compile(r"\+?[0-9][0-9 ().-]*$")


def _error(status, code, **fields):
    body = {"error": {"code": code}}
    body["error"].update(fields)
    return JSONResponse(status_code=status, content=body)


def create_app(queue_db_path, *, identity_present: bool) -> FastAPI:
    queue = DispatchQueue(queue_db_path)
    channels = ChannelStore(queue_db_path)

    @asynccontextmanager
    async def lifespan(app):
        yield
        queue.close()
        channels.close()

    app = FastAPI(title="arca-notify", lifespan=lifespan)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "identity_present": identity_present}

    @app.post("/send")
    async def send(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            return _error(422, "bad_json",
                          detail="request body must be a JSON object")
        if not isinstance(payload, dict):
            return _error(422, "bad_json",
                          detail="request body must be a JSON object")
        to = payload.get("to")
        message = payload.get("message")
        urgency = payload.get("urgency", "normal")
        fields = {}
        if not isinstance(to, str) or not to.strip():
            fields["to"] = "a recipient is required"
        if not isinstance(message, str) or not message.strip():
            fields["message"] = "a message is required"
        if urgency not in URGENCIES:
            fields["urgency"] = f"must be one of: {' / '.join(URGENCIES)}"
        if fields:
            return _error(422, "invalid_request", fields=fields)

        to = to.strip()
        if "@" in to:
            row_id = queue.enqueue(to, message, urgency, "smtp")
            return {"queued": True, "id": row_id}
        if _PHONE_RE.fullmatch(to):
            row_id = queue.enqueue(to, message, urgency, "gsm-sms")
            return {"queued": True, "id": row_id}

        # Not a free-form address: an identity user. This form only
        # exists when the identity pack is installed.
        if not identity_present:
            return _error(
                422, "identity_pack_absent",
                missing_pack="identity",
                detail="the identity pack is not installed on this "
                       "appliance, so 'to' cannot name a person — use a "
                       "free-form email address or phone number",
            )
        person = channels.resolve(to)
        if person is None:
            return _error(422, "person_unknown", person=to,
                          detail="no person with this name and no "
                                 "notification channels on file")
        ids = []
        if person["email"]:
            ids.append(queue.enqueue(person["email"], message, urgency,
                                     "smtp"))
        if person["phone"]:
            ids.append(queue.enqueue(person["phone"], message, urgency,
                                     "gsm-sms"))
        if not ids:
            return _error(422, "person_no_channels", person=to,
                          detail="this person has no notification "
                                 "channels on file")
        return {"queued": True, "ids": ids}

    return app
