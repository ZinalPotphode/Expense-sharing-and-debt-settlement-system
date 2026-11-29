"""One ACID transaction per attempt, with fresh sessions for bounded retries."""

import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.database import SessionLocal
from app.domain.errors import ConflictError, InvariantError, VersionConflict

T = TypeVar("T")
MAX_RETRIES = 3
logger = logging.getLogger(__name__)


def _is_contention(error: OperationalError) -> bool:
    return _sqlstate(error) in ("40001", "40P01", "55P03")


def _sqlstate(error: IntegrityError | OperationalError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


def _constraint_name(error: IntegrityError) -> str | None:
    return getattr(getattr(error.orig, "diag", None), "constraint_name", None)


def _is_idempotency_collision(error: IntegrityError) -> bool:
    return _sqlstate(error) == "23505" and _constraint_name(error) == "uq_idempotency_scope_key"


class TransactionRunner:
    def __init__(
        self,
        sessions: sessionmaker[Session] = SessionLocal,
        base_backoff_seconds: float = 0.02,
    ) -> None:
        self.sessions = sessions
        self.base_backoff_seconds = base_backoff_seconds

    def _retry(self, attempt: int, reason: str) -> None:
        delay = 0.0
        if self.base_backoff_seconds > 0:
            delay = self.base_backoff_seconds * (2**attempt) + random.uniform(
                0, self.base_backoff_seconds
            )
        logger.info(
            "Retrying transaction",
            extra={"retry_attempt": attempt + 1, "reason": reason, "delay_seconds": delay},
        )
        if delay > 0:
            time.sleep(delay)

    def run(self, operation: Callable[[Session], T]) -> T:
        """Retry the whole operation after rollback, at most three times after the first attempt."""
        for attempt in range(MAX_RETRIES + 1):
            try:
                with self.sessions() as session, session.begin():
                    result = operation(session)
                return result
            except VersionConflict as error:
                if attempt == MAX_RETRIES:
                    logger.warning(
                        "Transaction retries exhausted",
                        extra={"reason": "version_conflict", "attempts": attempt + 1},
                    )
                    raise ConflictError("Concurrent group update; retry the request.") from error
                self._retry(attempt, "version_conflict")
            except OperationalError as error:
                if not _is_contention(error):
                    raise
                if attempt == MAX_RETRIES:
                    logger.warning(
                        "Transaction retries exhausted",
                        extra={"reason": "database_contention", "attempts": attempt + 1},
                    )
                    raise ConflictError("Database is busy; retry the request.") from error
                self._retry(attempt, "database_contention")
            except IntegrityError as error:
                if _is_idempotency_collision(error):
                    if attempt == MAX_RETRIES:
                        logger.warning(
                            "Transaction retries exhausted",
                            extra={"reason": "idempotency_collision", "attempts": attempt + 1},
                        )
                        raise ConflictError(
                            "Concurrent idempotent request; retry the request."
                        ) from error
                    self._retry(attempt, "idempotency_collision")
                elif _sqlstate(error) == "23505":
                    raise ConflictError(
                        "A record with these unique values already exists."
                    ) from error
                else:
                    raise InvariantError(
                        "Database rejected an accounting or reference invariant."
                    ) from error
        raise RuntimeError("Transaction retry loop ended without a result.")
