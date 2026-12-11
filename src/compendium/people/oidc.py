"""OIDC login against Kanidm for the arca-people admin service.

Authorization-code flow with PKCE (S256), per the identity-notify plan:
authlib's httpx-based AsyncOAuth2Client performs the token exchange and
authlib's JOSE layer validates the id_token against Kanidm's JWKS. Tests
stub both the exchange and the JWKS fetch through an httpx MockTransport
injected on :class:`OidcConfig` (the suite-wide kill-switch fails any real
socket), so nothing here ever needs the network in tests.

Kanidm's OIDC endpoints for a client live under
``<issuer>/oauth2/openid/<client_id>/`` — the discovery document would say
the same; pinning the layout keeps the service one indirection lighter on
an offline appliance and is recorded here as the layout the Task 3 spike
verified for the pinned Kanidm build.

Session state rides in two SIGNED, HttpOnly cookies (see
:class:`SessionSigner`): the pending-flow cookie carries state + PKCE
verifier between /auth/login and /auth/callback, and the session cookie
carries the authenticated username. Cookie values are
``base64(json).base64(hmac-sha256)`` — itsdangerous is deliberately NOT a
dependency (authlib is the wave's only new one), and HMAC-SHA256 with a
per-install random key is the same construction starlette's signed cookies
use.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass

import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.jose import JsonWebKey, JsonWebToken


class OidcError(Exception):
    """The OIDC handshake failed (bad state, rejected code, bad id_token).

    Always safe to show the operator: messages name the problem in plain
    language, never tokens or claims.
    """


# Kanidm 1.12.2 endpoint layout, pinned LIVE on the preview VM (Task 7,
# 2026-12-11 — the Task 4 guesses were close but wrong, and only a live
# run could settle them):
#   * the browser authorize endpoint is IdP-WIDE: /ui/oauth2 with the
#     client_id carried as a query parameter. The per-client
#     /oauth2/openid/<client>/authorize 404s;
#   * the token endpoint is IdP-WIDE: /oauth2/token (the per-client
#     .../token 404s too — verified both against the live daemon);
#   * only the userinfo/JWKS endpoints are per-client, and the JWKS path
#     is SINGULAR public_key.jwk — the plural .jwks 404s.
_AUTHORIZE_PATH = "ui/oauth2"
_TOKEN_PATH = "oauth2/token"
_JWKS_PATH = "oauth2/openid/{client_id}/public_key.jwk"

JWT_ALGORITHMS = ["ES256", "RS256"]  # Kanidm signs with ES256 (RS256 for interop)


@dataclass
class OidcConfig:
    """Everything the OIDC flow needs. `transport` is a test-only seam:
    the MockTransport that stubs the token exchange and JWKS fetch.
    `ca_cert` is the production seam: kanidm's cert chains to the
    per-site CA, which is NOT in the system trust store, so every real
    HTTPS call the flow makes must verify against it (T7 live verify:
    without it httpx fails the exchange with CERTIFICATE_VERIFY_FAILED —
    the IdP is only reachable over its own CA)."""

    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str
    scope: str = "openid profile"
    timeout: float = 10.0
    transport: httpx.AsyncBaseTransport | None = None
    ca_cert: str | None = None

    @property
    def issuer_rstrip(self) -> str:
        return self.issuer.rstrip("/")

    @property
    def authorization_endpoint(self) -> str:
        return f"{self.issuer_rstrip}/{_AUTHORIZE_PATH.format(client_id=self.client_id)}"

    @property
    def token_endpoint(self) -> str:
        return f"{self.issuer_rstrip}/{_TOKEN_PATH.format(client_id=self.client_id)}"

    @property
    def jwks_uri(self) -> str:
        return f"{self.issuer_rstrip}/{_JWKS_PATH.format(client_id=self.client_id)}"


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge) for a new authorization request."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def new_state() -> str:
    return secrets.token_urlsafe(24)


def build_authorize_url(config: OidcConfig, state: str, challenge: str) -> str:
    """The Kanidm authorize URL the browser is sent to."""
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": config.redirect_uri,
        "scope": config.scope,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    request = httpx.Request("GET", config.authorization_endpoint, params=params)
    return str(request.url)


async def fetch_jwks(config: OidcConfig) -> dict:
    """Kanidm's public key set, through the (possibly stubbed) transport."""
    async with httpx.AsyncClient(
        transport=_transport_for(config), timeout=config.timeout
    ) as client:
        response = await client.get(config.jwks_uri)
    if response.status_code != 200:
        raise OidcError("the identity provider did not serve its signing keys")
    try:
        jwks = response.json()
    except ValueError as exc:
        raise OidcError("the identity provider returned a malformed key set") from exc
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise OidcError("the identity provider returned a malformed key set")
    return jwks


