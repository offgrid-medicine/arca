"""Sneakernet identity bundles: signed+encrypted person/group DATA only.

The identity-notify wave's federation path: site A exports its people as a
bundle, encrypts it to site B's key, and transports it by sneakernet; site B
verifies, diffs per person against its directory, and applies with admin
confirmation. Credentials (passwords, TOTP, passkeys) NEVER travel — export
ships ONLY allowlisted attributes (ruling IN-R3): the exact keys
``name``/``displayname``/``mail`` plus group membership, and refuses the
whole person (naming person + attribute) on anything else. This is an
allowlist rather than a credential-marker denylist deliberately: Kanidm
person attributes are a known-small set, and a denylist is gameable — any
newly named credential attribute would sail through it. Refusal (not silent
dropping) also makes every new attribute an explicit, reviewed decision
instead of hiding schema drift.

Cryptographic shape (sign-then-encrypt, ``cryptography`` only):

- Payload: canonical JSON — ``json.dumps(obj, sort_keys=True,
  separators=(",", ":"))`` — of ``{format, exported_at, origin_site,
  persons: [{name, attrs, groups}], groups}``. The ed25519 signature is
  computed over THOSE EXACT BYTES; any re-serialization invalidates it.
- Envelope (``arca-identity-envelope@1``): the signer signs the canonical
  payload bytes FIRST; then AES-256-GCM encrypts ``signature || payload``
  (12-byte nonce from ``os.urandom``). The AES key is X25519 ECDH — an
  ephemeral sender key against the recipient's invite key, distilled with
  HKDF-SHA256. The envelope metadata (``format || recipient_fp ||
  ephemeral_pubkey``, canonically serialized) is bound as AEAD associated
  data, so re-addressing an envelope to another site or swapping its fields
  breaks the GCM tag. Envelope JSON: ``{format, recipient_fp, nonce,
  ciphertext, ephemeral_pubkey}`` with nonce/ciphertext/ephemeral_pubkey
  base64-encoded. (``ephemeral_pubkey`` rides alongside the specified fields
  because the recipient needs the sender's ECDH public key to open the box —
  a static field set alone cannot convey it.)

Trust bootstrap (TOFU invite ceremony): the destination operator generates
an invite file (site name + encryption public key + fingerprint, which is
SHA-256 of the key's DER encoding rendered as colon-grouped hex). The source
verifies the fingerprint OUT OF BAND — same trust posture as the admin
password — via ``verify_invite``, and only verified invites are persisted to
the JSON invite store (written 0o600). ``encrypt_bundle`` refuses anything
that is not a ``VerifiedInvite``; the CLI additionally insists the invite
matches the persisted store entry, so a swapped or store-tampered invite
fails closed.

Conflict policy, per the spec: per-attribute last-write-wins comparing the
bundle's ``exported_at`` against the record's ``updated_at``; group
membership merges additively — removals are never applied; the confirm
callback gates every write, and an abort leaves the client untouched.
Trust assumption (documented): the source site is trusted for the
attributes it writes — LWW-by-timestamp means a source with a skewed or
far-future clock wins its collisions. Accepted posture for v1 (sneakernet
sites are few and known); monotonic counters are the recorded follow-up.
Recipients clamp the worst case: a bundle whose ``exported_at`` is more
than ~5 minutes in the future relative to the import-time wall clock is
refused as clock-skewed (``parse_bundle``/``decrypt_verify``). Timestamps
without a timezone are likewise refused — naive-vs-aware comparisons are
ambiguous and fail closed.

Everything here is offline. The CLI speaks plain language to stderr and
exits non-zero on failure.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

BUNDLE_FORMAT = "arca-identity-bundle@1"
ENVELOPE_FORMAT = "arca-identity-envelope@1"
INVITE_FORMAT = "arca-identity-invite@1"
STORE_FORMAT = "arca-identity-invites@1"

# Attribute allowlist for bundle export (ruling IN-R3). ONLY these exact
# lowercase keys ship in bundles, plus group membership. Export refuses any
# other attribute, naming the person and the attribute — silent dropping
# would hide schema drift; refusal makes every new attribute an explicit,
# reviewed decision. This is deliberately an allowlist, not a credential-
# marker denylist: Kanidm person attributes are a known-small set, and a
# denylist is gameable — any newly named credential attribute
# ("recovery_phrase", "webauthn_key", ...) would sail right through it.
ALLOWED_ATTRS = frozenset({"name", "displayname", "mail"})

# Recipient-side clock-skew tolerance: a bundle whose exported_at is more
# than this far in the future relative to the import-time wall clock is
# refused (see decrypt_verify/parse_bundle). Trust assumption, documented:
# the source site is trusted for the attributes it writes, and LWW-by-
# timestamp means a source with a skewed/far-future clock wins conflicts —
# accepted for v1; monotonic counters are the recorded follow-up.
FUTURE_SKEW_TOLERANCE_MINUTES = 5

_SIGNATURE_LEN = 64
_ENVELOPE_INFO = ENVELOPE_FORMAT.encode()


class BundleError(Exception):
    """A bundle that cannot be trusted: tampered, wrong key, untrusted
    signer, bad signature, credential-ish attribute data, or wrong format."""


class InviteError(Exception):
    """An invite or invite store that fails verification."""


# --- keys --------------------------------------------------------------------


def fingerprint(pubkey) -> str:
    """SHA-256 of the key's DER (SubjectPublicKeyInfo), colon-grouped hex."""
    der = pubkey.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    digest = hashlib.sha256(der).hexdigest()
    return ":".join(digest[i : i + 2] for i in range(0, len(digest), 2))


