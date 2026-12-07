"""Feature-pack manifests (``packs/<name>/pack.yaml``) and ``appliance.yaml``.

A pack declares a capability the appliance can enable: the services it runs,
the ports it claims, the hardware floor it needs, the state it owns, and the
content it carries. ``appliance.yaml`` declares the machine — which packs are
enabled, the target hardware, and the shape (``full`` carries content,
``bare`` does not). :func:`validate_appliance` checks an appliance against
its packs and returns an :class:`ApplianceReport` of plain-language refusals
and non-blocking warnings for the operator; empty refusals mean the
declaration is valid.

Every schema violation raises :class:`PackError`.
"""

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PACK_CLASSES = {"content", "system"}

APPLIANCE_SHAPES = {"full", "bare"}

PACK_REQUIRED_KEYS = {
    "name",
    "class",
    "version",
    "services",
    "ports",
    "hardware_floor",
    "state",
    "depends",
    "content",
}

PACK_OPTIONAL_KEYS = {
    "requires_content_at_first_boot",
    # Set when the pack serves a public name (e.g. kanidm): the appliance
    # must declare a deployer-controlled site_domain that passkeys can use.
    "requires_site_domain",
    # Data guarantees the pack declares but the appliance does not enforce
    # yet; validating warns instead of refusing (see ApplianceReport).
    "guarantees",
}

APPLIANCE_REQUIRED_KEYS = {"packs", "ram_gb", "storage_gb", "shape"}

# Operator-facing labels for hardware_floor keys in refusal messages.
_FLOOR_LABELS = {"ram_gb": "RAM", "storage_gb": "storage"}

# Resources an appliance declares; floor keys outside this set can never be
# enforced, so load_pack rejects them (refuse-to-build, not silent skip).
FLOOR_KEYS = set(_FLOOR_LABELS)

# Curated denylist of reserved and shared names for site_domain. This is
# deliberately small and bounded — it is NOT a full public-suffix list:
# reserved example names, a few second-level suffixes whose registrable form
# needs a third label, mDNS/TEST/INVALID-style names, and shared-hosting
# domains where a deployer cannot own the registrable name. Anything outside
# this list still passes the structural checks below.
SITE_DOMAIN_DENYLIST = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "co.uk",
        "org.uk",
        "ac.uk",
        "com.au",
        "co.jp",
        "test",
        "invalid",
        "localhost",
        "github.io",
        "gitlab.io",
        "pages.dev",
    }
)

_SITE_DOMAIN_LABEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


class PackError(Exception):
    """A pack manifest or appliance declaration violation."""


@dataclass
class Pack:
    name: str
    klass: str  # "content" | "system" (yaml key "class")
    version: int
    services: list[str]
    ports: dict[str, int]
    hardware_floor: dict[str, int]  # ram_gb, storage_gb
    state: list[str]
    depends: list[str]
    content: dict
    # True marks a pack whose content must be pre-sourced before first
    # boot; a "bare" appliance cannot satisfy it.
    requires_content_at_first_boot: bool = False
    # True when the pack serves a public name and needs appliance.site_domain.
    requires_site_domain: bool = False
    # Data guarantees the pack declares; validating warns that they are not
    # enforced yet (non-blocking, see validate_appliance).
    guarantees: list[str] = field(default_factory=list)


@dataclass
class Appliance:
    packs: list[str]
    ram_gb: int
    storage_gb: int
    shape: str  # "full" | "bare"
    # Deployer-controlled public name for identity-enabled appliances; the
    # passkeys flag says whether WebAuthn logins must work (.local names
    # break passkeys in Chromium — see validate_site_domain).
    site_domain: str | None = None
    passkeys: bool = True


@dataclass
class ApplianceReport:
    """Outcome of validating an appliance or a site_domain.

    ``refusals`` block the build (CLI exit 1); ``warnings`` are printed to
    stderr but never change the exit code.
    """

    refusals: list[str]
    warnings: list[str]


