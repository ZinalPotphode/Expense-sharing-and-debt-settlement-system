"""Expense creation and atomic reversals, with strategy selection and replay."""

import logging
from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.enums import ExpenseStatus, IdempotencyOperation
from app.domain.errors import BusinessRuleError, ConflictError, InvariantError
from app.domain.money import to_units
from app.domain.splits import Split, SplitStrategyFactory
from app.models import ExpenseSplit
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.idempotency import IdempotencyRepository, request_hash, validate_key
from app.repositories.ledger import LedgerRepository
from app.services.dtos import ExpenseCommand, ExpenseData, WriteResult, expense_data, response_body
from app.services.transactions import TransactionRunner

logger = logging.getLogger(__name__)


def _percentage_text(value: Decimal) -> str:
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _postings(payer_id: UUID, total_units: int, splits: tuple[Split, ...]) -> dict[UUID, int]:
    deltas = {payer_id: total_units}
    for split in splits:
        deltas[split.user_id] = deltas.get(split.user_id, 0) - split.amount_units
    return deltas


class ExpenseService:
    def __init__(
        self, transactions: TransactionRunner, strategies: SplitStrategyFactory | None = None
    ) -> None:
        self.transactions = transactions
        self.strategies = strategies if strategies is not None else SplitStrategyFactory()

    def create(
        self, group_id: UUID, command: ExpenseCommand, idempotency_key: str | None = None
    ) -> WriteResult:
        validate_key(idempotency_key)
        try:
            total = to_units(command.amount)
            splits = self.strategies.create(command.split_type).split(total, command.participants)
        except ValueError as error:
            raise BusinessRuleError(str(error)) from error
        description = command.description.strip()
        if len(description) > 500:
            raise BusinessRuleError("Expense description exceeds 500 characters.")
        fingerprint = request_hash(
            {
                "group_id": str(group_id),
                "payer_id": str(command.payer_id),
                "total_units": total,
                "currency": command.currency,
                "description": description,
                "split_type": command.split_type,
                "participants": [
                    {
                        "user_id": str(participant.user_id),
                        "amount_units": to_units(participant.amount, allow_zero=True)
                        if participant.amount is not None
                        else None,
                        "percentage": _percentage_text(participant.percentage)
                        if participant.percentage is not None
                        else None,
                    }
                    for participant in sorted(
                        command.participants, key=lambda participant: participant.user_id
                    )
                ],
            }
        )

        def create_expense(session: Session) -> tuple[WriteResult, bool]:
            groups = GroupRepository(session)
            group = groups.get(group_id)
            idempotency = IdempotencyRepository(session)
            operation = IdempotencyOperation.EXPENSE_CREATE
            replay = idempotency.replay(group_id, operation, idempotency_key, fingerprint)
            if replay is not None:
                return WriteResult(*replay), True
            if command.currency != group.currency:
                raise BusinessRuleError("Expense currency must match the group currency.")
            groups.require_active_member(group_id, command.payer_id)
            for split in splits:
                groups.require_active_member(group_id, split.user_id)
            groups.advance_version(group_id, group.version)
            ledger = LedgerRepository(session)
            expense = ledger.create_expense(
                group_id, command.payer_id, total, command.split_type, description, splits
            )
            BalanceRepository(session).apply_deltas(
                group_id, _postings(command.payer_id, total, splits)
            )
            body = response_body(
                expense_data(expense, ledger.expense_splits(expense.id), group.currency)
            )
            idempotency.store(group_id, operation, idempotency_key, fingerprint, 201, body)
            return WriteResult(201, body), False

        result, replayed = self.transactions.run(create_expense)
        logger.info(
            "Expense %s",
            "replayed" if replayed else "created",
            extra={"group_id": str(group_id), "expense_id": str(result.body["id"])},
        )
        return result

    def list(self, group_id: UUID, limit: int = 50, offset: int = 0) -> tuple[ExpenseData, ...]:
        def read(session: Session) -> tuple[ExpenseData, ...]:
            group = GroupRepository(session).get(group_id)
            ledger = LedgerRepository(session)
            splits_by_expense: dict[UUID, list[ExpenseSplit]] = defaultdict(list)
            for split in ledger.splits(group_id):
                splits_by_expense[split.expense_id].append(split)
            return tuple(
                expense_data(expense, splits_by_expense[expense.id], group.currency)
                for expense in ledger.expenses(group_id, limit, offset)
            )

        return self.transactions.run(read)

    def void(self, group_id: UUID, expense_id: UUID) -> ExpenseData:
        def void_expense(session: Session) -> ExpenseData:
            groups = GroupRepository(session)
            group = groups.get(group_id)
            ledger = LedgerRepository(session)
            expense = ledger.expense(group_id, expense_id)
            if expense.status is not ExpenseStatus.ACTIVE:
                raise ConflictError("Expense is already void.")
            rows = ledger.expense_splits(expense_id)
            splits = tuple(Split(row.user_id, row.amount_units) for row in rows)
            if not splits or sum(split.amount_units for split in splits) != expense.total_units:
                raise InvariantError("Stored splits do not match the expense total.")
            groups.advance_version(group_id, group.version)
            deltas = _postings(expense.payer_id, expense.total_units, splits)
            ledger.void(expense)
            BalanceRepository(session).apply_deltas(
                group_id, {user_id: -delta for user_id, delta in deltas.items()}
            )
            return expense_data(expense, rows, group.currency)

        result = self.transactions.run(void_expense)
        logger.info(
            "Expense voided",
            extra={"group_id": str(group_id), "expense_id": str(result.id)},
        )
        return result