@dataclass
class SiteKeys:
    """One ed25519 signing key + one X25519 encryption key for a site."""

    signing: Ed25519PrivateKey
    encryption: X25519PrivateKey

    def save_pem(self, directory: Path | str) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        _write_private_pem(directory / "signing.pem", self.signing)
        _write_private_pem(directory / "encryption.pem", self.encryption)

    @classmethod
    def load_pem(cls, directory: Path | str) -> SiteKeys:
        directory = Path(directory)
        return cls(
            signing=_load_signing_key(directory / "signing.pem"),
            encryption=serialization.load_pem_private_key(
                (directory / "encryption.pem").read_bytes(), password=None
            ),
        )


def generate_site_keys() -> SiteKeys:
    """A fresh per-site keypair: ed25519 for signing, X25519 for encryption."""
    return SiteKeys(
        signing=Ed25519PrivateKey.generate(),
        encryption=X25519PrivateKey.generate(),
    )


def _write_private_pem(path: Path, key) -> None:
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    _write_owner_only(path, pem)


def _write_owner_only(path: Path | str, data: bytes | str) -> None:
    """Write a file with 0o600 permissions (chmod too, so re-writes of an
    existing sloppily-permissioned file are tightened)."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data.encode() if isinstance(data, str) else data)
    os.chmod(path, 0o600)


def _load_signing_key(path: Path | str) -> Ed25519PrivateKey:
    return serialization.load_pem_private_key(
        Path(path).read_bytes(), password=None
    )


def _load_public_key(path: Path | str):
    return serialization.load_pem_public_key(Path(path).read_bytes())


# --- bundle payload (canonical JSON, data only) -------------------------------


def canonical_bytes(obj: Any) -> bytes:
    """The exact bytes signatures are computed over: sorted keys, tight
    separators. Re-serializing any other way invalidates the signature."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def build_bundle(
    origin_site: str,
    persons: list[dict],
    groups: list[str],
    exported_at: str | None = None,
) -> bytes:
    """Canonical bundle bytes; refuses any person carrying an attribute
    outside the allowlist (ruling IN-R3 — only name/displayname/mail ship;
    refusal, not silent dropping, so new attrs are a reviewed decision)."""
    clean_persons = []
    for person in persons:
        name = person.get("name", "<unnamed>")
        for attr in person.get("attrs", {}):
            if attr not in ALLOWED_ATTRS:
                raise BundleError(
                    f"refusing to export person '{name}': attribute '{attr}' "
                    f"is not in the bundle allowlist "
                    f"{sorted(ALLOWED_ATTRS)} — credentials and unreviewed "
                    f"attributes never travel in identity bundles; add the "
                    f"attribute to the allowlist deliberately or enroll it "
                    f"on the destination instead"
                )
        clean_persons.append(
            {
                "name": person["name"],
                "attrs": dict(person.get("attrs", {})),
                "groups": sorted(set(person.get("groups", []))),
            }
        )
    bundle = {
        "format": BUNDLE_FORMAT,
        "exported_at": exported_at or datetime.now(UTC).isoformat(),
        "origin_site": origin_site,
        "persons": clean_persons,
        "groups": sorted(set(groups)),
    }
    return canonical_bytes(bundle)


