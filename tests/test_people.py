"""arca-people admin service (identity-notify wave, Task 4).

The people admin service is a SEPARATE FastAPI app (port 8084), OIDC-fronted
via Kanidm. Review Focus 3 is binding here: no admin HTML is EVER rendered
without a valid OIDC session whose user is in the Kanidm admin group — an
unauthenticated GET on any admin page 302s to the Kanidm authorize URL, and
an unauthenticated API POST gets 401 JSON. The binding tests are adversarial
by construction: they walk the app's route table and fail the moment a new
admin route appears that does not go through the gate.

Tests never touch the network: the OIDC token exchange and JWKS fetch go
through an httpx MockTransport (the suite-wide kill-switch would fail any
real socket), and the directory is a fake implementing the
PeopleDirectory protocol that compendium.people.kanidm_client.KanidmDirectory
implements against the Kanidm v1 HTTPS API.

QR known-answer vectors: generated at development time with the reference
`segno` encoder (error correction L, mask 0 — the same fixed mask this
implementation always uses; the QR spec permits an encoder to choose any
mask) and embedded below so the suite stays offline. They pin the full
pipeline: byte-mode encoding, Reed-Solomon ECC, block interleaving (v6+ has
two blocks at level L), function patterns, and format information.
"""

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from authlib.jose import jwt as jose_jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from compendium.identity import PersonState
from compendium.people import __main__ as people_main
from compendium.people import qr
from compendium.people.app import STRINGS, create_app
from compendium.people.kanidm_client import KanidmDirectory, KanidmError
from compendium.people.oidc import OidcConfig, SessionSigner

ISSUER = "https://idm.example.com"
CLIENT_ID = "arca-people"
CLIENT_SECRET = "test-client-secret"
REDIRECT_URI = "http://arca.example:8084/auth/callback"
# Endpoint layout pinned LIVE against kanidm 1.12.2 (Task 7): the
# authorize + token endpoints are IdP-wide (/ui/oauth2, /oauth2/token —
# the per-client /oauth2/openid/<client>/{authorize,token} 404), and the
# JWKS path is singular public_key.jwk (plural .jwks 404s). Task 4's
# guesses were wrong in all three spots; only the live run settled them.
TOKEN_ENDPOINT = f"{ISSUER}/oauth2/token"
JWKS_URI = f"{ISSUER}/oauth2/openid/{CLIENT_ID}/public_key.jwk"
AUTHORIZE_PREFIX = f"{ISSUER}/ui/oauth2"
SESSION_SECRET = b"test-session-secret-0123456789abcdef"

KID = "test-key-1"


# QR known-answer matrices (rows of "0"/"1"), generated with segno 2.x:
# segno.make(content, error='l', mask=0, boost_error=False, micro=False).
# Spliced verbatim from the development-time generation; see module docstring.

