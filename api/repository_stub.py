"""In-memory stand-in for David's repository layer (D2).

TEMPORARY FILE for the running API: once the database repository lands, api/deps.py
points at it. It stays in the repo for the tests, which seed and reset it directly,
and as the reference behaviour the database repository's contract tests check
against (tests/test_repository_contract.py).

State lives in module-level dicts, so it is per-process and lost on restart.
That is fine for the pytest suite, and it is the reason this cannot ship: two
container replicas would not see each other's projects.

Projects and options: a project (one property) holds several design options
("As built", "Retrofit A", ...). Inputs and runs belong to an option. Creating a
project also creates its default option WITH THE SAME ID, so code that treats a
project id as an option id (E9, the tests) keeps working.
"""
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from api.repository_errors import OptionNameTaken, UnknownDocument, UnknownOption, UnknownProject

DEFAULT_OPTION_NAME = "Default"
DOCUMENT_STATUSES = ("uploaded", "processing", "extracted", "failed")

# key -> record. Copied on the way in and out, so a caller holding a dict
# cannot mutate stored state. The real repository is a database and behaves
# that way; a test relying on shared mutation would pass here and fail after D2.
_projects: dict[str, dict] = {}
_options: dict[str, dict] = {}
_inputs: dict[str, dict] = {}
_runs: dict[str, dict] = {}
# The input snapshot per run, kept apart so get_run returns exactly the run record.
_run_inputs: dict[str, dict | None] = {}
_extracted: dict[str, list[dict]] = {}
_documents: dict[str, dict] = {}
_properties: dict[str, dict] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_option(option_id: str) -> None:
    if option_id not in _options:
        raise UnknownOption(option_id)


# --- projects and options -----------------------------------------------------

def create_project(name: str) -> str:
    project_id = uuid4().hex
    _projects[project_id] = {"project_id": project_id, "name": name, "created_at": _now()}
    _options[project_id] = {
        "option_id": project_id,
        "project_id": project_id,
        "name": DEFAULT_OPTION_NAME,
        "is_default": True,
        "created_at": _now(),
    }
    return project_id


def create_option(project_id: str, name: str, copy_from: str | None = None) -> str:
    """Add a design option to a project, optionally starting from another option's inputs."""
    if project_id not in _projects:
        raise UnknownProject(project_id)
    if any(o["project_id"] == project_id and o["name"] == name for o in _options.values()):
        raise OptionNameTaken(name)
    if copy_from is not None:
        _require_option(copy_from)
    option_id = uuid4().hex
    _options[option_id] = {
        "option_id": option_id,
        "project_id": project_id,
        "name": name,
        "is_default": False,
        "created_at": _now(),
    }
    if copy_from is not None and copy_from in _inputs:
        _inputs[option_id] = deepcopy(_inputs[copy_from])
    return option_id


def get_project(project_id: str) -> dict | None:
    """The project with its options, oldest first."""
    stored = _projects.get(project_id)
    if stored is None:
        return None
    options = [o for o in _options.values() if o["project_id"] == project_id]
    return deepcopy({**stored, "options": options})


def get_option(option_id: str) -> dict | None:
    stored = _options.get(option_id)
    return deepcopy(stored) if stored is not None else None


# --- inputs ---------------------------------------------------------------------

def save_inputs(option_id: str, inputs: dict) -> None:
    """Store one row per dotted input key.

    Shape: {key: {"value", "unit", "source", "source_ref"}} (document rows also
    carry "confirmed"). Replaces the whole set, because that is what
    PATCH /options/{id}/inputs sends; a partial merge would hide a field the
    front end meant to clear.
    """
    _require_option(option_id)
    _inputs[option_id] = deepcopy(inputs)


def get_inputs(option_id: str) -> dict | None:
    """None if inputs were never saved; {} if an empty set was saved."""
    stored = _inputs.get(option_id)
    return deepcopy(stored) if stored is not None else None


# --- runs -----------------------------------------------------------------------

