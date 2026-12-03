"""Request and response schemas for projects, options and inputs (D2, David's half of T02).

A project is one property; it holds design options ("As built", "Retrofit A").
Each option has one input set and its runs. Ebube's run, assumptions, compare
and recommendation schemas are in api/schemas.py.
"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateProject(_Model):
    name: str = Field(min_length=1, max_length=200, examples=["12 Example St NW"])


class OptionOut(_Model):
    option_id: str
    project_id: str
    name: str
    # The option created with the project; its id is the project id.
    is_default: bool
    created_at: str


class ProjectOut(_Model):
    project_id: str
    name: str
    created_at: str
    options: list[OptionOut]


class CreateOption(_Model):
    name: str = Field(min_length=1, max_length=200, examples=["Retrofit A"])
    # Start from another option's inputs (usually the default option).
    copy_from: str | None = None


class InputRow(_Model):
    """One stored input value and where it came from."""

    value: Any
    unit: str = "-"
    # Who supplied it: typed by the user, retrieved from open data, or read off a document.
    source: Literal["user", "retrieved", "document"] = "user"
    source_ref: str | None = None
    # Document values only: whether the user has confirmed what OCR read.
    confirmed: bool | None = None


class SaveInputs(_Model):
    """The option's complete input set, keyed by dotted input name ("envelope.ach50").

    It replaces whatever was stored: a key left out is cleared, so the front end
    can remove a value by not sending it.
    """

    inputs: dict[str, InputRow]


class Flag(_Model):
    """Something missing or doubtful about a value.

    severity: "blocking" (can't go ahead), "warning" (check or enter this value
    yourself) or "info" (how a value was worked out).
    """

    code: str = Field(examples=["no_height"])
    severity: Literal["blocking", "warning", "info"]
    message: str


class Readiness(_Model):
    """What stops this option being run (E2), so the front end can show it before Run."""

    ready: bool
    missing: list[str]
    unconfirmed: list[str]


class InputsOut(_Model):
    option_id: str
    # False until inputs have been saved once (the stored set is empty until then).
    saved: bool
    # The rows exactly as stored (InputRow's fields, plus anything OCR review added).
    inputs: dict[str, dict[str, Any]]
    readiness: Readiness
    # Checks that don't stop a run, e.g. a floor area far from what the
    # property's outline suggests (D5). Empty when there's nothing to say.
    warnings: list[Flag] = []


class InputField(_Model):
    """One input the front end can show: what it is, what it accepts, and its default."""

    key: str                     # "envelope.ach50": the key used in inputs
    section: str
    name: str
    required: bool
    # How to show it: number / integer / boolean / choice / text /
    # insulation (value {"rsi": x} or {"r": x}) / object (e.g. window_split)
    kind: Literal["number", "integer", "boolean", "choice", "text", "insulation", "object"]
    unit: str
    options: list[Any] | None = None   # for kind "choice"
    minimum: float | None = None
    maximum: float | None = None
    default: Any = None                # what the run uses if the field is left out
    default_flag: Literal["standard", "default"] | None = None
    default_source: str | None = None
    provisional: bool = False          # default not yet reviewed, or a placeholder


class InputFieldsOut(_Model):
    fields: list[InputField]


class RunSummary(_Model):
    run_id: str
    parent_run_id: str | None
    created_at: str
    engine_version: str
    defaults_hash: str


class RunsOut(_Model):
    option_id: str
    # Oldest first.
    runs: list[RunSummary]
