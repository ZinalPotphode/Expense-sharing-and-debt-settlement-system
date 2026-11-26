"""FastAPI composition root, with database initialization deferred until startup."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from app.api.errors import register_error_handlers
from app.api.routers import balances, expenses, groups, settlements, users
from app.api.schemas import ErrorResponse, ValidationErrorResponse
from app.database import engine, init_db


def create_app(db_engine: Engine = engine) -> FastAPI:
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
    register_error_handlers(application)
    for router in (
        users.router,
        groups.router,
        expenses.router,
        balances.router,
        settlements.router,
    ):
        application.include_router(router)
    return application


app = create_app()
