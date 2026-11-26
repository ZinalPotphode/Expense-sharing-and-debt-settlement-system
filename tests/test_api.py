"""Full HTTP lifecycle, response contracts, and app-factory isolation."""

from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, inspect

from app.database import create_db_engine
from app.main import create_app
from app.services.balances import BalanceService


def test_full_http_lifecycle_clears_all_balances(
    client: TestClient,
    balance_service: BalanceService,
    api_trip: tuple[int, tuple[int, ...], int],
    api_expense: dict[str, object],
) -> None:
    group_id, members, _ = api_trip
    first, second, third, fourth = members
    assert len(client.get("/users").json()) == 5
    user = client.get(f"/users/{first}")
    assert user.status_code == 200 and user.json()["name"] == "Asha"
    assert datetime.fromisoformat(user.json()["created_at"]).utcoffset() == timedelta(0)
    group = client.get(f"/groups/{group_id}")
    assert group.status_code == 200 and group.json()["currency"] == "INR"
    assert [member["id"] for member in group.json()["members"]] == list(members)

    equal = client.post(
        f"/groups/{group_id}/expenses", json=api_expense, headers={"Idempotency-Key": "equal"}
    )
    assert equal.status_code == 201
    assert [split["amount"] for split in equal.json()["splits"]] == ["25.2", "25.1", "25.1", "25.1"]
    exact = client.post(
        f"/groups/{group_id}/expenses",
        json={
            "payer_id": second,
            "amount": "40.0",
            "split_type": "EXACT",
            "participants": [
                {"user_id": user_id, "amount": amount}
                for user_id, amount in zip(members, ("10.0", "0.0", "20.0", "10.0"), strict=True)
            ],
        },
        headers={"Idempotency-Key": "exact"},
    )
    assert exact.status_code == 201
    percentage = client.post(
        f"/groups/{group_id}/expenses",
        json={
            "payer_id": third,
            "amount": "30.0",
            "split_type": "PERCENTAGE",
            "participants": [
                {"user_id": user_id, "percentage": percentage}
                for user_id, percentage in zip(members, ("10", "20", "30", "40"), strict=True)
            ],
        },
        headers={"Idempotency-Key": "percentage"},
    )
    assert percentage.status_code == 201
    partial = client.post(
        f"/groups/{group_id}/settlements",
        json={"from_user_id": fourth, "to_user_id": first, "amount": "10.0"},
        headers={"Idempotency-Key": "partial"},
    )
    assert partial.status_code == 201
    balances = client.get(f"/groups/{group_id}/balances")
    assert balances.status_code == 200
    assert [row["net_balance"] for row in balances.json()] == ["52.3", "8.9", "-24.1", "-37.1"]
    balance_service.reconcile(group_id)

    plan = client.get(f"/groups/{group_id}/simplify")
    assert plan.status_code == 200 and len(plan.json()) == 3
    for index, transfer in enumerate(plan.json()):
        assert isinstance(transfer["amount"], str)
        recorded = client.post(
            f"/groups/{group_id}/settlements",
            json=transfer,
            headers={"Idempotency-Key": f"final-{index}"},
        )
        assert recorded.status_code == 201
    assert all(
        row["net_balance"] == "0.0" for row in client.get(f"/groups/{group_id}/balances").json()
    )
    assert client.get(f"/groups/{group_id}/simplify").json() == []
    assert client.get(f"/users/{second}/balances").json()[0]["net_balance"] == "0.0"
    assert len(client.get(f"/groups/{group_id}/expenses").json()) == 3
    assert len(client.get(f"/groups/{group_id}/settlements").json()) == 4
    balance_service.reconcile(group_id)


def test_member_addition_removal_and_readdition_keep_the_balance_row(
    client: TestClient, api_trip: tuple[int, tuple[int, ...], int]
) -> None:
    group_id, _, outsider = api_trip
    added = client.post(f"/groups/{group_id}/members", json={"user_id": outsider})
    assert added.status_code == 201 and len(added.json()["members"]) == 5
    assert client.post(f"/groups/{group_id}/members", json={"user_id": outsider}).status_code == 409
    removed = client.delete(f"/groups/{group_id}/members/{outsider}")
    assert removed.status_code == 204 and removed.content == b""
    assert len(client.get(f"/groups/{group_id}").json()["members"]) == 4
    retained = client.get(f"/groups/{group_id}/balances").json()[-1]
    assert retained["user_id"] == outsider and retained["is_active"] is False
    assert retained["net_balance"] == "0.0"
    assert client.post(f"/groups/{group_id}/members", json={"user_id": outsider}).status_code == 201