def parse_bundle(payload: bytes, now: datetime | None = None) -> dict:
    """Parse and validate bundle bytes; refuse anything of the wrong shape,
    any naive timestamp, or a wildly future-dated exported_at (clock-skew
    clamp, :data:`FUTURE_SKEW_TOLERANCE_MINUTES`)."""
    try:
        bundle = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as exc:
        raise BundleError(f"bundle is not valid JSON: {exc}") from exc
    if not isinstance(bundle, dict) or bundle.get("format") != BUNDLE_FORMAT:
        raise BundleError(
            f"unrecognized bundle format (expected {BUNDLE_FORMAT!r}); "
            "refusing to import"
        )
    if not isinstance(bundle.get("persons"), list):
        raise BundleError("bundle has no persons list; refusing to import")
    _check_exported_at(bundle, now)
    return bundle


def _parse_ts(value: str, what: str) -> datetime:
    """Parse an ISO timestamp, failing closed: naive timestamps (no
    timezone) are ambiguous in LWW comparisons and are refused."""
    try:
        ts = datetime.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise BundleError(f"{what} is not an ISO timestamp: {value!r}") from exc
    if ts.tzinfo is None:
        raise BundleError(
            f"{what} has no timezone ({value!r}) — refusing to compare "
            f"ambiguous timestamps; export with an offset or Z suffix"
        )
    return ts


def _check_exported_at(bundle: dict, now: datetime | None) -> None:
    exported_at = _parse_ts(bundle.get("exported_at"), "bundle exported_at")
    wall = now or datetime.now(UTC)
    if wall.tzinfo is None:
        wall = wall.replace(tzinfo=UTC)
    if exported_at - wall > timedelta(minutes=FUTURE_SKEW_TOLERANCE_MINUTES):
        raise BundleError(
            f"bundle exported_at {exported_at.isoformat()} is more than "
            f"{FUTURE_SKEW_TOLERANCE_MINUTES} minutes in the future — the "
            f"source site's clock is badly skewed; fix its clock and "
            f"re-export rather than importing stale-looking data"
        )


# --- envelope: sign canonical bytes, then AES-256-GCM -------------------------


@dataclass
class Envelope:
    format: str
    recipient_fp: str
    nonce: bytes
    ciphertext: bytes
    ephemeral_pubkey: X25519PublicKey

    def to_json_bytes(self) -> bytes:
        return json.dumps(
            {
                "format": self.format,
                "recipient_fp": self.recipient_fp,
                "nonce": base64.b64encode(self.nonce).decode(),
                "ciphertext": base64.b64encode(self.ciphertext).decode(),
                "ephemeral_pubkey": base64.b64encode(
                    self.ephemeral_pubkey.public_bytes(
                        serialization.Encoding.Raw,
                        serialization.PublicFormat.Raw,
                    )
                ).decode(),
            },
            indent=2,
        ).encode()

    @classmethod
    def from_json_bytes(cls, data: bytes) -> Envelope:
        try:
            raw = json.loads(data)
            nonce = base64.b64decode(raw["nonce"], validate=True)
            ciphertext = base64.b64decode(raw["ciphertext"], validate=True)
            ephemeral = X25519PublicKey.from_public_bytes(
                base64.b64decode(raw["ephemeral_pubkey"], validate=True)
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise BundleError(f"envelope is malformed: {exc}") from exc
        return cls(
            format=raw["format"],
            recipient_fp=raw["recipient_fp"],
            nonce=nonce,
            ciphertext=ciphertext,
            ephemeral_pubkey=ephemeral,
        )


def _envelope_aad(format: str, recipient_fp: str, ephemeral_pubkey) -> bytes:
    """AEAD associated data binding the envelope metadata (format,
    recipient_fp, ephemeral_pubkey) to the ciphertext: re-addressing or
    field-swapping an envelope breaks the GCM tag."""
    return canonical_bytes(
        {
            "ephemeral_pubkey": base64.b64encode(
                ephemeral_pubkey.public_bytes(
                    serialization.Encoding.Raw, serialization.PublicFormat.Raw
                )
            ).decode(),
            "format": format,
            "recipient_fp": recipient_fp,
        }
    )


def encrypt_bundle(
    payload_bytes: bytes,
    recipient: VerifiedInvite | X25519PublicKey,
    signer_ed25519_key: Ed25519PrivateKey,
) -> Envelope:
    """Sign the payload bytes, then encrypt ``signature || payload`` to the
    recipient's verified invite key. A bare public key is REFUSED: bundles
    may only be addressed to keys that completed the TOFU invite ceremony."""
    if isinstance(recipient, VerifiedInvite):
        recipient_pubkey = recipient.pubkey
    elif isinstance(recipient, X25519PublicKey):
        raise BundleError(
            "refusing to encrypt to an unverified key: run the invite "
            "ceremony first (invite create on the destination, invite "
            "verify with the out-of-band fingerprint on this site)"
        )
    else:
        raise BundleError(f"unrecognized recipient: {type(recipient).__name__}")
    # Sign FIRST, over the exact payload bytes (canonical JSON for bundles).
    signature = signer_ed25519_key.sign(payload_bytes)
    ephemeral = X25519PrivateKey.generate()
    shared = ephemeral.exchange(recipient_pubkey)
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=_ENVELOPE_INFO
    ).derive(shared)
    nonce = os.urandom(12)
    aad = _envelope_aad(ENVELOPE_FORMAT, fingerprint(recipient_pubkey), ephemeral.public_key())
    ciphertext = AESGCM(key).encrypt(nonce, signature + payload_bytes, aad)
    return Envelope(
        format=ENVELOPE_FORMAT,
        recipient_fp=fingerprint(recipient_pubkey),
        nonce=nonce,
        ciphertext=ciphertext,
        ephemeral_pubkey=ephemeral.public_key(),
    )


