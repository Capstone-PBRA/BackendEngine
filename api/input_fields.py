"""The catalogue of input fields the front end can show (GET /v1/input-fields).

Built from the engine's own input models (engine/inputs.py) and defaults
(config/defaults.yaml), so a field added to the engine appears here with no
change: the form, the defaults it shows, and the run all read the same source.
"""
from typing import Annotated, Any

from pydantic import TypeAdapter
from pydantic.fields import FieldInfo

from api.input_mapping import INSULATION_KEYS
from engine.inputs import HouseInput

# The building section's defaults depend on the house type; there is one today.
BUILDING_TYPE = "single_detached"


def _defaults_table(defaults: dict, section: str) -> dict:
    if section == "building":
        return defaults.get("archetypes", {}).get(BUILDING_TYPE, {})
    return defaults.get(section, {}) if section != "location" else {}


def _shape(key: str, field: FieldInfo) -> dict[str, Any]:
    """kind / options / limits from the field's type, in terms a form can use."""
    if key in INSULATION_KEYS:
        return {"kind": "insulation", "options": None, "minimum": 0, "maximum": None}
    # Limits such as gt=0 live on the field, not its type: put them back together.
    annotated = Annotated[(field.annotation, *field.metadata)] if field.metadata else field.annotation
    schema = TypeAdapter(annotated).json_schema()
    # Optional fields are "X or null": describe the X.
    choices = [s for s in schema.get("anyOf", [schema]) if s.get("type") != "null"]
    s = choices[0] if len(choices) == 1 else schema
    if "enum" in s or "const" in s:
        return {"kind": "choice", "options": s.get("enum", [s.get("const")]), "minimum": None, "maximum": None}
    kind = {"number": "number", "integer": "integer", "boolean": "boolean",
            "string": "text", "object": "object"}.get(s.get("type"), "object")
    return {
        "kind": kind,
        "options": None,
        "minimum": s.get("minimum", s.get("exclusiveMinimum")),
        "maximum": s.get("maximum", s.get("exclusiveMaximum")),
    }


def catalogue(defaults: dict) -> list[dict]:
    fields = []
    for section, info in HouseInput.model_fields.items():
        table = _defaults_table(defaults, section)
        for name, field in info.annotation.model_fields.items():
            key = f"{section}.{name}"
            entry = table.get(name) or {}
            extra = field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}
            source = entry.get("source")
            fields.append({
                "key": key,
                "section": section,
                "name": name,
                "required": field.is_required(),
                **_shape(key, field),
                "unit": entry.get("unit") or extra.get("unit") or "-",
                "default": entry.get("value"),
                "default_flag": entry.get("flag"),
                "default_source": source,
                # Still a draft value or a stand-in: worth saying next to it in the form.
                "provisional": entry.get("review") == "TODO" or str(source or "").startswith("PLACEHOLDER"),
            })
    return fields
