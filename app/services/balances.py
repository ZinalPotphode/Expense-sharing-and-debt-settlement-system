"""Materialized balance reads, debt planning, and independent ledger reconciliation."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.debts import Transfer, simplify_balances
from app.domain.enums import ExpenseStatus
from app.domain.errors import InvariantError
from app.domain.money import format_units
from app.models import ExpenseSplit
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.ledger import LedgerRepository
from app.repositories.users import UserRepository
from app.services.dtos import MemberBalanceData
from app.services.transactions import TransactionRunner


class BalanceService:
    def __init__(self, transactions: TransactionRunner) -> None:
        self.transactions = transactions

    def group_balances(self, group_id: UUID) -> tuple[MemberBalanceData, ...]:
        def read(session: Session) -> tuple[MemberBalanceData, ...]:
            group = GroupRepository(session).get(group_id)
            balances = BalanceRepository(session)
            return tuple(
                MemberBalanceData(
                    group_id, row.user_id, group.currency, format_units(row.net_balance), active
                )
                for row, active in balances.group_rows(group_id)
            )

        return self.transactions.run(read)

    def user_balances(self, user_id: UUID) -> tuple[MemberBalanceData, ...]:
        def read(session: Session) -> tuple[MemberBalanceData, ...]:
            UserRepository(session).get(user_id)
            return tuple(
                MemberBalanceData(
                    row.group_id, user_id, currency, format_units(row.net_balance), active
                )
                for row, currency, active in BalanceRepository(session).user_rows(user_id)
            )

        return self.transactions.run(read)

    def simplify(self, group_id: UUID) -> tuple[Transfer, ...]:
        def plan(session: Session) -> tuple[Transfer, ...]:
            GroupRepository(session).get(group_id)
            try:
                return simplify_balances(BalanceRepository(session).snapshot(group_id))
            except ValueError as error:
                raise InvariantError(
                    "Stored balances cannot produce a valid settlement plan."
                ) from error

        return self.transactions.run(plan)

    def reconcile(self, group_id: UUID) -> None:
        """Recompute independently from ledger rows; raise on any materialized discrepancy."""

        def compare(session: Session) -> None:
            groups = GroupRepository(session)
            groups.get(group_id)
            expected = {member.user_id: 0 for member, _ in groups.members(group_id)}
            actual = BalanceRepository(session).snapshot(group_id)
            ledger = LedgerRepository(session)
            splits_by_expense: dict[UUID, list[ExpenseSplit]] = defaultdict(list)
            for split in ledger.splits(group_id):
                splits_by_expense[split.expense_id].append(split)
            for expense in ledger.expenses(group_id):
                splits = splits_by_expense[expense.id]
                if (
                    not splits
                    or sum(split.amount_units for split in splits) != expense.total_units
                    or expense.payer_id not in expected
                    or any(split.user_id not in expected for split in splits)
                ):
                    raise InvariantError(
                        "Ledger expense splits or membership references are invalid."
                    )
                if expense.status is ExpenseStatus.ACTIVE:
                    expected[expense.payer_id] += expense.total_units
                    for split in splits:
                        expected[split.user_id] -= split.amount_units
            for settlement in ledger.settlements(group_id):
                if settlement.from_user_id not in expected or settlement.to_user_id not in expected:
                    raise InvariantError("Ledger settlement membership references are invalid.")
                expected[settlement.from_user_id] += settlement.amount_units
                expected[settlement.to_user_id] -= settlement.amount_units
            if expected != actual:
                raise InvariantError(
                    f"Ledger reconciliation failed: expected {expected}, stored {actual}."
                )

        self.transactions.run(compare)
