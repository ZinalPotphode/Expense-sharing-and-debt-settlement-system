"""Record real payments atomically and replay successful idempotent requests."""

import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.enums import IdempotencyOperation
from app.domain.errors import BusinessRuleError
from app.domain.money import to_units
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.idempotency import IdempotencyRepository, request_hash, validate_key
from app.repositories.ledger import LedgerRepository
from app.services.dtos import (
    SettlementCommand,
    SettlementData,
    WriteResult,
    response_body,
    settlement_data,
)
from app.services.transactions import TransactionRunner

logger = logging.getLogger(__name__)


class SettlementService:
    def __init__(self, transactions: TransactionRunner) -> None:
        self.transactions = transactions

    def create(
        self, group_id: UUID, command: SettlementCommand, idempotency_key: str | None = None
    ) -> WriteResult:
        validate_key(idempotency_key)
        try:
            amount = to_units(command.amount)
        except ValueError as error:
            raise BusinessRuleError(str(error)) from error
        if command.from_user_id == command.to_user_id:
            raise BusinessRuleError("Settlement sender and recipient must differ.")
        fingerprint = request_hash(
            {
                "group_id": str(group_id),
                "from_user_id": str(command.from_user_id),
                "to_user_id": str(command.to_user_id),
                "amount_units": amount,
                "currency": command.currency,
            }
        )

        def create_settlement(session: Session) -> tuple[WriteResult, bool]:
            groups = GroupRepository(session)
            group = groups.get(group_id)
            idempotency = IdempotencyRepository(session)
            operation = IdempotencyOperation.SETTLEMENT_CREATE
            replay = idempotency.replay(group_id, operation, idempotency_key, fingerprint)
            if replay is not None:
                return WriteResult(*replay), True
            if command.currency != group.currency:
                raise BusinessRuleError("Settlement currency must match the group currency.")
            groups.require_active_member(group_id, command.from_user_id)
            groups.require_active_member(group_id, command.to_user_id)
            groups.advance_version(group_id, group.version)
            settlement = LedgerRepository(session).create_settlement(
                group_id, command.from_user_id, command.to_user_id, amount
            )
            BalanceRepository(session).apply_deltas(
                group_id, {command.from_user_id: amount, command.to_user_id: -amount}
            )
            body = response_body(settlement_data(settlement, group.currency))
            idempotency.store(group_id, operation, idempotency_key, fingerprint, 201, body)
            return WriteResult(201, body), False

        result, replayed = self.transactions.run(create_settlement)
        logger.info(
            "Settlement %s",
            "replayed" if replayed else "created",
            extra={"group_id": str(group_id), "settlement_id": str(result.body["id"])},
        )
        return result

    def list(self, group_id: UUID, limit: int = 50, offset: int = 0) -> tuple[SettlementData, ...]:
        def read(session: Session) -> tuple[SettlementData, ...]:
            group = GroupRepository(session).get(group_id)
            return tuple(
                settlement_data(row, group.currency)
                for row in LedgerRepository(session).settlements(group_id, limit, offset)
            )

        return self.transactions.run(read)
