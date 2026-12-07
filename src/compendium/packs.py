"""Feature-pack manifests (``packs/<name>/pack.yaml``) and ``appliance.yaml``.

A pack declares a capability the appliance can enable: the services it runs,
the ports it claims, the hardware floor it needs, the state it owns, and the
content it carries. ``appliance.yaml`` declares the machine — which packs are
enabled, the target hardware, and the shape (``full`` carries content,
``bare`` does not). :func:`validate_appliance` checks an appliance against
its packs and returns plain-language refusals for the operator; an empty
list means the declaration is valid.

Every schema violation raises :class:`PackError`.
"""

import argparse
import sys
from dataclasses import dataclass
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

PACK_OPTIONAL_KEYS = {"requires_content_at_first_boot"}

APPLIANCE_REQUIRED_KEYS = {"packs", "ram_gb", "storage_gb", "shape"}

# Operator-facing labels for hardware_floor keys in refusal messages.
_FLOOR_LABELS = {"ram_gb": "RAM", "storage_gb": "storage"}

# Resources an appliance declares; floor keys outside this set can never be
# enforced, so load_pack rejects them (refuse-to-build, not silent skip).
FLOOR_KEYS = set(_FLOOR_LABELS)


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


@dataclass
class Appliance:
    packs: list[str]
    ram_gb: int
    storage_gb: int
    shape: str  # "full" | "bare"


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
    return Appliance(packs=packs, ram_gb=ram_gb, storage_gb=storage_gb, shape=shape)


def validate_appliance(appliance: Appliance, packs: dict[str, Pack]) -> list[str]:
    """Check an appliance against its enabled packs.

    Returns plain-language refusal strings (empty = valid). Messages are
    operator-facing: they name the pack, what it needs, and what the
    appliance declares.
    """
    refusals = []
    enabled: list[Pack] = []
    for name in appliance.packs:
        pack = packs.get(name)
        if pack is None:
            refusals.append(
                f"appliance enables pack {name!r}, but no pack named "
                f"{name!r} is installed"
            )
        else:
            enabled.append(pack)

    for pack in enabled:
        if appliance.shape == "bare" and pack.requires_content_at_first_boot:
            refusals.append(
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
                refusals.append(
                    f"pack {pack.name!r} needs {need} GB {label}; this "
                    f"appliance declares {have} GB"
                )

    port_owners: dict[int, str] = {}
    for pack in enabled:
        for service, port in pack.ports.items():
            owner = port_owners.get(port)
            if owner is not None:
                refusals.append(
                    f"port {port} is claimed by both pack {owner!r} and "
                    f"pack {pack.name!r} (service {service!r}); reassign "
                    f"one of them"
                )
            else:
                port_owners[port] = pack.name

    return refusals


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
    """CLI: ``python -m compendium.packs validate <appliance.yaml> <packs-dir>``.

    Prints every refusal to stderr and returns 1 when the appliance does
    not validate (0 = valid). image/build-vm.sh's preflight refuses to
    build on a non-zero exit.
    """
    parser = argparse.ArgumentParser(prog="compendium.packs")
    subcommands = parser.add_subparsers(dest="command", required=True)
    validate_cmd = subcommands.add_parser(
        "validate", help="validate an appliance declaration against a packs directory"
    )
    validate_cmd.add_argument("appliance", type=Path)
    validate_cmd.add_argument("packs_dir", type=Path)
    args = parser.parse_args(argv)

    try:
        appliance = load_appliance(args.appliance)
        packs = load_packs(args.packs_dir)
    except PackError as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        return 1
    refusals = validate_appliance(appliance, packs)
    for refusal in refusals:
        print(f"refusal: {refusal}", file=sys.stderr)
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
