"""E7: turn OCR output into engine inputs, and say what cannot be trusted.

D6 (David's lane) stores whatever Azure Document Intelligence returned for an
uploaded document. This module maps that to engine inputs using Phase 3
Table 38, which lives in config/document_fields.yaml.

What E7 owes the user is not a filled-in form, it is an honest one. Every
mapped value carries the page it came from, the reading it came from, and a
flag for anything that makes it doubtful: confidence below 0.80, a value
outside a plausible range, a number nobody could read, a weighted mean the
sheet gave no areas for, or a label this map does not recognise. Nothing is
quietly corrected, and nothing is quietly dropped.

The shape E7 reads from the store, per extracted field (the contract D6 has to
meet, since D6 had not landed when this was written):

    {"label": "Airtightness",       # the sheet's own wording
     "value": "0.95 ACH @ 50 Pa",   # text as read, or a number
     "confidence": 0.93,            # 0-1 from Document Intelligence
     "page": 2,                     # 1-based; "pageNumber" also accepted
     "area": 8.4}                   # optional, for area-weighted rules

Confirmed values join the option's inputs tagged "document". Unconfirmed ones
are written too, marked unconfirmed, so E2's gate refuses the run and names
them: a sheet that nobody has reviewed must not quietly become an assessment.
"""
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

#: Table 38: RSI = R / 5.678, COP = HSPF / 3.412.
R_TO_RSI = 5.678
HSPF_TO_COP = 3.412

NOT_AVAILABLE = ("n/a", "na", "none", "not applicable", "-", "")

#: Flags a reviewer has to see. Anything flagged still gets offered, with the
#: flag attached: deciding is the user's job, not ours (UC-16).
LOW_CONFIDENCE = "low_confidence"
OUT_OF_RANGE = "out_of_range"
MISSING_VALUE = "missing_value"
UNREADABLE = "unreadable_value"
NOT_ON_EXPECTED_PAGE = "not_on_expected_page"
WEIGHTED_BY_COUNT = "weighted_by_count"
SEVERAL_READINGS = "several_readings"
REFERENCE_ONLY = "reference_only"


class FieldMapError(ValueError):
    """config/document_fields.yaml is wrong. Raised at start-up."""


@dataclass(frozen=True)
class FieldSpec:
    id: str
    sheet_item: str
    pages: tuple[int, ...]
    labels: tuple[str, ...]
    input_key: str | None = None
    combine: str = "single"
    convert: str = "none"
    value_range: tuple[float, float] | None = None
    keywords: dict[str, tuple[str, ...]] = field(default_factory=dict)
    na_means_missing: bool = False
    reference: bool = False


COMBINERS = ("single", "sum", "area_weighted_rsi", "area_weighted_mean")
CONVERSIONS = ("none", "percent_to_fraction", "hspf_to_cop", "rsi_or_r",
               "gj_zero_to_false", "keyword")


@lru_cache(maxsize=4)
def load_field_map(path: Path) -> tuple[tuple[FieldSpec, ...], float]:
    """The Table 38 map and the confidence threshold, checked once per process."""
    with open(path, encoding="utf-8") as f:
        document = yaml.safe_load(f)

    threshold = float(document.get("confidence_threshold", 0.80))
    specs, seen = [], set()
    for entry in document.get("fields") or []:
        spec_id = entry.get("id")
        if not spec_id or spec_id in seen:
            raise FieldMapError(f"missing or duplicate field id {spec_id!r}")
        seen.add(spec_id)
        if not entry.get("labels"):
            raise FieldMapError(f"field {spec_id!r} has no labels to match on")
        if entry.get("combine", "single") not in COMBINERS:
            raise FieldMapError(f"field {spec_id!r}: unknown combine {entry['combine']!r}")
        if entry.get("convert", "none") not in CONVERSIONS:
            raise FieldMapError(f"field {spec_id!r}: unknown convert {entry['convert']!r}")
        if not entry.get("reference") and not entry.get("input_key"):
            raise FieldMapError(f"field {spec_id!r} fills no input and is not reference-only")
        if entry.get("convert") == "keyword" and not entry.get("keywords"):
            raise FieldMapError(f"field {spec_id!r} converts by keyword but lists none")

        specs.append(FieldSpec(
            id=spec_id,
            sheet_item=entry.get("sheet_item", spec_id),
            pages=tuple(entry.get("page") or ()),
            labels=tuple(label.lower() for label in entry["labels"]),
            input_key=entry.get("input_key"),
            combine=entry.get("combine", "single"),
            convert=entry.get("convert", "none"),
            value_range=tuple(entry["range"]) if entry.get("range") else None,
            keywords={k: tuple(v) for k, v in (entry.get("keywords") or {}).items()},
            na_means_missing=bool(entry.get("na_means_missing")),
            reference=bool(entry.get("reference")),
        ))
    return tuple(specs), threshold