def load_pack(path: Path) -> Pack:
    data = _load_yaml(path, "pack")
    unknown = set(data) - PACK_REQUIRED_KEYS - PACK_OPTIONAL_KEYS
    if unknown:
        raise PackError(f"{path}: unknown keys: {sorted(unknown)}")
    for key in sorted(PACK_REQUIRED_KEYS):
        if key not in data:
            raise PackError(f"{path}: missing required key {key!r}")

    name = data["name"]
    if not isinstance(name, str) or not name:
        raise PackError(f"{path}: 'name' must be a non-empty string")
    klass = data["class"]
    if not isinstance(klass, str) or klass not in PACK_CLASSES:
        raise PackError(
            f"pack {name!r}: 'class' must be one of {sorted(PACK_CLASSES)}, "
            f"got {klass!r}"
        )
    version = data["version"]
    if not isinstance(version, int) or version < 1:
        raise PackError(f"pack {name!r}: 'version' must be a positive integer")
    services = data["services"]
    if not isinstance(services, list) or not all(isinstance(s, str) for s in services):
        raise PackError(f"pack {name!r}: 'services' must be a list of strings")
    ports = data["ports"]
    if not isinstance(ports, dict) or not all(
        isinstance(svc, str) and isinstance(port, int) and 0 < port <= 65535
        for svc, port in ports.items()
    ):
        raise PackError(
            f"pack {name!r}: 'ports' must map service names to port numbers"
        )
    floor = data["hardware_floor"]
    if not isinstance(floor, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and v >= 0
        for k, v in floor.items()
    ):
        raise PackError(
            f"pack {name!r}: 'hardware_floor' must map resource names to "
            "non-negative integers"
        )
    unknown_floor = set(floor) - FLOOR_KEYS
    if unknown_floor:
        raise PackError(
            f"pack {name!r}: unknown 'hardware_floor' keys: "
            f"{sorted(unknown_floor)} (allowed: {sorted(FLOOR_KEYS)})"
        )
    for key in ("state", "depends"):
        value = data[key]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise PackError(f"pack {name!r}: {key!r} must be a list of strings")
    content = data["content"]
    if not isinstance(content, dict):
        raise PackError(f"pack {name!r}: 'content' must be a mapping")
    requires_content = data.get("requires_content_at_first_boot", False)
    if not isinstance(requires_content, bool):
        raise PackError(
            f"pack {name!r}: 'requires_content_at_first_boot' must be a boolean"
        )
    requires_site_domain = data.get("requires_site_domain", False)
    if not isinstance(requires_site_domain, bool):
        raise PackError(
            f"pack {name!r}: 'requires_site_domain' must be a boolean"
        )
    guarantees = data.get("guarantees", [])
    if not isinstance(guarantees, list) or not all(
        isinstance(g, str) for g in guarantees
    ):
        raise PackError(f"pack {name!r}: 'guarantees' must be a list of strings")

    return Pack(
        name=name,
        klass=klass,
        version=version,
        services=services,
        ports=ports,
        hardware_floor=floor,
        state=data["state"],
        depends=data["depends"],
        content=content,
        requires_content_at_first_boot=requires_content,
        requires_site_domain=requires_site_domain,
        guarantees=guarantees,
    )


def load_appliance(path: Path) -> Appliance:
    data = _load_yaml(path, "appliance")
    for key in sorted(APPLIANCE_REQUIRED_KEYS):
        if key not in data:
            raise PackError(f"{path}: missing required key {key!r}")
    packs = data["packs"]
    if not isinstance(packs, list) or not all(isinstance(p, str) for p in packs):
        raise PackError(f"{path}: 'packs' must be a list of pack names")
    ram_gb = data["ram_gb"]
    storage_gb = data["storage_gb"]
    for key, value in (("ram_gb", ram_gb), ("storage_gb", storage_gb)):
        if not isinstance(value, int) or value < 1:
            raise PackError(f"{path}: {key!r} must be a positive integer")
    shape = data["shape"]
    if not isinstance(shape, str) or shape not in APPLIANCE_SHAPES:
        raise PackError(
            f"{path}: 'shape' must be one of {sorted(APPLIANCE_SHAPES)}, "
            f"got {shape!r}"
        )
    site_domain = data.get("site_domain")
    if site_domain is not None and (
        not isinstance(site_domain, str) or not site_domain
    ):
        raise PackError(f"{path}: 'site_domain' must be a non-empty string")
    passkeys = data.get("passkeys", True)
    if not isinstance(passkeys, bool):
        raise PackError(f"{path}: 'passkeys' must be a boolean")
    return Appliance(
        packs=packs,
        ram_gb=ram_gb,
        storage_gb=storage_gb,
        shape=shape,
        site_domain=site_domain,
        passkeys=passkeys,
    )