QR_KATS = {
    'HELLO': (1, [
        '111111100010101111111',
        '100000100000101000001',
        '101110101010001011101',
        '101110100000101011101',
        '101110100101101011101',
        '100000100111001000001',
        '111111101010101111111',
        '000000001010000000000',
        '111011111010111000100',
        '111000010101010100010',
        '001101100101011101111',
        '110010011011110110010',
        '100101100111011100100',
        '000000001110001100110',
        '111111101010100010111',
        '100000101000001100000',
        '101110101110101010111',
        '101110100101010100110',
        '101110101101011010101',
        '100000101001110010010',
        '111111101111011100111',
    ]),
    'reset_url': (3, [
        '11111110010110110111001111111',
        '10000010010111011101101000001',
        '10111010101100000000001011101',
        '10111010000110101001101011101',
        '10111010010110111111001011101',
        '10000010010100010011101000001',
        '11111110101010101010101111111',
        '00000000111011001110100000000',
        '11101111101001011101111000100',
        '10101000010001001110011101001',
        '00111111101001100110010110111',
        '01011100110111111101111100010',
        '11101010001001001100111001011',
        '00101000110001001100111001001',
        '01001110111010000000111101011',
        '00011000001111000111100101010',
        '00000011010001011101111001011',
        '01010000011001001110101001101',
        '10000111010000000110100000011',
        '01111001001001101111010101010',
        '10100010110001011100111110000',
        '00000000101001001100100010111',
        '11111110110011001001101011011',
        '10000010110001011110100011010',
        '10111010110001100100111110011',
        '10111010011001101110000010101',
        '10111010110000100001000111001',
        '10000010101101001101110000010',
        '11111110100001110111111010011',
    ]),
    'hundred': (5, [
        '1111111000100011001100110011001111111',
        '1000001001000101110111011101101000001',
        '1011101010010000100010001000101011101',
        '1011101001001011001100110011001011101',
        '1011101001001011001100110011001011101',
        '1000001000111101110111011101101000001',
        '1111111010101010101010101010101111111',
        '0000000010010111011101110111000000000',
        '1110111110001100110011001100111000100',
        '0100010001011100110011001100111001011',
        '1010011011111010001000100010001111111',
        '0101000011001111011101110111000100000',
        '0111011001111100110011001100111000001',
        '0010110110010100110011001100111001011',
        '0000111111001010001000100010001111111',
        '1010000000110111011101110111000100000',
        '1110011101101100110011001100111000001',
        '0001100100110100110011001100111001011',
        '0100101010000010001000100010001111111',
        '1011110110110111011101110111000100000',
        '0101101110001100110011001100111000001',
        '0000000110101100110011001100111001011',
        '1000011011100010001000100010001111111',
        '0001110000010111011101110111000100000',
        '0110011100101100110011001100111000001',
        '0001000111101100110011001100111001011',
        '1011111111000010001000100010001111111',
        '0110000111010111011101110111000100000',
        '1011011101101100110011001100111110001',
        '0000000010001100110011001101100011011',
        '1111111011100010001000100011101011111',
        '1000001011110111011101110110100010010',
        '1011101010001100110011001100111110011',
        '1011101001101100110011001100000111011',
        '1011101010100010001000100010100111111',
        '1000001010010111011101110111110000010',
        '1111111011101100110011001101111010011',
    ]),
    'two_hundred': (9, [
        '11111110000101101011000110100110011001100110001111111',
        '10000010011001000101110111100111011101110111001000001',
        '10111010101000001001000011100010001000100001001011101',
        '10111010000100011001100111110110011001100010101011101',
        '10111010000110011001100111111110011001100110001011101',
        '10000010001000111101110110001111011101110110001000001',
        '11111110101010101010101010101010101010101010101111111',
        '00000000101101110001011110001101110111011101000000000',
        '11101111110111001011101111111001100110011000011000100',
        '00110101011001001001010101011001100110011000000111011',
        '10010111111000100011101000011000100010001000000010011',
        '01011000100001101111011000011101110111011101010110011',
        '00101111100101100110011000001001100110011000000110001',
        '11000100100111100110011101011001100110011000000111011',
        '11001111001010100100001000011000100010001000000010011',
        '00010101101100010111010000011101110111011101010110011',
        '01101010100000111100101000001001100110011000000110001',
        '10010001110110010100110101011001100110011000000111011',
        '11111111000010111010001000011000100010001000000010011',
        '01101000110111110110111000011101110111011101010110011',
        '00100111101001100110011000001001100110011000000110001',
        '00000100110001100110011101011001100110011000000111011',
        '00000010010001000010010000011000100010001000000010011',
        '11110100101001110001011000011101110111011101010110011',
        '01011111110011001011110011111001100110011000111110001',
        '10101000111111001001010010001001100110011000100011011',
        '00001010100100100011101010101000100010001001101010011',
        '00001000100001101111011110001101110111011101100010011',
        '01101111101101100110011011111001100110011000111110001',
        '11010100000111100110011011110001100110011000011001011',
        '11100010011100100100001010100000100010001000111000011',
        '00001001000110010111000001100101110111011100111100011',
        '11110011101110111100101011100001100110011000101000001',
        '00101001000100010100100011110001100110011000011001011',
        '01001111101010111010001010100000100010001000111000011',
        '01011000111001110110111001100101110111011100111100011',
        '10100011000111100110011011100001100110011000101000001',
        '00100001110111100110011011110001100110011000011001011',
        '00000011010101000010010010100000100010001000111000011',
        '10000001011011110001011001100101110111011100111100011',
        '00110110101101001011110011100001100110011000101000001',
        '01011001011001001001010011110001100110011000011001011',
        '11011111001010100011101010100000100010001000111000011',
        '01100001111011101111011001100101110111011100111100010',
        '00010010101011100110011011111001100110011000111110000',
        '00000000100111000110011110001001100110011001100011011',
        '11111110100110100100001110101000100010001001101010011',
        '10000010100100010111000010001101110111011101100010011',
        '10111010110101011100101011111001100110011000111110001',
        '10111010001011010100100110011001100110011001110111010',
        '10111010110001111010001010001000100010001001100110010',
        '10000010101110010110111111011101110111011101100110010',
        '11111110110010100110011110011001100110011000100010011',
    ]),
    'six': (6, [
        '11111110001011010001000100010001001111111',
        '10000010000100111101110111011101101000001',
        '10111010101111101000100010001000101011101',
        '10111010000001111011101110111011101011101',
        '10111010010100101001000100010001001011101',
        '10000010001101011101110111011101101000001',
        '11111110101010101010101010101010101111111',
        '00000000110101110111011101110111000000000',
        '11101111111001000100010001000100011000100',
        '00101001100111101110111011101110101001001',
        '01100110101010100010001000100010001111111',
        '10011101110011110111011101110111000100000',
        '01110110001110101100010001000100011101001',
        '10000001111111111110111011101110101001001',
        '10111110111110111010001000100010001111111',
        '11110100111011101111011101110111000100000',
        '10010111011101010100010001000100011101001',
        '11100000101010101110111011101110101001001',
        '10001111111001000010001000100010001111111',
        '11100001111100010111011101110111000100000',
        '10101011101000000100010001000100011101001',
        '00100101011101010110111011101110101001001',
        '01100111000000100010001000100010001111111',
        '10100001001101110111011101110111000100000',
        '01101111010001000100010001000100011101001',
        '01011101001011101110111011101110101001001',
        '01010110110000100010001000100010001111111',
        '11110101000101110111011101110111000100000',
        '11100110000010101100010001000100011101001',
        '00111001000111111110111011101110101001001',
        '10101011000110111010001000100010001111111',
        '01001100110011101111011101110111000100010',
        '10001111001101010100010001000100111111000',
        '00000000110010101110111011101110100011001',
        '11111110100001000010001000100011101011111',
        '10000010110100010111011101110110100010000',
        '10111010100000001010010001000100111111001',
        '10111010010101010100111011101110000011001',
        '10111010100000101010001000100010110111111',
        '10000010101101110111011101110110110000010',
        '11111110101001000100010001000101111011011',
    ]),
    'ten': (10, [
        '111111100111110111011101111101110111011101110111001111111',
        '100000100001100010001000101000100010001000100001001000001',
        '101110101110010111011101111101110111011101110011001011101',
        '101110100010000000010000101000100010001000100001001011101',
        '101110100100010011010101101111110111011101110101001011101',
        '100000100101100000011000101000100010001000100010001000001',
        '111111101010101010101010101010101010101010101010101111111',
        '000000001010101100101010001000101000100010001000000000000',
        '111011111111111101110111011111111101110111011101011000100',
        '010000001100001000100010000010001000100010001000000010001',
        '011010110101110100110111010111011101110111011101010111011',
        '010110010110011000000010000010001000100010001000000010001',
        '001111100110110100110111010111011101110111011101010111011',
        '011101010001010000000010000010001000100010001000000010001',
        '011000100010011101110111010111011101110111011101010111011',
        '111111001101101000100010000010001000100010001000000010001',
        '010110100001011101110111010111011101110111011101010111011',
        '000111000100101000100010000010001000100010001000000010001',
        '111100111001101101110111010111011101110111011101010111011',
        '011011001100000000100010000010001000100010001000000010001',
        '110001111100101011101111010111011101110111011101010111011',
        '011111000010000010110010000010001000100010001000000010001',
        '000100100010001001101111010111011101110111011101010111011',
        '101111001011010010110010000010001000100010001000000010010',
        '000100111111000101110111010111011101110111011101010111011',
        '110100010001010000100010000010001000100010001000000010001',
        '111111111010100101010111011111111101110111011101111111011',
        '100010001100101001100010001000101000100010001000100010001',
        '010010101110001101010111001010111101110111011101101011011',
        '100110001100100001000010001000101000100010001001100010001',
        '101111111101111101110111011111111101110111011101111111011',
        '001110001010001000100010011000101000100010001000101000001',
        '010111101000100101110111010101111101110111011100011101011',
        '001010011110100000100010011000101000100010001000101000001',
        '000010101010001101110111010101111101110111011100011101011',
        '110011000111000000100010011000101000100010001000101000001',
        '001100111010000111101111010101111101110111011100011101011',
        '111010011001110100110010011000101000100010001000101000010',
        '010001101111001111110111010101111101110111011100011101001',
        '111111010110101100100010011000101000100010001000101000000',
        '010111100001101101110111010101111101110111011100011101001',
        '001001001111110000100010011000101000100010001000101000001',
        '100001111011010100110111010101111101110111011100011101011',
        '000001010100011000000010011000101000100010001000101000001',
        '101000111000010100110111010101111101110111011100011101011',
        '010100001110111000000010011000101000100010001000101000001',
        '101001101000110101110111010101111101110111011100011101011',
        '111110001010111000100010011000101000100010001000101000001',
        '000000101010111101110111011111111101110111011100111111011',
        '000000001101110000100010001000101000100010001000100010001',
        '111111101101010101110111011010111101110111011101101011011',
        '100000101011010000100010011000101000100010001000100010001',
        '101110101000101011110111011111111101110111011100111111011',
        '101110100011011010100010001010001000100010001000100010010',
        '101110101101000001110111011111011101110111011101110111001',
        '100000101101111010100010001010001000100010001000100010010',
        '111111101011100101110111011111011101110111011101110111011',
    ]),
}