# --- reading what the OCR gave us -------------------------------------------

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)?")


def as_number(value: Any) -> float | None:
    """The first number in an OCR reading, or None if there is not one.

    OCR returns the sheet's own text: "0.95 ACH @ 50 Pa", "286.3 m2", "9.5 HSPF".
    Taking the first number keeps the units out of the way, and returning None
    for "N/A" or unreadable text is what makes the difference between a value
    the user must supply and a value we got wrong.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in NOT_AVAILABLE:
        return None
    match = _NUMBER.search(text.replace(",", ""))
    return float(match.group()) if match else None


def is_not_available(value: Any) -> bool:
    """Whether the sheet printed N/A (or nothing) rather than a value."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return False
    return str(value or "").strip().lower() in NOT_AVAILABLE


def _page(raw: dict) -> int | None:
    # Document Intelligence calls it pageNumber; accept either spelling.
    for key in ("page", "pageNumber", "page_number"):
        if raw.get(key) is not None:
            try:
                return int(raw[key])
            except (TypeError, ValueError):
                return None
    return None


def _text(raw: dict) -> str:
    for key in ("value", "content", "text"):
        if raw.get(key) is not None:
            return str(raw[key])
    return ""


def _label(raw: dict) -> str:
    for key in ("label", "name", "key"):
        if raw.get(key):
            return str(raw[key])
    return ""


def match(specs: tuple[FieldSpec, ...], label: str) -> FieldSpec | None:
    """The field a reading belongs to, by its label. Most specific match wins.

    Substring matching, because the sheet's wording varies between report years
    and Document Intelligence returns it verbatim. The *longest* matching label
    wins rather than the first, so "Main wall area" goes to the wall area and
    not to the wall RSI whose shorter "main wall" also matches. Ordering the
    yaml correctly would do the same job, but silently and only until someone
    inserts an entry in the wrong place.
    """
    lowered = label.lower()
    best, best_length = None, 0
    for spec in specs:
        for pattern in spec.labels:
            if pattern in lowered and len(pattern) > best_length:
                best, best_length = spec, len(pattern)
    return best


# --- converting one reading --------------------------------------------------


def convert(spec: FieldSpec, raw_text: str, number: float | None) -> Any:
    """Apply the sheet-to-engine conversion for one reading."""
    if spec.convert == "keyword":
        lowered = raw_text.lower()
        for value, patterns in spec.keywords.items():
            if any(pattern in lowered for pattern in patterns):
                return value
        return None
    if spec.convert == "gj_zero_to_false":
        # Sheet p.1 prints the solar contribution in GJ; 0 means no system.
        return None if number is None else number > 0
    if number is None:
        return None
    if spec.convert == "percent_to_fraction":
        # The sheet prints 83 % and 95 %; a value already below 1 is a fraction.
        return number / 100 if number > 1 else number
    if spec.convert == "hspf_to_cop":
        return number / HSPF_TO_COP
    if spec.convert == "rsi_or_r":
        # "RSI 5.00" is metric already; "R-28" is imperial and converts.
        lowered = raw_text.lower()
        if "rsi" not in lowered and re.search(r"\br-?\s*\d", lowered):
            return number / R_TO_RSI
        return number
    return number


