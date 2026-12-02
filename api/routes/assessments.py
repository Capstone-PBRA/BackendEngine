"""E1: run an assessment, and read a stored run back.

The route is deliberately thin : load inputs, resolve, call the
engine, save, shape the response. No physics and no arithmetic here beyond what
api/schemas.py does for units; all of it stays in engine/.

Paths are the Phase 3 Table 37 working names until the T02 contract is frozen.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from api import assumptions as assumptions_data
from api import compare as compare_data
from api import deps, provenance, readiness
from api import recommendations as recommendations_data
from api import report as report_data
from api import validation as validation_data
from api.errors import IncompleteError
from api.input_mapping import (
    InvalidInputSources,
    UnknownInputKeys,
    flatten,
    nest,
    origins,
    source_refs,
)
from api.schemas import (
    ApplyRecommendation,
    AssumptionsResponse,
    CompareResponse,
    IncompleteInputs,
    InvalidInput,
    RecommendationsResponse,
    RunResponse,
    ValidationCase,
    build_basis,
    build_outputs,
)
from api.settings import settings
from engine.inputs import HouseInput
from engine.model import run as run_engine
from engine.resolver import LocationError, ResolveError, resolve

router = APIRouter(prefix="/v1", tags=["assessments"])

# One 422 body for every reason a run cannot be attempted (api/schemas.py).
# The 422 body is the common error format (api/errors.py) with IncompleteInputs
# as its `detail`; documented that way so the contract matches the response.
INCOMPLETE = {status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": IncompleteError}}


def _incomplete(**kwargs) -> HTTPException:
    """422 carrying the one error shape, not FastAPI's default detail string."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=IncompleteInputs(**kwargs).model_dump(),
    )


def _dotted(loc: tuple) -> str:
    """A pydantic error location as an input key: ("building", "floor_area_m2")
    -> "building.floor_area_m2", the form the front end and OCR both use."""
    return ".".join(str(part) for part in loc)


def _house_from_store(stored: dict) -> HouseInput:
    """Validate the stored rows as a house, reporting every bad key at once."""
    try:
        nested = nest(stored)
    except UnknownInputKeys as exc:
        # A stored key that matches no input field: an OCR mapping or a rename
        # is wrong. Surfaced rather than ignored, because ignoring it would let
        # the run silently use a default in place of a value somebody entered.
        raise _incomplete(
            invalid=[InvalidInput(key=key, message="not an input field") for key in exc.keys]
        ) from exc

    try:
        return HouseInput.model_validate(nested)
    except ValidationError as exc:
        missing, invalid = [], []
        for error in exc.errors(include_url=False):
            key = _dotted(error["loc"])
            if error["type"] == "missing":
                missing.append(key)
            else:
                invalid.append(InvalidInput(key=key, message=error["msg"]))
        raise _incomplete(missing=missing, invalid=invalid) from exc


def _response(stored: dict) -> RunResponse:
    """Build the response from a stored run, so POST and GET cannot drift apart."""
    return RunResponse.model_validate({
        "run_id": stored["run_id"],
        "project_id": stored["project_id"],
        "parent_run_id": stored["parent_run_id"],
        "created_at": stored["created_at"],
        "engine_version": stored["engine_version"],
        "defaults_hash": stored["defaults_hash"],
        **stored["results"],
    })