QR_KAT_CONTENTS = {
    "HELLO": "HELLO",
    "reset_url": "https://arca.example/ui/reset?token=abcdef0123456789",
    "hundred": "a" * 100,
    "six": "q" * 120,
    "two_hundred": "b" * 200,
    "ten": "w" * 260,
}


# --- QR encoding (pure; reference vectors above) -----------------------------


@pytest.mark.parametrize("name", sorted(QR_KATS))
def test_qr_matches_the_reference_encoder(name):
    version, rows = QR_KATS[name]
    matrix = qr.qr_matrix(QR_KAT_CONTENTS[name])
    assert len(matrix) == 17 + 4 * version
    expected = [[ch == "1" for ch in row] for row in rows]
    assert matrix == expected


def test_qr_svg_rendering_is_deterministic_and_sized():
    content = "https://arca.example/ui/reset?token=abc"
    svg = qr.qr_svg(content, border=4)
    assert svg == qr.qr_svg(content, border=4)
    assert svg.startswith("<svg")
    size = len(qr.qr_matrix(content)) + 2 * 4
    assert f'viewBox="0 0 {size} {size}"' in svg
    assert "<path" in svg


def test_qr_refuses_content_that_does_not_fit():
    with pytest.raises(qr.QrCapacityError):
        qr.qr_matrix("x" * 300)


def test_qr_reset_link_roundtrip_size():
    # The credential-reset links the page renders must fit comfortably in
    # the QR capacity (byte-mode, ECC level L).
    link = "https://idm.example.com/ui/reset?token=" + "z" * 64
    assert len(link) <= 106  # v5-L holds 106 data bytes; plenty of headroom
    assert len(qr.qr_matrix(link)) == 37  # and it lands at v5


# --- Session cookie signer -----------------------------------------------------