def validate_site_domain(domain: str, passkeys: bool) -> ApplianceReport:
    """Check a deployer-controlled site domain for identity-enabled appliances.

    Pure: no I/O, no network. Refusals (plain language, naming what to fix):

    - fewer than 2 labels (a bare name like ``identity`` is not routable);
    - a label empty or containing characters outside ``[a-z0-9-]``
      (uppercase, underscores, adjacent dots);
    - the name (or a suffix of it) on the curated
      :data:`SITE_DOMAIN_DENYLIST` — a small, bounded list of reserved and
      shared-hosting names, NOT a full public-suffix list;
    - an all-numeric or single-character top-level label;
    - a ``.local`` mDNS name while ``passkeys`` is true — Chromium refuses
      passkeys for non-public RP IDs. With ``passkeys`` false a ``.local``
      name is accepted with a PASSKEY-LIMITED warning instead.
    """
    report = ApplianceReport(refusals=[], warnings=[])
    labels = domain.split(".")

    if any(
        not label or any(c not in _SITE_DOMAIN_LABEL_CHARS for c in label)
        for label in labels
    ):
        report.refusals.append(
            f"site_domain {domain!r} has an empty label or characters "
            "outside [a-z0-9-]; use lowercase letters, digits, and hyphens "
            "only, e.g. 'identity.arca-hospital.org'"
        )
        return report

    if len(labels) < 2:
        report.refusals.append(
            f"site_domain {domain!r} is a single name with no dots; set a "
            "deployer-controlled subdomain such as 'identity.<your-domain>'"
        )
        return report

    if any(
        domain == denied or domain.endswith(f".{denied}")
        for denied in SITE_DOMAIN_DENYLIST
    ):
        report.refusals.append(
            f"site_domain {domain!r} is a reserved or shared name that this "
            "appliance cannot own; set a deployer-controlled subdomain under "
            "a domain you registered"
        )
        return report

    tld = labels[-1]
    if tld == "local":
        if passkeys:
            report.refusals.append(
                f"site_domain {domain!r} is a .local mDNS name, and "
                "passkeys do not work on .local names in Chromium; set a "
                "deployer-controlled public subdomain, or disable passkeys "
                "and accept password + TOTP only"
            )
        else:
            report.warnings.append(
                f"PASSKEY-LIMITED: site_domain {domain!r} is a .local mDNS "
                "name; password + TOTP only; passkeys will fail in Chromium"
            )
        return report

    if len(tld) == 1 or tld.isdigit():
        report.refusals.append(
            f"site_domain {domain!r} ends in {tld!r}, which cannot be a "
            "public top-level label; set a deployer-controlled subdomain "
            "under a real domain, e.g. 'identity.arca-hospital.org'"
        )
        return report

    return report


def validate_appliance(
    appliance: Appliance, packs: dict[str, Pack]
) -> ApplianceReport:
    """Check an appliance against its enabled packs.

    Returns an :class:`ApplianceReport`: ``refusals`` block the declaration
    (empty = valid), ``warnings`` are non-blocking operator notices.
    Refusal messages name the pack, what it needs, and what the appliance
    declares. Each enabled pack with declared ``guarantees`` yields one
    warning per guarantee, since the appliance does not enforce them yet.
    """
    report = ApplianceReport(refusals=[], warnings=[])
    enabled: list[Pack] = []
    for name in appliance.packs:
        pack = packs.get(name)
        if pack is None:
            report.refusals.append(
                f"appliance enables pack {name!r}, but no pack named "
                f"{name!r} is installed"
            )
        else:
            enabled.append(pack)

    for pack in enabled:
        if appliance.shape == "bare" and pack.requires_content_at_first_boot:
            report.refusals.append(
                f"pack {pack.name!r} needs its content pre-sourced at first "
                f"boot, but this appliance has shape 'bare' and does not "
                f"carry content"
            )
        for key, need in pack.hardware_floor.items():
            have = getattr(appliance, key, None)
            if have is None:
                continue
            if need > have:
                label = _FLOOR_LABELS.get(key, key)
                report.refusals.append(
                    f"pack {pack.name!r} needs {need} GB {label}; this "
                    f"appliance declares {have} GB"
                )
        for guarantee in pack.guarantees:
            report.warnings.append(
                f"pack {pack.name!r} declares guarantee {guarantee!r} "
                "but the appliance does not enforce it yet"
            )

    port_owners: dict[int, str] = {}
    for pack in enabled:
        for service, port in pack.ports.items():
            owner = port_owners.get(port)
            if owner is not None:
                report.refusals.append(
                    f"port {port} is claimed by both pack {owner!r} and "
                    f"pack {pack.name!r} (service {service!r}); reassign "
                    f"one of them"
                )
            else:
                port_owners[port] = pack.name

    needing_domain = [pack for pack in enabled if pack.requires_site_domain]
    if needing_domain:
        if appliance.site_domain is None:
            for pack in needing_domain:
                report.refusals.append(
                    f"pack {pack.name!r} requires a site_domain: set a "
                    "deployer-controlled subdomain (one you registered, not "
                    ".local) in appliance.yaml; it is the public name "
                    "identity services and passkeys run on"
                )
        else:
            domain_report = validate_site_domain(
                appliance.site_domain, appliance.passkeys
            )
            report.warnings.extend(domain_report.warnings)
            for refusal in domain_report.refusals:
                needing = " and ".join(repr(p.name) for p in needing_domain)
                report.refusals.append(
                    f"pack {needing} requires a working site_domain: "
                    f"{refusal}"
                )

    return report


