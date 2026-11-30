"""E2: whether an option can be run at all (UC-03, UC-08).

Two things stop a run, and the front end needs both at once rather than one
error at a time, because it lists them for the user to fix:

  - missing: a required input with no value. The required keys are read off
    engine/inputs.py, so adding a required field to the model adds it to the
    gate; there is no list here to forget to update.
  - unconfirmed: a value OCR read off a document that nobody has confirmed.
    E7 writes these and flips the flag when the user confirms or corrects them.

A value whose source is a document counts as unconfirmed unless it says
`confirmed: true`. Silence is not confirmation: the cost of being wrong that
way is a whole assessment built on a misread sheet, and the gate cannot tell a
0.95 confidence reading from a 0.40 one (E7 flags those, this does not).

A typed value needs no confirmation, because typing it is the confirmation. Nor
does a retrieved open-data value, which nobody transcribed. So only `document`
rows are checked, which also means every input stored before E7 exists keeps
working untouched.
"""
from dataclasses import dataclass
from functools import lru_cache

from engine.inputs import HouseInput

DOCUMENT = "document"


@lru_cache(maxsize=1)
def required_keys() -> tuple[str, ...]:
    """Dotted keys of every input the model has no default for.

    Read from the model rather than listed, so the gate and HouseInput cannot
    disagree about what "required" means.
    """
    keys = []
    for section, info in HouseInput.model_fields.items():
        for name, field in getattr(info.annotation, "model_fields", {}).items():
            if field.is_required():
                keys.append(f"{section}.{name}")
    return tuple(keys)


@dataclass(frozen=True)
class Readiness:
    """Everything standing between an option and a run."""

    missing: list[str]
    unconfirmed: list[str]

    @property
    def ok(self) -> bool:
        return not self.missing and not self.unconfirmed


def check(flat: dict[str, dict]) -> Readiness:
    """What stops this option being run, reported all at once.

    A required field that was read from a document comes back as unconfirmed
    rather than missing: it has a value, and what the user has to do is confirm
    it, not type it again.
    """
    missing, unconfirmed = [], []

    for key in required_keys():
        row = flat.get(key)
        # An explicit null counts as no value: the front end clears a field by
        # sending one, and the resolver has no default for a required input.
        if row is None or (isinstance(row, dict) and row.get("value") is None):
            missing.append(key)

    for key, row in flat.items():
        if isinstance(row, dict) and row.get("source") == DOCUMENT and row.get("confirmed") is not True:
            unconfirmed.append(key)

    return Readiness(sorted(missing), sorted(unconfirmed))
