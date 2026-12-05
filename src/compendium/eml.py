"""Parser for the WHO eEML web list and merger with Spanish names.

The 23rd WHO Model List of Essential Medicines is published as PDF only;
its official machine-readable form is the eEML web list at
https://list.essentialmeds.org/ (plan ruling R4). :func:`parse_eeml` reads
the saved full-list page and yields one :class:`EmlEntry` per
(medicine, section) pair — a medicine listed under several sections yields
several entries. A floor of 400 entries makes eEML layout changes fail
loudly instead of silently shrinking the formulary.

The list page carries no ATC codes, so ``atc_code`` is always ``None``
for now; the field is kept for sources that provide it.
"""

from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

MIN_ENTRIES = 400


class EmlParseError(Exception):
    """The eEML page is missing its expected structure or entry count."""


@dataclass
class EmlEntry:
    name: str  # INN, lowercased
    section: str
    atc_code: str | None
    forms: list[str]
    notes: str | None


@dataclass
class FormularyDrug:
    name_en: str
    name_es: str | None
    section: str
    atc_code: str | None
    forms: list[str]
    notes: str | None
    translation_status: str  # "source-es" | "missing-es"


def parse_eeml(html_path: Path, *, min_entries: int = MIN_ENTRIES) -> list[EmlEntry]:
    """Parse the saved eEML full-list page into entries.

    Raises :class:`EmlParseError` if the expected markup is absent or
    fewer than ``min_entries`` entries parse.
    """
    try:
        html = Path(html_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise EmlParseError(f"cannot read eEML page {html_path}: {exc}") from exc

    parser = _EemlParser()
    parser.feed(html)
    parser.close()
    entries = parser.entries

    if not entries:
        raise EmlParseError(f"no eEML entries found in {html_path}")
    if len(entries) < min_entries:
        raise EmlParseError(
            f"only {len(entries)} eEML entries parsed from {html_path} "
            f"(floor: {min_entries}); the eEML page layout may have changed"
        )
    return entries


def merge_eml(en: list[EmlEntry], es_map: dict[str, str]) -> list[FormularyDrug]:
    """Join eEML entries with Spanish labels, keeping every drug.

    Names join on a normalized (lowercased, whitespace-collapsed) form.
    Entries without a Spanish label are kept and flagged ``missing-es``.
    """
    normalized_es = {_normalize(key): value for key, value in es_map.items()}
    drugs = []
    for entry in en:
        name_es = normalized_es.get(_normalize(entry.name))
        drugs.append(
            FormularyDrug(
                name_en=entry.name,
                name_es=name_es,
                section=entry.section,
                atc_code=entry.atc_code,
                forms=list(entry.forms),
                notes=entry.notes,
                translation_status="source-es" if name_es is not None else "missing-es",
            )
        )
    return drugs


def _normalize(name: str) -> str:
    return " ".join(name.lower().split())


class _EemlParser(HTMLParser):
    """State machine over the eEML list markup.

    Medicines are ``<h5 class="medicine-name" title="...">`` elements,
    each followed by one or more ``div.section-container`` blocks holding
    a ``div.section-name`` and a ``div.formulations`` list. Formulation
    items in the "Route > Form: strength" shape are dosage forms; any
    other text in the list (e.g. "All vaccines should comply with ...")
    is a note.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.entries: list[EmlEntry] = []
        self._div_stack: list[list[str]] = []
        self._medicine: str | None = None
        self._section: str | None = None
        self._forms: list[str] = []
        self._notes: list[str] = []
        self._capture: list[str] | None = None
        self._capture_is_section = False

    def handle_starttag(self, tag, attrs):
        classes = dict(attrs).get("class", "").split()
        if tag == "h5" and "medicine-name" in classes:
            self._flush()
            self._medicine = dict(attrs).get("title", "").strip() or None
        elif tag == "div":
            if "section-container" in classes:
                self._flush_section()
            self._div_stack.append(classes)
            if "section-name" in classes:
                self._capture = []
                self._capture_is_section = True
        elif tag == "li" and self._in_formulations():
            self._capture = []
            self._capture_is_section = False

    def handle_endtag(self, tag):
        if tag == "div" and self._div_stack:
            classes = self._div_stack.pop()
            if self._capture is not None and self._capture_is_section:
                self._section = " ".join("".join(self._capture).split())
                self._capture = None
            elif "section-container" in classes:
                self._flush_section()
        elif tag == "li" and self._capture is not None and not self._capture_is_section:
            self._add_formulation(" ".join("".join(self._capture).split()))
            self._capture = None

    def handle_data(self, data):
        if self._capture is not None:
            self._capture.append(data)

    def close(self):
        super().close()
        self._flush()

    def _in_formulations(self) -> bool:
        return any("formulations" in classes for classes in self._div_stack)

    def _add_formulation(self, text: str):
        if not text:
            return
        if ">" in text:
            self._forms.append(text)
        else:
            self._notes.append(text)

    def _flush_section(self):
        if self._medicine is None or self._section is None:
            self._section = None
            self._forms = []
            self._notes = []
            return
        self.entries.append(
            EmlEntry(
                name=self._medicine.lower(),
                section=self._section,
                atc_code=None,
                forms=self._forms,
                notes=" ".join(self._notes) if self._notes else None,
            )
        )
        self._section = None
        self._forms = []
        self._notes = []

    def _flush(self):
        self._flush_section()
        self._medicine = None