def _execute_run(
    repo: deps.Repository,
    option_id: str,
    stored_inputs: dict,
    defaults: dict,
    weather,
    parent_run_id: str | None,
    validation_case: validation_data.Case | None = None,
) -> RunResponse:
    """Gate, resolve, run, store, return. One path for every way a run starts.

    E1 starts a run from the option's own inputs; E6 starts one from those
    inputs with a recommendation applied. Both go through here, so an accepted
    recommendation is stored exactly like any other run and nothing downstream
    has to know the difference.
    """
    # E2: the gate runs before anything else, so the front end gets every field
    # that needs attention in one response (UC-08 alternate flow) instead of
    # whichever validation error the engine would have hit first. It is also
    # what keeps an unconfirmed OCR value out of a run entirely.
    ready = readiness.check(stored_inputs)
    if not ready.ok:
        raise _incomplete(missing=ready.missing, unconfirmed=ready.unconfirmed)

    house = _house_from_store(stored_inputs)

    try:
        # Where each supplied value came from, so an OCR or open-data value is
        # tagged "document"/"retrieved" rather than reported as user input (E3).
        supplied = origins(stored_inputs)
    except InvalidInputSources as exc:
        raise _incomplete(
            invalid=[
                InvalidInput(key=key, message=f"source {tag!r} is not a supplied-value tag")
                for key, tag in exc.items
            ]
        ) from exc

    try:
        resolved = resolve(house, defaults, supplied)
    except ResolveError as exc:
        # Fields with neither a user value nor a default: defaults.yaml holds a
        # null for them (an undecided value), so the user has to supply one.
        raise _incomplete(missing=exc.missing) from exc
    except LocationError as exc:
        # Outside the supported radius of the only weather station we have.
        raise _incomplete(invalid=[InvalidInput(key="location", message=str(exc))]) from exc

    results = run_engine(resolved, weather)

    # The stored results are the response payload itself, so GET /runs/{id},
    # the summary export (E8) and compare (E5) all serve exactly the figures
    # this run returned, with no second pass through the shaping code.
    payload = {
        "status_label": results.balance.all_energy.status,
        "basis": build_basis(results, resolved).model_dump(by_alias=True, mode="json"),
        "outputs": build_outputs(results, resolved).model_dump(by_alias=True, mode="json"),
    }
    if validation_case is not None:
        # E9: stored with the run, so reading the run back gives the checks too.
        payload["validation"] = validation_data.report(validation_case, resolved, results)

    run_id = repo.save_run(
        option_id,
        # Output 7.1: the resolved values with their flags, sources, references
        # and review status. Stored as a snapshot because inputs can be edited
        # afterwards and E3 must report what this run used (Phase 3 6.3).
        resolved=assumptions_data.snapshot(resolved, defaults, source_refs(stored_inputs)),
        results=payload,
        engine_version=provenance.engine_version(),
        defaults_hash=provenance.defaults_hash(settings().defaults_path),
        parent_run_id=parent_run_id,
    )

    # Read back rather than assembling the response from local values: it is
    # the created_at the repository assigned, and it fails here instead of in
    # the front end if a write did not land.
    stored = repo.get_run(run_id)
    if stored is None:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"run {run_id} was not stored")
    return _response(stored)


@router.post(
    "/options/{option_id}/runs",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
    responses=INCOMPLETE,
    summary="Run an assessment (E1)",
)
def create_run(
    option_id: str,
    parent_run_id: str | None = None,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    weather=Depends(deps.weather),
    defaults: dict = Depends(deps.defaults),
) -> RunResponse:
    """Resolve the option's inputs, run the engine once, store the run, return it.

    parent_run_id is accepted but not interpreted here: E5 is what sets it, and
    storing it from the start means re-run and compare need no schema change.
    """
    stored_inputs = repo.get_inputs(option_id)
    if stored_inputs is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no inputs for option {option_id}")
    return _execute_run(repo, option_id, stored_inputs, defaults, weather, parent_run_id)


