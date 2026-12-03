"""Property endpoints (D4): find a house by address or map click, and attach it to a project.

The front end's flow: search addresses as the user types (or let them click the
map), show the lookup (outline on the map, measurements, flags), then save it
to the project with PUT. The server repeats the lookup on save rather than
trusting values sent back, so a saved property always matches the open data.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from api import deps
from api.errors import CodedError, ErrorBody
from api.properties import LookupNotFound, OpenData, OpenDataUnavailable, is_blocking
from api.property_inputs import fill
from api.property_schemas import PropertyInputsOut, PropertyLookup, PropertySelector, SavedProperty, SearchOut
from api.routes.projects import inputs_out

router = APIRouter(prefix="/v1", tags=["properties"])

UNAVAILABLE = {503: {"model": ErrorBody, "description": "No open data: database not configured, "
                                                        "unreachable, or never loaded (open_data_unavailable)"}}
NOT_FOUND = {404: {"model": ErrorBody, "description": "Unknown address, building or project, "
                                                      "or nothing near the clicked point"}}
NOT_SUPPORTED = {422: {"model": ErrorBody, "description": "Invalid selector, or a blocking flag "
                                                          "(property_not_supported: outside the weather range)"}}


def _lookup(od: OpenData, selector: PropertySelector, defaults: dict) -> dict:
    try:
        return od.lookup(location_defaults=defaults["location"], **selector.model_dump())
    except OpenDataUnavailable as err:
        raise CodedError(status.HTTP_503_SERVICE_UNAVAILABLE, "open_data_unavailable", str(err)) from err
    except LookupNotFound as err:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(err)) from err


@router.get("/properties/search", response_model=SearchOut, responses=UNAVAILABLE,
            summary="Search City of Calgary addresses (as the user types)")
def search(
    q: str = Query(min_length=3, max_length=200, description="Part of an address, e.g. '103 huntford'"),
    limit: int = Query(10, ge=1, le=25),
    od: OpenData = Depends(deps.open_data),
) -> SearchOut:
    """Prefix matches first ("103 HUNT" -> "103 HUNTFORD CL NE"), then close spellings."""
    try:
        results = od.search(q, limit)
    except OpenDataUnavailable as err:
        raise CodedError(status.HTTP_503_SERVICE_UNAVAILABLE, "open_data_unavailable", str(err)) from err
    return SearchOut(query=q, results=results)


@router.get("/properties/lookup", response_model=PropertyLookup,
            responses={**NOT_FOUND, **NOT_SUPPORTED, **UNAVAILABLE},
            summary="Look up a property by address id or map click: outline, measurements, flags")
def lookup(
    address_id: int | None = Query(None, description="From /v1/properties/search"),
    latitude: float | None = Query(None, ge=-90, le=90, description="Map click"),
    longitude: float | None = Query(None, ge=-180, le=180, description="Map click"),
    building_id: int | None = Query(None, description="Use this outline instead of the one found"),
    od: OpenData = Depends(deps.open_data),
    defaults: dict = Depends(deps.defaults),
) -> PropertyLookup:
    """Give address_id, or latitude and longitude. Nothing is saved.

    A blocking flag (outside the weather range) still comes back as 200 here so
    the map can show why; saving it with PUT is what refuses.
    """
    try:
        selector = PropertySelector(address_id=address_id, latitude=latitude, longitude=longitude,
                                    building_id=building_id)
    except ValidationError as err:
        raise RequestValidationError(err.errors(include_url=False)) from err
    return PropertyLookup(**_lookup(od, selector, defaults))


@router.put("/projects/{project_id}/property", response_model=SavedProperty,
            responses={**NOT_FOUND, **NOT_SUPPORTED, **UNAVAILABLE},
            summary="Attach a property to a project (replaces any earlier one)")
def save_property(
    project_id: str,
    selector: PropertySelector,
    repo: deps.Repository = Depends(deps.repository),
    od: OpenData = Depends(deps.open_data),
    defaults: dict = Depends(deps.defaults),
) -> SavedProperty:
    if repo.get_project(project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no project {project_id}")
    found = _lookup(od, selector, defaults)
    if is_blocking(found):
        blocking = [f for f in found["flags"] if f["severity"] == "blocking"]
        raise CodedError(status.HTTP_422_UNPROCESSABLE_CONTENT, "property_not_supported",
                         blocking[0]["message"], detail=blocking)
    try:
        repo.save_property(project_id, found)
    except deps.UnknownProject as err:   # deleted between the check and the save
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no project {project_id}") from err
    return SavedProperty(**repo.get_property(project_id))


@router.get("/projects/{project_id}/property", response_model=SavedProperty, responses=NOT_FOUND,
            summary="The property saved for a project")
def get_property(project_id: str, repo: deps.Repository = Depends(deps.repository)) -> SavedProperty:
    saved = repo.get_property(project_id)
    if saved is None:
        detail = (f"no project {project_id}" if repo.get_project(project_id) is None
                  else f"project {project_id} has no property yet")
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail)
    return SavedProperty(**saved)


NO_PROPERTY = {409: {"model": ErrorBody, "description": "The option's project has no saved property yet (no_property)"}}


@router.post("/options/{option_id}/inputs/from-property", response_model=PropertyInputsOut,
             responses={**NOT_FOUND, **NO_PROPERTY},
             summary="Fill an option's inputs from its project's property (never overwrites typed values)")
def fill_inputs_from_property(
    option_id: str,
    repo: deps.Repository = Depends(deps.repository),
    defaults: dict = Depends(deps.defaults),
) -> PropertyInputsOut:
    """Location, orientation and aspect ratio from the lookup, plus storeys (from the
    height) and floor area (footprint less eaves, times storeys plus basement) as
    estimates. All are written as source "retrieved"; a value the user typed or a
    document gave is kept and listed in `kept`. Safe to call again after the
    property is re-picked: older retrieved values are replaced.
    """
    option = repo.get_option(option_id)
    if option is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no option {option_id}")
    saved = repo.get_property(option["project_id"])
    if saved is None:
        raise CodedError(status.HTTP_409_CONFLICT, "no_property",
                         "This project has no property yet: save one with PUT /v1/projects/{project_id}/property.")
    filled = fill(saved["lookup"], repo.get_inputs(option_id), defaults, deps.opendata_config().estimates)
    repo.save_inputs(option_id, filled.rows)
    return PropertyInputsOut(inputs=inputs_out(repo, option, defaults), applied=filled.applied,
                             kept=filled.kept, flags=filled.flags)
