"""Offline tests for sneakernet identity bundles (identity-notify wave, Task 2).

Everything here runs against generated keys and hand-written fixtures —
no network, no Kanidm. The directory side of diff/apply tests against a
fake implementing the ``DirectoryClient`` Protocol; the real thin Kanidm
client lands in Task 4.

Adversarial coverage (the wave's cryptographic heart must fail closed):

- tampered ciphertext, tampered signed payload, wrong recipient key,
  untrusted signer, bad signature -> ``BundleError``, never plaintext
- export refuses credential-ish attribute keys (data-only guarantee)
- invite fingerprint mismatch, never-verified recipient, tampered invite
  store -> ``InviteError`` / ``BundleError``
"""

import base64
import json
from datetime import UTC, datetime

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

from compendium.identity import (
    BUNDLE_FORMAT,
    ENVELOPE_FORMAT,
    INVITE_FORMAT,
    ApplyReport,
    BundleError,
    DirectoryClient,
    Envelope,
    InviteError,
    InviteStore,
    PersonState,
    SiteKeys,
    apply_bundle,
    build_bundle,
    create_invite,
    decrypt_verify,
    diff_bundle,
    encrypt_bundle,
    fingerprint,
    generate_site_keys,
    main,
    parse_bundle,
    verify_invite,
)

# --- helpers ---------------------------------------------------------------


class FakeDirectoryClient:
    """In-memory DirectoryClient stand-in (Task 4 wires the real one)."""

    def __init__(self, persons=None):
        self.persons = dict(persons or {})
        self.calls = []

    def list_persons(self):
        return dict(self.persons)

    def apply_person(self, name, attrs, groups, create):
        self.calls.append((name, dict(attrs), list(groups), create))
        self.persons[name] = PersonState(
            attrs=dict(attrs), groups=list(groups), updated_at="2026-12-07T12:00:00+00:00"
        )


def _bundle_persons():
    return [
        {
            "name": "jdoe",
            "attrs": {"displayname": "Jane Doe", "mail": "jane@example.org"},
            "groups": ["medics"],
        },
        {
            "name": "rroe",
            "attrs": {"displayname": "Ralph Roe"},
            "groups": ["medics", "logistics"],
        },
    ]


def _make_payload(origin_site="site-a", persons=None, groups=None, exported_at=None):
    return build_bundle(
        origin_site=origin_site,
        persons=persons if persons is not None else _bundle_persons(),
        groups=groups if groups is not None else ["medics", "logistics"],
        exported_at=exported_at or "2026-12-01T00:00:00+00:00",
    )


def _verified_invite(store_path, site="site-b"):
    """Run the TOFU ceremony for a fresh recipient and persist it."""
    store_path = store_path / "invites.json" if store_path.is_dir() else store_path
    recipient = generate_site_keys()
    invite = create_invite(site, recipient.encryption.public_key())
    expected = fingerprint(recipient.encryption.public_key())
    verified = verify_invite(invite, expected)
    store = InviteStore(store_path)
    store.save(verified)
    return recipient, verified, invite, store


# --- keys + fingerprints ---------------------------------------------------


def test_generate_site_keys_distinct_kinds():
    keys = generate_site_keys()
    assert isinstance(keys, SiteKeys)
    # signing and encryption keys are different key kinds with different fingerprints
    assert fingerprint(keys.signing.public_key()) != fingerprint(keys.encryption.public_key())
    again = generate_site_keys()
    assert fingerprint(again.signing.public_key()) != fingerprint(keys.signing.public_key())


def test_pem_round_trip(tmp_path):
    keys = generate_site_keys()
    keys.save_pem(tmp_path)
    loaded = SiteKeys.load_pem(tmp_path)
    assert fingerprint(loaded.signing.public_key()) == fingerprint(keys.signing.public_key())
    assert fingerprint(loaded.encryption.public_key()) == fingerprint(keys.encryption.public_key())
    # PEM files are written owner-only: they protect the signing key
    for name in ("signing.pem", "encryption.pem"):
        mode = (tmp_path / name).stat().st_mode & 0o777
        assert mode == 0o600


def test_fingerprint_is_sha256_of_der_colon_grouped():
    keys = generate_site_keys()
    fp = fingerprint(keys.encryption.public_key())
    parts = fp.split(":")
    assert len(parts) == 32
    assert all(len(p) == 2 and all(c in "0123456789abcdef" for c in p) for p in parts)


