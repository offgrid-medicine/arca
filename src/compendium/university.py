"""University pack appliance integration (university pack, Task 4).

The appliance's first-boot Kolibri import needs, per channel, the set of
media files the license-filtered channel databases still reference and a
map from each staged file to its Kolibri storage location. The pipeline's
university stage emits the needed-checksum lists (``needed-<lang>.txt``)
next to the filtered channel dbs; this module turns those lists plus the
khan lanes' staged media trees into the guest-consumable import manifest
that ``image/university/import-university.sh`` executes on the appliance
(hardlink each staged file into ``$KOLIBRI_HOME/content/storage/``).

Missing staged files (media-budget cutoffs, stale-checksum 404s) are
collected in :attr:`ImportPlan.missing` and logged — the import proceeds
without them, the same posture as the khan lane's 404 skips: Kolibri
shows the lesson without that file.
"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from compendium.khan import storage_relpath

logger = logging.getLogger(__name__)

_CHECKSUM_RE = re.compile(r"[0-9a-f]{32}|[0-9a-f]{64}")


class UniversityError(Exception):
    """An import-plan build or render failure."""


@dataclass
class ImportPlanEntry:
    checksum: str
    # The staged file on the build host (data/media/<tree>/<slug>/).
    source: Path
    # Path under the guest's university dir (/opt/compendium/university/):
    # media/<tree>/<slug>/<checksum>.<ext>.
    guest_relpath: str
    # Path under $KOLIBRI_HOME/content/storage/: <c1>/<c2>/<checksum>.<ext>.
    storage_relpath: str


@dataclass
class ImportPlan:
    entries: list[ImportPlanEntry] = field(default_factory=list)
    # Needed checksums with no staged file (logged; import proceeds).
    missing: list[str] = field(default_factory=list)


def build_import_plan(university_dir: Path, media_dirs: dict[str, Path]) -> ImportPlan:
    """Map every needed checksum to its staged media file.

    ``media_dirs`` maps a language (``en``/``es``) to the khan lane's
    staged media tree (``data/media/khan`` / ``data/media/khan-es``); each
    language's needed checksums come from
    ``university_dir/needed-<lang>.txt`` (the university stage's emitter
    output). The staged filename carries the extension, so the Kolibri
    storage relpath (``khan.storage_relpath``: ``<c1>/<c2>/<checksum>.<ext>``)
    is exact. A needed checksum with no staged file is logged and
    collected in ``ImportPlan.missing`` — never fatal. Checksums are
    validated before they may become filesystem paths (the same
    plain-storage-name rule as :mod:`compendium.khan`).
    """
    university_dir = Path(university_dir)
    plan = ImportPlan()
    for lang in sorted(media_dirs):
        media_dir = Path(media_dirs[lang])
        needed_path = university_dir / f"needed-{lang}.txt"
        if not needed_path.is_file():
            raise UniversityError(
                f"needed-checksum list missing: {needed_path} (the pipeline's "
                "university stage emits it next to the filtered channel dbs)"
            )
        for checksum in needed_path.read_text().split():
            if not _CHECKSUM_RE.fullmatch(checksum):
                raise UniversityError(
                    f"{needed_path}: {checksum!r} is not a storage checksum — "
                    "refusing to let it become a filesystem path"
                )
            staged = _find_staged(media_dir, checksum)
            if staged is None:
                logger.warning(
                    "university: %s file %s not staged under %s — the import "
                    "proceeds without it",
                    lang,
                    checksum,
                    media_dir,
                )
                plan.missing.append(checksum)
                continue
            extension = staged.name.rsplit(".", 1)[-1]
            plan.entries.append(
                ImportPlanEntry(
                    checksum=checksum,
                    source=staged,
                    guest_relpath=(
                        f"media/{media_dir.name}/"
                        f"{staged.parent.name}/{staged.name}"
                    ),
                    storage_relpath=storage_relpath(checksum, extension),
                )
            )
    plan.entries.sort(key=lambda entry: entry.guest_relpath)
    plan.missing.sort()
    return plan


def _find_staged(media_dir: Path, checksum: str) -> Path | None:
    """The staged ``<slug>/<checksum>.<ext>`` file, if the lane staged it."""
    matches = sorted(media_dir.glob(f"*/{checksum}.*"))
    if not matches:
        return None
    if len(matches) > 1:
        logger.warning(
            "university: checksum %s staged %d times under %s; using %s",
            checksum,
            len(matches),
            media_dir,
            matches[0],
        )
    return matches[0]


def write_import_script(plan: ImportPlan, dest: Path) -> Path:
    """Render the guest-side import manifest the shell script consumes.

    Tab-separated lines ``<guest media relpath>\\t<kolibri storage
    relpath>`` — sources relative to the guest's university dir,
    destinations relative to ``$KOLIBRI_HOME/content/storage``; ``#``
    lines are comments. ``image/university/import-university.sh``
    hardlinks each source to its storage path (copy fallback on EXDEV).
    """
    dest = Path(dest)
    lines = [
        "# ARCA university import manifest — consumed by import-university.sh.",
        (
            "# <media relpath under the guest university dir>\t"
            "<relpath under $KOLIBRI_HOME/content/storage>"
        ),
    ]
    lines.extend(
        f"{entry.guest_relpath}\t{entry.storage_relpath}" for entry in plan.entries
    )
    dest.write_text("\n".join(lines) + "\n")
    return dest
