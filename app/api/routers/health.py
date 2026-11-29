"""Database readiness check."""

from typing import cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=dict[str, str],
    responses={503: {"description": "Database unavailable"}},
)
def health(request: Request) -> JSONResponse:
    sessions = cast(sessionmaker[Session], request.app.state.session_factory)
    try:
        with sessions() as session:
            session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable"},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "database": "ok"})
