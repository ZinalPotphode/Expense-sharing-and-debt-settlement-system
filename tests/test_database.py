"""Schema constraints and SQLite transaction behavior, independent of HTTP."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import URL, Engine, inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session, sessionmaker

from app import database
from app.database import create_db_engine, init_db
from app.domain.enums import SplitType
from app.models import (
    Expense,
    ExpenseSplit,
    ExpenseStatus,
    Group,
    GroupMember,
    GroupMemberBalance,
    IdempotencyOperation,
    IdempotencyRecord,
    Settlement,
    User,
)

EXPECTED_TABLES = {
    "users",
    "groups",
    "group_members",
    "expenses",
    "expense_splits",
    "group_member_balances",
    "settlements",
    "idempotency_records",
}


@dataclass(frozen=True)
class SampleGroup:
    group_id: int
    first_user_id: int
    second_user_id: int
    outsider_id: int
    expense_id: int
    settlement_id: int


@pytest.fixture
def sample_group(db_session: Session) -> SampleGroup:
    with db_session.begin():
        users = [
            User(name="Asha", email="asha@example.com"),
            User(name="Kabir", email="kabir@example.com"),
            User(name="Meera", email="meera@example.com"),
        ]
        group = Group(name="Goa trip")
        db_session.add_all([*users, group])
        db_session.flush()
        db_session.add_all(GroupMember(group_id=group.id, user_id=user.id) for user in users[:2])
        db_session.flush()
        db_session.add_all(
            GroupMemberBalance(group_id=group.id, user_id=user.id) for user in users[:2]
        )
        expense = Expense(
            group_id=group.id,
            payer_id=users[0].id,
            description="Lunch",
            total_units=100,
            split_type=SplitType.EQUAL,
        )
        settlement = Settlement(
            group_id=group.id,
            from_user_id=users[1].id,
            to_user_id=users[0].id,
            amount_units=10,
        )
        db_session.add_all([expense, settlement])
        db_session.flush()
        db_session.add_all(
            ExpenseSplit(expense_id=expense.id, user_id=user.id, amount_units=50)
            for user in users[:2]
        )
        db_session.flush()
        return SampleGroup(
            group_id=group.id,
            first_user_id=users[0].id,
            second_user_id=users[1].id,
            outsider_id=users[2].id,
            expense_id=expense.id,
            settlement_id=settlement.id,
        )


def test_init_db_is_repeatable(db_engine: Engine) -> None:
    init_db(db_engine)
    assert set(inspect(db_engine).get_table_names()) == EXPECTED_TABLES


def test_foreign_keys_and_busy_timeout_apply_to_every_connection(db_engine: Engine) -> None:
    with db_engine.connect() as first, db_engine.connect() as second:
        for connection in (first, second):
            assert connection.scalar(text("PRAGMA foreign_keys")) == 1
            assert connection.scalar(text("PRAGMA busy_timeout")) == 5000


def test_defaults_and_utc_timestamp_round_trip(
    db_session: Session, sample_group: SampleGroup
) -> None:
    db_session.expire_all()
    group = db_session.get(Group, sample_group.group_id)
    member = db_session.get(GroupMember, (sample_group.group_id, sample_group.first_user_id))
    balance = db_session.get(
        GroupMemberBalance, (sample_group.group_id, sample_group.first_user_id)
    )
    expense = db_session.get(Expense, sample_group.expense_id)
    assert group is not None and member is not None and balance is not None and expense is not None
    assert group.currency == "INR"
    assert group.version == 0
    assert member.is_active is True
    assert balance.net_balance == 0
    assert expense.status is ExpenseStatus.ACTIVE
    assert expense.voided_at is None
    assert group.created_at.tzinfo is UTC
    assert member.joined_at.tzinfo is UTC
    assert expense.created_at.tzinfo is UTC


def test_email_uniqueness_is_case_insensitive(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with pytest.raises(IntegrityError, match="UNIQUE constraint"), db_session.begin():
        db_session.add(User(name="Duplicate", email="ASHA@EXAMPLE.COM"))
        db_session.flush()


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
@pytest.mark.parametrize("model", [User, Group])
def test_invalid_names_are_rejected(
    db_session: Session, name: str, model: type[User | Group]
) -> None:
    row = User(name=name, email="user@example.com") if model is User else Group(name=name)
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.add(row)
        db_session.flush()


@pytest.mark.parametrize("currency", ["inr", "IN", "INRR", "123"])
def test_invalid_currency_is_rejected(db_session: Session, currency: str) -> None:
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.add(Group(name="Trip", currency=currency))
        db_session.flush()


def test_negative_group_version_is_rejected(db_session: Session) -> None:
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.add(Group(name="Trip", version=-1))
        db_session.flush()


def test_membership_cannot_reference_missing_group(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.add(GroupMember(group_id=9999, user_id=sample_group.first_user_id))
        db_session.flush()


def test_membership_cannot_reference_missing_user(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.add(GroupMember(group_id=sample_group.group_id, user_id=9999))
        db_session.flush()


def test_balance_requires_membership(db_session: Session, sample_group: SampleGroup) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.add(
            GroupMemberBalance(group_id=sample_group.group_id, user_id=sample_group.outsider_id)
        )
        db_session.flush()


def test_expense_payer_requires_membership(db_session: Session, sample_group: SampleGroup) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.add(
            Expense(
                group_id=sample_group.group_id,
                payer_id=sample_group.outsider_id,
                total_units=100,
                split_type=SplitType.EQUAL,
            )
        )
        db_session.flush()


@pytest.mark.parametrize("outsider_is_sender", [True, False])
def test_settlement_participants_require_membership(
    db_session: Session, sample_group: SampleGroup, outsider_is_sender: bool
) -> None:
    sender = sample_group.outsider_id if outsider_is_sender else sample_group.first_user_id
    recipient = sample_group.first_user_id if outsider_is_sender else sample_group.outsider_id
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.add(
            Settlement(
                group_id=sample_group.group_id,
                from_user_id=sender,
                to_user_id=recipient,
                amount_units=10,
            )
        )
        db_session.flush()


def test_self_settlement_is_rejected(db_session: Session, sample_group: SampleGroup) -> None:
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.add(
            Settlement(
                group_id=sample_group.group_id,
                from_user_id=sample_group.first_user_id,
                to_user_id=sample_group.first_user_id,
                amount_units=10,
            )
        )
        db_session.flush()


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("expenses", "total_units", 0),
        ("expenses", "total_units", -1),
        ("expenses", "total_units", "1.5"),
        ("expense_splits", "amount_units", -1),
        ("expense_splits", "amount_units", "1.5"),
        ("group_member_balances", "net_balance", "1.5"),
        ("settlements", "amount_units", 0),
        ("settlements", "amount_units", -1),
        ("settlements", "amount_units", "1.5"),
    ],
)
def test_money_columns_reject_invalid_values(
    db_session: Session, sample_group: SampleGroup, table: str, column: str, value: int | str
) -> None:
    # Identifiers come only from the fixed cases above; values are bound parameters.
    statement = text(f"UPDATE {table} SET {column} = :value")
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.execute(statement, {"value": value})


def test_zero_splits_and_signed_balances_are_allowed(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with db_session.begin():
        db_session.execute(
            text("UPDATE expense_splits SET amount_units = 0 WHERE user_id = :user_id"),
            {"user_id": sample_group.first_user_id},
        )
        for user_id, balance in (
            (sample_group.first_user_id, 75),
            (sample_group.second_user_id, -75),
        ):
            db_session.execute(
                text("UPDATE group_member_balances SET net_balance = :balance WHERE user_id = :id"),
                {"balance": balance, "id": user_id},
            )
    assert list(
        db_session.scalars(
            select(GroupMemberBalance.net_balance).order_by(GroupMemberBalance.user_id)
        )
    ) == [75, -75]


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("expenses", "split_type", "SHARES"),
        ("expenses", "status", "DELETED"),
        ("group_members", "is_active", 2),
    ],
)
def test_enum_and_boolean_constraints_apply_to_raw_sql(
    db_session: Session, sample_group: SampleGroup, table: str, column: str, value: int | str
) -> None:
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.execute(text(f"UPDATE {table} SET {column} = :value"), {"value": value})


def test_duplicate_split_is_rejected(db_session: Session, sample_group: SampleGroup) -> None:
    with pytest.raises(IntegrityError, match="UNIQUE constraint"), db_session.begin():
        db_session.add(
            ExpenseSplit(
                expense_id=sample_group.expense_id,
                user_id=sample_group.first_user_id,
                amount_units=50,
            )
        )
        db_session.flush()


def test_void_status_requires_void_timestamp(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.execute(
            text("UPDATE expenses SET status = 'VOID' WHERE id = :id"),
            {"id": sample_group.expense_id},
        )


def test_void_status_and_timestamp_can_be_written_together(
    db_session: Session, sample_group: SampleGroup
) -> None:
    voided_at = datetime.now(UTC)
    with db_session.begin():
        expense = db_session.get(Expense, sample_group.expense_id)
        assert expense is not None
        expense.status = ExpenseStatus.VOID
        expense.voided_at = voided_at
    db_session.expire_all()
    expense = db_session.get(Expense, sample_group.expense_id)
    assert expense is not None
    assert expense.status is ExpenseStatus.VOID
    assert expense.voided_at == voided_at


def test_deactivated_membership_preserves_history(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with db_session.begin():
        member = db_session.get(GroupMember, (sample_group.group_id, sample_group.first_user_id))
        assert member is not None
        member.is_active = False
    db_session.expire_all()
    assert db_session.get(Expense, sample_group.expense_id) is not None
    assert db_session.get(Settlement, sample_group.settlement_id) is not None
    assert (
        db_session.get(GroupMemberBalance, (sample_group.group_id, sample_group.first_user_id))
        is not None
    )


@pytest.mark.parametrize("table", ["users", "groups", "group_members", "expenses"])
def test_referenced_records_cannot_be_deleted(
    db_session: Session, sample_group: SampleGroup, table: str
) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY constraint"), db_session.begin():
        db_session.execute(text(f"DELETE FROM {table}"))


def make_idempotency_record(
    group_id: int,
    operation: IdempotencyOperation = IdempotencyOperation.EXPENSE_CREATE,
    key: str = "trip-lunch-001",
) -> IdempotencyRecord:
    return IdempotencyRecord(
        group_id=group_id,
        operation=operation,
        key=key,
        request_hash="a" * 64,
        response_status=201,
        response_body={"id": 1, "amount": "10.0"},
    )


def test_idempotency_key_is_unique_within_group_and_operation(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with db_session.begin():
        db_session.add(make_idempotency_record(sample_group.group_id))
    with pytest.raises(IntegrityError, match="UNIQUE constraint"), db_session.begin():
        db_session.add(make_idempotency_record(sample_group.group_id))
        db_session.flush()


def test_idempotency_key_can_be_reused_across_groups_and_operations(
    db_session: Session, sample_group: SampleGroup
) -> None:
    with db_session.begin():
        other_group = Group(name="Another trip")
        db_session.add(other_group)
        db_session.flush()
        db_session.add_all(
            [
                make_idempotency_record(sample_group.group_id),
                make_idempotency_record(
                    sample_group.group_id, IdempotencyOperation.SETTLEMENT_CREATE
                ),
                make_idempotency_record(other_group.id),
            ]
        )
    db_session.expire_all()
    records = list(db_session.scalars(select(IdempotencyRecord)))
    assert len(records) == 3
    assert all(record.response_status == 201 for record in records)
    assert all(record.response_body == {"id": 1, "amount": "10.0"} for record in records)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("operation", "OTHER"),
        ("key", ""),
        ("key", "x" * 256),
        ("request_hash", "short"),
        ("response_status", 409),
    ],
)
def test_idempotency_metadata_constraints(
    db_session: Session, sample_group: SampleGroup, column: str, value: str | int
) -> None:
    with db_session.begin():
        db_session.add(make_idempotency_record(sample_group.group_id))
    with pytest.raises(IntegrityError, match="CHECK constraint"), db_session.begin():
        db_session.execute(
            text(f"UPDATE idempotency_records SET {column} = :value"), {"value": value}
        )


def test_timestamps_are_normalized_to_utc(db_session: Session) -> None:
    local_timestamp = datetime(2026, 11, 26, 12, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    with db_session.begin():
        user = User(name="Asha", email="asha@example.com", created_at=local_timestamp)
        db_session.add(user)
        db_session.flush()
        user_id = user.id
    db_session.expunge_all()
    reloaded = db_session.get(User, user_id)
    assert reloaded is not None
    assert reloaded.created_at == datetime(2026, 11, 26, 6, 30, tzinfo=UTC)
    assert reloaded.created_at.tzinfo is UTC


def test_naive_timestamps_are_rejected(db_session: Session) -> None:
    with pytest.raises(StatementError, match="timezone-aware"), db_session.begin():
        db_session.add(
            User(name="Asha", email="asha@example.com", created_at=datetime(2026, 11, 26))
        )
        db_session.flush()


def test_rollback_discards_writes(session_factory: sessionmaker[Session]) -> None:
    with pytest.raises(RuntimeError, match="abort"), session_factory.begin() as session:
        session.add(User(name="Rolled back", email="rollback@example.com"))
        session.flush()
        raise RuntimeError("abort")
    with session_factory() as session:
        assert list(session.scalars(select(User))) == []


def test_outer_rollback_reverts_released_savepoint(session_factory: sessionmaker[Session]) -> None:
    with pytest.raises(RuntimeError, match="abort outer"), session_factory.begin() as session:
        session.execute(select(User))
        with session.begin_nested():
            session.add(User(name="Nested", email="nested@example.com"))
        raise RuntimeError("abort outer")
    with session_factory() as session:
        assert list(session.scalars(select(User))) == []


def test_ddl_is_transactional(db_engine: Engine) -> None:
    with (
        pytest.raises(RuntimeError, match="abort schema change"),
        db_engine.begin() as connection,
    ):
        connection.exec_driver_sql("CREATE TABLE rollback_probe (id INTEGER PRIMARY KEY)")
        raise RuntimeError("abort schema change")
    assert "rollback_probe" not in inspect(db_engine).get_table_names()


def test_dependency_closes_session_without_committing(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    monkeypatch.setattr(database, "SessionLocal", session_factory)
    dependency = database.get_db()
    session = next(dependency)
    try:
        session.add(User(name="Uncommitted", email="uncommitted@example.com"))
        session.flush()
    finally:
        dependency.close()
    with session_factory() as check_session:
        assert list(check_session.scalars(select(User))) == []


def test_cli_initializes_preserves_and_resets_temporary_database(tmp_path: Path) -> None:
    database_path = tmp_path / "cli.db"
    database_url = URL.create("sqlite", database=str(database_path))
    cli_environment = {**os.environ, "DATABASE_URL": str(database_url)}

    def run_cli(*arguments: str) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "app.database", *arguments],
            cwd=Path(__file__).resolve().parents[1],
            env=cli_environment,
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stderr == ""
        return result.stdout

    assert "Initialized database:" in run_cli()
    test_engine = create_db_engine(database_url)
    try:
        test_sessions = sessionmaker(bind=test_engine)
        with test_sessions.begin() as session:
            session.add(User(name="Keep until reset", email="cli@example.com"))
        assert "Initialized database:" in run_cli()
        with test_sessions() as session:
            assert session.scalar(select(User.name)) == "Keep until reset"
        assert "Reset database:" in run_cli("--reset")
        assert set(inspect(test_engine).get_table_names()) == EXPECTED_TABLES
        with test_sessions() as session:
            assert list(session.scalars(select(User))) == []
    finally:
        test_engine.dispose()