# --- combining several readings into one input ------------------------------


def _area_weighted_rsi(values: list[float], areas: list[float | None]) -> tuple[float, list[str]]:
    """Effective RSI over several assemblies: SUM(A) / SUM(A / RSI) (Table 38).

    This is the resistance of the whole surface, not the average of the parts:
    a small badly insulated area drags the whole wall down more than a mean
    would suggest, which is the point of the weighting.
    """
    if len(values) == 1:
        # One assembly: the weighting has nothing to do, so no flag.
        return values[0], []
    if any(area is None for area in areas) or sum(a for a in areas if a) <= 0:
        return sum(values) / len(values), [WEIGHTED_BY_COUNT]
    total_area = sum(areas)
    return total_area / sum(area / value for area, value in zip(areas, values)), []


def _area_weighted_mean(values: list[float], areas: list[float | None]) -> tuple[float, list[str]]:
    """Mean U weighted by area, or by count when the sheet gives no areas.

    Table 38 says to flag the by-count case, because a sheet that lists 22
    windows without their areas gives a mean that treats a patio door and a
    bathroom window as equals.
    """
    if len(values) == 1:
        return values[0], []
    if any(area is None for area in areas) or sum(a for a in areas if a) <= 0:
        return sum(values) / len(values), [WEIGHTED_BY_COUNT]
    total_area = sum(areas)
    return sum(area * value for area, value in zip(areas, values)) / total_area, []


def combine(spec: FieldSpec, values: list[Any], areas: list[float | None]) -> tuple[Any, list[str]]:
    """One value for the input key, from every reading that mapped to it."""
    if not values:
        return None, [MISSING_VALUE]
    if spec.combine == "single":
        # More than one reading for a single-valued input: take the first, and
        # say so rather than guessing which the user meant.
        return values[0], [SEVERAL_READINGS] if len(values) > 1 else []
    numbers = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if len(numbers) != len(values):
        return values[0], [SEVERAL_READINGS] if len(values) > 1 else []
    if spec.combine == "sum":
        return sum(numbers), []
    if spec.combine == "area_weighted_rsi":
        return _area_weighted_rsi(numbers, areas)
    return _area_weighted_mean(numbers, areas)


# --- the review table --------------------------------------------------------


def _checks(spec: FieldSpec, value: Any, confidence: float | None, threshold: float) -> list[str]:
    flags = []
    if confidence is not None and confidence < threshold:
        flags.append(LOW_CONFIDENCE)
    if value is None:
        flags.append(MISSING_VALUE)
    elif spec.value_range and isinstance(value, (int, float)) and not isinstance(value, bool):
        low, high = spec.value_range
        if not low <= value <= high:
            flags.append(OUT_OF_RANGE)
    return flags


def review(
    extracted: list[dict],
    specs: tuple[FieldSpec, ...],
    threshold: float,
    document_id: str,
) -> dict:
    """Map a document's readings to inputs, with everything doubtful flagged.

    Returns one row per sheet item that was found, plus any reading whose label
    this map does not recognise, so an unmapped field on a new sheet layout is
    visible rather than silently missing.
    """
    grouped: dict[str, list[dict]] = {}
    unmatched = []
    for raw in extracted:
        label = _label(raw)
        spec = match(specs, label)
        if spec is None:
            unmatched.append({
                "label": label,
                "value": _text(raw),
                "page": _page(raw),
                "confidence": raw.get("confidence"),
            })
            continue
        grouped.setdefault(spec.id, []).append(raw)

    by_id = {spec.id: spec for spec in specs}
    rows = []
    for spec_id, readings in grouped.items():
        rows.append(_row(by_id[spec_id], readings, threshold))

    rows.sort(key=lambda row: row["id"])
    return {
        "document_id": document_id,
        "confidence_threshold": threshold,
        "fields": rows,
        "unmatched": unmatched,
        "flagged": sum(1 for row in rows if row["flags"] and not row["reference"]),
        "ready": sum(1 for row in rows if not row["flags"] and not row["reference"]),
    }