def test_balance_currencies_are_separate_and_usd_expenses_require_usd(
    client: TestClient, api_trip: tuple[int, tuple[int, ...], int], api_expense: dict[str, object]
) -> None:
    _, members, _ = api_trip
    created = client.post(
        "/groups", json={"name": "US trip", "currency": "USD", "member_ids": members}
    )
    assert created.status_code == 201
    group_id = created.json()["id"]
    assert client.post(f"/groups/{group_id}/expenses", json=api_expense).status_code == 400
    assert (
        client.post(
            f"/groups/{group_id}/expenses", json={**api_expense, "currency": "USD"}
        ).status_code
        == 201
    )
    assert [
        (row["currency"], row["net_balance"])
        for row in client.get(f"/users/{members[0]}/balances").json()
    ] == [("INR", "0.0"), ("USD", "75.3")]


def test_new_group_histories_and_debt_plan_are_empty(
    client: TestClient, api_trip: tuple[int, tuple[int, ...], int]
) -> None:
    for resource in ("expenses", "settlements", "simplify"):
        response = client.get(f"/groups/{api_trip[0]}/{resource}")
        assert response.status_code == 200 and response.json() == []


def test_swagger_and_openapi_document_all_fifteen_operations(client: TestClient) -> None:
    docs = client.get("/docs")
    assert docs.status_code == 200 and "swagger-ui" in docs.text
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    methods = {"get", "post", "delete"}
    operations = [
        (path, method)
        for path, entry in schema["paths"].items()
        for method in entry
        if method in methods
    ]
    assert len(operations) == 15
    assert ("/groups/{group_id}/expenses/{expense_id}/void", "post") in operations
    expense = schema["paths"]["/groups/{group_id}/expenses"]["post"]
    assert any(
        parameter["name"] == "Idempotency-Key" and parameter["in"] == "header"
        for parameter in expense["parameters"]
    )
    assert set(expense["responses"]) >= {"201", "400", "404", "409", "422", "500"}
    components = schema["components"]["schemas"]
    assert components["ExpenseResponse"]["properties"]["amount"]["type"] == "string"
    assert components["ExpenseCreate"]["properties"]["amount"]["anyOf"] == [
        {"type": "string"},
        {"type": "integer"},
    ]


def test_factory_defers_database_creation_until_lifespan_and_uses_the_injected_engine(
    tmp_path: Path,
) -> None:
    database_file = tmp_path / "lifespan.db"
    isolated_engine = create_db_engine(URL.create("sqlite", database=str(database_file)))
    application = create_app(isolated_engine)
    assert not database_file.exists()
    try:
        with TestClient(application) as isolated_client:
            assert database_file.exists()
            assert isolated_client.get("/users").json() == []
            response = isolated_client.post(
                "/users", json={"name": "Asha", "email": "asha@example.com"}
            )
            assert response.status_code == 201
        assert set(inspect(isolated_engine).get_table_names()) == {
            "users",
            "groups",
            "group_members",
            "expenses",
            "expense_splits",
            "group_member_balances",
            "settlements",
            "idempotency_records",
        }
    finally:
        isolated_engine.dispose()


def test_api_test_requests_never_connect_to_the_default_engine(
    client: TestClient, db_engine: Engine
) -> None:
    from sqlalchemy import event

    from app.database import engine as default_engine

    def reject_default(connection: object, record: object) -> None:
        raise AssertionError("Test request attempted to use the demo database.")

    event.listen(default_engine, "connect", reject_default)
    try:
        response = client.post("/users", json={"name": "Isolated", "email": "isolated@example.com"})
        assert response.status_code == 201
        assert len(client.get("/users").json()) == 1
    finally:
        event.remove(default_engine, "connect", reject_default)
