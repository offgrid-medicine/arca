#!/usr/bin/env bash
# Reader wave (Task 1): fetch pinned pdfjs-dist / epubjs dist builds into
# src/compendium/web/static/vendor/. Dev-time only — the appliance serves
# the vendored files; runtime never downloads. Every extracted file is
# verified against the sha256 pins in scripts/reader-vendor-pins.yaml; a
# mismatch fails loudly and writes nothing.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

exec uv run python - "$ROOT" <<'PY'
import hashlib
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import yaml

root = Path(sys.argv[1])
pins_path = root / "scripts" / "reader-vendor-pins.yaml"
vendor_dir = root / "src" / "compendium" / "web" / "static" / "vendor"

pins = yaml.safe_load(pins_path.read_text(encoding="utf-8"))

tmp = Path(tempfile.mkdtemp(prefix="reader-vendor-"))
try:
    for package, pin in pins.items():
        tarball = tmp / f"{package}.tgz"
        urllib.request.urlretrieve(pin["url"], tarball)
        written = []
        with tarfile.open(tarball, "r:gz") as tar:
            for entry in pin["files"]:
                member = tar.extractfile(entry["member"])
                if member is None:
                    raise SystemExit(f"pin {entry['member']}: not in {package} tarball")
                data = member.read()
                digest = hashlib.sha256(data).hexdigest()
                if digest != entry["sha256"]:
                    raise SystemExit(
                        f"sha256 mismatch for {package} {entry['member']}: "
                        f"got {digest}, pinned {entry['sha256']}"
                    )
                dest = vendor_dir / entry["dest"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                written.append(dest)
        sizes = ", ".join(f"{p.name}={p.stat().st_size}B" for p in written)
        print(f"{package} {pin['version']}: {sizes}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
PY