def _row(spec: FieldSpec, readings: list[dict], threshold: float) -> dict:
    """One sheet item: what was read, what it maps to, and what is wrong with it."""
    values, areas, flags = [], [], []
    sources = []
    for raw in readings:
        text = _text(raw)
        page = _page(raw)
        sources.append({
            "label": _label(raw),
            "value": text,
            "page": page,
            "confidence": raw.get("confidence"),
            "area": raw.get("area"),
        })
        if spec.pages and page is not None and page not in spec.pages:
            flags.append(NOT_ON_EXPECTED_PAGE)

        if spec.na_means_missing and is_not_available(text):
            # The sheet says N/A: not a zero, and not ours to invent.
            continue
        number = as_number(text)
        converted = convert(spec, text, number)
        if converted is None:
            flags.append(UNREADABLE if not is_not_available(text) else MISSING_VALUE)
            continue
        values.append(converted)
        areas.append(raw.get("area"))

    value, combine_flags = (None, [MISSING_VALUE]) if spec.reference else combine(spec, values, areas)
    flags.extend(combine_flags)

    # The lowest confidence of the readings behind the value: a weighted mean is
    # only as trustworthy as its worst input.
    confidences = [r["confidence"] for r in sources if r["confidence"] is not None]
    confidence = min(confidences) if confidences else None

    if spec.reference:
        # EnerGuide rating and energy use are comparison values (Table 38).
        # Listed so the reviewer sees them, never offered as an input.
        return {
            "id": spec.id, "sheet_item": spec.sheet_item, "input_key": None,
            "value": None, "readings": sources, "pages": list(spec.pages),
            "confidence": confidence, "reference": True, "flags": [REFERENCE_ONLY],
        }

    flags.extend(_checks(spec, value, confidence, threshold))
    return {
        "id": spec.id,
        "sheet_item": spec.sheet_item,
        "input_key": spec.input_key,
        "value": value,
        "readings": sources,
        "pages": list(spec.pages),
        "confidence": confidence,
        "reference": False,
        # Deduplicated, order kept, so a repeated page warning reads once.
        "flags": list(dict.fromkeys(flags)),
    }


def derived_roof_type(rows: list[dict]) -> dict | None:
    """Table 38: "roof type set from ceiling type".

    The sheet names each ceiling assembly, so which ceiling row matched is what
    says whether the house has an attic or a cathedral roof. Derived rather than
    read, so it is marked as such for the reviewer.
    """
    found = {row["id"] for row in rows if row["value"] is not None}
    if "attic_rsi" in found:
        roof_type = "pitched_attic"
    elif "cathedral_rsi" in found:
        roof_type = "cathedral"
    else:
        return None
    return {
        "id": "roof_type",
        "sheet_item": "Roof type, from the ceiling assemblies (p.2)",
        "input_key": "roof.roof_type",
        "value": roof_type,
        "readings": [],
        "pages": [2],
        "confidence": None,
        "reference": False,
        "flags": [],
    }


def input_rows(rows: list[dict], page_label: str = "EnerGuide sheet") -> dict[str, dict]:
    """The stored-input rows for fields that have a usable value.

    source_ref names the sheet and the page, so the Assumptions table can say
    where a number came from (E3) rather than just that a document supplied it.
    """
    out = {}
    for row in rows:
        if row["reference"] or row["input_key"] is None or row["value"] is None:
            continue
        pages = sorted({r["page"] for r in row["readings"] if r["page"]}) or row["pages"]
        reference = f"{page_label} p.{', p.'.join(str(p) for p in pages)}" if pages else page_label
        out[row["input_key"]] = {
            "value": row["value"],
            "unit": "-",
            "source": "document",
            "source_ref": reference,
        }
    return out
