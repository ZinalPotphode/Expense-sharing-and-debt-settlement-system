"""HTTP translation for transactional failures, idempotency, and ledger reversal."""

from collections.abc import Mapping
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.domain.errors import InvariantError, VersionConflict
from app.models import Expense, Group, IdempotencyRecord, Settlement, User
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.users import UserRepository
from app.services.balances import BalanceService


def test_nonzero_removal_double_void_and_idempotent_replay_preserve_accounting(
    client: TestClient,
    balance_service: BalanceService,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    group_id, members, _ = api_trip
    path = f"/groups/{group_id}/expenses"
    headers = {"Idempotency-Key": "lunch"}
    first = client.post(path, json=api_expense, headers=headers)
    assert first.status_code == 201
    second = client.post(path, json=api_expense, headers=headers)
    assert second.status_code == 201 and second.json() == first.json()
    assert client.get(path).json()[0] == first.json()
    assert client.delete(f"/groups/{group_id}/members/{members[1]}").status_code == 409
    assert (
        client.post(
            path, json={**api_expense, "description": "Changed"}, headers=headers
        ).status_code
        == 409
    )
    expense_id = first.json()["id"]
    voided = client.post(f"{path}/{expense_id}/void")
    assert voided.status_code == 200 and voided.json()["status"] == "VOID"
    assert voided.json()["splits"] == first.json()["splits"]
    assert voided.json()["voided_at"] is not None
    assert client.post(f"{path}/{expense_id}/void").status_code == 409
    assert client.delete(f"/groups/{group_id}/members/{members[1]}").status_code == 204
    replay = client.post(path, json=api_expense, headers=headers)
    assert replay.status_code == 201 and replay.json() == first.json()
    assert client.get(path).json()[0]["status"] == "VOID"
    assert len(client.get(path).json()) == 1
    assert all(
        row["net_balance"] == "0.0" for row in client.get(f"/groups/{group_id}/balances").json()
    )
    balance_service.reconcile(UUID(group_id))


def test_settlement_replay_is_identical_and_changed_amount_conflicts(
    client: TestClient,
    balance_service: BalanceService,
    api_trip: tuple[str, tuple[str, ...], str],
) -> None:
    group_id, members, _ = api_trip
    path = f"/groups/{group_id}/settlements"
    payload = {"from_user_id": members[1], "to_user_id": members[0], "amount": "1.0"}
    headers = {"Idempotency-Key": "payment"}
    first = client.post(path, json=payload, headers=headers)
    assert first.status_code == 201
    replay = client.post(path, json=payload, headers=headers)
    assert replay.status_code == 201 and replay.json() == first.json()
    assert client.get(path).json()[0] == first.json()
    assert client.post(path, json={**payload, "amount": "2.0"}, headers=headers).status_code == 409
    assert len(client.get(path).json()) == 1
    balance_service.reconcile(UUID(group_id))


@pytest.mark.parametrize(
    "path",
    [
        "/users/00000000-0000-7000-8000-000000000099",
        "/users/00000000-0000-7000-8000-000000000099/balances",
        "/groups/00000000-0000-7000-8000-000000000099",
        "/groups/00000000-0000-7000-8000-000000000099/expenses",
        "/groups/00000000-0000-7000-8000-000000000099/balances",
        "/groups/00000000-0000-7000-8000-000000000099/simplify",
        "/groups/00000000-0000-7000-8000-000000000099/settlements",
    ],
)
def test_unknown_resources_return_404(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404 and isinstance(response.json()["detail"], str)


def test_unknown_members_and_cross_group_expenses_are_not_accepted(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    group_id, members, outsider = api_trip
    unknown_user_id = "00000000-0000-7000-8000-000000000099"
    assert (
        client.post(f"/groups/{group_id}/members", json={"user_id": unknown_user_id}).status_code
        == 404
    )
    assert (
        client.post(
            f"/groups/{group_id}/expenses", json={**api_expense, "payer_id": outsider}
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/groups/{group_id}/settlements",
            json={"from_user_id": outsider, "to_user_id": members[0], "amount": "1.0"},
        ).status_code
        == 400
    )
    original = client.post(f"/groups/{group_id}/expenses", json=api_expense)
    assert original.status_code == 201
    other = client.post("/groups", json={"name": "Other", "member_ids": members})
    assert other.status_code == 201
    wrong = client.post(f"/groups/{other.json()['id']}/expenses/{original.json()['id']}/void")
    assert wrong.status_code == 404
    assert client.get(f"/groups/{group_id}/expenses").json()[0]["status"] == "ACTIVE"


def test_retry_exhaustion_is_409_and_leaves_no_partial_expense(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    session_factory: sessionmaker[Session],
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    attempts = 0

    def conflict(repository: GroupRepository, group_id: UUID, expected_version: int) -> None:
        nonlocal attempts
        attempts += 1
        raise VersionConflict("Injected conflict.")

    monkeypatch.setattr(GroupRepository, "advance_version", conflict)
    response = client.post(
        f"/groups/{api_trip[0]}/expenses", json=api_expense, headers={"Idempotency-Key": "conflict"}
    )
    assert response.status_code == 409 and attempts == 4
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Expense)) == 0
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0
        assert session.scalar(select(Group.version).where(Group.id == api_trip[0])) == 0


def test_accounting_failure_returns_generic_500_and_rolls_back_flushed_rows(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    def fail(repository: BalanceRepository, group_id: UUID, deltas: Mapping[UUID, int]) -> None:
        raise InvariantError("Sensitive internal accounting details.")

    monkeypatch.setattr(BalanceRepository, "apply_deltas", fail)
    response = client.post(
        f"/groups/{api_trip[0]}/expenses", json=api_expense, headers={"Idempotency-Key": "failure"}
    )
    assert response.status_code == 500 and response.json() == {
        "detail": "Internal accounting error."
    }
    assert "Sensitive" not in response.text
    with session_factory() as session:
        for model in (Expense, Settlement, IdempotencyRecord):
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert session.scalar(select(Group.version).where(Group.id == api_trip[0])) == 0
    balance_service.reconcile(UUID(api_trip[0]))


def test_unexpected_failures_return_json_without_exposing_exception_details(
    monkeypatch: pytest.MonkeyPatch, api_app: FastAPI
) -> None:
    def fail(repository: UserRepository) -> list[User]:
        raise RuntimeError("Private implementation details.")

    monkeypatch.setattr(UserRepository, "list", fail)
    with TestClient(api_app, raise_server_exceptions=False) as isolated_client:
        response = isolated_client.get("/users")
    assert response.status_code == 500 and response.json() == {"detail": "Internal server error."}
    assert "Private" not in response.text