def save_run(
    option_id: str,
    resolved: list[dict] | dict,
    results: dict,
    engine_version: str,
    defaults_hash: str,
    parent_run_id: str | None = None,
    inputs: dict | None = None,
) -> str:
    """Write a run once. There is deliberately no update: a run is immutable.

    `resolved` is a snapshot of what the engine actually used, not a pointer to
    the input set, because inputs can be edited afterwards (PATCH) and E3 must
    report the values of this run. `inputs` is the raw input set the run was
    made from (a recommendation run uses a variant, not the stored set); it is
    kept for the record and is not part of get_run's result.
    """
    _require_option(option_id)
    run_id = uuid4().hex
    _runs[run_id] = deepcopy({
        "run_id": run_id,
        # project_id holds the option id: what E1-E9 already read. option_id says so plainly.
        "project_id": option_id,
        "option_id": option_id,
        "parent_run_id": parent_run_id,
        "created_at": _now(),
        "engine_version": engine_version,
        "defaults_hash": defaults_hash,
        "resolved": resolved,
        "results": results,
    })
    _run_inputs[run_id] = deepcopy(inputs)
    return run_id


def get_run(run_id: str) -> dict | None:
    stored = _runs.get(run_id)
    return deepcopy(stored) if stored is not None else None


def list_runs(option_id: str) -> list[dict]:
    """Summaries of an option's runs, oldest first (empty if none or unknown option)."""
    return [
        {k: run[k] for k in ("run_id", "parent_run_id", "created_at", "engine_version", "defaults_hash")}
        for run in _runs.values()
        if run["option_id"] == option_id
    ]


# --- documents and extracted fields ----------------------------------------------

def create_document(
    option_id: str, filename: str, content_type: str, size_bytes: int, sha256: str, blob_path: str
) -> str:
    """Record an uploaded file (D6). The file itself lives in blob storage at blob_path."""
    _require_option(option_id)
    document_id = uuid4().hex
    _documents[document_id] = {
        "document_id": document_id,
        "option_id": option_id,
        "filename": filename,
        "content_type": content_type,
        "size_bytes": size_bytes,
        "sha256": sha256,
        "blob_path": blob_path,
        "status": "uploaded",
        "ocr_raw": None,
        "error": None,
        "uploaded_at": _now(),
    }
    return document_id


def get_document(document_id: str) -> dict | None:
    stored = _documents.get(document_id)
    return deepcopy(stored) if stored is not None else None


def set_document_status(
    document_id: str, status: str, ocr_raw: dict | None = None, error: str | None = None
) -> None:
    """Move a document through uploaded -> processing -> extracted | failed, keeping the raw OCR result."""
    if document_id not in _documents:
        raise UnknownDocument(document_id)
    if status not in DOCUMENT_STATUSES:
        raise ValueError(f"unknown document status {status!r}")
    doc = _documents[document_id]
    doc["status"] = status
    if ocr_raw is not None:
        doc["ocr_raw"] = deepcopy(ocr_raw)
    doc["error"] = error


def save_extracted_fields(document_id: str, fields: list[dict]) -> None:
    """OCR output for one document (D6 writes these; E7 reads and maps them)."""
    _extracted[document_id] = deepcopy(fields)


def get_extracted_fields(document_id: str) -> list[dict] | None:
    """None if never saved; [] if saved empty."""
    stored = _extracted.get(document_id)
    return deepcopy(stored) if stored is not None else None


# --- property (open-data lookup, D4) ---------------------------------------------

def save_property(project_id: str, prop: dict) -> str:
    """Attach the property found by address or map click to a project (one per project; replaces)."""
    if project_id not in _projects:
        raise UnknownProject(project_id)
    property_id = uuid4().hex
    _properties[project_id] = deepcopy({
        "property_id": property_id,
        "project_id": project_id,
        "saved_at": _now(),
        "lookup": prop,
    })
    return property_id


def get_property(project_id: str) -> dict | None:
    stored = _properties.get(project_id)
    return deepcopy(stored) if stored is not None else None


def reset() -> None:
    """Test-only: empty the store so tests cannot leak into each other."""
    for store in (_projects, _options, _inputs, _runs, _run_inputs, _extracted, _documents, _properties):
        store.clear()
