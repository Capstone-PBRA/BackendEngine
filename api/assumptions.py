"""E3: what a run used, and what the estimate cannot tell you.

Output 7.1 is the resolved table: every value, its unit, its source tag and its
source. Two things the engine does not carry are added here, at the moment the
run is saved:

  - `review`: the team's confirmation status for the defaults.yaml entry behind
    the value ("TODO" = drafted, "ok" = confirmed). It is a process annotation
    on the defaults file, not an engine concept, which is why it lives in this
    layer rather than in engine/resolver.py.
  - `source_ref`: the page or dataset a supplied value came from, carried
    through from the input store (E7 fills it for OCR values).

Both are written into the stored snapshot rather than looked up when the
endpoint is called. A run is read long after it was made, and defaults.yaml
will have moved on; the Assumptions page has to show what *this* run used
(Phase 3 6.3), so the snapshot has to be self-contained.

Outputs 7.2 and 7.3, the stated limits, come from config/limits.yaml.
"""
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from engine.resolver import SUPPLIED_FLAGS, ResolvedInputs

PLACEHOLDER = "PLACEHOLDER"


@lru_cache(maxsize=4)
def load_limits(path: Path) -> dict:
    """The stated limits and the disclaimer, read once per process."""
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _entry(defaults: dict, building_type: str, key: str) -> dict:
    """The defaults.yaml entry behind a resolved key, or {} if it has none.

    Mirrors app/common.default_entry so the API and the Streamlit page report
    the same review status for the same key. Building defaults are per
    archetype; location, systems, roof, operating and constants are flat.
    A supplied value may have no entry at all, and neither do the station rows.
    """
    section, _, name = key.partition(".")
    if section == "building":
        table = defaults["archetypes"].get(building_type, {})
    else:
        table = defaults.get(section, {})
    entry = table.get(name, {}) if isinstance(table, dict) else {}
    return entry if isinstance(entry, dict) else {}


def snapshot(resolved: ResolvedInputs, defaults: dict, source_refs: dict[str, Any] | None = None) -> list[dict]:
    """The rows stored with a run: Output 7.1 plus review status and references.

    `provisional` is the one derived field, because it is what the front end
    highlights and both halves of it come from here: an entry still marked
    review TODO, or a value whose source says it is a placeholder.
    """
    refs = source_refs or {}
    building_type = resolved["building.building_type"]
    rows = []
    for row in resolved.table().to_dict("records"):
        key = row["key"]
        entry = _entry(defaults, building_type, key)
        review = str(entry.get("review", ""))
        placeholder = str(row["source"]).startswith(PLACEHOLDER)
        rows.append({
            **row,
            "source_ref": refs.get(key),
            # Kept for every key, as the Streamlit page shows it, even where the
            # value came from elsewhere: it still says whether our default for
            # that key has been confirmed.
            "review": review,
            "placeholder": placeholder,
            # Provisional means "our number, not yet confirmed". A supplied
            # value is the house's own, so an unreviewed default it overrode
            # does not make it provisional. The Streamlit page says
            # `flag != "user"` here, which meant the same thing when "user" was
            # the only supplied tag; with five tags it is the supplied set.
            "provisional": placeholder or (review == "TODO" and row["flag"] not in SUPPLIED_FLAGS),
        })
    return rows


def counts(rows: list[dict]) -> dict:
    """Totals for the one-line summary under the table."""
    by_flag: dict[str, int] = {}
    for row in rows:
        by_flag[row["flag"]] = by_flag.get(row["flag"], 0) + 1
    return {
        "total": len(rows),
        "by_flag": by_flag,
        "provisional": sum(1 for r in rows if r.get("provisional")),
        "placeholder": sum(1 for r in rows if r.get("placeholder")),
    }
