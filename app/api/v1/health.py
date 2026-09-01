"""Health and readiness endpoints."""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db.session import SessionLocal

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Liveness probe",
    description=(
        "Returns quickly if the process is up. Does not check Postgres.\n\n"
        '**Sample response:** `{"status":"ok"}`'
    ),
    responses={200: {"content": {"application/json": {"example": {"status": "ok"}}}}},
)
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/health/ready",
    summary="Readiness probe",
    description=(
        "Runs `SELECT 1` against Postgres. Use for k8s readiness.\n\n"
        '**Sample ready:** `{"status":"ready"}`\n\n'
        '**Sample not ready (503):** `{"status":"not_ready"}`'
    ),
    responses={
        200: {"content": {"application/json": {"example": {"status": "ready"}}}},
        503: {"content": {"application/json": {"example": {"status": "not_ready"}}}},
    },
)
def readiness() -> JSONResponse:
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return JSONResponse({"status": "ready"})
    except Exception:
        return JSONResponse(
            {"status": "not_ready"},
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