def test_session_signer_roundtrip_and_tamper_rejection():
    signer = SessionSigner(SESSION_SECRET)
    value = signer.dumps({"user": "alice"})
    assert signer.loads(value) == {"user": "alice"}
    # A different secret must not validate (HMAC key separation).
    assert SessionSigner(b"not-the-secret-not-the-secret-0123456789").loads(value) is None
    # Flipping any character invalidates the MAC.
    for pos in (0, len(value) // 2, len(value) - 2):
        flipped = value[:pos] + ("A" if value[pos] != "A" else "B") + value[pos + 1 :]
        assert signer.loads(flipped) is None
    assert signer.loads("not-a-cookie") is None
    assert signer.loads("") is None


# --- Fakes and OIDC stub --------------------------------------------------------


class FakeDirectory:
    """The PeopleDirectory protocol over plain dicts; records every call.

    This is the test double the whole app is written against — the real
    KanidmDirectory (tests below) implements the same protocol over the
    Kanidm v1 HTTPS API.
    """

    def __init__(self, persons=None, groups=None):
        self.persons = dict(persons or {})
        self.groups = {name: set(members) for name, members in (groups or {}).items()}
        self.calls = []
        self.locked = set()

    def list_persons(self):
        self.calls.append(("list_persons",))
        result = {}
        for name, state in self.persons.items():
            memberships = sorted(
                group for group, members in self.groups.items() if name in members
            )
            result[name] = PersonState(
                attrs=dict(state.attrs),
                groups=memberships,
                updated_at=state.updated_at,
            )
        return result

    def apply_person(self, name, attrs, groups, create):
        self.calls.append(("apply_person", name, dict(attrs), list(groups), create))

    def list_groups(self):
        self.calls.append(("list_groups",))
        return sorted(self.groups)

    def create_person(self, name, displayname, email):
        self.calls.append(("create_person", name, displayname, email))
        self.persons[name] = PersonState(
            attrs={"name": name, "displayname": displayname, "mail": email},
            groups=[],
            updated_at="2026-12-07T00:00:00+00:00",
        )

    def update_attrs(self, name, attrs):
        self.calls.append(("update_attrs", name, dict(attrs)))
        self.persons[name].attrs.update(attrs)

    def set_membership(self, group, person, member):
        self.calls.append(("set_membership", group, person, member))
        self.groups.setdefault(group, set())
        if member:
            self.groups[group].add(person)
        else:
            self.groups[group].discard(person)

    def person_in_group(self, person, group):
        self.calls.append(("person_in_group", person, group))
        return person in self.groups.get(group, set())

    def person_is_active(self, person):
        self.calls.append(("person_is_active", person))
        return person not in self.locked

    def reset_credential_link(self, person, ttl_seconds=3600):
        self.calls.append(("reset_credential_link", person, ttl_seconds))
        return f"https://idm.example.com/ui/reset?token={person}-token"


class OidcStub:
    """OIDC exchange + JWKS over an httpx MockTransport (no network).

    `token_payload`/`token_status` model a failing token endpoint;
    `token_overrides` patches the signed id_token claims.
    """

    def __init__(self, username="admin-person", token_overrides=None,
                 token_payload=None, token_status=200):
        self.username = username
        self.token_overrides = token_overrides
        self.token_payload = token_payload
        self.token_status = token_status
        self.requests = []
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = self.private_key.public_key().public_numbers()
        def b64url(value: int) -> str:
            raw = value.to_bytes(32, "big")
            return (
                __import__("base64").urlsafe_b64encode(raw).decode().rstrip("=")
            )

        self.jwk_dict = {
            "kty": "EC",
            "crv": "P-256",
            "x": b64url(numbers.x),
            "y": b64url(numbers.y),
            "kid": KID,
            "use": "sig",
            "alg": "ES256",
        }
        self.config = OidcConfig(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            redirect_uri=REDIRECT_URI,
            transport=httpx.MockTransport(self._handle),
        )

    def _make_token(self, username, **overrides):
        now = int(time.time())
        payload = {
            # kanidm 1.12.2 pins the per-client issuer form (T7 live
            # verify): <kanidm>/oauth2/openid/<client_id>.
            "iss": f"{ISSUER}/oauth2/openid/{CLIENT_ID}",
            "aud": CLIENT_ID,
            "sub": username,
            "preferred_username": username,
            "iat": now,
            "exp": now + 600,
        }
        payload.update(overrides)
        return jose_jwt.encode(
            {"alg": "ES256", "kid": KID, "typ": "JWT"}, payload, self.private_key
        ).decode()

    def _handle(self, request):
        self.requests.append(request)
        if request.method == "GET" and str(request.url) == JWKS_URI:
            return httpx.Response(200, json={"keys": [self.jwk_dict]})
        if request.method == "POST" and str(request.url) == TOKEN_ENDPOINT:
            if self.token_payload is not None:
                return httpx.Response(self.token_status, json=self.token_payload)
            return httpx.Response(
                200,
                json={
                    "access_token": "at-1",
                    "token_type": "Bearer",
                    "id_token": self._make_token(
                        self.username, **(self.token_overrides or {})
                    ),
                },
            )
        return httpx.Response(404, json={"error": f"unexpected {request.url}"})

    def token_requests(self):
        return [r for r in self.requests if str(r.url) == TOKEN_ENDPOINT]


@pytest.fixture
def fake_dir():
    return FakeDirectory(
        persons={
            "admin-person": PersonState(
                {"name": "admin-person", "displayname": "Admin Person",
                 "mail": "admin@example.com"},
                [], "2026-12-01T00:00:00+00:00",
            ),
            "alice": PersonState(
                {"name": "alice", "displayname": "Alice A",
                 "mail": "alice@example.com"},
                [], "2026-12-01T00:00:00+00:00",
            ),
        },
        groups={"admins": {"admin-person"}, "nurses": {"alice"}},
    )


@pytest.fixture
def oidc_stub():
    return OidcStub()


@pytest.fixture
def oidc_config(oidc_stub):
    return oidc_stub.config


def build_app(fake_dir, oidc_config, channel_writer=None, **kwargs):
    return create_app(
        kanidm=fake_dir,
        oidc_config=oidc_config,
        channel_writer=channel_writer,
        session_secret=SESSION_SECRET,
        **kwargs,
    )


@pytest.fixture
def admin_client(fake_dir, oidc_config):
    return TestClient(build_app(fake_dir, oidc_config))


def start_login(client):
    """GET /auth/login only: 302 + authorize query; leaves the pending
    cookie in place (the callback consumes it)."""
    response = client.get("/auth/login", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(AUTHORIZE_PREFIX), location
    query = parse_qs(urlsplit(location).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["scope"] == ["openid profile"]
    assert query["code_challenge_method"] == ["S256"]
    return response, query


def begin_login(client):
    """Start the OIDC flow; return (callback_response, code_challenge)."""
    _response, query = start_login(client)
    state = query["state"][0]
    callback = client.get(
        f"/auth/callback?code=auth-code-1&state={state}", follow_redirects=False
    )
    return callback, query["code_challenge"][0]


def login(client):
    callback, _challenge = begin_login(client)
    assert callback.status_code == 302, callback.text
    assert callback.headers["location"] == "/"
    return callback


# --- Review Focus 3: binding, adversarial over the whole route table -----------


def test_every_admin_route_rejects_unauthenticated_access(fake_dir, oidc_config):
    app = build_app(fake_dir, oidc_config)
    client = TestClient(app)
    exercised = set()
    public_prefixes = ("/auth/", "/static")
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path
        if any(path.startswith(prefix) for prefix in public_prefixes):
            continue
        concrete = path.replace("{name}", "someone")
        if route.methods & {"GET", "HEAD"}:
            response = client.get(concrete, follow_redirects=False)
            exercised.add(path)
            assert response.status_code == 302, (
                f"GET {path}: unauthenticated admin page must redirect, "
                f"never render"
            )
            assert response.headers["location"].startswith(AUTHORIZE_PREFIX), path
            assert response.text == "", (
                f"GET {path}: a redirect must carry no page body"
            )
        if route.methods & {"POST"}:
            response = client.post(concrete, follow_redirects=False)
            exercised.add(path)
            assert response.status_code == 401, (
                f"POST {path}: unauthenticated API write must be 401 JSON"
            )
            assert response.headers["content-type"].startswith("application/json")
            assert "detail" in response.json()
    # Coverage: this is the full set of admin routes — a new one must appear
    # here or the loop above already failed it.
    assert exercised == {
        "/",
        "/persons",
        "/persons/new",
        "/persons/{name}",
        "/persons/{name}/groups",
        "/persons/{name}/reset",
    }


def test_garbage_session_cookie_is_treated_as_unauthenticated(
    admin_client, fake_dir
):
    response = admin_client.get(
        "/", cookies={"arca_people_session": "garbage"}, follow_redirects=False
    )
    assert response.status_code == 302
    assert response.headers["location"].startswith(AUTHORIZE_PREFIX)
    assert fake_dir.calls == []  # no directory leak before authentication


def test_session_cookie_signed_with_another_secret_is_rejected(
    fake_dir, oidc_config
):
    client = TestClient(build_app(fake_dir, oidc_config))
    forged = SessionSigner(b"a-different-secret-0123456789abcd").dumps(
        {"user": "admin-person"}
    )
    response = client.get(
        "/", cookies={"arca_people_session": forged}, follow_redirects=False
    )
    assert response.status_code == 302


def test_non_admin_session_gets_a_plain_403_not_admin_markup(fake_dir, oidc_config):
    stub = OidcStub(username="regular-person")
    client = TestClient(build_app(fake_dir, stub.config))
    login(client)
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 403
    assert "Not authorized" in response.text
    # The gate consults the directory, never trusting the token's own claims.
    assert ("person_in_group", "regular-person", "admins") in fake_dir.calls


def test_non_admin_login_does_not_reach_the_person_list(fake_dir):
    stub = OidcStub(username="regular-person")
    client = TestClient(build_app(fake_dir, stub.config))
    login(client)
    page = client.get("/", follow_redirects=False)
    assert "Alice A" not in page.text


def test_admin_removed_from_the_admin_group_loses_access(admin_client, fake_dir):
    login(admin_client)
    assert admin_client.get("/").status_code == 200
    fake_dir.groups["admins"].discard("admin-person")
    response = admin_client.get("/", follow_redirects=False)
    assert response.status_code == 403
    assert "Not authorized" in response.text


# --- OIDC flow ------------------------------------------------------------------


def test_successful_callback_sets_a_signed_httponly_session_cookie(
    admin_client, oidc_stub
):
    login(admin_client)
    cookie = admin_client.cookies.get("arca_people_session")
    assert cookie, "callback must set the session cookie"
    signer = SessionSigner(SESSION_SECRET)
    payload = signer.loads(cookie)
    assert payload["user"] == "admin-person"
    assert payload["exp"] > int(time.time()), "a fresh session must carry a future exp"


def test_authorize_redirect_uses_pkce_s256(admin_client):
    start_login(admin_client)
    cookie = admin_client.cookies.get("arca_people_oidc")
    assert cookie, "pending-flow cookie must be set for the callback"
    # The pending cookie must NOT contain the verifier in client-readable
    # form: it is signed, and decoding the payload without the secret fails.
    assert SessionSigner(b"not-the-secret-not-the-secret-0123456789").loads(cookie) is None


def test_token_exchange_sends_the_pkce_verifier_matching_the_challenge(
    admin_client, oidc_stub
):
    _callback, challenge = begin_login(admin_client)
    token_requests = oidc_stub.token_requests()
    assert len(token_requests) == 1
    body = parse_qs(token_requests[0].content.decode())
    verifier = body["code_verifier"][0]
    import base64
    import hashlib

    digest = hashlib.sha256(verifier.encode()).digest()
    computed = (
        base64.urlsafe_b64encode(digest).decode().rstrip("=")
    )
    assert computed == challenge


def test_callback_with_a_wrong_state_is_rejected(admin_client, fake_dir):
    response = admin_client.get(
        "/auth/callback?code=auth-code-1&state=wrong-state", follow_redirects=False
    )
    assert response.status_code == 400
    assert "could not sign you in" in response.text
    assert "arca_people_session" not in admin_client.cookies
    assert fake_dir.calls == []


def test_token_exchange_failure_is_a_plain_error_page(fake_dir):
    stub = OidcStub(token_payload={"error": "invalid_grant"}, token_status=400)
    client = TestClient(build_app(fake_dir, stub.config))
    callback, _ = begin_login(client)
    assert callback.status_code == 400
    assert "could not sign you in" in callback.text
    assert "arca_people_session" not in client.cookies


def test_id_token_with_the_wrong_audience_is_rejected(fake_dir):
    stub = OidcStub(token_overrides={"aud": "some-other-client"})
    client = TestClient(build_app(fake_dir, stub.config))
    callback, _ = begin_login(client)
    assert callback.status_code == 400
    assert "arca_people_session" not in client.cookies


def test_id_token_from_the_wrong_issuer_is_rejected(fake_dir):
    stub = OidcStub(token_overrides={"iss": "https://evil.example.com"})
    client = TestClient(build_app(fake_dir, stub.config))
    callback, _ = begin_login(client)
    assert callback.status_code == 400
    assert "arca_people_session" not in client.cookies


def test_id_token_with_the_idp_wide_base_issuer_is_rejected(fake_dir):
    # T7 LIVE VERIFY (kanidm 1.12.2): the real id_token iss is the
    # PER-CLIENT <kanidm>/oauth2/openid/<client_id>. A token carrying the
    # IdP-wide base URL instead is the wrong-issuer shape — the fix for
    # the live "token exchange or verification failed" was to require the
    # per-client form, so this must stay refused.
    stub = OidcStub(token_overrides={"iss": ISSUER})
    client = TestClient(build_app(fake_dir, stub.config))
    callback, _ = begin_login(client)
    assert callback.status_code == 400
    assert "arca_people_session" not in client.cookies


def test_id_token_signed_by_an_unknown_key_is_rejected(fake_dir, oidc_stub):
    stranger = OidcStub()  # a DIFFERENT keypair, unknown to the served JWKS
    client = TestClient(build_app(fake_dir, oidc_stub.config))
    response = client.get("/auth/login", follow_redirects=False)
    location = response.headers["location"]
    state = parse_qs(urlsplit(location).query)["state"][0]
    # The token is signed by the stranger's key, but the JWKS endpoint
    # still serves THIS stub's keys — verification must fail.
    oidc_stub.private_key = stranger.private_key
    callback = client.get(
        f"/auth/callback?code=auth-code-1&state={state}", follow_redirects=False
    )
    assert callback.status_code == 400
    assert "arca_people_session" not in client.cookies


def test_logout_clears_the_session_and_requires_login_again(admin_client):
    login(admin_client)
    assert admin_client.get("/").status_code == 200
    response = admin_client.get("/auth/logout", follow_redirects=False)
    assert response.status_code == 302
    again = admin_client.get("/", follow_redirects=False)
    assert again.status_code == 302
    assert again.headers["location"].startswith(AUTHORIZE_PREFIX)


# --- Person CRUD behind the gate -------------------------------------------------


def test_person_list_renders_directory_contents(admin_client):
    login(admin_client)
    page = admin_client.get("/")
    assert page.status_code == 200
    assert "Alice A" in page.text
    assert "alice@example.com" in page.text
    assert 'class="person-list"' in page.text


def test_create_person_calls_the_directory(admin_client, fake_dir):
    login(admin_client)
    response = admin_client.post(
        "/persons",
        data={"name": "bob", "displayname": "Bob B", "email": "bob@example.com",
              "phone": ""},
        follow_redirects=False,
    )
    assert response.status_code == 302
    # An email was given but no notify pack is installed: the page says so.
    assert response.headers["location"] == "/persons/bob?saved=1&channel=absent"
    assert ("create_person", "bob", "Bob B", "bob@example.com") in fake_dir.calls


def test_create_person_requires_name_and_display_name(admin_client, fake_dir):
    login(admin_client)
    response = admin_client.post(
        "/persons", data={"name": "", "displayname": "", "email": ""}
    )
    assert response.status_code == 400
    assert "required" in response.text
    assert not any(call[0] == "create_person" for call in fake_dir.calls)


def test_edit_person_updates_attrs_and_captures_the_channel(
    admin_client, fake_dir
):
    login(admin_client)
    response = admin_client.post(
        "/persons/alice",
        data={"displayname": "Alice Smith", "email": "alice@hospital.lan",
              "phone": "+1-555-0100"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert ("update_attrs", "alice",
            {"displayname": "Alice Smith", "mail": "alice@hospital.lan"}) in fake_dir.calls


def test_channel_writer_receives_person_email_and_phone(fake_dir, oidc_config):
    written = []
    client = TestClient(
        build_app(
            fake_dir, oidc_config,
            channel_writer=lambda *args: written.append(args),
        )
    )
    login(client)
    client.post(
        "/persons/alice",
        data={"displayname": "Alice Smith", "email": "alice@hospital.lan",
              "phone": "+1-555-0100"},
        follow_redirects=False,
    )
    assert written == [("alice", "alice@hospital.lan", "+1-555-0100")]


def test_channel_writer_failure_does_not_break_the_person_save(
    fake_dir, oidc_config
):
    def broken_writer(person_id, email, phone):
        raise RuntimeError("notify queue unreachable")

    client = TestClient(
        build_app(fake_dir, oidc_config, channel_writer=broken_writer)
    )
    login(client)
    response = client.post(
        "/persons/alice",
        data={"displayname": "Alice Smith", "email": "alice@hospital.lan",
              "phone": ""},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/persons/alice?saved=1&channel=error"


def test_notify_absent_surfaces_a_plain_note_on_save(fake_dir, oidc_config):
    client = TestClient(build_app(fake_dir, oidc_config, channel_writer=None))
    login(client)
    page = client.get("/persons/alice?saved=1")
    assert page.status_code == 200
    assert "not being stored" in page.text


def test_notify_present_surfaces_a_saved_note_on_save(fake_dir, oidc_config):
    written = []
    client = TestClient(
        build_app(
            fake_dir, oidc_config,
            channel_writer=lambda *args: written.append(args),
        )
    )
    login(client)
    page = client.get("/persons/alice?saved=1")
    assert "Notification channel saved" in page.text


def test_unknown_person_edit_page_is_a_404(admin_client):
    login(admin_client)
    response = admin_client.get("/persons/nobody")
    assert response.status_code == 404
    assert "not found" in response.text


def test_group_membership_toggle_add_and_remove(admin_client, fake_dir):
    login(admin_client)
    add = admin_client.post(
        "/persons/alice/groups",
        data={"group": "admins", "action": "add"},
        follow_redirects=False,
    )
    assert add.status_code == 302
    assert ("set_membership", "admins", "alice", True) in fake_dir.calls
    remove = admin_client.post(
        "/persons/alice/groups",
        data={"group": "admins", "action": "remove"},
        follow_redirects=False,
    )
    assert remove.status_code == 302
    assert ("set_membership", "admins", "alice", False) in fake_dir.calls


def test_edit_page_lists_groups_with_membership_state(admin_client):
    login(admin_client)
    page = admin_client.get("/persons/alice")
    assert page.status_code == 200
    assert 'name="group" value="nurses"' in page.text
    assert 'name="group" value="admins"' in page.text


def test_reset_page_shows_the_link_and_a_qr_code(admin_client, fake_dir):
    login(admin_client)
    page = admin_client.get("/persons/alice/reset")
    assert page.status_code == 200
    assert "https://idm.example.com/ui/reset?token=alice-token" in page.text
    assert "<svg" in page.text, "the reset link must also render as a QR code"
    assert ("reset_credential_link", "alice", 3600) in fake_dir.calls


# --- Bilingual -------------------------------------------------------------------


def test_strings_have_full_en_es_parity():
    for key, entry in STRINGS.items():
        assert set(entry) == {"en", "es"}, f"STRINGS[{key!r}] lacks en/es parity"
        assert entry["en"].strip() and entry["es"].strip(), key


def test_pages_render_in_spanish(admin_client):
    login(admin_client)
    page = admin_client.get("/", params={"lang": "es"})
    assert page.status_code == 200
    assert "Personas" in page.text


def test_notify_absent_note_is_bilingual(fake_dir, oidc_config):
    client = TestClient(build_app(fake_dir, oidc_config, channel_writer=None))
    login(client)
    en = client.get("/persons/alice?saved=1&lang=en")
    es = client.get("/persons/alice?saved=1&lang=es")
    assert "not being stored" in en.text
    assert "no se están guardando" in es.text


# --- Port guard (Kolibri ZIP_CONTENT_PORT is 8083 — never collide) ---------------


def test_default_port_is_8084_and_never_kolibris_8083():
    assert people_main.DEFAULT_PORT == 8084
    assert people_main.DEFAULT_PORT != 8083
    # The constant is documented where it lives, so the next port assignment
    # sees the constraint.
    source = Path(people_main.__file__).read_text(encoding="utf-8")
    assert "ZIP_CONTENT_PORT" in source
    assert "8083" in source


# --- The thin Kanidm DirectoryClient (offline, MockTransport) ---------------------


KANIDM_BASE = "https://idm.example.com:8443"


def kanidm_stub(responses):
    """responses: {(method, path): (status, json_payload)}; records requests."""
    requests = []

    def handler(request):
        requests.append(request)
        key = (request.method, request.url.path)
        if key not in responses:
            return httpx.Response(404, json={"error": f"unexpected {key}"})
        status, payload = responses[key]
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler), requests


def make_kanidm(transport):
    return KanidmDirectory(
        KANIDM_BASE, "svc-token", ca_cert=None, transport=transport
    )


def test_kanidm_client_lists_persons_with_groups_and_updated_at():
    transport, requests = kanidm_stub({
        ("GET", "/v1/person"): (200, [
            {"attrs": {
                "name": ["alice"],
                "displayname": ["Alice A"],
                "mail": ["alice@example.com"],
                "last_modified": ["2026-12-01T00:00:00Z"],
            }},
        ]),
        ("GET", "/v1/group"): (200, [
            {"attrs": {"name": ["nurses"], "member": ["alice"]}},
            {"attrs": {"name": ["admins"]}},
        ]),
    })
    persons = make_kanidm(transport).list_persons()
    alice = persons["alice"]
    assert alice.attrs["displayname"] == "Alice A"
    assert alice.attrs["mail"] == "alice@example.com"
    assert alice.groups == ["nurses"]
    assert alice.updated_at == "2026-12-01T00:00:00Z"
    assert requests[0].headers["authorization"] == "Bearer svc-token"


def test_kanidm_client_sends_the_service_account_bearer_token():
    transport, requests = kanidm_stub({("GET", "/v1/group"): (200, [])})
    assert make_kanidm(transport).list_groups() == []
    assert requests[0].headers["authorization"] == "Bearer svc-token"


def test_kanidm_client_creates_a_person():
    transport, requests = kanidm_stub({("POST", "/v1/person"): (200, {})})
    make_kanidm(transport).create_person("bob", "Bob B", "bob@example.com")
    assert requests[0].method == "POST"
    assert json.loads(requests[0].content) == {
        "attrs": {"name": ["bob"], "displayname": ["Bob B"], "mail": ["bob@example.com"]}
    }


def test_kanidm_client_updates_attributes():
    transport, requests = kanidm_stub({("PATCH", "/v1/person/alice"): (200, {})})
    make_kanidm(transport).update_attrs(
        "alice", {"displayname": "Alice Smith", "mail": "alice@hospital.lan"}
    )
    assert requests[0].method == "PATCH"
    assert json.loads(requests[0].content) == {
        "attrs": {"displayname": ["Alice Smith"], "mail": ["alice@hospital.lan"]}
    }


def test_kanidm_client_group_membership_add_and_remove():
    # T7 LIVE VERIFY (kanidm 1.12.2): both calls use the SAME path with
    # a raw JSON ARRAY body (an object body 422s; person-in-path DELETE
    # is a 404). Adding is POST, removing is DELETE.
    transport, requests = kanidm_stub({
        ("POST", "/v1/group/nurses/_attr/member"): (200, None),
        ("DELETE", "/v1/group/nurses/_attr/member"): (200, None),
    })
    client = make_kanidm(transport)
    client.set_membership("nurses", "alice", True)
    client.set_membership("nurses", "alice", False)
    post, delete = requests
    assert post.method == "POST"
    assert json.loads(post.content) == ["alice"]
    assert delete.method == "DELETE"
    assert json.loads(delete.content) == ["alice"]


def test_kanidm_client_person_in_group():
    transport, _ = kanidm_stub({
        ("GET", "/v1/group/nurses"): (200, {"attrs": {"name": ["nurses"], "member": ["alice"]}}),
    })
    client = make_kanidm(transport)
    assert client.person_in_group("alice", "nurses") is True
    assert client.person_in_group("bob", "nurses") is False


def test_kanidm_client_person_in_group_matches_spn_members():
    # T7 LIVE VERIFY (kanidm 1.12.2): the v1 group record lists members
    # as SPNs ("alice@idm.example.com") — the bare-name session user must
    # still match, or every admin is locked out of arca-people.
    transport, _ = kanidm_stub({
        ("GET", "/v1/group/nurses"): (
            200,
            {
                "attrs": {
                    "name": ["nurses"],
                    "member": ["alice@idm.example.com", "bob@idm.example.com"],
                }
            },
        ),
    })
    client = make_kanidm(transport)
    assert client.person_in_group("alice", "nurses") is True
    assert client.person_in_group("bob", "nurses") is True
    assert client.person_in_group("carol", "nurses") is False
    # a same-prefix different-name SPN must not match by prefix alone
    transport2, _ = kanidm_stub({
        ("GET", "/v1/group/nurses"): (
            200,
            {"attrs": {"name": ["nurses"], "member": ["alice2@idm.example.com"]}},
        ),
    })
    assert make_kanidm(transport2).person_in_group("alice", "nurses") is False


def test_kanidm_client_reset_credential_link():
    # T7 LIVE VERIFY: GET with the TTL in the query string (POST is 405
    # on the live IdP); the body carries token + expiry_time.
    transport, requests = kanidm_stub({
        ("GET", "/v1/person/alice/_credential/_update_intent"):
            (200, {"token": "tok123", "expiry_time": 1796952511}),
    })
    link = make_kanidm(transport).reset_credential_link("alice")
    assert link == f"{KANIDM_BASE}/ui/reset?token=tok123"
    assert requests[0].method == "GET"
    assert "ttl=3600" in str(requests[0].url)


def test_kanidm_client_apply_person_creates_with_groups():
    transport, requests = kanidm_stub({
        ("POST", "/v1/person"): (200, {}),
        ("POST", "/v1/group/nurses/_attr/member"): (200, {}),
    })
    make_kanidm(transport).apply_person(
        "bob", {"name": "bob", "displayname": "Bob", "mail": "bob@x"},
        ["nurses"], create=True,
    )
    assert [r.method for r in requests] == ["POST", "POST"]


def test_kanidm_client_apply_person_updates_attrs_and_adds_groups_only():
    # Bundle policy (Task 2): group membership merges additively — the
    # Kanidm client never removes memberships it did not place, and only
    # POSTs groups the person is not already in.
    transport, requests = kanidm_stub({
        ("PATCH", "/v1/person/alice"): (200, {}),
        ("GET", "/v1/person/alice"): (200, {"attrs": {"memberof": ["nurses"]}}),
        ("POST", "/v1/group/former/_attr/member"): (200, {}),
    })
    make_kanidm(transport).apply_person(
        "alice", {"displayname": "Alice Smith", "mail": "alice@hospital.lan"},
        ["nurses", "former"], create=False,
    )
    assert requests[0].method == "PATCH"
    assert json.loads(requests[0].content) == {
        "attrs": {"displayname": ["Alice Smith"], "mail": ["alice@hospital.lan"]}
    }
    assert [r.method for r in requests[1:]] == ["GET", "POST"]


# --- Fix round 1: session expiry, account validity, fail-closed paths -------


def mint_session(user="admin-person", exp=None):
    signer = SessionSigner(SESSION_SECRET)
    payload = {"user": user}
    if exp is not None:
        payload["exp"] = exp
    return signer.dumps(payload)


def test_expired_session_is_refused_and_the_cookie_cleared(fake_dir, oidc_config):
    client = TestClient(build_app(fake_dir, oidc_config))
    client.get(
        "/", cookies={"arca_people_session": mint_session(exp=int(time.time()) - 10)},
        follow_redirects=False,
    )
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(AUTHORIZE_PREFIX)
    assert client.cookies.get("arca_people_session") is None, (
        "the dead cookie must be explicitly cleared, not replayed"
    )


def test_session_without_exp_is_refused_fail_closed(fake_dir, oidc_config):
    # A payload minted by an older signer shape (no exp) must not authenticate.
    client = TestClient(build_app(fake_dir, oidc_config))
    response = client.get(
        "/", cookies={"arca_people_session": mint_session()}, follow_redirects=False
    )
    assert response.status_code == 302
    assert response.headers["location"].startswith(AUTHORIZE_PREFIX)


def test_session_expiry_uses_the_configured_max_age(fake_dir, oidc_config):
    client = TestClient(
        build_app(fake_dir, oidc_config, session_max_age_seconds=-1)
    )
    login(client)  # the callback mints a session already past its exp
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert client.cookies.get("arca_people_session") is None


def test_fresh_session_still_authenticates(admin_client):
    login(admin_client)
    page = admin_client.get("/")
    assert page.status_code == 200
    assert "Alice A" in page.text


def test_locked_account_is_refused_even_with_a_valid_session(
    fake_dir, oidc_config
):
    client = TestClient(build_app(fake_dir, oidc_config))
    login(client)
    fake_dir.locked.add("admin-person")  # the account is locked mid-session
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 403
    assert "Not authorized" in response.text
    assert ("person_is_active", "admin-person") in fake_dir.calls


def test_account_validity_check_can_be_disabled(fake_dir, oidc_config):
    client = TestClient(build_app(fake_dir, oidc_config, check_account_valid=False))
    login(client)
    fake_dir.locked.add("admin-person")
    assert client.get("/").status_code == 200


def test_directory_outage_mid_session_is_a_fail_closed_503(
    fake_dir, oidc_config
):
    client = TestClient(build_app(fake_dir, oidc_config))
    login(client)

    def down():
        raise KanidmError("kanidm did not answer")

    fake_dir.list_persons = down
    response = client.get("/")
    assert response.status_code == 503
    assert "not answering" in response.text


def test_reset_page_survives_a_qr_capacity_overflow(admin_client, fake_dir):
    login(admin_client)
    fake_dir.calls.clear()
    # An over-long reset link (beyond even a v10-L symbol): the page must
    # still render the link as text with a plain note — never a 500.
    fake_dir.reset_credential_link = lambda person, ttl_seconds=3600: (
        "https://idm.example.com/ui/reset?token=" + "z" * 300
    )
    page = admin_client.get("/persons/alice/reset")
    assert page.status_code == 200
    assert "too long for a QR code" in page.text
    assert "https://idm.example.com/ui/reset?token=" + "z" * 300 in page.text
    assert "<svg" not in page.text


def test_save_without_channels_says_so_and_skips_the_writer(
    fake_dir, oidc_config
):
    written = []
    client = TestClient(
        build_app(
            fake_dir, oidc_config,
            channel_writer=lambda *args: written.append(args),
        )
    )
    login(client)
    response = client.post(
        "/persons/alice",
        data={"displayname": "Alice A", "email": "", "phone": ""},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/persons/alice?saved=1&channel=none"
    assert written == [], "the writer must not be called with nothing to capture"
    page = client.get("/persons/alice?saved=1&channel=none")
    assert "No notification channels captured" in page.text
    page_es = client.get("/persons/alice?saved=1&channel=none&lang=es")
    assert "No se capturaron canales de notificación" in page_es.text


def test_oidc_failure_log_does_not_leak_the_code_and_state(fake_dir, caplog):
    import logging as _logging

    stub = OidcStub(token_payload={"error": "invalid_grant"}, token_status=400)
    client = TestClient(build_app(fake_dir, stub.config))
    start_login(client)
    with caplog.at_level(_logging.WARNING, logger="compendium.people"):
        state = parse_qs(
            urlsplit(client.get("/auth/login", follow_redirects=False)
                     .headers["location"]).query
        )["state"][0]
        client.get(f"/auth/callback?code=secret-code&state={state}")
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "secret-code" not in messages
    assert state not in messages
    assert "/auth/callback" in messages


def test_kanidm_client_person_is_active_past_expiry_is_inactive():
    transport, _ = kanidm_stub({
        ("GET", "/v1/person/alice"): (200, {
            "attrs": {"account_expire": ["2020-01-01T00:00:00Z"]}
        }),
    })
    assert make_kanidm(transport).person_is_active("alice") is False


def test_kanidm_client_person_is_active_future_or_absent_expiry_is_active():
    transport, _ = kanidm_stub({
        ("GET", "/v1/person/alice"): (200, {
            "attrs": {"account_expire": ["2999-01-01T00:00:00Z"]}
        }),
        ("GET", "/v1/person/bob"): (200, {"attrs": {}}),
    })
    client = make_kanidm(transport)
    assert client.person_is_active("alice") is True
    assert client.person_is_active("bob") is True


def test_kanidm_client_person_is_active_fails_closed_on_directory_errors():
    # A 404/500 from the directory (undefined stub paths) must deny, never
    # allow: an uncertain account is refused.
    transport, _ = kanidm_stub({})
    assert make_kanidm(transport).person_is_active("alice") is False


def test_transport_for_pins_the_site_ca_in_production(tmp_path):
    # T7 LIVE VERIFY (kanidm 1.12.2): the flow's HTTPS calls must verify
    # kanidm against the per-site CA — without it the token exchange
    # fails with CERTIFICATE_VERIFY_FAILED (the IdP's chain is unknown
    # to the system trust store). The test seam passes through untouched.
    from compendium.people.oidc import _transport_for

    seam = httpx.MockTransport(lambda request: httpx.Response(200))
    cfg = OidcConfig(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI, transport=seam,
    )
    assert _transport_for(cfg) is seam

    # The real transport loads the CA file eagerly — hand it a parseable
    # (throwaway, self-signed) PEM, the same shape as the site CA.
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "t7")]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "t7")]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(
            datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)
        )
        .not_valid_after(
            datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=1)
        )
        .sign(key, hashes.SHA256())
    )
    ca_file = tmp_path / "ca.pem"
    ca_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    prod = OidcConfig(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI, ca_cert=str(ca_file),
    )
    transport = _transport_for(prod)
    assert isinstance(transport, httpx.AsyncHTTPTransport)

    default = OidcConfig(
        issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
    )
    assert _transport_for(default) is None
