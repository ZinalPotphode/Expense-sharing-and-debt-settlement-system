"""Ledger inserts and queries; the only expense update is its void transition."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import ExpenseStatus, SplitType
from app.domain.errors import BusinessRuleError, NotFoundError
from app.domain.money import MAX_UNITS
from app.domain.splits import Split
from app.models import Expense, ExpenseSplit, Settlement, utc_now


class LedgerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_expense(
        self,
        group_id: int,
        payer_id: int,
        total_units: int,
        split_type: SplitType,
        description: str,
        splits: Sequence[Split],
    ) -> Expense:
        expense = Expense(
            group_id=group_id,
            payer_id=payer_id,
            total_units=total_units,
            split_type=split_type,
            description=description,
        )
        self.session.add(expense)
        self.session.flush()
        self.session.add_all(
            ExpenseSplit(
                expense_id=expense.id, user_id=split.user_id, amount_units=split.amount_units
            )
            for split in splits
        )
        self.session.flush()
        return expense

    def expense(self, group_id: int, expense_id: int) -> Expense:
        if type(expense_id) is not int or not 0 < expense_id <= MAX_UNITS:
            raise BusinessRuleError("Expense ID must be a positive SQLite integer.")
        expense = self.session.scalar(
            select(Expense).where(Expense.group_id == group_id, Expense.id == expense_id)
        )
        if expense is None:
            raise NotFoundError(f"Expense {expense_id} was not found in group {group_id}.")
        return expense

    def expenses(self, group_id: int) -> list[Expense]:
        return list(
            self.session.scalars(
                select(Expense).where(Expense.group_id == group_id).order_by(Expense.id)
            )
        )

    def splits(self, group_id: int) -> list[ExpenseSplit]:
        return list(
            self.session.scalars(
                select(ExpenseSplit)
                .join(Expense, Expense.id == ExpenseSplit.expense_id)
                .where(Expense.group_id == group_id)
                .order_by(ExpenseSplit.expense_id, ExpenseSplit.user_id)
            )
        )

    def expense_splits(self, expense_id: int) -> list[ExpenseSplit]:
        return list(
            self.session.scalars(
                select(ExpenseSplit)
                .where(ExpenseSplit.expense_id == expense_id)
                .order_by(ExpenseSplit.user_id)
            )
        )

    def void(self, expense: Expense) -> None:
        expense.status = ExpenseStatus.VOID
        expense.voided_at = utc_now()
        self.session.flush()

    def create_settlement(
        self, group_id: int, from_user_id: int, to_user_id: int, amount_units: int
    ) -> Settlement:
        settlement = Settlement(
            group_id=group_id,
            from_user_id=from_user_id,
            to_user_id=to_user_id,
            amount_units=amount_units,
        )
        self.session.add(settlement)
        self.session.flush()
        return settlement

    def settlements(self, group_id: int) -> list[Settlement]:
        return list(
            self.session.scalars(
                select(Settlement).where(Settlement.group_id == group_id).order_by(Settlement.id)
            )
        )