def decrypt_verify(
    envelope: Envelope,
    recipient_x25519_key: X25519PrivateKey,
    trusted_signers: dict[str, Any],
    now: datetime | None = None,
) -> bytes:
    """Open an envelope and return the payload bytes. Every distrust path —
    wrong recipient key, tampered ciphertext or metadata (the envelope
    fields are AEAD-associated-data bound), untrusted signer, bad signature,
    or a far-future exported_at (clock skew) — raises BundleError and never
    returns plaintext."""
    if envelope.format != ENVELOPE_FORMAT:
        raise BundleError(
            f"unrecognized envelope format {envelope.format!r}; refusing"
        )
    if envelope.recipient_fp != fingerprint(recipient_x25519_key.public_key()):
        raise BundleError(
            "this bundle is not addressed to this site's key — it belongs "
            f"to {envelope.recipient_fp}; refusing to decrypt"
        )
    try:
        shared = recipient_x25519_key.exchange(envelope.ephemeral_pubkey)
    except ValueError as exc:  # low-order point etc.
        raise BundleError(f"key agreement failed: {exc}") from exc
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=_ENVELOPE_INFO
    ).derive(shared)
    aad = _envelope_aad(envelope.format, envelope.recipient_fp, envelope.ephemeral_pubkey)
    try:
        plaintext = AESGCM(key).decrypt(envelope.nonce, envelope.ciphertext, aad)
    except Exception as exc:
        raise BundleError(
            "bundle could not be decrypted (tampered in transit or opened "
            "with the wrong key)"
        ) from exc
    if len(plaintext) < _SIGNATURE_LEN:
        raise BundleError("bundle plaintext is too short to carry a signature")
    signature, payload = plaintext[:_SIGNATURE_LEN], plaintext[_SIGNATURE_LEN:]
    for signer_pubkey in trusted_signers.values():
        try:
            signer_pubkey.verify(signature, payload)
        except InvalidSignature:
            continue
        # The signature is over these exact bytes, so the exported_at we
        # check here is the one the trusted signer produced.
        try:
            maybe_bundle = json.loads(payload)
        except ValueError:
            maybe_bundle = None
        if isinstance(maybe_bundle, dict) and "exported_at" in maybe_bundle:
            _check_exported_at(maybe_bundle, now)
        return payload
    raise BundleError(
        "bundle signature could not be verified with any trusted signer "
        "key — the signer is untrusted or the bundle was tampered with"
    )


# --- TOFU invite ceremony ------------------------------------------------------