@router.get(
    "/runs/{run_id}",
    response_model=RunResponse,
    summary="Read a stored run",
)
def get_run(
    run_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> RunResponse:
    """A run is written once and never updated, so this always returns the
    figures as they were computed."""
    stored = repo.get_run(run_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")
    return _response(stored)


@router.post(
    "/validation-cases",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
    responses=INCOMPLETE,
    summary="Run a published validation case (E9)",
)
def create_validation_case(
    body: ValidationCase | None = None,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    weather=Depends(deps.weather),
    defaults: dict = Depends(deps.defaults),
) -> RunResponse:
    """Run a house with published figures and store the comparison with the run.

    The case is a normal project, option and run: the same gate, resolver and
    engine as any other, so the figures being validated are the figures the
    tool actually produces, and the run can be inspected with /assumptions
    (which is where the slab placeholder shows up).
    """
    case_id = (body.case if body is not None else None) or validation_data.DEFAULT_CASE
    case = validation_data.CASES.get(case_id)
    if case is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"no validation case {case_id!r}; available: {sorted(validation_data.CASES)}",
        )

    project_id = repo.create_project(f"Validation: {case.title}")
    stored_inputs = flatten(validation_data.case_inputs(case_id))
    repo.save_inputs(project_id, stored_inputs)
    return _execute_run(
        repo, project_id, stored_inputs, defaults, weather,
        parent_run_id=None, validation_case=case,
    )


@router.post(
    "/runs/{run_id}/report",
    response_class=HTMLResponse,
    summary="Download a printable summary of a run (E8)",
    responses={200: {"content": {"text/html": {}}, "description": "A self-contained HTML summary"}},
)
def create_report(
    run_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    weather=Depends(deps.weather),
    defaults: dict = Depends(deps.defaults),
    rules: tuple = Depends(deps.rules),
    rules_meta: dict = Depends(deps.rules_meta),
    limits: dict = Depends(deps.limits),
) -> HTMLResponse:
    """One self-contained file, sent as a download (UC-12, Q7: HTML to print).

    Every figure comes from the run's stored payload. The only calculation is
    Output 6.1, the recommendations, because those are not stored with a run -
    which costs one engine call per triggered rule, the same as E6.
    """
    stored = repo.get_run(run_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")

    recommendations = {
        **recommendations_data.evaluate(stored, rules, defaults, weather),
        **rules_meta,
    }
    html = report_data.build(stored, recommendations, limits)
    return HTMLResponse(
        content=html,
        headers={
            # A download, not a page to render in place: the front end offers it
            # as a file, and the name carries the run it came from.
            "Content-Disposition": f'attachment; filename="{report_data.filename(stored)}"',
        },
    )


@router.get(
    "/runs/{run_id}/recommendations",
    response_model=RecommendationsResponse,
    summary="Ranked upgrades for a run (E6)",
)
def get_recommendations(
    run_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    weather=Depends(deps.weather),
    defaults: dict = Depends(deps.defaults),
    rules: tuple = Depends(deps.rules),
    rules_meta: dict = Depends(deps.rules_meta),
) -> RecommendationsResponse:
    """Every rule that applies to this run, with its effect, ranked (UC-07).

    Each triggered rule is one engine run, against the inputs recovered from
    this run's own snapshot. The weather frame is the one loaded at start-up,
    so no rule re-reads it.
    """
    stored = repo.get_run(run_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")

    body = recommendations_data.evaluate(stored, rules, defaults, weather)
    return RecommendationsResponse.model_validate({**body, **rules_meta})


@router.post(
    "/recommendations/{run_id}/apply",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
    responses=INCOMPLETE,
    summary="Accept a recommendation and run again (E6)",
)
def apply_recommendation(
    run_id: str,
    body: ApplyRecommendation,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    weather=Depends(deps.weather),
    defaults: dict = Depends(deps.defaults),
    rules: tuple = Depends(deps.rules),
) -> RunResponse:
    """Run the house again with one recommendation applied, parented to this run.

    The option's own inputs are left alone: accepting a recommendation produces
    a run to look at and compare (E5), not a silent edit to what the user
    entered. Keeping it is then a normal input change.
    """
    baseline = repo.get_run(run_id)
    if baseline is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")

    rule = next((r for r in rules if r.id == body.rule_id), None)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no recommendation {body.rule_id}")

    flat = recommendations_data.inputs_from_snapshot(baseline["resolved"])
    variant = recommendations_data.with_change(flat, rule)
    return _execute_run(
        repo, baseline["project_id"], variant, defaults, weather, parent_run_id=run_id
    )


@router.get(
    "/runs/{run_id}/compare",
    response_model=CompareResponse,
    responses=INCOMPLETE,
    summary="Compare a run with an earlier one (E5)",
)
def compare_runs(
    run_id: str,
    baseline_run_id: str | None = None,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
) -> CompareResponse:
    """Changed inputs and better/worse deltas against an earlier run (UC-09).

    The baseline defaults to the run's own parent, which is the re-run case: run,
    change an input, run again, compare. Pass baseline_run_id to pin a different
    run instead, as the Compare page's "set as baseline" button does.

    Both runs are read from storage, so the earlier run is untouched and the
    comparison keeps working after the inputs have moved on.
    """
    current = repo.get_run(run_id)
    if current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")

    baseline_id = baseline_run_id or current["parent_run_id"]
    if baseline_id is None:
        raise _incomplete(invalid=[InvalidInput(
            key="baseline_run_id",
            message="this run has no parent run; give a baseline to compare against",
        )])
    if baseline_id == run_id:
        raise _incomplete(invalid=[InvalidInput(
            key="baseline_run_id", message="a run cannot be compared with itself",
        )])

    baseline = repo.get_run(baseline_id)
    if baseline is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {baseline_id}")

    return CompareResponse.model_validate(compare_data.build(current, baseline))


@router.get(
    "/runs/{run_id}/assumptions",
    response_model=AssumptionsResponse,
    summary="Every value a run used, and the stated limits (E3)",
)
def get_assumptions(
    run_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    limits: dict = Depends(deps.limits),
) -> AssumptionsResponse:
    """Output 7.1 from the run's own snapshot, plus Outputs 7.2 and 7.3.

    The values are read from the snapshot, never re-resolved: the inputs may
    have been edited since, and defaults.yaml may have moved on, but this run's
    figures came from the values recorded here.
    """
    stored = repo.get_run(run_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no run {run_id}")

    rows = stored["resolved"]
    return AssumptionsResponse.model_validate({
        "run_id": stored["run_id"],
        "project_id": stored["project_id"],
        "created_at": stored["created_at"],
        "engine_version": stored["engine_version"],
        "defaults_hash": stored["defaults_hash"],
        "values": rows,
        "counts": assumptions_data.counts(rows),
        # Limits are properties of the method, not of one run, so they come
        # from config/limits.yaml as it is now. What is specific to this run is
        # in `counts` and in each row's own review status.
        "limits": limits["limits"],
        "disclaimer": limits["disclaimer"],
    })
