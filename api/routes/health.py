"""Health checks for the platform: is the process up, and is it ready to serve runs.

Two endpoints because Azure Container Apps asks two different questions:
- liveness (/health): answers as soon as the process accepts requests. It
  touches nothing else, so a slow dependency never gets a healthy container killed.
- readiness (/health/ready): 200 only after the lifespan has loaded the weather
  and config, so no request is routed to a replica that would fail on app.state.
"""
from fastapi import APIRouter, Request, Response, status

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/health/ready", responses={503: {"description": "Still loading weather and config"}})
def ready(request: Request, response: Response) -> dict:
    if getattr(request.app.state, "ready", False):
        return {"status": "ready"}
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "starting"}
