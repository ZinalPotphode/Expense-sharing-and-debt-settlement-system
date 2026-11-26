"""Translate application failures and validation issues into JSON responses."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.domain.errors import AppError, BusinessRuleError, ConflictError, NotFoundError

logger = logging.getLogger(__name__)


async def application_error(request: Request, error: Exception) -> JSONResponse:
    if isinstance(error, NotFoundError):
        return JSONResponse(status_code=404, content={"detail": str(error)})
    if isinstance(error, BusinessRuleError):
        return JSONResponse(status_code=400, content={"detail": str(error)})
    if isinstance(error, ConflictError):
        return JSONResponse(status_code=409, content={"detail": str(error)})
    logger.error("Accounting invariant failure on %s", request.url.path, exc_info=error)
    return JSONResponse(status_code=500, content={"detail": "Internal accounting error."})


async def request_validation_error(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    issues = [
        {"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]}
        for issue in error.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": issues})


async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    logger.error("Unhandled request failure on %s", request.url.path, exc_info=error)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, application_error)
    app.add_exception_handler(RequestValidationError, request_validation_error)
    app.add_exception_handler(Exception, unexpected_error)
