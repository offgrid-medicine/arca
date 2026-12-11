"""Uvicorn entry point: ``python -m compendium.people``.

Wires the thin Kanidm client (service-account token from the root-only
file the identity installer writes), the OIDC flow against Kanidm, and
the optional notify channel writer. Everything the appliance needs is
flag- or file-driven so the service stays one unit away from the pack
install scripts (the arca-people unit lands with the Task 7 VM wiring,
like the university pack's port forward).

Port discipline: the default is 8084 — EXPLICITLY not 8083, which is
Kolibri's ZIP_CONTENT_PORT (Global Constraints, ports). The guard test
(tests/test_people.py) pins this constant.
"""

import argparse
import os
import sys
from pathlib import Path

import uvicorn

from compendium.people.app import create_app
from compendium.people.kanidm_client import KanidmDirectory
from compendium.people.oidc import OidcConfig

#: The people service binds 8084 — NOT 8083 (Kolibri's ZIP_CONTENT_PORT;
#: see Global Constraints). The guard test asserts both.
DEFAULT_PORT = 8084
DEFAULT_HOST = "0.0.0.0"

DEFAULT_KANIDM_URL = "https://127.0.0.1:8443"
DEFAULT_TOKEN_FILE = "/etc/arca/kanidm-service-account"
DEFAULT_CA_CERT = "/etc/arca/kanidm/ca.pem"
DEFAULT_SESSION_SECRET_FILE = "/etc/arca/people-session-key"
DEFAULT_OIDC_CLIENT_ID = "arca-people"
# The arca-notify dispatch queue (notify pack, Task 5): the channel
# writer the person form saves through is wired when the notify pack has
# installed its queue db. person_id passed to the writer is the Kanidm
# person name.
DEFAULT_QUEUE_DB = "/var/lib/arca-notify/queue.db"

PEOPLE_PACKAGE_DIR = Path(__file__).parent


def build_channel_writer(queue_db: Path):
    """The arca-people -> arca-notify bridge: the real
    ``channel_writer(person_id, email, phone)`` callable backed by the
    notify pack's channel table, or None when the notify pack has not
    installed its queue db (the person page then says channels are not
    being stored — its existing 'absent' state)."""
    if not queue_db.exists():
        return None
    from compendium.notify.channels import make_channel_writer

    return make_channel_writer(queue_db)


def _read_secret_file(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SystemExit(f"arca-people: cannot read {what} at {path}: {exc}")


def _load_or_create_session_secret(path: Path) -> bytes:
    """The signing key for the session cookie. Persisted root-only at
    install time so sessions survive restarts; created on first start
    (0o600) when the installer has not placed it yet."""
    if path.exists():
        return _read_secret_file(path, "session secret").encode("utf-8")
    import secrets

    secret = secrets.token_urlsafe(48).encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(secret)
    return secret


def main() -> None:
    parser = argparse.ArgumentParser(prog="compendium.people")
    parser.add_argument("--kanidm-url", default=None,
                        help="Kanidm base URL the service talks to; "
                        "defaults to https://<site-domain>:8443, or "
                        f"{DEFAULT_KANIDM_URL} without --site-domain")
    parser.add_argument("--site-domain", default=None,
                        help="the appliance site domain (from appliance.yaml); "
                        "used to build the kanidm URL and the OIDC redirect "
                        "when those are not given explicitly")
    parser.add_argument("--token-file", type=Path, default=Path(DEFAULT_TOKEN_FILE),
                        help="root-only service-account token file "
                        "(default: /etc/arca/kanidm-service-account)")
    parser.add_argument("--ca-cert", type=Path, default=Path(DEFAULT_CA_CERT),
                        help="per-site CA for Kanidm TLS verification")
    parser.add_argument("--oidc-client-id", default=DEFAULT_OIDC_CLIENT_ID,
                        help="the Kanidm OAuth2 client representing this "
                        "service (default: arca-people)")
    parser.add_argument("--oidc-client-secret", default=None,
                        help="client secret; defaults to the "
                        "ARCA_PEOPLE_OIDC_SECRET environment variable")
    parser.add_argument("--redirect-uri", default=None,
                        help="public callback URL; defaults to "
                        "http://<site-domain>:8084/auth/callback")
    parser.add_argument("--admin-group", default="admins",
                        help="Kanidm group whose members may administer "
                        "people (default: admins)")
    parser.add_argument("--session-secret-file", type=Path,
                        default=Path(DEFAULT_SESSION_SECRET_FILE),
                        help="root-only session-signing key; created 0o600 "
                        "on first start if absent")
    parser.add_argument("--queue-db", type=Path,
                        default=Path(DEFAULT_QUEUE_DB),
                        help="arca-notify dispatch queue db; the channel "
                        "writer is wired when it exists (the notify pack "
                        "installed it), so person saves also store "
                        f"notification channels (default: {DEFAULT_QUEUE_DB})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default=DEFAULT_HOST)
    args = parser.parse_args()

    site_domain = args.site_domain
    kanidm_url = args.kanidm_url or (
        f"https://{site_domain}:8443" if site_domain else DEFAULT_KANIDM_URL
    )
    token = _read_secret_file(args.token_file, "service-account token")
    secret = args.oidc_client_secret or os.environ.get("ARCA_PEOPLE_OIDC_SECRET")
    if not secret:
        raise SystemExit(
            "arca-people: the OIDC client secret is required — pass "
            "--oidc-client-secret or set ARCA_PEOPLE_OIDC_SECRET"
        )
    if site_domain and not site_domain.endswith(":8443"):
        public_base = f"http://{site_domain}:{DEFAULT_PORT}"
    else:
        public_base = f"http://127.0.0.1:{DEFAULT_PORT}"
    redirect_uri = args.redirect_uri or f"{public_base}/auth/callback"

    kanidm = KanidmDirectory(
        kanidm_url,
        token,
        ca_cert=args.ca_cert if args.ca_cert.exists() else None,
    )
    oidc_config = OidcConfig(
        issuer=kanidm_url,
        client_id=args.oidc_client_id,
        client_secret=secret,
        redirect_uri=redirect_uri,
        # The flow's HTTPS calls (token exchange, JWKS) verify kanidm
        # against the per-site CA — it is not in the system trust store
        # (T7 live verify: without this the exchange dies with
        # CERTIFICATE_VERIFY_FAILED).
        ca_cert=str(args.ca_cert) if args.ca_cert.exists() else None,
    )
    app = create_app(
        kanidm=kanidm,
        oidc_config=oidc_config,
        channel_writer=build_channel_writer(args.queue_db),
        session_secret=_load_or_create_session_secret(args.session_secret_file),
        admin_group=args.admin_group,
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    sys.exit(main())
