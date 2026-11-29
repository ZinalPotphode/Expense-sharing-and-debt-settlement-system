"""FastAPI composition root, with database initialization deferred until startup."""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from app.api.errors import register_error_handlers
from app.api.routers import balances, expenses, groups, health, settlements, users
from app.api.schemas import ErrorResponse, ValidationErrorResponse
from app.database import engine, init_db
from app.domain.ids import new_uuid
from app.logging_config import configure_logging, request_id_var

logger = logging.getLogger(__name__)


def create_app(db_engine: Engine = engine) -> FastAPI:
    configure_logging()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        init_db(db_engine)
        try:
            yield
        finally:
            db_engine.dispose()

    application = FastAPI(
        title="Expense Sharing and Debt Settlement",
        version="0.1.0",
        description="Shared expenses, exact integer balances, and deterministic settlement plans.",
        lifespan=lifespan,
        responses={
            400: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            409: {"model": ErrorResponse},
            422: {"model": ValidationErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    application.state.session_factory = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False
    )
    origins = [
        origin.strip()
        for origin in os.environ.get(
            "CORS_ALLOW_ORIGINS",
            "http://127.0.0.1:8501,http://localhost:8501",
        ).split(",")
        if origin.strip()
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    @application.middleware("http")
    async def request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("X-Request-ID", "").strip()
        if not 1 <= len(request_id) <= 128 or any(
            not 0x20 <= ord(character) <= 0x7E for character in request_id
        ):
            request_id = str(new_uuid())
        token = request_id_var.set(request_id)
        started = perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            logger.info(
                "HTTP request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": response.status_code,
                    "duration_ms": round((perf_counter() - started) * 1000, 3),
                },
            )
            return response
        finally:
            request_id_var.reset(token)

    register_error_handlers(application)
    for router in (
        users.router,
        groups.router,
        health.router,
        expenses.router,
        balances.router,
        settlements.router,
    ):
        application.include_router(router)
    return application


app = create_app()