@dataclass
class VerifiedInvite:
    """An invite whose fingerprint matched out-of-band; the only kind
    ``encrypt_bundle`` accepts."""

    site: str
    fingerprint: str
    pubkey: X25519PublicKey
    invite: dict = field(default_factory=dict)


def create_invite(site_name: str, enc_pubkey: X25519PublicKey) -> str:
    """The destination's invite file: its public key + fingerprint + site.
    Transported to the source by sneakernet or QR."""
    invite = {
        "format": INVITE_FORMAT,
        "site": site_name,
        "fingerprint": fingerprint(enc_pubkey),
        "enc_pubkey_pem": enc_pubkey.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode(),
    }
    return json.dumps(invite, indent=2)


def verify_invite(invite: str | dict, expected_fingerprint: str) -> VerifiedInvite:
    """TOFU check: the invite's key must hash to the fingerprint the
    operator verified out of band. The embedded fingerprint field alone is
    never trusted — it is recomputed from the key."""
    if isinstance(invite, (str, bytes)):
        try:
            raw = json.loads(invite)
        except ValueError as exc:
            raise InviteError(f"invite is not valid JSON: {exc}") from exc
    else:
        raw = dict(invite)
    if raw.get("format") != INVITE_FORMAT:
        raise InviteError(
            f"unrecognized invite format {raw.get('format')!r}; refusing"
        )
    pem = raw.get("enc_pubkey_pem")
    if not isinstance(pem, str):
        raise InviteError(
            f"invite public key is not a PEM string (got "
            f"{type(pem).__name__}); the invite file is corrupted or forged"
        )
    try:
        pubkey = serialization.load_pem_public_key(pem.encode())
    except ValueError as exc:
        raise InviteError(
            f"invite public key is unreadable (corrupted or tampered?): {exc}"
        ) from exc
    if not isinstance(pubkey, X25519PublicKey):
        raise InviteError("invite key is not an X25519 encryption key")
    actual = fingerprint(pubkey)
    if actual != expected_fingerprint:
        raise InviteError(
            f"invite fingerprint mismatch: expected {expected_fingerprint} "
            f"but the invite key hashes to {actual} — do NOT trust this "
            f"invite; re-verify out of band (the file may be forged or "
            f"corrupted)"
        )
    return VerifiedInvite(
        site=raw.get("site", "<unknown>"),
        fingerprint=actual,
        pubkey=pubkey,
        invite=raw,
    )


