"""In-memory stand-in for David's repository layer (D2, due Mon Nov 30).

TEMPORARY FILE. Delete it once D2 lands and point api/deps.py at the real
module. The signatures below are the ones published in back-end plan , copied
exactly, so swapping the implementation needs no change to any route.

State lives in module-level dicts, so it is per-process and lost on restart.
That is fine for E1 and for the pytest suite, and it is the reason this cannot
ship: two container replicas would not see each other's projects.

confirmation with David: the published signatures take `project_id`,
but the Table 37 paths hang runs and inputs off an option
(POST /v1/options/{id}/runs). This stub treats the id as one opaque key either
way, so whichever David publishes, only the parameter name changes here.
"""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

# key -> record. Copied on the way in and out, so a caller holding a dict
# cannot mutate stored state. The real repository will be a database and will
# behave that way; a test relying on shared mutation would pass here and fail
# after D2.
_projects: dict[str, dict] = {}
_inputs: dict[str, dict] = {}
_runs: dict[str, dict] = {}
_extracted: dict[str, list[dict]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_project(name: str) -> str:
    project_id = uuid4().hex
    _projects[project_id] = {"project_id": project_id, "name": name, "created_at": _now()}
    return project_id


def save_inputs(project_id: str, inputs: dict) -> None:
    """Store one row per dotted input key.

    Shape per CLAUDE.md 3: {key: {"value", "unit", "source", "source_ref"}}.
    Replaces the whole set, because that is what PATCH /options/{id}/inputs
    sends; a partial merge would hide a field the front end meant to clear.
    """
    _inputs[project_id] = deepcopy(inputs)


def get_inputs(project_id: str) -> dict | None:
    stored = _inputs.get(project_id)
    return deepcopy(stored) if stored is not None else None


def save_run(
    project_id: str,
    resolved: list[dict] | dict,
    results: dict,
    engine_version: str,
    defaults_hash: str,
    parent_run_id: str | None = None,
) -> str:
    """Write a run once. There is deliberately no update: a run is immutable.

    `resolved` is a snapshot of what the engine actually used, not a pointer to
    the input set, because inputs can be edited afterwards (PATCH) and E3 must
    report the values of this run (Phase 3 6.3).
    """
    run_id = uuid4().hex
    _runs[run_id] = deepcopy({
        "run_id": run_id,
        "project_id": project_id,
        "parent_run_id": parent_run_id,
        "created_at": _now(),
        "engine_version": engine_version,
        "defaults_hash": defaults_hash,
        "resolved": resolved,
        "results": results,
    })
    return run_id


def get_run(run_id: str) -> dict | None:
    stored = _runs.get(run_id)
    return deepcopy(stored) if stored is not None else None


def save_extracted_fields(document_id: str, fields: list[dict]) -> None:
    """OCR output for one document (E7 writes these; D6 produces the raw form)."""
    _extracted[document_id] = deepcopy(fields)


def get_extracted_fields(document_id: str) -> list[dict] | None:
    """Not in David's published list; E7 needs a read side, so flag it to him."""
    stored = _extracted.get(document_id)
    return deepcopy(stored) if stored is not None else None


def reset() -> None:
    """Test-only: empty the store so tests cannot leak into each other."""
    _projects.clear()
    _inputs.clear()
    _runs.clear()
    _extracted.clear()
