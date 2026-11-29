"""Validation at the HTTP boundary, including inputs that must never reach PostgreSQL."""

import json
from typing import cast

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "amount", ["0", "-0.1", "0.01", "1.00", "10.50", "NaN", "Infinity", True, None]
)
def test_invalid_expense_money_returns_422_without_a_ledger_write(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    amount: object,
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses", json={**api_expense, "amount": amount}
    )
    assert response.status_code == 422
    issue = response.json()["detail"][0]
    assert issue["loc"] == ["body", "amount"]
    assert set(issue) == {"loc", "msg", "type"}
    assert client.get(f"/groups/{api_trip[0]}/expenses").json() == []


@pytest.mark.parametrize("raw_amount", ["100.5", "100.0", "NaN", "Infinity"])
def test_unquoted_fractional_or_nonfinite_json_money_is_rejected(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    raw_amount: str,
) -> None:
    body = json.dumps(api_expense).replace('"100.5"', raw_amount)
    response = client.post(
        f"/groups/{api_trip[0]}/expenses",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert "input" not in response.json()["detail"][0]


def test_whole_json_integer_amounts_are_accepted(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    response = client.post(f"/groups/{api_trip[0]}/expenses", json={**api_expense, "amount": 100})
    assert response.status_code == 201 and response.json()["amount"] == "100.0"


@pytest.mark.parametrize("identifier", [0, -1, True, "1", "not-a-uuid"])
def test_payload_ids_require_valid_uuids(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    identifier: object,
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses", json={**api_expense, "payer_id": identifier}
    )
    assert response.status_code == 422
    assert (
        client.post(f"/groups/{api_trip[0]}/members", json={"user_id": identifier}).status_code
        == 422
    )


@pytest.mark.parametrize(
    "identifier",
    ["0", "-1", "not-an-id", "00000000-0000-7000-8000-0000000000zz"],
)
def test_path_ids_are_parsed_then_checked(client: TestClient, identifier: str) -> None:
    response = client.get(f"/users/{identifier}")
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["path", "user_id"]


@pytest.mark.parametrize(
    ("name", "email"), [(" ", "a@example.com"), ("x" * 101, "a@example.com"), ("Asha", "bad-email")]
)
def test_user_schema_rejects_invalid_names_and_emails(
    client: TestClient, name: str, email: str
) -> None:
    assert client.post("/users", json={"name": name, "email": email}).status_code == 422
    assert client.get("/users").json() == []


def test_duplicate_email_is_an_http_conflict(client: TestClient) -> None:
    payload = {"name": "Asha", "email": "ASHA@example.com"}
    assert client.post("/users", json=payload).status_code == 201
    response = client.post("/users", json=payload)
    assert response.status_code == 409
    assert isinstance(response.json()["detail"], str)
    assert "UNIQUE constraint" not in response.text


@pytest.mark.parametrize(
    "change",
    [
        {"name": " "},
        {"currency": "inr"},
        {"currency": "INRR"},
        {"member_ids": []},
        {"member_ids": ["00000000-0000-7000-8000-000000000001"] * 2},
        {"member_ids": [True]},
        {"extra": "field"},
    ],
)
def test_invalid_group_schemas_are_rejected(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    change: dict[str, object],
) -> None:
    payload: dict[str, object] = {"name": "Trip", "member_ids": list(api_trip[1])}
    assert client.post("/groups", json={**payload, **change}).status_code == 422


@pytest.mark.parametrize(
    "change", [{"participants": []}, {"split_type": "SHARES"}, {"unknown": "field"}]
)
def test_invalid_expense_shapes_are_rejected(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    change: dict[str, object],
) -> None:
    assert (
        client.post(f"/groups/{api_trip[0]}/expenses", json={**api_expense, **change}).status_code
        == 422
    )


def test_duplicate_participants_and_unknown_nested_fields_are_rejected(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    group_id, members, _ = api_trip
    for participants in (
        [{"user_id": members[0]}, {"user_id": members[0]}],
        [{"user_id": members[0], "unexpected": 1}],
    ):
        assert (
            client.post(
                f"/groups/{group_id}/expenses", json={**api_expense, "participants": participants}
            ).status_code
            == 422
        )


@pytest.mark.parametrize(
    ("split_type", "values"),
    [
        ("EQUAL", {"amount": "1.0"}),
        ("EQUAL", {"percentage": "100"}),
        ("EXACT", {}),
        ("EXACT", {"amount": "100.5", "percentage": "100"}),
        ("PERCENTAGE", {}),
        ("PERCENTAGE", {"amount": "100.5", "percentage": "100"}),
    ],
)
def test_strategy_specific_participant_fields_are_checked_by_pydantic(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    split_type: str,
    values: dict[str, object],
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses",
        json={
            **api_expense,
            "split_type": split_type,
            "participants": [{"user_id": api_trip[1][0], **values}],
        },
    )
    assert response.status_code == 422


@pytest.mark.parametrize("amount", ["-0.1", "0.01", "1.00"])
def test_exact_split_amounts_use_the_shared_precision_validator(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    amount: str,
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses",
        json={
            **api_expense,
            "split_type": "EXACT",
            "participants": [{"user_id": api_trip[1][0], "amount": amount}],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "participants", 0, "amount"]


def test_zero_exact_shares_are_accepted_and_sum_mismatch_is_a_business_error(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    group_id, members, _ = api_trip
    payload = {
        **api_expense,
        "split_type": "EXACT",
        "participants": [
            {"user_id": members[0], "amount": "0.0"},
            {"user_id": members[1], "amount": "100.5"},
        ],
    }
    assert client.post(f"/groups/{group_id}/expenses", json=payload).status_code == 201
    cast(list[dict[str, object]], payload["participants"])[1]["amount"] = "100.4"
    response = client.post(f"/groups/{group_id}/expenses", json=payload)
    assert response.status_code == 400 and "sum" in response.json()["detail"]


@pytest.mark.parametrize("percentage", ["-0.1", "100.1", "NaN"])
def test_percentage_bounds_are_validated_in_the_schema(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    percentage: str,
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses",
        json={
            **api_expense,
            "split_type": "PERCENTAGE",
            "participants": [{"user_id": api_trip[1][0], "percentage": percentage}],
        },
    )
    assert response.status_code == 422


def test_percentage_precision_is_independent_of_money_and_wrong_sum_returns_400(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
) -> None:
    payload = {
        **api_expense,
        "split_type": "PERCENTAGE",
        "participants": [
            {"user_id": user_id, "percentage": percentage}
            for user_id, percentage in zip(
                api_trip[1][:3], ("33.33", "33.33", "33.34"), strict=True
            )
        ],
    }
    response = client.post(f"/groups/{api_trip[0]}/expenses", json=payload)
    assert response.status_code == 201
    assert [split["amount"] for split in response.json()["splits"]] == ["33.5", "33.5", "33.5"]
    cast(list[dict[str, object]], payload["participants"])[0]["percentage"] = "33.32"
    response = client.post(f"/groups/{api_trip[0]}/expenses", json=payload)
    assert response.status_code == 400 and "sum to 100" in response.json()["detail"]


@pytest.mark.parametrize(("key", "expected"), [("", 422), ("x" * 256, 422), ("   ", 400)])
def test_idempotency_header_validation(
    client: TestClient,
    api_trip: tuple[str, tuple[str, ...], str],
    api_expense: dict[str, object],
    key: str,
    expected: int,
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/expenses", json=api_expense, headers={"Idempotency-Key": key}
    )
    assert response.status_code == expected


@pytest.mark.parametrize("amount", ["0", "-1", "1.00", "NaN"])
def test_settlement_amounts_are_validated_before_the_service(
    client: TestClient, api_trip: tuple[str, tuple[str, ...], str], amount: str
) -> None:
    group_id, members, _ = api_trip
    response = client.post(
        f"/groups/{group_id}/settlements",
        json={"from_user_id": members[1], "to_user_id": members[0], "amount": amount},
    )
    assert response.status_code == 422


def test_self_payment_is_a_schema_error(
    client: TestClient, api_trip: tuple[str, tuple[str, ...], str]
) -> None:
    response = client.post(
        f"/groups/{api_trip[0]}/settlements",
        json={"from_user_id": api_trip[1][0], "to_user_id": api_trip[1][0], "amount": "1.0"},
    )
    assert response.status_code == 422


def test_invalid_json_returns_only_json_safe_validation_fields(client: TestClient) -> None:
    response = client.post(
        "/users", content='{"name":', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert set(response.json()["detail"][0]) == {"loc", "msg", "type"}
