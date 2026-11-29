"""Database integration tests for service use cases, independent of HTTP routing."""

import logging
from dataclasses import replace
from decimal import Decimal
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.engine import Connection, Engine, ExecutionContext
from sqlalchemy.orm import Session, sessionmaker

from app.domain.enums import ExpenseStatus, SplitType
from app.domain.errors import BusinessRuleError, ConflictError, NotFoundError
from app.domain.money import MAX_UNITS, format_units
from app.domain.splits import SplitParticipant
from app.models import Expense, Group, GroupMemberBalance, IdempotencyRecord, Settlement
from app.services.balances import BalanceService
from app.services.dtos import ExpenseCommand, SettlementCommand
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.settlements import SettlementService
from app.services.users import UserService


def test_user_registration_normalizes_email_and_returns_detached_records(
    user_service: UserService,
) -> None:
    user = user_service.create(" Asha ", " ASHA@EXAMPLE.COM ")
    assert user.name == "Asha"
    assert user.email == "asha@example.com"
    assert user_service.get(user.id) == user
    assert user_service.list() == (user,)
    with pytest.raises(ConflictError):
        user_service.create("Asha again", "asha@example.com")


@pytest.mark.parametrize(
    ("name", "email"), [(" ", "a@example.com"), ("x" * 101, "a@example.com"), ("Asha", "bad")]
)
def test_invalid_users_are_rejected(user_service: UserService, name: str, email: str) -> None:
    with pytest.raises(BusinessRuleError):
        user_service.create(name, email)
    assert user_service.list() == ()


def test_missing_user_and_group_raise_not_found(
    user_service: UserService, group_service: GroupService
) -> None:
    missing_id = UUID(int=999)
    with pytest.raises(NotFoundError):
        user_service.get(missing_id)
    with pytest.raises(NotFoundError):
        group_service.get(missing_id)


@pytest.mark.parametrize("identifier", [0, -1, True, MAX_UNITS + 1])
def test_invalid_identifiers_are_rejected(
    user_service: UserService, group_service: GroupService, identifier: int
) -> None:
    with pytest.raises(BusinessRuleError):
        user_service.get(cast(UUID, identifier))
    with pytest.raises(BusinessRuleError):
        group_service.get(cast(UUID, identifier))


def test_group_creation_addition_removal_and_readdition(
    group_service: GroupService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, outsider = trip
    assert tuple(user.id for user in group_service.get(group_id).members) == members
    group = group_service.add_member(group_id, outsider)
    assert len(group.members) == 5
    with pytest.raises(ConflictError):
        group_service.add_member(group_id, outsider)
    assert len(group_service.remove_member(group_id, outsider).members) == 4
    assert balance_service.group_balances(group_id)[-1].is_active is False
    assert len(group_service.add_member(group_id, outsider).members) == 5
    assert all(row.net_balance == "0.0" for row in balance_service.group_balances(group_id))
    balance_service.reconcile(group_id)


def test_group_listing_loads_active_members_in_one_batch(
    db_engine: Engine,
    group_service: GroupService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    second_group = group_service.create("Second group", members)
    group_service.remove_member(group_id, members[-1])
    queries: list[str] = []

    def record_select(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        if statement.lstrip().upper().startswith("SELECT") and "group_members" in statement.lower():
            queries.append(statement)

    event.listen(db_engine, "before_cursor_execute", record_select)
    try:
        groups = group_service.list()
    finally:
        event.remove(db_engine, "before_cursor_execute", record_select)
    assert {group.id for group in groups} == {group_id, second_group.id}
    members_by_group = {group.id: tuple(member.id for member in group.members) for group in groups}
    assert members_by_group[group_id] == members[:-1]
    assert members_by_group[second_group.id] == members
    assert len(queries) == 1


@pytest.mark.parametrize(
    ("name", "currency", "members"),
    [("", "INR", (1,)), ("Trip", "inr", (1,)), ("Trip", "INR", ()), ("Trip", "INR", (1, 1))],
)
def test_invalid_group_inputs_fail_before_persistence(
    group_service: GroupService,
    session_factory: sessionmaker[Session],
    name: str,
    currency: str,
    members: tuple[UUID, ...],
) -> None:
    with pytest.raises(BusinessRuleError):
        group_service.create(name, members, currency)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Group)) == 0


def test_unknown_initial_member_does_not_leave_an_orphan_group(
    group_service: GroupService, user_service: UserService, session_factory: sessionmaker[Session]
) -> None:
    user = user_service.create("Asha", "asha@example.com")
    with pytest.raises(NotFoundError):
        group_service.create("Trip", [user.id, UUID(int=999)])
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Group)) == 0