def _load_yaml(path: Path, kind: str) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text())
    except FileNotFoundError:
        raise PackError(f"{kind} file not found: {path}") from None
    except yaml.YAMLError as exc:
        raise PackError(f"{kind} file {path} is not valid YAML: {exc}") from None
    if not isinstance(data, dict):
        raise PackError(f"{kind} file {path} must contain a mapping")
    return data


def load_packs(packs_dir: Path) -> dict[str, Pack]:
    """Load every ``packs/<name>/pack.yaml`` under a packs directory."""
    return {
        pack.name: pack
        for pack in (load_pack(p) for p in sorted(Path(packs_dir).glob("*/pack.yaml")))
    }


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m compendium.packs <command> <appliance.yaml> <packs-dir>``.

    ``validate`` prints every refusal and warning to stderr and returns 1
    when the appliance has refusals (0 = valid, even with warnings).
    image/build-vm.sh's preflight refuses to build on a non-zero exit.

    ``site-env`` prints the appliance's site config as KEY=VALUE lines for
    shell consumption (provision-vm.sh stages them in the guest as
    site.env; the identity installer renders kanidm's domain from them).
    The domain is validated with ``validate_site_domain`` and refusals
    exit 1: the staged file is sourced as ROOT in the guest, so nothing
    the validator would refuse may survive (e.g. ``x;id``). Prints
    nothing when no site_domain is declared — pack installers treat
    an absent site.env as "pack not enabled" (ruling IN-R2: packs land
    dark until appliance.yaml enables them). Domain syntax is validated
    ([a-z0-9.-] by validate_site_domain), so the output is safe to source.
    """
    parser = argparse.ArgumentParser(prog="compendium.packs")
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate_cmd = subcommands.add_parser(
        "validate", help="validate an appliance declaration against a packs directory"
    )
    validate_cmd.add_argument("appliance", type=Path)
    validate_cmd.add_argument("packs_dir", type=Path)
    site_env_cmd = subcommands.add_parser(
        "site-env",
        help="print the appliance site config as KEY=VALUE lines (empty when unset)",
    )
    site_env_cmd.add_argument("appliance", type=Path)
    site_env_cmd.add_argument("packs_dir", type=Path)
    args = parser.parse_args(argv)

    try:
        appliance = load_appliance(args.appliance)
        if args.command == "validate":
            packs = load_packs(args.packs_dir)
        else:
            packs = {}
    except PackError as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        return 1

    if args.command == "site-env":
        if appliance.site_domain is None:
            return 0
        site_report = validate_site_domain(appliance.site_domain, appliance.passkeys)
        for refusal in site_report.refusals:
            print(f"refusal: {refusal}", file=sys.stderr)
        for warning in site_report.warnings:
            print(f"warning: {warning}", file=sys.stderr)
        if site_report.refusals:
            return 1
        print(f"SITE_DOMAIN={appliance.site_domain}")
        print(f"PASSKEYS={'true' if appliance.passkeys else 'false'}")
        return 0

    report = validate_appliance(appliance, packs)
    for refusal in report.refusals:
        print(f"refusal: {refusal}", file=sys.stderr)
    for warning in report.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 1 if report.refusals else 0


if __name__ == "__main__":
    sys.exit(main())