def validate_id_token(config: OidcConfig, id_token: str, jwks: dict) -> dict:
    """Verify the id_token signature against the JWKS and validate iss/aud/
    exp — a token from any other key, client, or issuer is refused."""
    try:
        key_set = JsonWebKey.import_key_set(jwks)
        claims = JsonWebToken(JWT_ALGORITHMS).decode(id_token, key_set)
        claims.validate()  # exp / iat / nbf
    except Exception as exc:
        raise OidcError("the identity token could not be verified") from exc
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    # T7 LIVE VERIFY (kanidm 1.12.2): id_tokens are issued with the
    # PER-CLIENT issuer <kanidm>/oauth2/openid/<client_id> — NOT the
    # IdP-wide base URL the flow endpoints live under. A base-URL iss
    # claim is exactly what a token minted for another client shape
    # would carry, so the per-client form is the only one accepted.
    expected_iss = f"{config.issuer_rstrip}/oauth2/openid/{config.client_id}"
    if claims.get("iss") != expected_iss or config.client_id not in audiences:
        raise OidcError("the identity token belongs to another issuer or client")
    return claims


def _transport_for(config: OidcConfig) -> httpx.AsyncBaseTransport | None:
    """The transport the OIDC HTTP calls run over: the test seam when
    injected, else a real transport pinned to the per-site CA (kanidm's
    chain is unknown to the system trust store — verifying against it is
    what makes the exchange/JWKS calls authenticate the IdP instead of
    any TLS endpoint on the LAN)."""
    if config.transport is not None:
        return config.transport
    if config.ca_cert:
        return httpx.AsyncHTTPTransport(verify=config.ca_cert)
    return None


async def exchange_code(config: OidcConfig, code: str, verifier: str) -> dict:
    """Authorization code -> token response (authlib AsyncOAuth2Client over
    the injected transport). Raises OidcError on any failure, including the
    IdP answering `error` on the token endpoint."""
    try:
        async with AsyncOAuth2Client(
            client_id=config.client_id,
            client_secret=config.client_secret,
            transport=_transport_for(config),
            timeout=config.timeout,
        ) as client:
            return await client.fetch_token(
                config.token_endpoint,
                code=code,
                redirect_uri=config.redirect_uri,
                code_verifier=verifier,
            )
    except Exception as exc:
        raise OidcError("the identity provider rejected the sign-in") from exc


class SessionSigner:
    """HMAC-SHA256-signed JSON cookie values (stdlib only).

    ``dumps`` returns ``base64url(json) + "." + base64url(hmac)``;
    ``loads`` returns None on ANY problem (garbage, wrong secret, stale
    format) so unauthenticated is always the default posture.
    """

    def __init__(self, secret: bytes):
        if len(secret) < 32:
            raise ValueError("session secret must be at least 32 bytes")
        self._secret = secret

    def dumps(self, payload: dict) -> str:
        body = base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        ).decode("ascii").rstrip("=")
        mac = hmac.new(self._secret, body.encode("ascii"), hashlib.sha256)
        tag = base64.urlsafe_b64encode(mac.digest()).decode("ascii").rstrip("=")
        return f"{body}.{tag}"

    def loads(self, value: str | None) -> dict | None:
        if not value or "." not in value:
            return None
        body, _, tag = value.rpartition(".")
        try:
            expected = hmac.new(
                self._secret, body.encode("ascii"), hashlib.sha256
            ).digest()
            supplied = base64.urlsafe_b64decode(tag.encode("ascii") + b"=" * (-len(tag) % 4))
        except (ValueError, TypeError):
            return None
        if not hmac.compare_digest(expected, supplied):
            return None
        try:
            payload = json.loads(
                base64.urlsafe_b64decode(body.encode("ascii") + b"=" * (-len(body) % 4))
            )
        except (ValueError, TypeError):
            return None
        return payload if isinstance(payload, dict) else None
