"""Translate between the repository's flat input store and HouseInput's nesting.

The store holds one row per dotted key, "envelope.ach50", because that is what
the front end edits, what OCR fills (Phase 3 Table 38) and what the Assumptions
table lists. HouseInput is nested by section. This module is the only place the
translation happens, so E2 and E7 reuse it rather than repeating it.

Insulation fields are the one awkward case: HouseInput takes {"rsi": x} or
{"r": x} (engine/inputs.py Insulation), never a bare number. Both dict forms
pass through unchanged and a bare number is read as RSI. Which fields these are
is read off the model, so adding one to engine/inputs.py needs no edit here.
"""
from typing import Any, get_args

from engine.inputs import HouseInput, Insulation
from engine.resolver import SUPPLIED_FLAGS, Origin

#: Wording for a supplied value that carries no reference of its own, so the
#: Assumptions table never shows a blank source.
UNREFERENCED = {
    "user": "user input",
    "retrieved": "retrieved from open data",
    "document": "read from an uploaded document",
}

SECTIONS: tuple[str, ...] = tuple(HouseInput.model_fields)


def _section_fields(section: str) -> dict:
    """The field map of one section model (building, envelope, ...)."""
    info = HouseInput.model_fields[section]
    return getattr(info.annotation, "model_fields", {})


def is_input_key(key: str) -> bool:
    """Whether a dotted key names a real field on HouseInput.

    Used to check the recommendation rules at start-up (E6), so a typo in
    config/recommendations.yaml fails the process rather than a request.
    """
    section, _, name = key.partition(".")
    return bool(name) and section in SECTIONS and name in _section_fields(section)


def _insulation_keys() -> frozenset[str]:
    """Dotted keys whose field is an Insulation, read from the input models."""
    keys = set()
    for section in SECTIONS:
        for name, field in _section_fields(section).items():
            # Insulation | None -> get_args gives (Insulation, NoneType)
            if field.annotation is Insulation or Insulation in get_args(field.annotation):
                keys.add(f"{section}.{name}")
    return frozenset(keys)


INSULATION_KEYS = _insulation_keys()


class UnknownInputKeys(ValueError):
    """Stored keys that match no input field, reported all at once."""

    def __init__(self, keys: list[str]):
        self.keys = keys
        super().__init__("not input keys: " + ", ".join(keys))


class InvalidInputSources(ValueError):
    """Stored rows whose `source` is not one of the three supplied tags.

    A stored value is something somebody supplied, so it can only be "user",
    "retrieved" or "document"; "standard" and "default" belong to
    defaults.yaml. A wrong tag here would misreport provenance on the
    Assumptions page, so it fails the run rather than being corrected silently.
    """

    def __init__(self, items: list[tuple[str, Any]]):
        self.items = items
        super().__init__("; ".join(f"{key}: {source!r}" for key, source in items))


def nest(flat: dict[str, dict]) -> dict[str, Any]:
    """Stored rows to the dict HouseInput.model_validate expects.

    Raises rather than dropping an unrecognised key: a typo in an OCR mapping
    or a renamed field would otherwise look like a house that simply left the
    value blank, and the run would quietly use a default instead.
    """
    nested: dict[str, Any] = {}
    unknown: list[str] = []
    for key, row in flat.items():
        section, _, name = key.partition(".")
        if section not in SECTIONS or not name or name not in _section_fields(section):
            unknown.append(key)
            continue
        value = row["value"] if isinstance(row, dict) and "value" in row else row
        if key in INSULATION_KEYS and not isinstance(value, dict):
            value = {"rsi": value}
        nested.setdefault(section, {})[name] = value
    if unknown:
        raise UnknownInputKeys(sorted(unknown))
    return nested


def origins(flat: dict[str, dict]) -> dict[str, Origin]:
    """Source tag and reference per stored key, for the resolver.

    Rows tagged "user" are left out: the resolver's own default for a supplied
    value is "user input", so only the other two tags need saying. The
    reference, where there is one, becomes the source text that appears in the
    Assumptions table.
    """
    out: dict[str, Origin] = {}
    invalid: list[tuple[str, Any]] = []
    for key, row in flat.items():
        if not isinstance(row, dict):
            continue
        tag = row.get("source", "user")
        if tag not in SUPPLIED_FLAGS:
            invalid.append((key, tag))
            continue
        if tag == "user" and not row.get("source_ref"):
            continue
        out[key] = Origin(flag=tag, source=str(row.get("source_ref") or UNREFERENCED[tag]))
    if invalid:
        raise InvalidInputSources(invalid)
    return out


def source_refs(flat: dict[str, dict]) -> dict[str, Any]:
    """The raw reference per stored key, kept beside the resolved value (E3)."""
    return {
        key: row["source_ref"]
        for key, row in flat.items()
        if isinstance(row, dict) and row.get("source_ref")
    }


def flatten(data: dict[str, Any], source: str = "user", source_ref: str | None = None) -> dict[str, dict]:
    """Nested house data to stored rows, skipping blanks.

    A None is left out rather than stored, because the store means "a value
    somebody supplied"; blanks are what the resolver fills from defaults.yaml.
    """
    units = _units()
    flat: dict[str, dict] = {}
    unknown: list[str] = []
    for section, values in data.items():
        if section not in SECTIONS or not isinstance(values, dict):
            unknown.append(section)
            continue
        for name, value in values.items():
            if value is None:
                continue
            if name not in _section_fields(section):
                unknown.append(f"{section}.{name}")
                continue
            key = f"{section}.{name}"
            flat[key] = {
                "value": value,
                "unit": units.get(key, "-"),
                "source": source,
                "source_ref": source_ref,
            }
    if unknown:
        raise UnknownInputKeys(sorted(unknown))
    return flat


def _units() -> dict[str, str]:
    """Unit per dotted key, from json_schema_extra on the input fields.

    Only the required fields declare a unit there; every other field takes its
    unit from defaults.yaml at resolve time, so "-" is the honest answer here
    rather than a guess.
    """
    out: dict[str, str] = {}
    for section in SECTIONS:
        for name, field in _section_fields(section).items():
            extra = field.json_schema_extra or {}
            if isinstance(extra, dict) and extra.get("unit"):
                out[f"{section}.{name}"] = str(extra["unit"])
    return out
