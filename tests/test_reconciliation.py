"""Independent ledger checks and materialized read-path behavior."""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import Engine, delete, event, update
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.orm import Session, sessionmaker

from app.domain import money
from app.domain.errors import InvariantError, NotFoundError
from app.models import ExpenseSplit, GroupMemberBalance
from app.services.balances import BalanceService
from app.services.dtos import ExpenseCommand, SettlementCommand
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.settlements import SettlementService


def test_reconciliation_handles_partial_payments_voids_and_retained_members(
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    group_service: GroupService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    balance_service.reconcile(group_id)
    original = expense_service.create(group_id, expense_command)
    balance_service.reconcile(group_id)
    settlement_service.create(group_id, SettlementCommand(members[1], members[0], Decimal("10.0")))
    balance_service.reconcile(group_id)
    expense_service.void(group_id, UUID(str(original.body["id"])))
    balance_service.reconcile(group_id)
    assert [row.net_balance for row in balance_service.group_balances(group_id)] == [
        "-10.0",
        "10.0",
        "0.0",
        "0.0",
    ]
    group_service.remove_member(group_id, members[2])
    balance_service.reconcile(group_id)


def test_reconciliation_detects_cache_corruption_even_when_the_group_still_sums_to_zero(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    expense_service.create(group_id, expense_command)
    with session_factory.begin() as session:
        for user_id, delta in ((members[0], 1), (members[1], -1)):
            session.execute(
                update(GroupMemberBalance)
                .where(
                    GroupMemberBalance.group_id == group_id, GroupMemberBalance.user_id == user_id
                )
                .values(net_balance=GroupMemberBalance.net_balance + delta)
            )
    with pytest.raises(InvariantError, match="reconciliation failed"):
        balance_service.reconcile(group_id)


def test_nonzero_sum_blocks_reading_or_simplifying_corrupted_balances(
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    with session_factory.begin() as session:
        session.execute(
            update(GroupMemberBalance)
            .where(
                GroupMemberBalance.group_id == group_id, GroupMemberBalance.user_id == members[0]
            )
            .values(net_balance=1)
        )
    for operation in (
        balance_service.group_balances,
        balance_service.simplify,
        balance_service.reconcile,
    ):
        with pytest.raises(InvariantError, match="sum to zero"):
            operation(group_id)


def test_missing_balance_row_is_detected_even_if_it_was_zero(
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    with session_factory.begin() as session:
        session.execute(
            delete(GroupMemberBalance).where(
                GroupMemberBalance.group_id == group_id, GroupMemberBalance.user_id == members[0]
            )
        )
    with pytest.raises(InvariantError, match="cover all memberships"):
        balance_service.reconcile(group_id)


def test_reconciliation_detects_invalid_ledger_split_totals(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    result = expense_service.create(trip[0], expense_command)
    with session_factory.begin() as session:
        session.execute(
            update(ExpenseSplit)
            .where(ExpenseSplit.expense_id == result.body["id"], ExpenseSplit.user_id == trip[1][0])
            .values(amount_units=ExpenseSplit.amount_units + 1)
        )
    with pytest.raises(InvariantError, match="Ledger expense splits"):
        balance_service.reconcile(trip[0])


def test_reconciliation_detects_split_members_outside_the_expense_group(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    result = expense_service.create(trip[0], expense_command)
    with session_factory.begin() as session:
        session.execute(
            update(ExpenseSplit)
            .where(ExpenseSplit.expense_id == result.body["id"], ExpenseSplit.user_id == trip[1][0])
            .values(user_id=trip[2])
        )
    with pytest.raises(InvariantError, match="membership references"):
        balance_service.reconcile(trip[0])


def test_unknown_group_does_not_appear_to_reconcile_successfully(
    balance_service: BalanceService,
) -> None:
    with pytest.raises(NotFoundError):
        balance_service.reconcile(UUID(int=999))


def test_balance_reads_and_planning_do_not_scan_ledger_tables(
    db_engine: Engine,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    expense_service.create(trip[0], expense_command)
    selects: list[str] = []

    def record_select(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement.lower())

    event.listen(db_engine, "before_cursor_execute", record_select)
    try:
        assert len(balance_service.group_balances(trip[0])) == 4
        assert len(balance_service.user_balances(trip[1][0])) == 1
        assert len(balance_service.simplify(trip[0])) == 3
    finally:
        event.remove(db_engine, "before_cursor_execute", record_select)
    assert selects
    assert all(
        table not in statement
        for statement in selects
        for table in ("expenses", "expense_splits", "settlements")
    )


def test_services_support_scale_100_without_changing_transaction_or_ledger_logic(
    monkeypatch: pytest.MonkeyPatch,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    settlement_service: SettlementService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    monkeypatch.setattr(money, "SCALE", 100)
    result = expense_service.create(trip[0], replace(expense_command, amount=Decimal("1.01")))
    assert result.body["amount"] == "1.01"
    assert [row.net_balance for row in balance_service.group_balances(trip[0])] == [
        "0.75",
        "-0.25",
        "-0.25",
        "-0.25",
    ]
    for transfer in balance_service.simplify(trip[0]):
        settlement_service.create(
            trip[0],
            SettlementCommand(
                transfer.from_user_id,
                transfer.to_user_id,
                Decimal(money.format_units(transfer.amount_units)),
            ),
        )
    assert all(row.net_balance == "0.00" for row in balance_service.group_balances(trip[0]))
    balance_service.reconcile(trip[0])