class InviteStore:
    """Verified invites persisted as JSON so the ceremony is one-time per
    site. Loading re-verifies every entry against its recorded fingerprint,
    so a tampered store fails closed instead of minting trust."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def save(self, verified: VerifiedInvite) -> None:
        raw = self._read_all()
        raw["invites"][verified.fingerprint] = {
            "format": INVITE_FORMAT,
            "site": verified.site,
            "fingerprint": verified.fingerprint,
            "enc_pubkey_pem": verified.pubkey.public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode(),
        }
        _write_owner_only(self.path, json.dumps(raw, indent=2, sort_keys=True))

    def load(self, expected_fingerprint: str) -> VerifiedInvite:
        raw = self._read_all()
        entry = raw["invites"].get(expected_fingerprint)
        if entry is None:
            raise InviteError(
                f"no verified invite for fingerprint {expected_fingerprint} "
                f"in {self.path} — run the invite ceremony (invite create on "
                f"the destination, invite verify here) before exporting"
            )
        # Re-verify instead of trusting the file: a tampered store must not
        # mint trust.
        return verify_invite(entry, expected_fingerprint)

    def _read_all(self) -> dict:
        if not self.path.exists():
            return {"format": STORE_FORMAT, "invites": {}}
        try:
            raw = json.loads(self.path.read_text())
        except ValueError as exc:
            raise InviteError(
                f"invite store {self.path} is corrupt ({exc}); re-run the "
                f"invite ceremony for this site"
            ) from exc
        if not isinstance(raw, dict) or not isinstance(
            raw.get("invites"), dict
        ):
            raise InviteError(
                f"invite store {self.path} is malformed; re-run the invite "
                f"ceremony for this site"
            )
        return raw


# --- directory boundary: pure diff/apply ---------------------------------------


@dataclass
class PersonState:
    """One directory record as the importer sees it."""

    attrs: dict[str, Any]
    groups: list[str]
    updated_at: str


@runtime_checkable
class DirectoryClient(Protocol):
    """The Task 4 thin Kanidm client implements this; tests use a fake."""

    def list_persons(self) -> dict[str, PersonState]: ...

    def apply_person(self, name: str, attrs: dict, groups: list[str], create: bool) -> None: ...


@dataclass
class PersonDiff:
    """What applying the bundle does to one person. ``attrs``/``groups``
    are the RESULTING full values; ``changed_attrs``/``added_groups`` say
    what the bundle contributed."""

    name: str
    action: str  # "create" | "update" | "none"
    attrs: dict[str, Any]
    groups: list[str]
    changed_attrs: list[str] = field(default_factory=list)
    added_groups: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.action == "none":
            return f"none   {self.name} (no changes)"
        bits = []
        if self.changed_attrs:
            bits.append(f"{len(self.changed_attrs)} attr(s): {', '.join(self.changed_attrs)}")
        if self.added_groups:
            bits.append(f"+group(s): {', '.join(self.added_groups)}")
        return f"{self.action:6} {self.name} ({'; '.join(bits)})"


@dataclass
class ApplyReport:
    applied: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    aborted: bool = False


def diff_bundle(bundle: dict, current: dict[str, PersonState]) -> list[PersonDiff]:
    """Per-person create/update/none against the directory state. Colliding
    attributes resolve last-write-wins PER ATTRIBUTE: the bundle's
    ``exported_at`` beats the record's ``updated_at`` or not, applied to
    each attribute independently. Attributes only in the directory are
    never removed; groups merge as a union (removals never applied). Pure:
    inputs are not mutated."""
    exported_at = _parse_ts(bundle["exported_at"], "bundle exported_at")
    diffs = []
    for person in bundle["persons"]:
        name = person["name"]
        record = current.get(name)
        bundle_attrs = person.get("attrs", {})
        bundle_groups = set(person.get("groups", []))
        if record is None:
            diffs.append(
                PersonDiff(
                    name=name,
                    action="create",
                    attrs=dict(bundle_attrs),
                    groups=sorted(bundle_groups),
                    changed_attrs=sorted(bundle_attrs),
                    added_groups=sorted(bundle_groups),
                )
            )
            continue
        updated_at = _parse_ts(record.updated_at, f"record updated_at for '{name}'")
        bundle_wins = exported_at >= updated_at
        merged_attrs = dict(record.attrs)
        changed = []
        for key, value in bundle_attrs.items():
            if key not in merged_attrs or bundle_wins:
                if merged_attrs.get(key) != value:
                    changed.append(key)
                merged_attrs[key] = value
        merged_groups = sorted(set(record.groups) | bundle_groups)
        added_groups = sorted(bundle_groups - set(record.groups))
        diffs.append(
            PersonDiff(
                name=name,
                action="update" if changed or added_groups else "none",
                attrs=merged_attrs,
                groups=merged_groups,
                changed_attrs=changed,
                added_groups=added_groups,
            )
        )
    return diffs


def apply_bundle(
    client: DirectoryClient,
    diffs: list[PersonDiff],
    confirm: Callable[[list[PersonDiff]], bool],
) -> ApplyReport:
    """The confirm callback sees the full diff and gates EVERY write; on
    False the client is left completely untouched."""
    if not confirm(list(diffs)):
        return ApplyReport(
            applied=[],
            unchanged=[d.name for d in diffs],
            aborted=True,
        )
    report = ApplyReport()
    for diff in diffs:
        if diff.action == "none":
            report.unchanged.append(diff.name)
            continue
        client.apply_person(
            diff.name, diff.attrs, diff.groups, create=diff.action == "create"
        )
        report.applied.append(diff.name)
    return report


# --- state fixtures (offline stand-in until the Task 4 client) ------------------


def load_state_fixture(path: Path | str) -> dict[str, PersonState]:
    """A fixture snapshot of the directory: ``{"persons": [{name, attrs,
    groups, updated_at}]}``."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise BundleError(f"could not read state fixture {path}: {exc}") from exc
    persons = {}
    for entry in raw.get("persons", []):
        persons[entry["name"]] = PersonState(
            attrs=dict(entry.get("attrs", {})),
            groups=list(entry.get("groups", [])),
            updated_at=entry["updated_at"],
        )
    return persons


def dump_state_fixture(persons: dict[str, PersonState]) -> dict:
    return {
        "persons": [
            {
                "name": name,
                "attrs": state.attrs,
                "groups": state.groups,
                "updated_at": state.updated_at,
            }
            for name, state in sorted(persons.items())
        ]
    }


