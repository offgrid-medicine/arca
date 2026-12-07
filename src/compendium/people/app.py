"""arca-people: the people-admin service (separate FastAPI app, port 8084).

Kanidm-fronted administration for people, groups, credential resets, and
notify-channel capture — deliberately NOT a hub route: the hub stays
login-free forever (Global Constraints), so this is its own OIDC-gated app
that operators open from the hub's Administration card.

Security posture (Review Focus 3, binding): EVERY admin route sits on an
APIRouter guarded by the `require_admin` dependency. No session → a page
GET answers 302 to the Kanidm authorize URL (never a rendered page), an
API POST answers 401 JSON. A session exists only after a full OIDC
code+PKCE handshake whose id_token verifies against Kanidm's JWKS, and the
session is an ADMIN session only while the directory says the user is in
the admin group — checked on every request, so a revoked admin loses
access immediately. tests/test_people.py walks the whole route table
adversarially.

Notify boundary: `channel_writer` is the callable Task 5 (arca-notify)
will wire to its channel upsert — signature
``channel_writer(person_id, email, phone)``. This package never imports
compendium.notify (it does not exist yet); when no writer is configured
the save succeeds and the page says plainly that channels are not being
stored. A writer that raises never breaks a person save: the edit is
kept, the failure is logged, and the page says the channel could not be
saved.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from compendium.people.kanidm_client import KanidmError, PeopleDirectory
from compendium.people.oidc import (
    OidcConfig,
    OidcError,
    SessionSigner,
    build_authorize_url,
    exchange_code,
    fetch_jwks,
    new_state,
    pkce_pair,
    validate_id_token,
)
from compendium.people.qr import QrCapacityError, qr_svg

log = logging.getLogger("compendium.people")

LANGS = ("en", "es")

#: The Kanidm group whose members may use this service. The identity
#: installer creates this group on the appliance (T7 live-verifies the
#: bootstrap against the pinned Kanidm build).
ADMIN_GROUP = "admins"

SESSION_COOKIE = "arca_people_session"
PENDING_COOKIE = "arca_people_oidc"

#: Absolute lifetime of an admin session: the cookie payload carries an
#: `exp` claim (unix seconds) minted at login; require_admin refuses
#: expired and exp-less sessions outright — a stolen cookie (the service
#: speaks http on the LAN) is replayable for hours, never indefinitely.
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60  # 12 hours

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")

# Channel writer boundary Task 5 (arca-notify) implements: records the
# person's notification channels. person_id is the directory name; email
# and phone may be None.
ChannelWriter = Callable[[str, str | None, str | None], None]

STRINGS: dict[str, dict[str, str]] = {
    "site_title": {"en": "ARCA People", "es": "ARCA Personas"},
    "people_heading": {"en": "People", "es": "Personas"},
    "people_intro": {
        "en": "Everyone who can sign in to this appliance. Choose a person "
        "to edit their details, groups, or credentials.",
        "es": "Todas las personas que pueden iniciar sesión en este "
        "equipo. Elija una persona para editar sus datos, grupos o "
        "credenciales.",
    },
    "new_person": {"en": "New person", "es": "Nueva persona"},
    "column_name": {"en": "Username", "es": "Nombre de usuario"},
    "column_displayname": {"en": "Display name", "es": "Nombre para mostrar"},
    "column_email": {"en": "Email", "es": "Correo electrónico"},
    "column_groups": {"en": "Groups", "es": "Grupos"},
    "person_name": {"en": "Username", "es": "Nombre de usuario"},
    "person_name_help": {
        "en": "Lowercase letters, digits, dashes and underscores.",
        "es": "Letras minúsculas, números, guiones y guiones bajos.",
    },
    "person_displayname": {"en": "Display name", "es": "Nombre para mostrar"},
    "person_email": {"en": "Email", "es": "Correo electrónico"},
    "person_phone": {"en": "Phone (optional)", "es": "Teléfono (opcional)"},
    "save_person": {"en": "Save", "es": "Guardar"},
    "cancel": {"en": "Cancel", "es": "Cancelar"},
    "edit_person": {"en": "Edit person", "es": "Editar persona"},
    "groups_heading": {"en": "Group membership", "es": "Pertenencia a grupos"},
    "add_to_group": {"en": "Add", "es": "Añadir"},
    "remove_from_group": {"en": "Remove", "es": "Quitar"},
    "member": {"en": "member", "es": "miembro"},
    "reset_credential": {
        "en": "Reset credentials",
        "es": "Restablecer credenciales",
    },
    "reset_intro": {
        "en": "The person opens this link to set a new password and "
        "enrol a second factor. The link works once and expires — show it "
        "to them directly or scan the code.",
        "es": "La persona abre este enlace para crear una contraseña "
        "nueva y registrar un segundo factor. El enlace funciona una vez y "
        "caduca — muéstreselo directamente o escanee el código.",
    },
    "sign_out": {"en": "Sign out", "es": "Cerrar sesión"},
    "language_toggle": {"en": "Español", "es": "English"},
    "not_authorized_heading": {"en": "Not authorized", "es": "No autorizado"},
    "not_authorized_body": {
        "en": "Your account signed in, but it is not in the administrator "
        "group. Ask another administrator to add you.",
        "es": "Su cuenta inició sesión, pero no pertenece al grupo de "
        "administradores. Pida a otro administrador que le añada.",
    },
    "oidc_error_heading": {
        "en": "Sign-in did not finish",
        "es": "El inicio de sesión no se completó",
    },
    "oidc_error_body": {
        "en": "The identity provider could not sign you in (the link may "
        "have expired). Try again.",
        "es": "El proveedor de identidad no pudo iniciar su sesión (el "
        "enlace puede haber caducado). Inténtelo de nuevo.",
    },
    "person_not_found": {
        "en": "That person was not found.",
        "es": "No se encontró esa persona.",
    },
    "directory_unavailable": {
        "en": "The directory is not answering. Try again in a moment.",
        "es": "El directorio no responde. Inténtelo de nuevo en un momento.",
    },
    "field_required": {
        "en": "A username and a display name are required.",
        "es": "Se requieren un nombre de usuario y un nombre para mostrar.",
    },
    "field_name_invalid": {
        "en": "The username may only contain lowercase letters, digits, "
        "dashes and underscores.",
        "es": "El nombre de usuario solo puede contener letras "
        "minúsculas, números, guiones y guiones bajos.",
    },
    "note_channel_saved": {
        "en": "Notification channel saved (email/phone).",
        "es": "Canal de notificación guardado (correo/teléfono).",
    },
    "note_notify_absent": {
        "en": "The notify pack is not installed: notification channels "
        "are not being stored.",
        "es": "El paquete de notificaciones no está instalado: los "
        "canales de notificación no se están guardando.",
    },
    "note_channel_error": {
        "en": "The notification channel could not be saved — see the "
        "server log.",
        "es": "No se pudo guardar el canal de notificación — consulte el "
        "registro del servidor.",
    },
    "note_no_channels": {
        "en": "No notification channels captured — the email and phone "
        "were both empty.",
        "es": "No se capturaron canales de notificación: el correo y el "
        "teléfono estaban vacíos.",
    },
    "qr_unavailable": {
        "en": "This link is too long for a QR code — copy it manually.",
        "es": "Este enlace es demasiado largo para un código QR — "
        "cópielo manualmente.",
    },
    "back_to_people": {"en": "All people", "es": "Todas las personas"},
}


def _clamp_lang(lang: str) -> str:
    return lang if lang in LANGS else "en"


def _other_lang(lang: str) -> str:
    return "es" if lang == "en" else "en"


class LoginRequired(Exception):
    """Internal control flow: the 302 + pending cookie live on the
    response carried by the exception."""

    def __init__(self, response):
        super().__init__("redirecting to the identity provider")
        self.response = response


class Forbidden(Exception):
    """Authenticated but not in the admin group."""


def create_app(
    *,
    kanidm: PeopleDirectory,
    oidc_config: OidcConfig,
    channel_writer: ChannelWriter | None = None,
    templates_dir: Path | str | None = None,
    session_secret: bytes | None = None,
    admin_group: str = ADMIN_GROUP,
    session_max_age_seconds: int = SESSION_MAX_AGE_SECONDS,
    check_account_valid: bool = True,
) -> FastAPI:
    app = FastAPI(title="arca-people")
    package_dir = Path(__file__).parent
    templates = Jinja2Templates(
        directory=str(templates_dir or package_dir / "templates")
    )
    app.mount(
        "/static",
        StaticFiles(directory=package_dir / "static"),
        name="static",
    )
    if session_secret is None:
        # Dev/test default: a random per-process key (sessions reset on
        # restart). The appliance uses a persisted root-only key via
        # __main__ --session-secret-file.
        session_secret = os.urandom(32)
        log.warning(
            "arca-people: no session secret configured; using a random "
            "per-process key (sessions reset on restart)"
        )
    signer = SessionSigner(session_secret)

    def base_context(request: Request, lang: str) -> dict:
        query = dict(request.query_params)
        query["lang"] = _other_lang(lang)
        return {
            "request": request,
            "lang": lang,
            "t": lambda key: STRINGS[key][lang],
            "toggle_url": f"{request.url.path}?{urlencode(query)}",
        }

    def login_redirect(request: Request) -> RedirectResponse:
        """302 to the Kanidm authorize URL with a fresh state/PKCE pending
        cookie (HttpOnly, signed)."""
        state = new_state()
        verifier, challenge = pkce_pair()
        response = RedirectResponse(
            build_authorize_url(oidc_config, state, challenge),
            status_code=302,
        )
        response.set_cookie(
            PENDING_COOKIE,
            signer.dumps({"state": state, "verifier": verifier}),
            httponly=True,
            samesite="lax",
            path="/",
        )
        return response

    def session_expired(session: dict) -> bool:
        """Absolute expiry, checked on every request. A session without
        a well-formed `exp` is treated as expired (fail closed)."""
        exp = session.get("exp")
        return not isinstance(exp, (int, float)) or exp <= time.time()

    async def require_admin(request: Request) -> str:
        """The gate every admin route sits behind (Review Focus 3)."""
        session = signer.loads(request.cookies.get(SESSION_COOKIE))
        if session is not None and session_expired(session):
            session = None
            expired = True
        else:
            expired = False
        if session is None:
            if request.method in ("GET", "HEAD"):
                redirect = login_redirect(request)
                if expired:
                    # Explicitly clear the dead cookie so the browser does
                    # not keep replaying it until its own expiry.
                    redirect.delete_cookie(SESSION_COOKIE, path="/")
                raise LoginRequired(redirect)
            raise HTTPException(status_code=401, detail="authentication required")
        user = session.get("user")
        if not user or not kanidm.person_in_group(user, admin_group):
            log.warning(
                "arca-people: %r is not in the %r group — refusing %s %s",
                user,
                admin_group,
                request.method,
                request.url.path,
            )
            raise Forbidden()
        if (
            check_account_valid
            and hasattr(kanidm, "person_is_active")
            and not kanidm.person_is_active(user)
        ):
            log.warning(
                "arca-people: %r is no longer an active account — "
                "refusing %s %s",
                user,
                request.method,
                request.url.path,
            )
            raise Forbidden()
        return user

    @app.exception_handler(LoginRequired)
    async def login_required_handler(request: Request, exc: LoginRequired):
        return exc.response

    @app.exception_handler(Forbidden)
    async def forbidden_handler(request: Request, exc: Forbidden):
        lang = _clamp_lang(request.query_params.get("lang", "en"))
        return templates.TemplateResponse(
            request,
            "forbidden.html",
            base_context(request, lang),
            status_code=403,
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        if exc.status_code == 401:
            return JSONResponse(status_code=401, content={"detail": exc.detail})
        return JSONResponse(
            status_code=exc.status_code, content={"detail": str(exc.detail)}
        )

    @app.exception_handler(KanidmError)
    async def kanidm_error_handler(request: Request, exc: KanidmError):
        log.error("arca-people: directory error: %s", exc)
        lang = _clamp_lang(request.query_params.get("lang", "en"))
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                **base_context(request, lang),
                "message": STRINGS["directory_unavailable"][lang],
            },
            status_code=503,
        )

    async def _form(request: Request) -> dict[str, str]:
        """Parse an application/x-www-form-urlencoded body without
        python-multipart (the wave's only new dependency is authlib; the
        admin forms are simple urlencoded fields)."""
        body = (await request.body()).decode("utf-8", errors="replace")
        return {
            key: values[-1]
            for key, values in parse_qs(body).items()
            if values
        }

    def capture_channel(person_id: str, email: str, phone: str) -> str:
        """Persist notify channels if a writer is wired; the person save
        NEVER fails because of the channel write. States: "saved",
        "absent" (channels given, no notify pack), "error" (writer raised),
        "none" (nothing to capture — the writer is NOT called)."""
        if not email and not phone:
            return "none"
        if channel_writer is None:
            return "absent"
        try:
            channel_writer(person_id, email or None, phone or None)
        except Exception:
            log.exception("arca-people: channel writer failed for %r", person_id)
            return "error"
        return "saved"

    def saved_url(name: str, channel: str) -> str:
        suffix = "" if channel == "saved" else f"&channel={channel}"
        return f"/persons/{name}?saved=1{suffix}"

    # --- OIDC routes (public: they ARE the login) -------------------------

    @app.get("/auth/login")
    def auth_login(request: Request):
        return login_redirect(request)

    @app.get("/auth/callback")
    async def auth_callback(request: Request, code: str = "", state: str = ""):
        lang = _clamp_lang(request.query_params.get("lang", "en"))
        pending = signer.loads(request.cookies.get(PENDING_COOKIE))
        if pending is None or not code or state != pending.get("state"):
            return _oidc_failure(request, lang, "state mismatch or stale login")
        try:
            tokens = await exchange_code(oidc_config, code, pending["verifier"])
            jwks = await fetch_jwks(oidc_config)
            claims = validate_id_token(oidc_config, tokens["id_token"], jwks)
        except (OidcError, KeyError):
            return _oidc_failure(request, lang, "token exchange or verification failed")
        user = claims.get("preferred_username") or claims.get("sub")
        if not user:
            return _oidc_failure(request, lang, "token carried no username")
        if not kanidm.person_in_group(user, admin_group):
            log.warning(
                "arca-people: %r signed in but is not in the %r group",
                user,
                admin_group,
            )
        response = RedirectResponse("/", status_code=302)
        response.set_cookie(
            SESSION_COOKIE,
            signer.dumps(
                {"user": user, "exp": int(time.time()) + session_max_age_seconds}
            ),
            httponly=True,
            samesite="lax",
            path="/",
        )
        response.delete_cookie(PENDING_COOKIE, path="/")
        return response

    def _oidc_failure(request: Request, lang: str, reason: str) -> HTMLResponse:
        # Log the path and failure class only: the full callback URL
        # carries the one-time `code` and `state` — secrets in logs.
        log.warning(
            "arca-people: OIDC callback failed: %s (%s)", reason, request.url.path
        )
        return templates.TemplateResponse(
            request,
            "oidc_error.html",
            base_context(request, lang),
            status_code=400,
        )

    @app.get("/auth/logout")
    def auth_logout():
        response = RedirectResponse("/", status_code=302)
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(PENDING_COOKIE, path="/")
        return response

    # --- Admin routes: every route registered with the require_admin
    # dependency directly on the app, so app.routes honestly lists the
    # full guarded surface (tests walk it adversarially). -------------------

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def person_list(request: Request, lang: str = "en"):
        lang = _clamp_lang(lang)
        persons = [
            {
                "name": name,
                "displayname": state.attrs.get("displayname") or name,
                "email": state.attrs.get("mail") or "",
                "groups": state.groups,
            }
            for name, state in sorted(kanidm.list_persons().items())
        ]
        return templates.TemplateResponse(
            request,
            "index.html",
            {**base_context(request, lang), "persons": persons},
        )

    @app.get("/persons/new", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def person_new(request: Request, lang: str = "en"):
        lang = _clamp_lang(lang)
        return templates.TemplateResponse(
            request,
            "person_form.html",
            {**base_context(request, lang), "person": None, "error": None},
        )

    @app.post("/persons", dependencies=[Depends(require_admin)])
    async def person_create(request: Request, lang: str = "en"):
        lang = _clamp_lang(lang)
        form = await _form(request)
        name = form.get("name", "").strip()
        displayname = form.get("displayname", "").strip()
        email = form.get("email", "").strip()
        phone = form.get("phone", "").strip()
        error = None
        if not name or not displayname:
            error = STRINGS["field_required"][lang]
        elif not _NAME_RE.match(name):
            error = STRINGS["field_name_invalid"][lang]
        if error:
            return templates.TemplateResponse(
                request,
                "person_form.html",
                {
                    **base_context(request, lang),
                    "person": {"name": name, "displayname": displayname,
                               "email": email, "phone": phone},
                    "error": error,
                },
                status_code=400,
            )
        kanidm.create_person(name, displayname, email)
        channel = capture_channel(name, email, phone)
        return RedirectResponse(saved_url(name, channel), status_code=302)

    def _get_person(name: str):
        return kanidm.list_persons().get(name)

    def _person_missing(request: Request, lang: str) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                **base_context(request, lang),
                "message": STRINGS["person_not_found"][lang],
            },
            status_code=404,
        )

    @app.get("/persons/{name}", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def person_edit(
        request: Request, name: str, lang: str = "en",
        saved: str = "", channel: str = "",
    ):
        lang = _clamp_lang(lang)
        state = _get_person(name)
        if state is None:
            return _person_missing(request, lang)
        note = None
        if saved:
            if channel == "error":
                note = STRINGS["note_channel_error"][lang]
            elif channel == "none":
                note = STRINGS["note_no_channels"][lang]
            elif channel_writer is None:
                note = STRINGS["note_notify_absent"][lang]
            else:
                note = STRINGS["note_channel_saved"][lang]
        memberships = {
            group: name in state.groups for group in kanidm.list_groups()
        }
        return templates.TemplateResponse(
            request,
            "person_edit.html",
            {
                **base_context(request, lang),
                "person": {
                    "name": name,
                    "displayname": state.attrs.get("displayname") or name,
                    "email": state.attrs.get("mail") or "",
                    "phone": "",
                },
                "memberships": memberships,
                "note": note,
            },
        )

    @app.post("/persons/{name}", dependencies=[Depends(require_admin)])
    async def person_update(request: Request, name: str, lang: str = "en"):
        lang = _clamp_lang(lang)
        if _get_person(name) is None:
            return _person_missing(request, lang)
        form = await _form(request)
        displayname = form.get("displayname", "").strip()
        email = form.get("email", "").strip()
        phone = form.get("phone", "").strip()
        updates: dict[str, str] = {}
        if displayname:
            updates["displayname"] = displayname
        if email:
            updates["mail"] = email
        if updates:
            kanidm.update_attrs(name, updates)
        channel = capture_channel(name, email, phone)
        return RedirectResponse(saved_url(name, channel), status_code=302)

    @app.post("/persons/{name}/groups", dependencies=[Depends(require_admin)])
    async def person_group_toggle(request: Request, name: str, lang: str = "en"):
        lang = _clamp_lang(lang)
        form = await _form(request)
        group = form.get("group", "").strip()
        action = form.get("action", "").strip()
        if group and action in ("add", "remove"):
            kanidm.set_membership(group, name, action == "add")
        return RedirectResponse(f"/persons/{name}", status_code=302)

    @app.get("/persons/{name}/reset", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def person_reset(request: Request, name: str, lang: str = "en"):
        lang = _clamp_lang(lang)
        if _get_person(name) is None:
            return _person_missing(request, lang)
        link = kanidm.reset_credential_link(name)
        try:
            svg = qr_svg(link)
        except QrCapacityError:
            # The link exceeds the largest symbol; the flow must not break
            # — the link renders as text with a plain-language note.
            log.warning(
                "arca-people: reset link for %r is too long for a QR code",
                name,
            )
            svg = None
        return templates.TemplateResponse(
            request,
            "reset.html",
            {
                **base_context(request, lang),
                "person_name": name,
                "reset_link": link,
                "qr_svg": svg,
            },
        )


    return app
