"""Projects, design options and their inputs (D2).

The front end's flow: create a project (it comes with a default option), fill
in that option's inputs, run it (E1, POST /v1/options/{id}/runs), and add more
options to compare retrofits. Saving and loading go through the repository
only (api/deps.py); nothing here calculates.
"""
from fastapi import APIRouter, Depends, HTTPException, status

from api import deps, readiness
from api.errors import ErrorBody
from api.input_fields import catalogue
from api.input_mapping import is_input_key
from api.property_inputs import floor_area_warnings
from api.project_schemas import (
    CreateOption,
    CreateProject,
    InputField,
    InputFieldsOut,
    InputRow,
    InputsOut,
    OptionOut,
    ProjectOut,
    Readiness,
    RunsOut,
    RunSummary,
    SaveInputs,
)

router = APIRouter(prefix="/v1", tags=["projects"])

NOT_FOUND = {404: {"model": ErrorBody, "description": "No project or option with this id"}}
INVALID = {422: {"model": ErrorBody, "description": "Invalid body, or unknown input keys"}}
CONFLICT = {409: {"model": ErrorBody, "description": "The project already has an option with this name"}}


def _project_or_404(repo: deps.Repository, project_id: str) -> dict:
    project = repo.get_project(project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no project {project_id}")
    return project


def _option_or_404(repo: deps.Repository, option_id: str) -> dict:
    option = repo.get_option(option_id)
    if option is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no option {option_id}")
    return option


def inputs_out(repo: deps.Repository, option: dict, defaults: dict) -> InputsOut:
    """The option's stored inputs, what stops a run, and checks against its property."""
    option_id = option["option_id"]
    stored = repo.get_inputs(option_id)
    rows = stored or {}
    ready = readiness.check(rows)
    saved_property = repo.get_property(option["project_id"]) if rows else None
    warnings = floor_area_warnings(rows, saved_property["lookup"], defaults,
                                   deps.opendata_config().estimates) if saved_property else []
    return InputsOut(
        option_id=option_id,
        saved=stored is not None,
        # A row stored as a bare value (older data) is shown in the row shape.
        inputs={key: row if isinstance(row, dict) else {"value": row} for key, row in rows.items()},
        readiness=Readiness(ready=ready.ok, missing=ready.missing, unconfirmed=ready.unconfirmed),
        warnings=warnings,
    )


def _stored_row(row: InputRow) -> dict:
    """The row as the repository keeps it: always value, unit, source and source_ref;
    `confirmed` only on document rows that carry it."""
    stored = row.model_dump()
    if stored["confirmed"] is None:
        del stored["confirmed"]
    return stored


@router.get("/input-fields", response_model=InputFieldsOut,
            summary="Every input field: type, unit, options, whether required, and its default")
def input_fields(defaults: dict = Depends(deps.defaults)) -> InputFieldsOut:
    """The form's building blocks, from the same models and defaults the engine uses."""
    return InputFieldsOut(fields=[InputField(**f) for f in catalogue(defaults)])


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED, responses=INVALID,
             summary="Create a project (comes with a default option)")
def create_project(
    body: CreateProject,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> ProjectOut:
    project_id = repo.create_project(body.name)
    return ProjectOut(**_project_or_404(repo, project_id))


@router.get("/projects/{project_id}", response_model=ProjectOut, responses=NOT_FOUND,
            summary="Read a project and its options")
def get_project(
    project_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> ProjectOut:
    return ProjectOut(**_project_or_404(repo, project_id))


@router.post(
    "/projects/{project_id}/options",
    response_model=OptionOut,
    status_code=status.HTTP_201_CREATED,
    responses={**NOT_FOUND, **CONFLICT, **INVALID},
    summary="Add a design option, optionally copying another option's inputs",
)
def create_option(
    project_id: str,
    body: CreateOption,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> OptionOut:
    try:
        option_id = repo.create_option(project_id, body.name, copy_from=body.copy_from)
    except deps.UnknownProject:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no project {project_id}") from None
    except deps.UnknownOption:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"copy_from: no option {body.copy_from}") from None
    except deps.OptionNameTaken:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"this project already has an option named {body.name!r}") from None
    return OptionOut(**repo.get_option(option_id))


@router.get("/options/{option_id}", response_model=OptionOut, responses=NOT_FOUND, summary="Read an option")
def get_option(
    option_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> OptionOut:
    return OptionOut(**_option_or_404(repo, option_id))


@router.get("/options/{option_id}/inputs", response_model=InputsOut, responses=NOT_FOUND,
            summary="Read an option's inputs, and what still stops it being run")
def get_inputs(
    option_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    defaults: dict = Depends(deps.defaults),
) -> InputsOut:
    return inputs_out(repo, _option_or_404(repo, option_id), defaults)


@router.patch(
    "/options/{option_id}/inputs",
    response_model=InputsOut,
    responses={**NOT_FOUND, **INVALID},
    summary="Save an option's inputs (replaces the whole set)",
)
def save_inputs(
    option_id: str,
    body: SaveInputs,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    defaults: dict = Depends(deps.defaults),
) -> InputsOut:
    """Replace the stored set with the one sent; keys left out are cleared.

    Unknown keys are refused, all at once, rather than stored: a misspelt key
    would otherwise sit unused while the run quietly took the default.
    """
    option = _option_or_404(repo, option_id)
    unknown = sorted(key for key in body.inputs if not is_input_key(key))
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"not input keys: {', '.join(unknown)}")
    repo.save_inputs(option_id, {key: _stored_row(row) for key, row in body.inputs.items()})
    return inputs_out(repo, option, defaults)


@router.get("/options/{option_id}/runs", response_model=RunsOut, responses=NOT_FOUND,
            summary="List an option's runs, oldest first")
def list_runs(
    option_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> RunsOut:
    _option_or_404(repo, option_id)
    return RunsOut(option_id=option_id, runs=[RunSummary(**r) for r in repo.list_runs(option_id)])