class _FixtureDirectoryClient:
    """DirectoryClient over a loaded fixture; import writes the resulting
    state back out so the ceremony is exercisable offline end to end."""

    def __init__(self, persons: dict[str, PersonState], updated_at: str):
        self.persons = persons
        self.updated_at = updated_at

    def list_persons(self) -> dict[str, PersonState]:
        return dict(self.persons)

    def apply_person(self, name, attrs, groups, create):
        self.persons[name] = PersonState(
            attrs=dict(attrs), groups=list(groups), updated_at=self.updated_at
        )


def _load_payload(path: str, decrypt_key: str | None, signer_key: str | None) -> bytes:
    data = Path(path).read_bytes()
    try:
        raw = json.loads(data)
    except ValueError:
        return data  # not JSON: treat as raw payload bytes
    if isinstance(raw, dict) and "ciphertext" in raw:
        if not decrypt_key or not signer_key:
            raise BundleError(
                "bundle is encrypted; provide --decrypt-key (this site's "
                "encryption key) and --signer-key (the sender's signing key)"
            )
        recipient = serialization.load_pem_private_key(
            Path(decrypt_key).read_bytes(), password=None
        )
        signer_pub = _load_public_key(signer_key)
        return decrypt_verify(
            Envelope.from_json_bytes(data),
            recipient,
            {fingerprint(signer_pub): signer_pub},
        )
    return data


# --- CLI ------------------------------------------------------------------------


def _cmd_keygen(args) -> int:
    keys = generate_site_keys()
    keys.save_pem(args.dir)
    print(f"wrote site keys to {args.dir} (owner-only permissions)")
    print(f"signing fingerprint:    {fingerprint(keys.signing.public_key())}")
    print(f"encryption fingerprint: {fingerprint(keys.encryption.public_key())}")
    return 0


def _cmd_invite_create(args) -> int:
    keys = SiteKeys.load_pem(args.dir)
    invite = create_invite(args.site, keys.encryption.public_key())
    Path(args.out).write_text(invite)
    print(f"wrote invite for site '{args.site}' to {args.out}")
    print(f"encryption fingerprint: {fingerprint(keys.encryption.public_key())}")
    return 0


def _cmd_invite_verify(args) -> int:
    verified = verify_invite(Path(args.invite).read_text(), args.fingerprint)
    InviteStore(args.store).save(verified)
    print(
        f"verified invite for site '{verified.site}' "
        f"({verified.fingerprint}); saved to {args.store}"
    )
    return 0


def _cmd_export(args) -> int:
    signer = _load_signing_key(args.signing_key)
    verified = verify_invite(Path(args.invite).read_text(), args.fingerprint)
    # The persisted store must independently agree with this invite file:
    # catches swapped invites and store tamper in the export path itself.
    stored = InviteStore(args.store).load(args.fingerprint)
    if stored.pubkey.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ) != verified.pubkey.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    ):
        raise InviteError(
            "invite file does not match the verified invite in the store "
            "for this fingerprint — re-run the invite ceremony"
        )
    try:
        fixture = json.loads(Path(args.persons).read_text())
    except (OSError, ValueError) as exc:
        raise BundleError(f"could not read persons fixture: {exc}") from exc
    payload = build_bundle(
        origin_site=fixture["origin_site"],
        persons=fixture.get("persons", []),
        groups=fixture.get("groups", []),
    )
    envelope = encrypt_bundle(payload, verified, signer)
    Path(args.out).write_bytes(envelope.to_json_bytes())
    print(f"wrote encrypted bundle for site '{stored.site}' to {args.out}")
    return 0


def _diff_from_args(args) -> tuple[dict, list[PersonDiff]]:
    payload = _load_payload(args.bundle, args.decrypt_key, args.signer_key)
    bundle = parse_bundle(payload)
    current = load_state_fixture(args.state_from)
    return bundle, diff_bundle(bundle, current)


def _cmd_diff(args) -> int:
    _bundle, diffs = _diff_from_args(args)
    for diff in diffs:
        print(diff.summary())
    return 0