def test_full_lifecycle_with_all_split_types_and_partial_settlement(
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    first, second, third, fourth = members
    expense_service.create(group_id, expense_command, "equal")
    expense_service.create(
        group_id,
        ExpenseCommand(
            second,
            Decimal("40.0"),
            SplitType.EXACT,
            tuple(
                SplitParticipant(user_id, amount=Decimal(amount))
                for user_id, amount in zip(members, ("10.0", "0.0", "20.0", "10.0"), strict=True)
            ),
        ),
        "exact",
    )
    expense_service.create(
        group_id,
        ExpenseCommand(
            third,
            Decimal("30.0"),
            SplitType.PERCENTAGE,
            tuple(
                SplitParticipant(user_id, percentage=Decimal(percentage))
                for user_id, percentage in zip(members, (10, 20, 30, 40), strict=True)
            ),
        ),
        "percentage",
    )
    settlement_service.create(
        group_id, SettlementCommand(fourth, first, Decimal("10.0")), "partial"
    )
    assert [row.net_balance for row in balance_service.group_balances(group_id)] == [
        "52.3",
        "8.9",
        "-24.1",
        "-37.1",
    ]
    balance_service.reconcile(group_id)
    for index, transfer in enumerate(balance_service.simplify(group_id)):
        settlement_service.create(
            group_id,
            SettlementCommand(
                transfer.from_user_id,
                transfer.to_user_id,
                Decimal(format_units(transfer.amount_units)),
            ),
            f"final-{index}",
        )
        balance_service.reconcile(group_id)
    assert all(row.net_balance == "0.0" for row in balance_service.group_balances(group_id))
    assert balance_service.simplify(group_id) == ()
    assert len(expense_service.list(group_id)) == 3
    assert len(settlement_service.list(group_id)) == 4
    assert balance_service.user_balances(second)[0].net_balance == "0.0"


def test_payer_can_pay_without_participating_in_the_split(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    expense_service.create(
        group_id,
        ExpenseCommand(
            members[0],
            Decimal(10),
            SplitType.EQUAL,
            (SplitParticipant(members[1]), SplitParticipant(members[2])),
        ),
    )
    assert [row.net_balance for row in balance_service.group_balances(group_id)] == [
        "10.0",
        "-5.0",
        "-5.0",
        "0.0",
    ]
    balance_service.reconcile(group_id)


def test_nonzero_balance_blocks_removal(
    group_service: GroupService,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    expense_service.create(group_id, expense_command)
    with pytest.raises(ConflictError, match="zero balance"):
        group_service.remove_member(group_id, members[1])
    assert len(group_service.get(group_id).members) == 4
    balance_service.reconcile(group_id)


def test_void_preserves_history_and_exactly_reverses_the_postings(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, _, _ = trip
    created = expense_service.create(group_id, expense_command)
    expense_id = UUID(str(created.body["id"]))
    before = expense_service.list(group_id)[0]
    voided = expense_service.void(group_id, expense_id)
    assert voided.status is ExpenseStatus.VOID
    assert voided.voided_at is not None
    assert voided.splits == before.splits
    assert voided.amount == before.amount
    assert expense_service.list(group_id) == (voided,)
    assert all(row.net_balance == "0.0" for row in balance_service.group_balances(group_id))
    with pytest.raises(ConflictError, match="already void"):
        expense_service.void(group_id, expense_id)
    balance_service.reconcile(group_id)


def test_void_uses_retained_balance_rows_and_readdition_preserves_the_reversed_debt(
    group_service: GroupService,
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    command = replace(
        expense_command, amount=Decimal(10), participants=(SplitParticipant(members[1]),)
    )
    created = expense_service.create(group_id, command, "original")
    settlement_service.create(group_id, SettlementCommand(members[1], members[0], Decimal(10)))
    group_service.remove_member(group_id, members[1])
    expense_service.void(group_id, UUID(str(created.body["id"])))
    former_member = balance_service.group_balances(group_id)[1]
    assert former_member.is_active is False and former_member.net_balance == "10.0"
    balance_service.reconcile(group_id)
    group_service.add_member(group_id, members[1])
    assert balance_service.group_balances(group_id)[1].net_balance == "10.0"
    settlement_service.create(group_id, SettlementCommand(members[0], members[1], Decimal(10)))
    assert all(row.net_balance == "0.0" for row in balance_service.group_balances(group_id))
    balance_service.reconcile(group_id)


def test_void_is_scoped_to_the_requested_group(
    group_service: GroupService,
    expense_service: ExpenseService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    created = expense_service.create(group_id, expense_command)
    other = group_service.create("Other", members)
    with pytest.raises(NotFoundError):
        expense_service.void(other.id, UUID(str(created.body["id"])))
    assert expense_service.list(group_id)[0].status is ExpenseStatus.ACTIVE


@pytest.mark.parametrize("currency", ["USD", "inr"])
def test_currency_mismatch_rejects_expenses_and_settlements(
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
    currency: str,
) -> None:
    group_id, members, _ = trip
    with pytest.raises(BusinessRuleError, match="currency"):
        expense_service.create(group_id, replace(expense_command, currency=currency))
    with pytest.raises(BusinessRuleError, match="currency"):
        settlement_service.create(
            group_id, SettlementCommand(members[1], members[0], Decimal(1), currency)
        )
    assert expense_service.list(group_id) == ()
    assert settlement_service.list(group_id) == ()


def test_nonmembers_and_inactive_members_cannot_create_ledger_entries(
    group_service: GroupService,
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, outsider = trip
    for command in (
        replace(expense_command, payer_id=outsider),
        replace(expense_command, participants=(SplitParticipant(outsider),)),
    ):
        with pytest.raises(BusinessRuleError, match="active group member"):
            expense_service.create(group_id, command)
    group_service.remove_member(group_id, members[1])
    with pytest.raises(BusinessRuleError):
        expense_service.create(group_id, expense_command)
    with pytest.raises(BusinessRuleError):
        settlement_service.create(group_id, SettlementCommand(members[1], members[0], Decimal(1)))


@pytest.mark.parametrize("amount", ["0", "-1", "0.01", "1.00", "NaN"])
def test_invalid_amounts_are_rejected_by_services(
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
    amount: str,
) -> None:
    group_id, members, _ = trip
    with pytest.raises(BusinessRuleError):
        expense_service.create(group_id, replace(expense_command, amount=Decimal(amount)))
    with pytest.raises(BusinessRuleError):
        settlement_service.create(
            group_id, SettlementCommand(members[1], members[0], Decimal(amount))
        )


def test_settlement_allows_overpayment_and_blocks_self_payment(
    settlement_service: SettlementService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    settlement_service.create(group_id, SettlementCommand(members[1], members[0], Decimal(10)))
    assert [row.net_balance for row in balance_service.group_balances(group_id)] == [
        "-10.0",
        "10.0",
        "0.0",
        "0.0",
    ]
    with pytest.raises(BusinessRuleError, match="must differ"):
        settlement_service.create(group_id, SettlementCommand(members[0], members[0], Decimal(1)))
    balance_service.reconcile(group_id)


def test_user_balances_keep_different_currencies_separate(
    group_service: GroupService,
    settlement_service: SettlementService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    other = group_service.create("US trip", members, "USD")
    settlement_service.create(group_id, SettlementCommand(members[1], members[0], Decimal(10)))
    settlement_service.create(
        other.id, SettlementCommand(members[0], members[1], Decimal(5), "USD")
    )
    assert [
        (row.currency, row.net_balance) for row in balance_service.user_balances(members[0])
    ] == [("INR", "-10.0"), ("USD", "5.0")]


def test_expense_idempotency_returns_original_response_even_after_void(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, _, _ = trip
    original = expense_service.create(group_id, expense_command, "lunch")
    assert expense_service.create(group_id, expense_command, "lunch") == original
    expense_service.void(group_id, UUID(str(original.body["id"])))
    assert expense_service.create(group_id, expense_command, "lunch") == original
    assert original.body["status"] == "ACTIVE"
    assert expense_service.list(group_id)[0].status is ExpenseStatus.VOID
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Expense)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
    balance_service.reconcile(group_id)


def test_stored_idempotent_response_is_not_changed_by_mutating_a_returned_body(
    expense_service: ExpenseService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, _, _ = trip
    first = expense_service.create(group_id, expense_command, "snapshot")
    first.body["description"] = "Caller mutation"
    cast(list[dict[str, object]], first.body["splits"])[0]["amount"] = "999.0"
    replay = expense_service.create(group_id, expense_command, "snapshot")
    assert replay.body["description"] == "Lunch"
    assert cast(list[dict[str, object]], replay.body["splits"])[0]["amount"] == "25.2"
    replay.body["amount"] = "0.0"
    assert expense_service.create(group_id, expense_command, "snapshot").body["amount"] == "100.5"


def test_same_key_with_changed_payload_conflicts_without_extra_postings(
    expense_service: ExpenseService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    expense_service.create(group_id, expense_command, "same")
    before = balance_service.group_balances(group_id)
    for changed in (
        replace(expense_command, description="Different"),
        replace(expense_command, amount=Decimal(101)),
        replace(expense_command, payer_id=members[1]),
    ):
        with pytest.raises(ConflictError, match="different request"):
            expense_service.create(group_id, changed, "same")
    assert balance_service.group_balances(group_id) == before


def test_request_hash_normalizes_participant_order_and_equivalent_decimal_inputs(
    expense_service: ExpenseService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    command = replace(
        expense_command,
        amount=Decimal(10),
        split_type=SplitType.PERCENTAGE,
        participants=(
            SplitParticipant(members[0], percentage=Decimal("50.00")),
            SplitParticipant(members[1], percentage=Decimal("50.0")),
        ),
    )
    first = expense_service.create(group_id, command, "canonical")
    equivalent = replace(
        command,
        amount=Decimal("10.0"),
        participants=(
            SplitParticipant(members[1], percentage=Decimal(50)),
            SplitParticipant(members[0], percentage=Decimal(50)),
        ),
    )
    assert expense_service.create(group_id, equivalent, "canonical") == first
    changed = replace(
        command,
        participants=(
            SplitParticipant(members[0], percentage=Decimal(60)),
            SplitParticipant(members[1], percentage=Decimal(40)),
        ),
    )
    with pytest.raises(ConflictError):
        expense_service.create(group_id, changed, "canonical")


def test_settlement_idempotency_and_operation_scoping(
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    balance_service: BalanceService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    expense_service.create(group_id, expense_command, "shared")
    command = SettlementCommand(members[1], members[0], Decimal(1))
    original = settlement_service.create(group_id, command, "shared")
    before = balance_service.group_balances(group_id)
    assert settlement_service.create(group_id, command, "shared") == original
    with pytest.raises(ConflictError):
        settlement_service.create(group_id, replace(command, amount=Decimal(2)), "shared")
    assert balance_service.group_balances(group_id) == before
    assert len(settlement_service.list(group_id)) == 1


def test_ledger_write_logs_include_event_group_and_entity_ids(
    caplog: pytest.LogCaptureFixture,
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    with caplog.at_level(logging.INFO):
        expense = expense_service.create(group_id, expense_command, "logged-expense")
        expense_service.create(group_id, expense_command, "logged-expense")
        expense_service.void(group_id, UUID(str(expense.body["id"])))
        settlement = settlement_service.create(
            group_id,
            SettlementCommand(members[0], members[1], Decimal("1.0")),
            "logged-settlement",
        )
        settlement_service.create(
            group_id,
            SettlementCommand(members[0], members[1], Decimal("1.0")),
            "logged-settlement",
        )

    events = {
        record.getMessage(): record
        for record in caplog.records
        if record.name in {"app.services.expenses", "app.services.settlements"}
    }
    assert set(events) == {
        "Expense created",
        "Expense replayed",
        "Expense voided",
        "Settlement created",
        "Settlement replayed",
    }
    assert events["Expense created"].__dict__["group_id"] == str(group_id)
    assert events["Expense created"].__dict__["expense_id"] == expense.body["id"]
    assert events["Settlement created"].__dict__["settlement_id"] == settlement.body["id"]


def test_same_key_in_different_groups_is_independent(
    group_service: GroupService,
    expense_service: ExpenseService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    group_id, members, _ = trip
    other = group_service.create("Other", members)
    first = expense_service.create(group_id, expense_command, "shared")
    second = expense_service.create(other.id, expense_command, "shared")
    assert first.body["id"] != second.body["id"]


@pytest.mark.parametrize("key", ["", "   ", "x" * 256])
def test_invalid_idempotency_keys_are_rejected(
    expense_service: ExpenseService,
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
    key: str,
) -> None:
    with pytest.raises(BusinessRuleError, match="Idempotency key"):
        expense_service.create(trip[0], expense_command, key)


def test_requests_without_keys_are_distinct_creations(
    expense_service: ExpenseService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    first = expense_service.create(trip[0], expense_command)
    second = expense_service.create(trip[0], expense_command)
    assert first.body["id"] != second.body["id"]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0


def test_balance_overflow_rolls_back_ledger_version_and_idempotency(
    settlement_service: SettlementService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, members, _ = trip
    largest = Decimal(format_units(MAX_UNITS))
    settlement_service.create(
        group_id, SettlementCommand(members[0], members[1], largest), "largest"
    )
    before = balance_service.group_balances(group_id)
    with pytest.raises(BusinessRuleError, match="signed 64-bit integer capacity"):
        settlement_service.create(
            group_id, SettlementCommand(members[0], members[1], Decimal("0.1")), "overflow"
        )
    assert balance_service.group_balances(group_id) == before
    with session_factory() as session:
        assert session.scalar(select(Group.version).where(Group.id == group_id)) == 1
        assert session.scalar(select(func.count()).select_from(Settlement)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
        assert session.get(GroupMemberBalance, (group_id, members[0])) is not None
    balance_service.reconcile(group_id)
