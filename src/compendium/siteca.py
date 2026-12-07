"""Per-site TLS CA + Kanidm server certificate (identity pack, Task 3).

The appliance is offline-first and never buys public certificates: each
site becomes its own CA. This module generates that per-site root (a
self-signed ECDSA P-256 CA, 10 years) and the Kanidm TLS certificate
chained to it (SAN = the appliance's site_domain, ~2 years). The CA
certificate and its fingerprint ship in the ops payload for the
out-of-band verification ceremony — the colon-grouped hex SHA-256
rendering matches ``compendium.identity.fingerprint`` so operators see
one fingerprint format everywhere.

Re-run rules (idempotency lives here, not in the caller):

- An existing CA (``ca-key.pem`` + ``ca.pem``) is ALWAYS reused; a re-run
  must never rotate the root enrolled sites trust.
- One of the CA pair without the other is partial state and refuses —
  silently minting a new CA next to a stale ``ca.pem`` would split trust.
- An existing leaf (``key.pem`` + ``chain.pem``) covering the requested
  domain and unexpired is kept; otherwise a new leaf is issued from the
  (existing or new) CA.

Key files are written 0o600; certificates are public (0o644). The CA
private key never leaves the directory it was issued in.

CLI: ``python -m compendium.siteca issue --domain DOMAIN --dir DIR``
prints the CA fingerprint (colon-hex SHA-256 of the CA certificate DER)
to stdout — the one line callers may capture; everything else logs to
stderr. Exit 1 on any refusal, plain language.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

CA_KEY_NAME = "ca-key.pem"
CA_CERT_NAME = "ca.pem"
LEAF_KEY_NAME = "key.pem"
LEAF_CHAIN_NAME = "chain.pem"

_CA_YEARS = 10
_LEAF_DAYS = 825  # stay under the 825-day public-TLS habit; local CA anyway
_RENEW_WITHIN_DAYS = 30


class SiteCAError(Exception):
    """Plain-language refusal (partial state, bad files, bad arguments)."""


def _colon_hex(digest: bytes) -> str:
    hexed = digest.hex()
    return ":".join(hexed[i : i + 2] for i in range(0, len(hexed), 2))


def ca_fingerprint(ca_cert_pem: bytes) -> str:
    """Colon-grouped hex SHA-256 of the CA certificate DER."""
    cert = x509.load_pem_x509_certificate(ca_cert_pem)
    der = cert.public_bytes(serialization.Encoding.DER)
    return _colon_hex(hashlib.sha256(der).digest())


def _load_key(path: Path) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise SiteCAError(f"{path}: expected an ECDSA private key")
    return key


def _write_owner_only(path: Path, data: bytes) -> None:
    # umask first so a rewritten key is never momentarily group/other
    # readable, then chmod for the rewrite case.
    previous = os.umask(0o077)
    try:
        path.write_bytes(data)
    finally:
        os.umask(previous)
    path.chmod(0o600)


def _new_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _key_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _issue_ca(domain: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = _new_key()
    now = datetime.datetime.now(datetime.UTC)
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, f"ARCA identity CA ({domain})")]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365 * _CA_YEARS))
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None), critical=True
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _issue_leaf(
    domain: str, ca_key: ec.EllipticCurvePrivateKey, ca_cert: x509.Certificate
) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = _new_key()
    now = datetime.datetime.now(datetime.UTC)
    name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, f"kanidm {domain}")]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=_LEAF_DAYS))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(domain)]), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    return key, cert


def _load_or_issue_ca(out_dir: Path, domain: str):
    ca_key_path = out_dir / CA_KEY_NAME
    ca_cert_path = out_dir / CA_CERT_NAME
    if ca_key_path.exists() != ca_cert_path.exists():
        missing = CA_CERT_NAME if ca_key_path.exists() else CA_KEY_NAME
        raise SiteCAError(
            f"partial CA state in {out_dir}: {CA_KEY_NAME} and {CA_CERT_NAME} "
            f"must exist together ({missing} is missing); restore the pair "
            "or remove both to mint a fresh CA (re-enrol every site)"
        )
    if ca_key_path.exists():
        key = _load_key(ca_key_path)
        cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
        if not cert.extensions.get_extension_for_class(
            x509.BasicConstraints
        ).value.ca:
            raise SiteCAError(f"{ca_cert_path}: stored CA certificate is not a CA")
        return key, cert, False
    key, cert = _issue_ca(domain)
    _write_owner_only(ca_key_path, _key_pem(key))
    ca_cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return key, cert, True


def _leaf_usable(cert: x509.Certificate, domain: str) -> bool:
    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    except x509.ExtensionNotFound:
        return False
    if san.value.get_values_for_type(x509.DNSName) != [domain]:
        return False
    remaining = cert.not_valid_after_utc - datetime.datetime.now(datetime.UTC)
    return remaining > datetime.timedelta(days=_RENEW_WITHIN_DAYS)


def issue(domain: str, out_dir: Path) -> str:
    """Issue (or reuse) the per-site CA + Kanidm leaf in ``out_dir``.

    Returns the CA fingerprint (colon-hex SHA-256 of the CA cert DER).
    Idempotent: re-runs reuse the CA and a usable leaf, and return the
    same fingerprint.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ca_key, ca_cert, ca_fresh = _load_or_issue_ca(out_dir, domain)

    leaf_key_path = out_dir / LEAF_KEY_NAME
    leaf_chain_path = out_dir / LEAF_CHAIN_NAME
    leaf_usable = False
    if leaf_key_path.exists() and leaf_chain_path.exists():
        try:
            leaf = x509.load_pem_x509_certificate(leaf_chain_path.read_bytes())
            _load_key(leaf_key_path)
            leaf_usable = _leaf_usable(leaf, domain)
        except (ValueError, SiteCAError):
            leaf_usable = False
    if not leaf_usable:
        if leaf_key_path.exists() != leaf_chain_path.exists():
            raise SiteCAError(
                f"partial leaf state in {out_dir}: {LEAF_KEY_NAME} and "
                f"{LEAF_CHAIN_NAME} must exist together; remove both to "
                "issue a fresh leaf"
            )
        leaf_key, leaf_cert = _issue_leaf(domain, ca_key, ca_cert)
        _write_owner_only(leaf_key_path, _key_pem(leaf_key))
        leaf_chain_path.write_bytes(
            leaf_cert.public_bytes(serialization.Encoding.PEM)
            + ca_cert.public_bytes(serialization.Encoding.PEM)
        )
        print(f"issued {'CA + leaf' if ca_fresh else 'leaf'} for {domain}", file=sys.stderr)
    else:
        print(f"reusing existing CA + leaf for {domain}", file=sys.stderr)
    return ca_fingerprint(ca_cert.public_bytes(serialization.Encoding.PEM))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="compendium.siteca")
    subcommands = parser.add_subparsers(dest="command", required=True)
    issue_cmd = subcommands.add_parser(
        "issue", help="issue (or reuse) the per-site CA + kanidm leaf"
    )
    issue_cmd.add_argument("--domain", required=True, help="the appliance site_domain")
    issue_cmd.add_argument("--dir", required=True, type=Path, help="output directory")
    args = parser.parse_args(argv)

    try:
        if args.command == "issue":
            print(issue(args.domain, args.dir))
            return 0
    except SiteCAError as exc:
        print(f"siteca: {exc}", file=sys.stderr)
        return 1
    return 2  # unreachable: subparsers enforce a command


if __name__ == "__main__":
    sys.exit(main())