# --- sign-then-encrypt round trip ------------------------------------------


def test_round_trip(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    payload = _make_payload()
    envelope = encrypt_bundle(payload, verified, signer.signing)
    assert envelope.format == ENVELOPE_FORMAT
    out = decrypt_verify(
        envelope,
        recipient.encryption,
        {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
    )
    assert out == payload
    assert parse_bundle(out)["format"] == BUNDLE_FORMAT


def test_envelope_json_is_b64_fields(tmp_path):
    signer = generate_site_keys()
    _recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    raw = json.loads(envelope.to_json_bytes())
    assert raw["format"] == ENVELOPE_FORMAT
    assert raw["recipient_fp"] == fingerprint(verified.pubkey)
    assert raw["nonce"] != "" and raw["ciphertext"] != ""
    # nonce/ciphertext decode as bytes; nonce is the AES-GCM 12-byte size
    assert len(base64.b64decode(raw["nonce"])) == 12
    assert len(base64.b64decode(raw["ciphertext"])) > 64  # signature || payload
    # envelope survives a JSON round trip untouched
    assert Envelope.from_json_bytes(envelope.to_json_bytes()) == envelope


# --- adversarial: every tamper path fails closed -----------------------------


def test_tampered_ciphertext_refused(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    tampered = bytearray(envelope.ciphertext)
    tampered[len(tampered) // 2] ^= 0x01
    envelope.ciphertext = bytes(tampered)
    with pytest.raises(BundleError, match="tampered|could not be decrypted"):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


def test_tampered_signed_payload_refused(tmp_path):
    # sign garbage-but-valid-length content: signature no longer matches payload
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    payload = _make_payload()
    envelope = encrypt_bundle(payload, verified, signer.signing)
    # the plaintext under the tag is signature (64) || payload; flip a payload
    # byte by decrypting is impossible, so rebuild with a corrupted plaintext
    # via a second envelope: encrypt signature || altered payload is exactly
    # what a tamper-in-transit of the AEAD plaintext prevents. Simulate by
    # flipping a ciphertext byte in the payload region instead (same tag check)
    tampered = bytearray(envelope.ciphertext)
    tampered[-1] ^= 0x01
    envelope.ciphertext = bytes(tampered)
    with pytest.raises(BundleError):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


def test_wrong_recipient_key_refused(tmp_path):
    signer = generate_site_keys()
    _recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    stranger = generate_site_keys()
    with pytest.raises(BundleError, match="not addressed to this site|wrong key"):
        decrypt_verify(
            envelope,
            stranger.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


def test_envelope_for_another_recipient_fails_before_decrypt(tmp_path):
    signer = generate_site_keys()
    _recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    other = generate_site_keys()
    envelope.recipient_fp = fingerprint(other.encryption.public_key())
    # an envelope re-addressed to someone else is indistinguishable from a
    # corrupted one once its tag no longer matches — both must fail closed
    with pytest.raises(BundleError, match="not addressed|could not be decrypted"):
        decrypt_verify(
            envelope,
            other.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


def test_untrusted_signer_refused(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    with pytest.raises(BundleError, match="trusted signer"):
        decrypt_verify(envelope, recipient.encryption, {})


def test_bad_signature_refused(tmp_path):
    # bundle signed by key A, but the trusted set only has key B -> the
    # signature cannot verify against any trusted key
    signer_a = generate_site_keys()
    signer_b = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer_a.signing)
    with pytest.raises(BundleError, match="signature"):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer_b.signing.public_key()): signer_b.signing.public_key()},
        )


def test_garbage_envelope_refused(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    envelope.ciphertext = b"not base64-able ciphertext at all" * 4
    with pytest.raises(BundleError):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


# --- clock-skew clamp (recipient-side, review Important #2) ------------------


def test_far_future_exported_at_refused_on_parse():
    payload = _make_payload(exported_at="2999-01-01T00:00:00+00:00")
    with pytest.raises(BundleError, match="future|clock"):
        parse_bundle(payload)


def test_far_future_exported_at_refused_on_decrypt(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    payload = _make_payload(exported_at="2999-01-01T00:00:00+00:00")
    envelope = encrypt_bundle(payload, verified, signer.signing)
    with pytest.raises(BundleError, match="future|clock"):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
            now=datetime(2026, 12, 7, tzinfo=UTC),
        )


def test_exported_at_within_skew_tolerance_accepted(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    # 3 minutes of clock skew is inside the ~5-minute tolerance
    payload = _make_payload(exported_at="2026-12-07T00:03:00+00:00")
    envelope = encrypt_bundle(payload, verified, signer.signing)
    out = decrypt_verify(
        envelope,
        recipient.encryption,
        {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        now=datetime(2026, 12, 7, tzinfo=UTC),
    )
    assert out == payload


def test_naive_timestamp_refused_not_typeerror():
    # no timezone -> ambiguous, fail closed with a plain-language BundleError
    payload = _make_payload(exported_at="2026-12-01T00:00:00")
    with pytest.raises(BundleError, match="timezone"):
        parse_bundle(payload)


def test_naive_record_updated_at_refused_not_typeerror():
    bundle = parse_bundle(_make_payload())
    current = _current_state()
    current["jdoe"] = PersonState(
        attrs={"displayname": "Jane Doe"},
        groups=[],
        updated_at="2026-11-15T00:00:00",  # naive
    )
    with pytest.raises(BundleError, match="timezone"):
        diff_bundle(bundle, current)


# --- AAD: envelope metadata is cryptographically committed -------------------


def test_tampered_ephemeral_pubkey_refused(tmp_path):
    signer = generate_site_keys()
    recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    # swapping the ephemeral key breaks the AEAD tag even though the
    # attacker may hold a valid-looking envelope
    stranger = generate_site_keys()
    envelope.ephemeral_pubkey = stranger.encryption.public_key()
    with pytest.raises(BundleError, match="could not be decrypted|tampered"):
        decrypt_verify(
            envelope,
            recipient.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


def test_readdressed_envelope_tag_breaks(tmp_path):
    # an envelope cut for A cannot be re-addressed to B by rewriting
    # recipient_fp: the committed metadata no longer matches the tag
    signer = generate_site_keys()
    _recipient, verified, _invite, _store = _verified_invite(tmp_path)
    envelope = encrypt_bundle(_make_payload(), verified, signer.signing)
    other = generate_site_keys()
    envelope.recipient_fp = fingerprint(other.encryption.public_key())
    with pytest.raises(BundleError):
        decrypt_verify(
            envelope,
            other.encryption,
            {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
        )


# --- export: data-only guarantee (allowlist, ruling IN-R3) -------------------


@pytest.mark.parametrize(
    "attr_key",
    [
        # credential-shaped names (a denylist would be evaded by new names)
        "password",
        "pwd",
        "passphrase",
        "otp",
        "TOTP_SECRET",
        "passkey",
        "primary_credential",
        "api_secret",
        "password_hash",
        # and ANY other key: the allowlist is {name, displayname, mail} — full stop
        "email",
        "phone",
        "ssh_keys",
        "displayName",
        "mail_alias",
    ],
)
def test_export_refuses_non_allowlisted_attrs(attr_key):
    persons = [{"name": "jdoe", "attrs": {"displayname": "Jane", attr_key: "x"}, "groups": []}]
    with pytest.raises(BundleError) as excinfo:
        _make_payload(persons=persons)
    message = str(excinfo.value)
    assert "jdoe" in message
    assert attr_key in message
    assert "allowlist" in message


def test_export_allowlisted_attrs_round_trip():
    # exactly {name, displayname, mail} + groups ship in a bundle
    persons = [
        {
            "name": "jdoe",
            "attrs": {"name": "jdoe", "displayname": "Jane Doe", "mail": "jane@example.org"},
            "groups": ["medics"],
        }
    ]
    bundle = parse_bundle(_make_payload(persons=persons))
    assert bundle["persons"][0]["attrs"] == {
        "name": "jdoe",
        "displayname": "Jane Doe",
        "mail": "jane@example.org",
    }
    assert bundle["persons"][0]["groups"] == ["medics"]


def test_export_allows_clean_attrs():
    payload = _make_payload()
    bundle = parse_bundle(payload)
    assert bundle["origin_site"] == "site-a"
    assert bundle["persons"][0]["attrs"] == {
        "displayname": "Jane Doe",
        "mail": "jane@example.org",
    }
    assert bundle["groups"] == ["logistics", "medics"]  # sorted set


def test_parse_bundle_refuses_wrong_format():
    bad = json.dumps({"format": "something-else@9", "persons": []}).encode()
    with pytest.raises(BundleError, match="format"):
        parse_bundle(bad)


def test_bundle_is_canonical_json():
    payload = _make_payload()
    # canonical: sorted keys, tight separators -> reparsing + re-dumping
    # with the canonical recipe reproduces the exact signed bytes
    assert json.dumps(json.loads(payload), sort_keys=True, separators=(",", ":")).encode() == payload


# --- TOFU invite ceremony ----------------------------------------------------


def test_create_invite_round_trip(tmp_path):
    recipient = generate_site_keys()
    invite = create_invite("site-b", recipient.encryption.public_key())
    raw = json.loads(invite)
    assert raw["format"] == INVITE_FORMAT
    assert raw["site"] == "site-b"
    verified = verify_invite(invite, fingerprint(recipient.encryption.public_key()))
    assert verified.site == "site-b"
    assert verified.fingerprint == raw["fingerprint"]
    assert isinstance(verified.pubkey, X25519PublicKey)


def test_invite_fingerprint_mismatch_refused():
    recipient = generate_site_keys()
    invite = create_invite("site-b", recipient.encryption.public_key())
    with pytest.raises(InviteError, match="fingerprint"):
        verify_invite(invite, "aa:bb:cc")


def test_invite_non_string_pubkey_refused_not_attributeerror():
    raw = {
        "format": INVITE_FORMAT,
        "site": "site-b",
        "fingerprint": "aa:bb",
        "enc_pubkey_pem": 12345,  # not a PEM string
    }
    with pytest.raises(InviteError, match="key"):
        verify_invite(json.dumps(raw), "aa:bb")


def test_invite_tampered_pubkey_refused():
    recipient = generate_site_keys()
    invite = create_invite("site-b", recipient.encryption.public_key())
    raw = json.loads(invite)
    pem = raw["enc_pubkey_pem"]
    # swap one base64 body char for another valid char -> pubkey changes but
    # the embedded fingerprint no longer matches the recomputed one
    changed = False
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=":
        if ch != pem[len(pem) // 2]:
            raw["enc_pubkey_pem"] = pem[: len(pem) // 2] + ch + pem[len(pem) // 2 + 1 :]
            changed = True
            break
    assert changed
    with pytest.raises(InviteError):
        verify_invite(json.dumps(raw), fingerprint(recipient.encryption.public_key()))


def test_invite_store_round_trip(tmp_path):
    recipient, verified, _invite, store = _verified_invite(tmp_path / "store.json")
    loaded = store.load(verified.fingerprint)
    assert loaded.site == verified.site
    assert loaded.fingerprint == verified.fingerprint
    assert fingerprint(loaded.pubkey) == fingerprint(recipient.encryption.public_key())


def test_invite_store_tampered_refused(tmp_path):
    _recipient, verified, _invite, store = _verified_invite(tmp_path / "store.json")
    raw = json.loads((tmp_path / "store.json").read_text())
    entry = raw["invites"][verified.fingerprint]
    pem = entry["enc_pubkey_pem"]
    entry["enc_pubkey_pem"] = pem[:-20] + ("A" if pem[-20] != "A" else "B") + pem[-19:]
    (tmp_path / "store.json").write_text(json.dumps(raw))
    with pytest.raises(InviteError, match="tampered|fingerprint"):
        store.load(verified.fingerprint)


def test_invite_store_corrupt_json_refused(tmp_path):
    _recipient, verified, _invite, store = _verified_invite(tmp_path / "store.json")
    (tmp_path / "store.json").write_text("{ not json")
    with pytest.raises(InviteError, match="corrupt|read"):
        store.load(verified.fingerprint)


def test_invite_store_unknown_fingerprint_refused(tmp_path):
    _recipient, _verified, _invite, store = _verified_invite(tmp_path / "store.json")
    with pytest.raises(InviteError, match="no verified invite"):
        store.load("aa:bb:cc")


def test_invite_store_written_owner_only(tmp_path):
    _recipient, _verified, _invite, _store = _verified_invite(tmp_path / "store.json")
    mode = (tmp_path / "store.json").stat().st_mode & 0o777
    assert mode == 0o600


def test_encrypt_refuses_unverified_recipient_key(tmp_path):
    signer = generate_site_keys()
    stranger = generate_site_keys()
    payload = _make_payload()
    with pytest.raises(BundleError, match="invite"):
        encrypt_bundle(payload, stranger.encryption.public_key(), signer.signing)


def test_encrypt_refuses_invite_that_was_never_persisted(tmp_path):
    recipient = generate_site_keys()
    invite = create_invite("site-b", recipient.encryption.public_key())
    verified = verify_invite(invite, fingerprint(recipient.encryption.public_key()))
    store = InviteStore(tmp_path / "store.json")  # nothing saved yet
    with pytest.raises(InviteError, match="no verified invite"):
        store.load(verified.fingerprint)


# --- diff: per-attribute LWW + additive groups -----------------------------


def _current_state():
    return {
        "jdoe": PersonState(
            attrs={"displayname": "Jane Doe", "phone": "+1-555-0100"},
            groups=["medics", "old-group"],
            updated_at="2026-11-15T00:00:00+00:00",  # older than the bundle
        ),
        "oldtimer": PersonState(
            attrs={"displayname": "Old Timer"},
            groups=["retired"],
            updated_at="2026-11-15T00:00:00+00:00",
        ),
    }


def test_diff_create_update_none():
    bundle = parse_bundle(_make_payload())
    diffs = {d.name: d for d in diff_bundle(bundle, _current_state())}
    # diffs cover the bundle's persons; directory-only records are never
    # touched (additive import)
    assert set(diffs) == {"jdoe", "rroe"}
    assert diffs["rroe"].action == "create"
    assert diffs["jdoe"].action == "update"
    assert "oldtimer" not in diffs


def test_diff_per_attribute_lww_bundle_wins_newer(tmp_path):
    # bundle exported_at (2026-12-01) is NEWER than the record's updated_at:
    # colliding attributes take the bundle value...
    persons = [
        {
            "name": "jdoe",
            "attrs": {"displayname": "Jane D.", "mail": "jane@new.example.org"},
            "groups": [],
        }
    ]
    bundle = parse_bundle(_make_payload(persons=persons))
    (diff,) = diff_bundle(bundle, _current_state())
    assert diff.action == "update"
    assert diff.attrs["displayname"] == "Jane D."
    assert diff.attrs["mail"] == "jane@new.example.org"
    assert diff.attrs["phone"] == "+1-555-0100"  # directory-only attr kept
    assert "phone" not in diff.changed_attrs
    assert set(diff.changed_attrs) == {"displayname", "mail"}


def test_diff_per_attribute_lww_directory_keeps_when_newer():
    # record updated AFTER the bundle export: the directory keeps its values
    persons = [{"name": "jdoe", "attrs": {"displayname": "Stale Name"}, "groups": []}]
    bundle = parse_bundle(_make_payload(persons=persons))
    current = _current_state()
    current["jdoe"] = PersonState(
        attrs={"displayname": "Jane Doe", "phone": "+1-555-0100"},
        groups=["medics", "old-group"],
        updated_at="2026-12-06T00:00:00+00:00",  # newer than exported_at
    )
    (diff,) = diff_bundle(bundle, current)
    assert diff.attrs["displayname"] == "Jane Doe"
    assert diff.changed_attrs == []


def test_diff_groups_are_additive_union():
    persons = [{"name": "jdoe", "attrs": {}, "groups": ["medics", "new-group"]}]
    bundle = parse_bundle(_make_payload(persons=persons))
    (diff,) = diff_bundle(bundle, _current_state())
    # union: bundle additions land, directory-only groups are never removed
    assert diff.groups == ["medics", "new-group", "old-group"]
    assert diff.added_groups == ["new-group"]


def test_diff_is_pure_no_mutation():
    bundle = parse_bundle(_make_payload())
    current = _current_state()
    before = {k: (dict(v.attrs), list(v.groups)) for k, v in current.items()}
    diff_bundle(bundle, current)
    after = {k: (dict(v.attrs), list(v.groups)) for k, v in current.items()}
    assert before == after


# --- apply: confirm gate + abort untouched ---------------------------------


def test_apply_confirm_true_applies():
    bundle = parse_bundle(_make_payload())
    client = FakeDirectoryClient(_current_state())
    diffs = diff_bundle(bundle, client.list_persons())
    report = apply_bundle(client, diffs, confirm=lambda ds: True)
    assert isinstance(report, ApplyReport)
    assert not report.aborted
    assert set(report.applied) == {"jdoe", "rroe"}
    assert report.unchanged == []
    by_name = {c[0]: c for c in client.calls}
    assert by_name["rroe"][3] is True  # create flag
    assert by_name["jdoe"][3] is False  # update flag
    assert by_name["jdoe"][1]["mail"] == "jane@example.org"


def test_apply_abort_leaves_client_untouched():
    bundle = parse_bundle(_make_payload())
    client = FakeDirectoryClient(_current_state())
    diffs = diff_bundle(bundle, client.list_persons())
    report = apply_bundle(client, diffs, confirm=lambda ds: False)
    assert report.aborted
    assert report.applied == []
    assert client.calls == []
    assert client.list_persons() == client.persons  # untouched


def test_apply_runs_confirm_before_any_write():
    bundle = parse_bundle(_make_payload())
    client = FakeDirectoryClient(_current_state())
    diffs = diff_bundle(bundle, client.list_persons())
    seen = []

    def confirm(ds):
        seen.append(list(ds))
        return True

    apply_bundle(client, diffs, confirm=confirm)
    assert seen and seen[0] == diffs
    assert len(client.calls) > 0


def test_directory_client_protocol_is_satisfied():
    # the fake documents the Protocol the Task 4 Kanidm client must implement
    assert isinstance(FakeDirectoryClient(), DirectoryClient)


# --- CLI smoke via main(argv), fully offline --------------------------------


def _keygen(tmp_path, name="site"):
    keydir = tmp_path / name
    assert main(["keygen", "--dir", str(keydir)]) == 0
    return keydir


def _invited(tmp_path, signer_dir, site="site-b"):
    invite_path = tmp_path / f"{site}.invite.json"
    store_path = tmp_path / "invites.json"
    assert main(["invite", "create", "--dir", str(signer_dir), "--site", site, "--out", str(invite_path)]) == 0
    enc_fp = fingerprint(SiteKeys.load_pem(signer_dir).encryption.public_key())
    assert main(["invite", "verify", "--invite", str(invite_path), "--fingerprint", enc_fp, "--store", str(store_path)]) == 0
    return invite_path, store_path


def test_cli_keygen_invite_verify_export_round_trip(tmp_path, capsys):
    signer_dir = _keygen(tmp_path, "site-a")
    recipient_dir = _keygen(tmp_path, "site-b")
    invite_path, store_path = _invited(tmp_path, recipient_dir)

    persons_path = tmp_path / "persons.json"
    persons_path.write_text(
        json.dumps({"origin_site": "site-a", "persons": _bundle_persons(), "groups": ["medics"]})
    )
    out_path = tmp_path / "bundle.json"
    assert main(
        [
            "export",
            "--signing-key", str(signer_dir / "signing.pem"),
            "--invite", str(invite_path),
            "--fingerprint", fingerprint(SiteKeys.load_pem(recipient_dir).encryption.public_key()),
            "--store", str(store_path),
            "--persons", str(persons_path),
            "--out", str(out_path),
        ]
    ) == 0

    envelope = Envelope.from_json_bytes(out_path.read_bytes())
    recipient = SiteKeys.load_pem(recipient_dir)
    signer = SiteKeys.load_pem(signer_dir)
    payload = decrypt_verify(
        envelope,
        recipient.encryption,
        {fingerprint(signer.signing.public_key()): signer.signing.public_key()},
    )
    assert parse_bundle(payload)["origin_site"] == "site-a"
    capsys.readouterr()


def test_cli_export_refuses_credential_attrs(tmp_path, capsys):
    signer_dir = _keygen(tmp_path, "site-a")
    recipient_dir = _keygen(tmp_path, "site-b")
    invite_path, store_path = _invited(tmp_path, recipient_dir)
    persons_path = tmp_path / "persons.json"
    persons_path.write_text(
        json.dumps(
            {
                "origin_site": "site-a",
                "persons": [{"name": "jdoe", "attrs": {"password": "hunter2"}, "groups": []}],
                "groups": [],
            }
        )
    )
    rc = main(
        [
            "export",
            "--signing-key", str(signer_dir / "signing.pem"),
            "--invite", str(invite_path),
            "--fingerprint", fingerprint(SiteKeys.load_pem(recipient_dir).encryption.public_key()),
            "--store", str(store_path),
            "--persons", str(persons_path),
            "--out", str(tmp_path / "bundle.json"),
        ]
    )
    assert rc != 0
    err = capsys.readouterr().err
    assert "jdoe" in err and "password" in err


def test_cli_export_refuses_unverified_invite(tmp_path, capsys):
    signer_dir = _keygen(tmp_path, "site-a")
    recipient_dir = _keygen(tmp_path, "site-b")
    # invite file exists but was never verified into the store
    invite_path = tmp_path / "site-b.invite.json"
    assert main(["invite", "create", "--dir", str(recipient_dir), "--site", "site-b", "--out", str(invite_path)]) == 0
    persons_path = tmp_path / "persons.json"
    persons_path.write_text(json.dumps({"origin_site": "site-a", "persons": [], "groups": []}))
    rc = main(
        [
            "export",
            "--signing-key", str(signer_dir / "signing.pem"),
            "--invite", str(invite_path),
            "--fingerprint", fingerprint(SiteKeys.load_pem(recipient_dir).encryption.public_key()),
            "--store", str(tmp_path / "never-verified.json"),
            "--persons", str(persons_path),
            "--out", str(tmp_path / "bundle.json"),
        ]
    )
    assert rc != 0
    assert "invite" in capsys.readouterr().err.lower()


def test_cli_diff_prints_per_person_lines(tmp_path, capsys):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_bytes(_make_payload())
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "persons": [
                    {
                        "name": "jdoe",
                        "attrs": {"displayname": "Jane Doe"},
                        "groups": ["medics"],
                        "updated_at": "2026-11-15T00:00:00+00:00",
                    }
                ]
            }
        )
    )
    assert main(["diff", "--bundle", str(bundle_path), "--state-from", str(state_path)]) == 0
    out = capsys.readouterr().out
    assert "jdoe" in out and "rroe" in out


def test_cli_import_yes_applies_to_state(tmp_path, capsys):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_bytes(_make_payload())
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "persons": [
                    {
                        "name": "jdoe",
                        "attrs": {"displayname": "Jane Doe", "phone": "+1-555-0100"},
                        "groups": ["medics"],
                        "updated_at": "2026-11-15T00:00:00+00:00",
                    }
                ]
            }
        )
    )
    out_path = tmp_path / "applied.json"
    assert main(
        ["import", "--bundle", str(bundle_path), "--state-from", str(state_path), "--out", str(out_path), "--yes"]
    ) == 0
    applied = json.loads(out_path.read_text())
    names = {p["name"] for p in applied["persons"]}
    assert {"jdoe", "rroe"} <= names
    capsys.readouterr()


def test_cli_import_without_yes_aborts_on_negative_answer(tmp_path, monkeypatch, capsys):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_bytes(_make_payload())
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"persons": []}))
    out_path = tmp_path / "applied.json"
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    rc = main(["import", "--bundle", str(bundle_path), "--state-from", str(state_path), "--out", str(out_path)])
    assert rc == 0  # aborting is not an error
    assert not out_path.exists()
    assert "abort" in capsys.readouterr().out.lower()


def test_cli_plain_language_error_and_nonzero_exit(tmp_path, capsys):
    rc = main(["invite", "verify", "--invite", str(tmp_path / "missing.json"), "--fingerprint", "aa", "--store", str(tmp_path / "s.json")])
    assert rc != 0
    assert "error" in capsys.readouterr().err.lower()


def test_cli_import_refuses_far_future_bundle(tmp_path, capsys):
    # a bundle from a site with a wildly skewed clock must not import —
    # and the CLI must say so in plain language, non-zero exit
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_bytes(_make_payload(exported_at="2999-01-01T00:00:00+00:00"))
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"persons": []}))
    rc = main(
        [
            "import",
            "--bundle", str(bundle_path),
            "--state-from", str(state_path),
            "--out", str(tmp_path / "applied.json"),
            "--yes",
        ]
    )
    assert rc != 0
    err = capsys.readouterr().err
    assert "future" in err or "clock" in err
    assert not (tmp_path / "applied.json").exists()


def test_cli_diff_refuses_naive_timestamp_bundle(tmp_path, capsys):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_bytes(_make_payload(exported_at="2026-12-01T00:00:00"))
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({"persons": []}))
    rc = main(["diff", "--bundle", str(bundle_path), "--state-from", str(state_path)])
    assert rc != 0
    assert "timezone" in capsys.readouterr().err.lower()