def _cmd_import(args) -> int:
    bundle, diffs = _diff_from_args(args)
    for diff in diffs:
        print(diff.summary())
    if args.yes:
        confirmed = True
    else:
        try:
            answer = input(f"Apply {len(diffs)} person diff(s) to the directory? [y/N]: ")
        except EOFError:
            answer = ""
        confirmed = answer.strip().lower() in {"y", "yes"}
    if not confirmed:
        print("aborted — nothing was changed")
        return 0
    client = _FixtureDirectoryClient(
        load_state_fixture(args.state_from), datetime.now(UTC).isoformat()
    )

    def confirm(ds):
        return True

    report = apply_bundle(client, diffs, confirm)
    print(f"applied: {', '.join(report.applied) or '(none)'}")
    if args.out:
        Path(args.out).write_text(
            json.dumps(dump_state_fixture(client.persons), indent=2, sort_keys=True)
        )
        print(f"wrote resulting state to {args.out}")
    print(f"imported bundle from {bundle['origin_site']}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m compendium.identity",
        description=(
            "Signed+encrypted identity bundles (person/group DATA only — "
            "credentials never travel) with a TOFU invite ceremony. Offline."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    keygen = sub.add_parser("keygen", help="generate this site's signing + encryption keys")
    keygen.add_argument("--dir", required=True, help="directory to write signing.pem/encryption.pem")
    keygen.set_defaults(func=_cmd_keygen)

    invite = sub.add_parser("invite", help="TOFU invite ceremony")
    invite_sub = invite.add_subparsers(dest="invite_command", required=True)
    invite_create = invite_sub.add_parser("create", help="write this site's invite file")
    invite_create.add_argument("--dir", required=True, help="site key directory (from keygen)")
    invite_create.add_argument("--site", required=True, help="this site's name")
    invite_create.add_argument("--out", required=True, help="invite file to write")
    invite_create.set_defaults(func=_cmd_invite_create)
    invite_verify = invite_sub.add_parser(
        "verify", help="verify an invite's fingerprint out of band and persist it"
    )
    invite_verify.add_argument("--invite", required=True, help="invite file received")
    invite_verify.add_argument(
        "--fingerprint", required=True, help="fingerprint verified out of band (colon-grouped hex)"
    )
    invite_verify.add_argument("--store", required=True, help="verified-invite JSON store")
    invite_verify.set_defaults(func=_cmd_invite_verify)

    export = sub.add_parser("export", help="build and encrypt a bundle for a verified site")
    export.add_argument("--signing-key", required=True, help="this site's signing key PEM")
    export.add_argument("--invite", required=True, help="destination's invite file")
    export.add_argument("--fingerprint", required=True, help="destination fingerprint (verified out of band)")
    export.add_argument("--store", required=True, help="verified-invite JSON store")
    export.add_argument(
        "--persons",
        required=True,
        help='fixture JSON: {"origin_site", "persons": [{name, attrs, groups}], "groups"}',
    )
    export.add_argument("--out", required=True, help="encrypted bundle file to write")
    export.set_defaults(func=_cmd_export)

    diff = sub.add_parser("diff", help="print the per-person diff a bundle would apply")
    diff.add_argument("--bundle", required=True, help="bundle file (raw or encrypted)")
    diff.add_argument(
        "--state-from", required=True, help="directory state fixture JSON"
    )
    diff.add_argument("--decrypt-key", help="this site's encryption key PEM (encrypted bundles)")
    diff.add_argument("--signer-key", help="sender's signing public key PEM (encrypted bundles)")
    diff.set_defaults(func=_cmd_diff)

    import_cmd = sub.add_parser("import", help="diff, confirm, then apply a bundle")
    import_cmd.add_argument("--bundle", required=True, help="bundle file (raw or encrypted)")
    import_cmd.add_argument(
        "--state-from", required=True, help="directory state fixture JSON"
    )
    import_cmd.add_argument("--out", help="write the resulting state fixture here")
    import_cmd.add_argument("--decrypt-key", help="this site's encryption key PEM (encrypted bundles)")
    import_cmd.add_argument("--signer-key", help="sender's signing public key PEM (encrypted bundles)")
    import_cmd.add_argument("--yes", action="store_true", help="apply without prompting")
    import_cmd.set_defaults(func=_cmd_import)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (BundleError, InviteError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        # key-material shapes (e.g. a PRIVATE key passed where the
        # sender's PUBLIC signing key belongs) carry plain-language
        # messages already — surface them, never a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
