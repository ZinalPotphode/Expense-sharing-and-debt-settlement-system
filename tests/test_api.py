"""Full HTTP lifecycle, response contracts, and app-factory isolation."""

import json
import logging
import os
from datetime import datetime, timedelta
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import SQLAlchemyError

from app.database import Base, create_db_engine
from app.logging_config import JsonFormatter, request_id_var
from app.main import create_app
from app.services.balances import BalanceService


def test_full_http_lifecycle_clears_all_balances(
    client: TestClient,
    balance_service: BalanceService,
    api_trip: tuple[str, tuple[str, ...], str],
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
    balance_service.reconcile(UUID(group_id))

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
    balance_service.reconcile(UUID(group_id))


def test_member_addition_removal_and_readdition_keep_the_balance_row(
    client: TestClient, api_trip: tuple[str, tuple[str, ...], str]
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
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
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
    client: TestClient, api_trip: tuple[str, tuple[str, ...], str]
) -> None:
    for resource in ("expenses", "settlements", "simplify"):
        response = client.get(f"/groups/{api_trip[0]}/{resource}")
        assert response.status_code == 200 and response.json() == []


def test_health_reports_database_availability(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, api_app: FastAPI
) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}

    class UnavailableSession:
        def __enter__(self) -> "UnavailableSession":
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def execute(self, statement: object) -> None:
            raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(api_app.state, "session_factory", UnavailableSession)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}


def test_groups_and_paginated_lists_return_stable_pages(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    group_id, members, _ = api_trip
    created_group = client.post("/groups", json={"name": "Second group", "member_ids": members})
    assert created_group.status_code == 201
    groups = {group["id"]: group for group in client.get("/groups").json()}
    assert [member["id"] for member in groups[group_id]["members"]] == list(members)

    for key in ("expense-one", "expense-two"):
        assert (
            client.post(
                f"/groups/{group_id}/expenses",
                json=api_expense,
                headers={"Idempotency-Key": key},
            ).status_code
            == 201
        )
    for amount in ("1.0", "2.0"):
        assert (
            client.post(
                f"/groups/{group_id}/settlements",
                json={
                    "from_user_id": members[0],
                    "to_user_id": members[1],
                    "amount": amount,
                },
            ).status_code
            == 201
        )

    endpoints = (
        "/users",
        "/groups",
        f"/groups/{group_id}/expenses",
        f"/groups/{group_id}/settlements",
    )
    for endpoint in endpoints:
        all_rows = client.get(endpoint).json()
        page = client.get(f"{endpoint}?limit=1&offset=1")
        assert page.status_code == 200
        assert page.json() == all_rows[1:2]


@pytest.mark.parametrize(
    "path",
    [
        "/users?limit=0",
        "/groups?limit=201",
        "/groups/00000000-0000-7000-8000-000000000001/expenses?offset=-1",
        "/groups/00000000-0000-7000-8000-000000000001/settlements?limit=201",
    ],
)
def test_pagination_rejects_out_of_range_parameters(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


def test_request_id_is_validated_echoed_and_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    accepted_id = "r" * 128
    boundary = client.get("/health", headers={"X-Request-ID": accepted_id})
    assert boundary.headers["X-Request-ID"] == accepted_id

    with caplog.at_level(logging.INFO, logger="app.main"):
        response = client.get("/health", headers={"X-Request-ID": "  request-123  "})
    assert response.headers["X-Request-ID"] == "request-123"
    record = next(record for record in caplog.records if record.name == "app.main")
    assert record.__dict__["method"] == "GET"
    assert record.__dict__["path"] == "/health"
    assert record.__dict__["status_code"] == 200
    assert record.__dict__["duration_ms"] >= 0

    invalid = client.get("/health", headers={"X-Request-ID": "x" * 129})
    generated_id = invalid.headers["X-Request-ID"]
    assert UUID(generated_id).version == 7
    unsafe = client.get("/health", headers={"X-Request-ID": "request\tinjected"})
    assert UUID(unsafe.headers["X-Request-ID"]).version == 7


def test_json_formatter_includes_request_id_and_extra_fields() -> None:
    token = request_id_var.set("request-456")
    try:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "Request completed", (), None)
        record.__dict__["group_id"] = "group-123"
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert payload["request_id"] == "request-456"
    assert payload["group_id"] == "group-123"
    assert payload["message"] == "Request completed"
    assert {"timestamp", "level", "logger"} <= payload.keys()


def test_cors_preflight_and_response_headers(
    monkeypatch: pytest.MonkeyPatch, db_engine: Engine
) -> None:
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "http://other.example, http://localhost:8501")
    origin = "http://localhost:8501"
    with TestClient(create_app(db_engine)) as client:
        preflight = client.options(
            "/users",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Request-ID",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["Access-Control-Allow-Origin"] == origin
        assert "GET" in preflight.headers["Access-Control-Allow-Methods"]
        assert "x-request-id" in preflight.headers["Access-Control-Allow-Headers"].lower()

        response = client.get("/health", headers={"Origin": origin})
        assert response.headers["Access-Control-Expose-Headers"] == "X-Request-ID"
        assert response.headers["X-Request-ID"]


def test_swagger_and_openapi_document_all_seventeen_operations(client: TestClient) -> None:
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
    assert len(operations) == 17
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


def test_factory_defers_database_creation_until_lifespan_and_uses_the_injected_engine() -> None:
    test_database_url = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_test",
    )
    isolated_engine = create_db_engine(test_database_url)
    Base.metadata.drop_all(bind=isolated_engine)
    application = create_app(isolated_engine)
    assert Base.metadata.tables
    try:
        with TestClient(application) as isolated_client:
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
