"""One ACID transaction per attempt, with fresh sessions for bounded retries."""

import sqlite3
from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.database import SessionLocal
from app.domain.errors import ConflictError, InvariantError, VersionConflict

T = TypeVar("T")
MAX_RETRIES = 3


def _is_contention(error: OperationalError) -> bool:
    original = error.orig
    return isinstance(original, sqlite3.Error) and original.sqlite_errorcode & 255 in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    )


def _is_idempotency_collision(error: IntegrityError) -> bool:
    return (
        isinstance(error.orig, sqlite3.Error)
        and error.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
        and "idempotency_records.group_id, idempotency_records.operation, idempotency_records.key"
        in str(error.orig)
    )


class TransactionRunner:
    def __init__(self, sessions: sessionmaker[Session] = SessionLocal) -> None:
        self.sessions = sessions

    def run(self, operation: Callable[[Session], T]) -> T:
        """Retry the whole operation after rollback, at most three times after the first attempt."""
        for attempt in range(MAX_RETRIES + 1):
            try:
                with self.sessions() as session, session.begin():
                    result = operation(session)
                return result
            except VersionConflict as error:
                if attempt == MAX_RETRIES:
                    raise ConflictError("Concurrent group update; retry the request.") from error
            except OperationalError as error:
                if not _is_contention(error):
                    raise
                if attempt == MAX_RETRIES:
                    raise ConflictError("Database is busy; retry the request.") from error
            except IntegrityError as error:
                if _is_idempotency_collision(error):
                    if attempt == MAX_RETRIES:
                        raise ConflictError(
                            "Concurrent idempotent request; retry the request."
                        ) from error
                elif (
                    isinstance(error.orig, sqlite3.Error)
                    and error.orig.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE
                ):
                    raise ConflictError(
                        "A record with these unique values already exists."
                    ) from error
                else:
                    raise InvariantError(
                        "Database rejected an accounting or reference invariant."
                    ) from error
        raise RuntimeError("Transaction retry loop ended without a result.")
