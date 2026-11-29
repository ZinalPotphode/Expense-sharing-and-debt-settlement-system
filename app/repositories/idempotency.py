"""Persist request fingerprints and original successful response snapshots."""

import json
from copy import deepcopy
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import IdempotencyOperation
from app.domain.errors import BusinessRuleError, ConflictError
from app.models import IdempotencyRecord


def validate_key(key: str | None) -> None:
    if key is not None and (not 1 <= len(key) <= 255 or not key.strip()):
        raise BusinessRuleError("Idempotency key must contain 1 to 255 characters.")


def request_hash(payload: dict[str, object]) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(serialized.encode("utf-8")).hexdigest()


class IdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def replay(
        self, group_id: UUID, operation: IdempotencyOperation, key: str | None, fingerprint: str
    ) -> tuple[int, dict[str, object]] | None:
        if key is None:
            return None
        record = self.session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.group_id == group_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.key == key,
            )
        )
        if record is None:
            return None
        if record.request_hash != fingerprint:
            raise ConflictError("Idempotency key was already used with a different request.")
        return record.response_status, deepcopy(record.response_body)

    def store(
        self,
        group_id: UUID,
        operation: IdempotencyOperation,
        key: str | None,
        fingerprint: str,
        status_code: int,
        body: dict[str, object],
    ) -> None:
        if key is not None:
            self.session.add(
                IdempotencyRecord(
                    group_id=group_id,
                    operation=operation,
                    key=key,
                    request_hash=fingerprint,
                    response_status=status_code,
                    response_body=deepcopy(body),
                )
            )
            self.session.flush()
