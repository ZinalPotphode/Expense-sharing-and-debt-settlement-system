"""Each test owns the expense_test PostgreSQL database and never opens the demo database."""

import os
from collections.abc import Iterator
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base, create_db_engine, init_db
from app.domain.enums import SplitType
from app.domain.splits import SplitParticipant
from app.main import create_app
from app.services.balances import BalanceService
from app.services.dtos import ExpenseCommand
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.settlements import SettlementService
from app.services.transactions import TransactionRunner
from app.services.users import UserService

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_test",
)


@pytest.fixture
def db_engine() -> Iterator[Engine]:
    test_engine = create_db_engine(TEST_DATABASE_URL)
    Base.metadata.drop_all(bind=test_engine)
    init_db(test_engine)
    try:
        yield test_engine
    finally:
        test_engine.dispose()


@pytest.fixture
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def transactions(session_factory: sessionmaker[Session]) -> TransactionRunner:
    return TransactionRunner(session_factory, base_backoff_seconds=0.0)


@pytest.fixture
def user_service(transactions: TransactionRunner) -> UserService:
    return UserService(transactions)


@pytest.fixture
def group_service(transactions: TransactionRunner) -> GroupService:
    return GroupService(transactions)


@pytest.fixture
def expense_service(transactions: TransactionRunner) -> ExpenseService:
    return ExpenseService(transactions)


@pytest.fixture
def settlement_service(transactions: TransactionRunner) -> SettlementService:
    return SettlementService(transactions)


@pytest.fixture
def balance_service(transactions: TransactionRunner) -> BalanceService:
    return BalanceService(transactions)


@pytest.fixture
def trip(
    user_service: UserService, group_service: GroupService
) -> tuple[UUID, tuple[UUID, ...], UUID]:
    members = tuple(
        user_service.create(name, f"{name.lower()}@example.com").id
        for name in ("Asha", "Kabir", "Meera", "Ravi")
    )
    outsider = user_service.create("Outsider", "outsider@example.com")
    group = group_service.create("Goa trip", members)
    return group.id, members, outsider.id


@pytest.fixture
def expense_command(trip: tuple[UUID, tuple[UUID, ...], UUID]) -> ExpenseCommand:
    _, members, _ = trip
    return ExpenseCommand(
        payer_id=members[0],
        amount=Decimal("100.5"),
        split_type=SplitType.EQUAL,
        participants=tuple(SplitParticipant(user_id) for user_id in members),
        description="Lunch",
    )


@pytest.fixture
def api_app(db_engine: Engine) -> FastAPI:
    return create_app(db_engine)


@pytest.fixture
def client(api_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(api_app) as test_client:
        yield test_client


@pytest.fixture
def api_trip(client: TestClient) -> tuple[str, tuple[str, ...], str]:
    users: list[str] = []
    for name in ("Asha", "Kabir", "Meera", "Ravi", "Outsider"):
        result = client.post("/users", json={"name": name, "email": f"{name.lower()}@example.com"})
        assert result.status_code == 201
        users.append(result.json()["id"])
    result = client.post("/groups", json={"name": "Goa trip", "member_ids": users[:4]})
    assert result.status_code == 201
    return result.json()["id"], tuple(users[:4]), users[4]


@pytest.fixture
def api_expense(api_trip: tuple[str, tuple[str, ...], str]) -> dict[str, object]:
    return {
        "payer_id": api_trip[1][0],
        "amount": "100.5",
        "description": "Lunch",
        "split_type": "EQUAL",
        "participants": [{"user_id": user_id} for user_id in api_trip[1]],
    }
