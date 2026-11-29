"""The demo uses real services, can resume, and preserves unrelated data."""

import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_db_engine
from app.domain import money
from app.domain.debts import Transfer
from app.domain.enums import ExpenseStatus, SplitType
from app.domain.errors import ConflictError
from app.models import Expense, Group, IdempotencyRecord, Settlement, User
from app.services.balances import BalanceService
from app.services.dtos import ExpenseCommand, WriteResult
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.transactions import TransactionRunner
from app.services.users import UserService
from seed import DEMO_GROUP_NAME, DEMO_MEMBERS, seed_demo


def test_seed_creates_the_complete_scenario_and_the_api_exposes_exact_balances(
    db_engine: Engine, client: TestClient, balance_service: BalanceService
) -> None:
    result = seed_demo(db_engine)
    asha, kabir, meera, ravi = result.users
    assert [user.name for user in result.users] == ["Asha", "Kabir", "Meera", "Ravi"]
    assert [expense.split_type for expense in result.expenses] == list(SplitType)
    assert [expense.amount for expense in result.expenses] == ["1200.5", "4800.0", "3000.5"]
    assert all(expense.status is ExpenseStatus.ACTIVE for expense in result.expenses)
    assert len(result.settlements) == 1
    payment = result.settlements[0]
    assert (payment.from_user_id, payment.to_user_id, payment.amount) == (
        ravi.id,
        kabir.id,
        "500.0",
    )
    assert [row.net_balance for row in result.balances] == ["-899.8", "2499.8", "600.3", "-2200.3"]
    assert result.transfers == (
        Transfer(ravi.id, kabir.id, 22003),
        Transfer(asha.id, meera.id, 6003),
        Transfer(asha.id, kabir.id, 2995),
    )
    response = client.get(f"/groups/{result.group_id}/balances")
    assert response.status_code == 200
    assert [row["net_balance"] for row in response.json()] == [
        row.net_balance for row in result.balances
    ]
    assert client.get(f"/groups/{result.group_id}/simplify").json() == [
        {"from_user_id": str(ravi.id), "to_user_id": str(kabir.id), "amount": "2200.3"},
        {"from_user_id": str(asha.id), "to_user_id": str(meera.id), "amount": "600.3"},
        {"from_user_id": str(asha.id), "to_user_id": str(kabir.id), "amount": "299.5"},
    ]
    balance_service.reconcile(result.group_id)


def test_repeated_seed_reuses_identities_and_does_not_post_again(
    db_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    first = seed_demo(db_engine)
    assert seed_demo(db_engine) == first
    with session_factory() as session:
        for model, count in (
            (User, 4),
            (Group, 1),
            (Expense, 3),
            (Settlement, 1),
            (IdempotencyRecord, 4),
        ):
            assert session.scalar(select(func.count()).select_from(model)) == count
        assert session.scalar(select(Group.version).where(Group.id == first.group_id)) == 4


def test_interrupted_seed_resumes_without_duplicating_the_first_expense(
    monkeypatch: pytest.MonkeyPatch, db_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    original = ExpenseService.create
    attempts = 0

    def fail_second(
        service: ExpenseService,
        group_id: UUID,
        command: ExpenseCommand,
        idempotency_key: str | None = None,
    ) -> WriteResult:
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise RuntimeError("Injected interruption between expense transactions.")
        return original(service, group_id, command, idempotency_key)

    monkeypatch.setattr(ExpenseService, "create", fail_second)
    with pytest.raises(RuntimeError, match="interruption"):
        seed_demo(db_engine)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Expense)) == 1
        original_id = session.scalar(select(Expense.id))
    monkeypatch.setattr(ExpenseService, "create", original)
    result = seed_demo(db_engine)
    assert len(result.expenses) == 3 and len(result.settlements) == 1
    assert result.expenses[0].id == original_id
    assert [row.net_balance for row in result.balances] == ["-899.8", "2499.8", "600.3", "-2200.3"]


