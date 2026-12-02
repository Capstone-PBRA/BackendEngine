"""One error format for every endpoint (T02).

Every error response has the same body:

    {"code": "not_found", "message": "no run 1a2b", "detail": ...}

  - code: stable, machine-readable; the front end switches on this.
  - message: one sentence a person can read; safe to show.
  - detail: whatever FastAPI or the route already put there, unchanged:
    a string, the IncompleteInputs lists (missing / unconfirmed / invalid),
    or the list of request validation errors. Existing clients and tests
    that read `detail` keep working.

A 500 never includes the exception or a traceback.
"""
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.schemas import IncompleteInputs

CODES = {
    400: "bad_request",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "unprocessable",
    500: "internal_error",
    503: "unavailable",
}


class CodedError(StarletteHTTPException):
    """An HTTP error with its own code, for when the status alone is too vague
    (503 "open_data_unavailable" rather than "unavailable")."""

    def __init__(self, status_code: int, code: str, message: str, detail: Any = None) -> None:
        super().__init__(status_code, message)
        self.code = code
        self.extra = detail


class ErrorBody(BaseModel):
    """The body of every error response."""

    code: str
    message: str
    detail: Any = None


class IncompleteError(ErrorBody):
    """422 from a run that can't be attempted yet: code "incomplete_inputs"."""

    detail: IncompleteInputs


def _body(code: str, message: str, detail: Any = None) -> dict:
    return ErrorBody(code=code, message=message, detail=jsonable_encoder(detail)).model_dump()


def _is_incomplete(detail: Any) -> bool:
    return isinstance(detail, dict) and {"missing", "unconfirmed", "invalid"} <= detail.keys()


async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(exc, CodedError):
        body = _body(exc.code, exc.detail, exc.extra if exc.extra is not None else exc.detail)
    elif exc.status_code == 422 and _is_incomplete(detail):
        n = sum(len(detail[k]) for k in ("missing", "unconfirmed", "invalid"))
        body = _body("incomplete_inputs",
                     f"The option can't be run yet: {n} input(s) need attention.", detail)
    else:
        code = CODES.get(exc.status_code, f"http_{exc.status_code}")
        message = detail if isinstance(detail, str) else code.replace("_", " ").capitalize()
        body = _body(code, message, detail)
    return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # detail keeps FastAPI's own list of problems (loc, msg, type) for each field.
    return JSONResponse(
        _body("request_invalid", "The request's body or parameters are invalid.", exc.errors()),
        status_code=422,
    )


async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        _body("internal_error", "Something went wrong on the server. Try again, or report it."),
        status_code=500,
    )


def install(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(Exception, unexpected_error)


# For route `responses=`: documents the error body in the OpenAPI contract.
ERRORS = {
    404: {"model": ErrorBody, "description": "Not found"},
    422: {"model": ErrorBody, "description": "Invalid request, or the option can't be run yet"},
    500: {"model": ErrorBody, "description": "Unexpected server error"},
}
