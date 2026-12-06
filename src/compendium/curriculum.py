"""Schools curriculum: bilingual sequenced learning paths.

``curriculum.yaml`` (repo root) defines four schools — one per audience
level L1–L4 — each with 4–6 modules in teaching order. Every module lists
content items (a ZIM from the bundle, or the hub's formulary) and a
competency checklist framed for supervisor sign-off. All human-facing
text is a ``{en, es}`` mapping.

:func:`load_curriculum` parses the YAML into dataclasses;
:func:`validate_curriculum` is the loud gate the hub runs at startup: an
unknown ZIM ref, a missing language, an empty checklist, a duplicate id,
or a module count outside 4–6 raises :class:`CurriculumError` naming the
problem, so a broken curriculum never ships silently.
"""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

LANGS = ("en", "es")
ITEM_KINDS = ("zim", "formulary")
MIN_MODULES = 4
MAX_MODULES = 6


class CurriculumError(ValueError):
    """The curriculum file is invalid; the message names the problem."""


@dataclass(frozen=True)
class Item:
    kind: str
    ref: str
    note: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Module:
    id: str
    title: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    items: tuple = ()
    checklist: tuple = ()


@dataclass(frozen=True)
class School:
    id: str
    level: int = 0
    title: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    modules: tuple = ()


@dataclass(frozen=True)
class Curriculum:
    schools: tuple = ()


def _localized(raw) -> dict:
    return dict(raw) if isinstance(raw, dict) else {}


def _parse_item(raw: dict) -> Item:
    return Item(
        kind=str(raw.get("kind", "")),
        ref=str(raw.get("ref", "")),
        note=_localized(raw.get("note")),
    )


def _parse_module(raw: dict) -> Module:
    return Module(
        id=str(raw.get("id", "")),
        title=_localized(raw.get("title")),
        summary=_localized(raw.get("summary")),
        items=tuple(_parse_item(item) for item in raw.get("items") or []),
        checklist=tuple(_localized(entry) for entry in raw.get("checklist") or []),
    )


def _parse_school(raw: dict) -> School:
    level = raw.get("level")
    return School(
        id=str(raw.get("id", "")),
        level=level if isinstance(level, int) else 0,
        title=_localized(raw.get("title")),
        summary=_localized(raw.get("summary")),
        modules=tuple(_parse_module(m) for m in raw.get("modules") or []),
    )


def load_curriculum(path: Path) -> Curriculum:
    """Parse ``curriculum.yaml`` into a :class:`Curriculum`.

    Structural problems (unreadable file, top-level shape) raise
    :class:`CurriculumError` here; content rules are checked by
    :func:`validate_curriculum`.
    """
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text())
    except OSError as exc:
        raise CurriculumError(f"cannot read curriculum file {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise CurriculumError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("schools"), list):
        raise CurriculumError(
            f"{path}: top level must be a mapping with a 'schools' list"
        )
    schools = []
    for entry in raw["schools"]:
        if not isinstance(entry, dict):
            raise CurriculumError(f"{path}: each school must be a mapping")
        schools.append(_parse_school(entry))
    return Curriculum(schools=tuple(schools))


def _check_localized(where: str, value: dict) -> None:
    for lang in LANGS:
        text = value.get(lang)
        if not isinstance(text, str) or not text.strip():
            raise CurriculumError(f"{where}: missing '{lang}' text")


def validate_curriculum(c: Curriculum, zim_names: set[str]) -> None:
    """Enforce the curriculum rules, raising :class:`CurriculumError`.

    ``zim_names`` is the authoritative ZIM inventory (zims.json names);
    every ``kind: zim`` item ref must be one of them.
    """
    school_ids: set[str] = set()
    module_ids: set[str] = set()
    for school in c.schools:
        where = f"school '{school.id}'"
        if not school.id:
            raise CurriculumError("school with empty id")
        if school.id in school_ids:
            raise CurriculumError(f"duplicate school id '{school.id}'")
        school_ids.add(school.id)
        _check_localized(f"{where} title", school.title)
        _check_localized(f"{where} summary", school.summary)
        if not MIN_MODULES <= len(school.modules) <= MAX_MODULES:
            raise CurriculumError(
                f"{where}: {len(school.modules)} modules, "
                f"expected {MIN_MODULES}-{MAX_MODULES}"
            )
        for module in school.modules:
            mwhere = f"{where}, module '{module.id}'"
            if not module.id:
                raise CurriculumError(f"{where}: module with empty id")
            if module.id in module_ids:
                raise CurriculumError(f"duplicate module id '{module.id}'")
            module_ids.add(module.id)
            _check_localized(f"{mwhere} title", module.title)
            _check_localized(f"{mwhere} summary", module.summary)
            if not module.items:
                raise CurriculumError(f"{mwhere}: no content items")
            for item in module.items:
                if item.kind not in ITEM_KINDS:
                    raise CurriculumError(f"{mwhere}: unknown item kind '{item.kind}'")
                if item.kind == "zim" and item.ref not in zim_names:
                    raise CurriculumError(
                        f"{mwhere}: unknown zim ref '{item.ref}' (not in zims.json)"
                    )
                _check_localized(f"{mwhere} item '{item.ref}' note", item.note)
            if not module.checklist:
                raise CurriculumError(f"{mwhere}: empty competency checklist")
            for i, entry in enumerate(module.checklist, start=1):
                _check_localized(f"{mwhere} checklist item {i}", entry)