def test_existing_users_and_unrelated_groups_are_preserved(
    db_engine: Engine,
    user_service: UserService,
    group_service: GroupService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
) -> None:
    unrelated = user_service.create("Other", "other@example.com")
    existing_meera = user_service.create("Existing Meera", DEMO_MEMBERS[2][1])
    other_group = group_service.create("Existing group", [unrelated.id])
    result = seed_demo(db_engine)
    assert result.users[2].id == existing_meera.id
    assert result.users[2].name == "Existing Meera"
    assert group_service.get(other_group.id).members == (unrelated,)
    assert balance_service.group_balances(other_group.id)[0].net_balance == "0.0"
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 5
        assert session.scalar(select(func.count()).select_from(Group)) == 2
    balance_service.reconcile(result.group_id)


@pytest.mark.parametrize("currency", ["INR", "USD"])
def test_reserved_group_collision_rolls_back_new_demo_users_and_preserves_existing_data(
    db_engine: Engine,
    user_service: UserService,
    group_service: GroupService,
    session_factory: sessionmaker[Session],
    currency: str,
) -> None:
    unrelated = user_service.create("Other", "other@example.com")
    group = group_service.create(DEMO_GROUP_NAME, [unrelated.id], currency)
    with pytest.raises(ConflictError, match="currency or membership differs"):
        seed_demo(db_engine)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert session.scalar(select(func.count()).select_from(Group)) == 1
        assert session.scalar(select(func.count()).select_from(Expense)) == 0
        assert session.scalar(select(Group.currency).where(Group.id == group.id)) == currency


def test_ambiguous_demo_group_name_is_rejected_without_creating_more_groups(
    db_engine: Engine,
    user_service: UserService,
    group_service: GroupService,
    session_factory: sessionmaker[Session],
) -> None:
    user = user_service.create("Other", "other@example.com")
    group_service.create(DEMO_GROUP_NAME, [user.id])
    group_service.create(DEMO_GROUP_NAME, [user.id])
    with pytest.raises(ConflictError, match="Multiple Goa Trip Demo"):
        seed_demo(db_engine)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Group)) == 2
        assert session.scalar(select(func.count()).select_from(User)) == 1


def test_rerunning_seed_preserves_a_later_void(
    db_engine: Engine, expense_service: ExpenseService, balance_service: BalanceService
) -> None:
    first = seed_demo(db_engine)
    expense_service.void(first.group_id, first.expenses[0].id)
    balances_after_void = balance_service.group_balances(first.group_id)
    repeated = seed_demo(db_engine)
    assert repeated.expenses[0].status is ExpenseStatus.VOID
    assert len(repeated.expenses) == 3 and len(repeated.settlements) == 1
    assert repeated.balances == balances_after_void
    balance_service.reconcile(first.group_id)


def test_seed_uses_shared_precision_when_scale_changes(
    monkeypatch: pytest.MonkeyPatch, db_engine: Engine
) -> None:
    monkeypatch.setattr(money, "SCALE", 100)
    result = seed_demo(db_engine)
    assert [row.net_balance for row in result.balances] == [
        "-899.68",
        "2499.77",
        "600.23",
        "-2200.32",
    ]
    assert seed_demo(db_engine) == result


def test_seed_cli_is_repeatable_and_uses_the_configured_database() -> None:
    database_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_test",
    )
    setup_engine = create_db_engine(database_url)
    Base.metadata.drop_all(bind=setup_engine)
    setup_engine.dispose()
    environment = {**os.environ, "DATABASE_URL": str(database_url)}

    def run_seed() -> str:
        result = subprocess.run(
            [sys.executable, "seed.py"],
            cwd=Path(__file__).resolve().parents[1],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stderr == ""
        return result.stdout

    first = run_seed()
    assert run_seed() == first
    group_id = re.search(r"Group: Goa Trip Demo \(id=([0-9a-f-]{36})\)", first)
    assert group_id is not None and UUID(group_id.group(1)).version == 7
    assert "Ledger: expenses=3, settlements=1" in first
    assert re.search(r"Asha \(user [0-9a-f-]{36}\): -899.8 INR", first)
    assert "Ledger reconciliation: passed" in first
    isolated = create_db_engine(database_url)
    try:
        result = seed_demo(isolated)
        assert len(result.users) == 4 and len(result.expenses) == 3
        BalanceService(TransactionRunner(sessionmaker(bind=isolated))).reconcile(result.group_id)
    finally:
        isolated.dispose()
