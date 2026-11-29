"""Exercise HTTP contracts without starting a server or opening a database."""

import json
from collections.abc import Callable
from copy import deepcopy
from decimal import Decimal

import httpx
import pytest

from ui.api_client import (
    DEFAULT_API_BASE_URL,
    ApiClient,
    ApiResult,
    ExpensePayload,
    ParticipantPayload,
    SettlementPayload,
    SplitType,
)

TIMESTAMP = "2026-11-27T18:00:00+00:00"
USER_ID_1 = "00000000-0000-7000-8000-000000000001"
USER_ID_2 = "00000000-0000-7000-8000-000000000002"
GROUP_ID = "00000000-0000-7000-8000-000000000007"
GROUP_ID_2 = "00000000-0000-7000-8000-000000000008"
EXPENSE_ID = "00000000-0000-7000-8000-000000000013"
SETTLEMENT_ID = "00000000-0000-7000-8000-000000000017"
USER = {"id": USER_ID_1, "name": "Asha", "email": "asha@example.com", "created_at": TIMESTAMP}
GROUP = {
    "id": GROUP_ID,
    "name": "Trip",
    "currency": "INR",
    "members": [USER],
    "created_at": TIMESTAMP,
}
HEALTH = {"status": "ok", "database": "ok"}
EXPENSE = {
    "id": EXPENSE_ID,
    "group_id": GROUP_ID,
    "payer_id": USER_ID_1,
    "description": "Lunch",
    "amount": "100.5",
    "currency": "INR",
    "split_type": "EQUAL",
    "status": "ACTIVE",
    "splits": [
        {"user_id": USER_ID_1, "amount": "50.3"},
        {"user_id": USER_ID_2, "amount": "50.2"},
    ],
    "created_at": TIMESTAMP,
    "voided_at": None,
}
VOID_EXPENSE = {**EXPENSE, "status": "VOID", "voided_at": TIMESTAMP}
BALANCE = {
    "group_id": GROUP_ID,
    "user_id": USER_ID_2,
    "currency": "INR",
    "net_balance": "-50.2",
    "is_active": False,
}
TRANSFER = {"from_user_id": USER_ID_2, "to_user_id": USER_ID_1, "amount": "50.2"}
SETTLEMENT = {
    "id": SETTLEMENT_ID,
    "group_id": GROUP_ID,
    **TRANSFER,
    "currency": "INR",
    "created_at": TIMESTAMP,
}
EXPENSE_PAYLOAD: ExpensePayload = {
    "payer_id": USER_ID_1,
    "amount": "100.5",
    "description": "Lunch",
    "currency": "INR",
    "split_type": "EQUAL",
    "participants": [{"user_id": USER_ID_1}, {"user_id": USER_ID_2}],
}
SETTLEMENT_PAYLOAD: SettlementPayload = {
    "from_user_id": USER_ID_2,
    "to_user_id": USER_ID_1,
    "amount": "50.2",
}
Operation = Callable[[ApiClient], ApiResult[object]]


@pytest.mark.parametrize(
    ("operation", "method", "path", "payload", "response_body", "status_code"),
    [
        (
            lambda api: api.create_user("Asha", "asha@example.com"),
            "POST",
            "/users",
            {"name": "Asha", "email": "asha@example.com"},
            USER,
            201,
        ),
        (lambda api: api.list_users(), "GET", "/users", None, [USER], 200),
        (lambda api: api.health(), "GET", "/health", None, HEALTH, 200),
        (lambda api: api.list_groups(), "GET", "/groups?limit=100&offset=0", None, [GROUP], 200),
        (lambda api: api.get_user(USER_ID_1), "GET", f"/users/{USER_ID_1}", None, USER, 200),
        (
            lambda api: api.create_group("Trip", (USER_ID_1,)),
            "POST",
            "/groups",
            {"name": "Trip", "currency": "INR", "member_ids": [USER_ID_1]},
            GROUP,
            201,
        ),
        (
            lambda api: api.get_group(GROUP_ID),
            "GET",
            f"/groups/{GROUP_ID}",
            None,
            GROUP,
            200,
        ),
        (
            lambda api: api.add_member(GROUP_ID, USER_ID_1),
            "POST",
            f"/groups/{GROUP_ID}/members",
            {"user_id": USER_ID_1},
            GROUP,
            201,
        ),
        (
            lambda api: api.remove_member(GROUP_ID, USER_ID_2),
            "DELETE",
            f"/groups/{GROUP_ID}/members/{USER_ID_2}",
            None,
            None,
            204,
        ),
        (
            lambda api: api.create_expense(GROUP_ID, EXPENSE_PAYLOAD),
            "POST",
            f"/groups/{GROUP_ID}/expenses",
            EXPENSE_PAYLOAD,
            EXPENSE,
            201,
        ),
        (
            lambda api: api.list_expenses(GROUP_ID),
            "GET",
            f"/groups/{GROUP_ID}/expenses",
            None,
            [EXPENSE, VOID_EXPENSE],
            200,
        ),
        (
            lambda api: api.void_expense(GROUP_ID, EXPENSE_ID),
            "POST",
            f"/groups/{GROUP_ID}/expenses/{EXPENSE_ID}/void",
            None,
            VOID_EXPENSE,
            200,
        ),
        (
            lambda api: api.get_group_balances(GROUP_ID),
            "GET",
            f"/groups/{GROUP_ID}/balances",
            None,
            [BALANCE],
            200,
        ),
        (
            lambda api: api.get_user_balances(USER_ID_2),
            "GET",
            f"/users/{USER_ID_2}/balances",
            None,
            [BALANCE],
            200,
        ),
        (
            lambda api: api.simplify_group(GROUP_ID),
            "GET",
            f"/groups/{GROUP_ID}/simplify",
            None,
            [TRANSFER],
            200,
        ),
        (
            lambda api: api.create_settlement(GROUP_ID, SETTLEMENT_PAYLOAD),
            "POST",
            f"/groups/{GROUP_ID}/settlements",
            SETTLEMENT_PAYLOAD,
            SETTLEMENT,
            201,
        ),
        (
            lambda api: api.list_settlements(GROUP_ID),
            "GET",
            f"/groups/{GROUP_ID}/settlements",
            None,
            [SETTLEMENT],
            200,
        ),
    ],
    ids=[
        "create-user",
        "list-users",
        "health",
        "list-groups",
        "get-user",
        "create-group",
        "get-group",
        "add-member",
        "remove-member",
        "create-expense",
        "list-expenses",
        "void-expense",
        "group-balances",
        "user-balances",
        "simplify",
        "create-settlement",
        "list-settlements",
    ],
)
def test_endpoint_contracts(
    operation: Operation,
    method: str,
    path: str,
    payload: object,
    response_body: object,
    status_code: int,
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == method
        assert str(request.url) == f"{DEFAULT_API_BASE_URL}{path}"
        assert "Idempotency-Key" not in request.headers
        assert request.extensions["timeout"] == {"connect": 10, "read": 10, "write": 10, "pool": 10}
        if payload is None:
            assert request.content == b""
        else:
            assert json.loads(request.content) == payload
        if status_code == 204:
            return httpx.Response(204)
        return httpx.Response(status_code, json=response_body)

    with ApiClient(DEFAULT_API_BASE_URL, transport=httpx.MockTransport(handle)) as api:
        result = operation(api)
    assert result.ok and result.error is None
    assert result.status_code == status_code
    assert result.body == response_body
    assert (result.data is None) == (status_code == 204)


@pytest.mark.parametrize(
    ("split_type", "participants"),
    [
        ("EQUAL", [{"user_id": USER_ID_1}, {"user_id": USER_ID_2}]),
        (
            "EXACT",
            [
                {"user_id": USER_ID_1, "amount": "0.0"},
                {"user_id": USER_ID_2, "amount": "10.00"},
            ],
        ),
        (
            "PERCENTAGE",
            [
                {"user_id": USER_ID_1, "percentage": "33.33"},
                {"user_id": USER_ID_2, "percentage": "66.67"},
            ],
        ),
    ],
)
def test_expense_inputs_reach_backend_without_normalization(
    split_type: SplitType, participants: list[ParticipantPayload]
) -> None:
    payload: ExpensePayload = {
        "payer_id": USER_ID_1,
        "amount": "10.00",
        "currency": "USD",
        "description": "  Keep original text  ",
        "split_type": split_type,
        "participants": participants,
    }
    original = deepcopy(payload)

    def handle(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == original
        return httpx.Response(422, json={"detail": "Money allows at most 1 decimal place."})

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.create_expense(GROUP_ID, payload)
    assert result.status_code == 422
    assert payload == original


@pytest.mark.parametrize("key", [None, "", "repeat-key-1"])
@pytest.mark.parametrize("operation", ["expense", "settlement"])
def test_idempotency_headers_are_optional_and_unchanged(key: str | None, operation: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Idempotency-Key") == key
        if operation == "settlement":
            assert json.loads(request.content) == {
                **SETTLEMENT_PAYLOAD,
                "amount": "10.00",
                "currency": "USD",
            }
        return httpx.Response(409, json={"detail": "Same key with different data."})

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result: ApiResult[object]
        if operation == "expense":
            result = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, key)
        else:
            result = api.create_settlement(
                GROUP_ID, {**SETTLEMENT_PAYLOAD, "amount": "10.00", "currency": "USD"}, key
            )
    assert result.status_code == 409
    assert not result.ok


def test_replay_preserves_original_status_and_json_then_surfaces_conflict() -> None:
    seen: list[bytes] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["Idempotency-Key"] == "demo-key"
        seen.append(request.content)
        if request.content != seen[0]:
            return httpx.Response(
                409, json={"detail": "Idempotency key was used with different data."}
            )
        return httpx.Response(201, json=EXPENSE)

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        created = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, "demo-key")
        replay = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, "demo-key")
        conflict = api.create_expense(GROUP_ID, {**EXPENSE_PAYLOAD, "amount": "101.0"}, "demo-key")
    assert created.ok and replay.ok
    assert created.status_code == replay.status_code == 201
    assert created.body == replay.body == EXPENSE
    assert conflict.status_code == 409 and conflict.error is not None
    assert "different data" in conflict.error.message
    assert len(seen) == 3


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 409, 422, 500, 503])
def test_http_errors_keep_status_detail_and_original_json(status_code: int) -> None:
    body = {"detail": "Member has a non-zero balance."}
    with ApiClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(status_code, json=body))
    ) as api:
        result = api.remove_member(GROUP_ID, USER_ID_2)
    assert not result.ok and result.data is None
    assert result.status_code == status_code
    assert result.body == body
    assert result.error is not None and result.error.kind == "http"
    assert result.error.message == body["detail"]


def test_validation_errors_include_each_field_path_and_message() -> None:
    issues = [
        {"loc": ["body", "amount"], "msg": "At most 1 decimal place.", "type": "value_error"},
        {"loc": ["body", "participants", 0, "amount"], "msg": "Field required.", "type": "missing"},
    ]
    with ApiClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(422, json={"detail": issues}))
    ) as api:
        result = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD)
    assert result.status_code == 422 and result.error is not None
    assert [issue.model_dump() for issue in result.error.issues] == issues
    assert result.error.message == (
        "body.amount: At most 1 decimal place.; body.participants.0.amount: Field required."
    )


@pytest.mark.parametrize(
    "body", [None, [], {}, {"detail": None}, {"detail": " "}, {"detail": []}, {"detail": ["bad"]}]
)
def test_unknown_error_shapes_have_readable_fallback(body: object) -> None:
    with ApiClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(500, json=body))
    ) as api:
        result = api.get_group(GROUP_ID)
    assert result.status_code == 500 and result.error is not None
    assert result.error.message == "Backend returned HTTP 500 Internal Server Error."


@pytest.mark.parametrize("status_code", [400, 404, 409, 422, 500, 502])
def test_non_json_http_errors_do_not_expose_html(status_code: int) -> None:
    with ApiClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status_code, text="<html>Proxy failure</html>")
        )
    ) as api:
        result = api.list_expenses(GROUP_ID)
    assert result.status_code == status_code and result.error is not None
    assert result.error.kind == "http"
    assert str(status_code) in result.error.message
    assert "<html>" not in result.error.message


@pytest.mark.parametrize(
    ("response", "error_kind"),
    [
        (httpx.Response(200, text="not JSON"), "invalid_response"),
        (httpx.Response(200, content=b"\xff"), "invalid_response"),
        (httpx.Response(200, json={"id": USER_ID_1}), "invalid_response"),
        (httpx.Response(200, json=None), "invalid_response"),
        (httpx.Response(200, json=[{**USER, "id": 1}]), "invalid_response"),
        (httpx.Response(204), "invalid_response"),
        (httpx.Response(302, headers={"Location": "/users"}), "http"),
    ],
)
def test_invalid_success_responses_and_redirects_are_errors(
    response: httpx.Response, error_kind: str
) -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.list_users()
    assert not result.ok and result.data is None
    assert result.status_code == response.status_code
    assert result.error is not None and result.error.kind == error_kind
    assert calls == 1


@pytest.mark.parametrize(
    ("error_type", "kind"),
    [
        (httpx.ConnectError, "connection"),
        (httpx.ConnectTimeout, "timeout"),
        (httpx.ReadTimeout, "timeout"),
        (httpx.WriteTimeout, "timeout"),
        (httpx.PoolTimeout, "timeout"),
        (httpx.ReadError, "connection"),
        (httpx.RemoteProtocolError, "connection"),
    ],
)
def test_transport_failures_are_displayable_and_writes_are_not_retried(
    error_type: type[httpx.RequestError], kind: str
) -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise error_type("Simulated transport failure", request=request)

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.create_settlement(GROUP_ID, SETTLEMENT_PAYLOAD, "retry-key")
    assert not result.ok and result.status_code is None
    assert result.data is None and result.body is None
    assert result.error is not None and result.error.kind == kind
    assert calls == 1
    if kind == "timeout":
        assert "same Idempotency-Key" in result.error.message


@pytest.mark.parametrize("failure", ["connect", "gateway"])
def test_get_retries_transient_failures(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    calls = 0
    delays: list[float] = []
    monkeypatch.setattr("ui.api_client.time.sleep", delays.append)

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1 and failure == "connect":
            raise httpx.ConnectError("Temporary failure", request=request)
        if calls == 1:
            return httpx.Response(503, json={"detail": "Temporary failure."})
        return httpx.Response(200, json=[USER])

    with ApiClient(transport=httpx.MockTransport(handle), backoff_seconds=0.25) as api:
        result = api.list_users()
    assert result.ok and result.data is not None
    assert [user.id for user in result.data] == [USER_ID_1]
    assert calls == 2 and delays == [0.25]


def test_get_retries_stop_at_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    delays: list[float] = []
    monkeypatch.setattr("ui.api_client.time.sleep", delays.append)

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"detail": "Temporary failure."})

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.list_users()
    assert result.status_code == 503 and result.error is not None
    assert calls == 3 and delays == [0.2, 0.4]


@pytest.mark.parametrize("status_code", [400, 500])
def test_get_does_not_retry_nontransient_statuses(status_code: int) -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, json={"detail": "Request failed."})

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.list_users()
    assert result.status_code == status_code and result.error is not None
    assert calls == 1


def test_post_gateway_failure_is_not_retried_by_default() -> None:
    calls = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"detail": "Temporary failure."})

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, "request-key")
    assert result.status_code == 503 and result.error is not None
    assert calls == 1


def test_idempotent_post_retry_requires_opt_in_and_reuses_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    delays: list[float] = []
    monkeypatch.setattr("ui.api_client.time.sleep", delays.append)

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["Idempotency-Key"] == "request-key"
        if calls == 1:
            raise httpx.ConnectError("Temporary failure", request=request)
        return httpx.Response(201, json=EXPENSE)

    with ApiClient(
        transport=httpx.MockTransport(handle),
        max_retries=1,
        backoff_seconds=0.1,
        retry_idempotent_writes=True,
    ) as api:
        result = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, "request-key")
    assert result.ok and result.data is not None
    assert result.data.id == EXPENSE_ID
    assert calls == 2 and delays == [0.1]


@pytest.mark.parametrize(
    ("argument", "environment", "expected"),
    [
        (None, None, DEFAULT_API_BASE_URL),
        (None, "https://api.example.com/", "https://api.example.com"),
        ("http://localhost:9000/", "http://ignored.example.com", "http://localhost:9000"),
        (" https://api.example.com/v1/// ", None, "https://api.example.com/v1"),
    ],
)
def test_api_url_precedence_and_base_path(
    monkeypatch: pytest.MonkeyPatch, argument: str | None, environment: str | None, expected: str
) -> None:
    if environment is None:
        monkeypatch.delenv("API_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("API_BASE_URL", environment)

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{expected}/users"
        return httpx.Response(200, json=[])

    with ApiClient(argument, transport=httpx.MockTransport(handle)) as api:
        assert api.base_url == expected
        assert api.list_users().ok


@pytest.mark.parametrize(
    "base_url",
    [
        "",
        "localhost:8000",
        "ftp://localhost",
        "http://",
        "http://localhost:bad",
        "http://[bad",
        "http://localhost?x=1",
        "http://localhost#fragment",
    ],
)
def test_invalid_url_is_an_error_result(base_url: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail("An invalid URL must not send an HTTP request.")

    with ApiClient(base_url, transport=httpx.MockTransport(handle)) as api:
        result = api.list_users()
    assert not result.ok and result.status_code is None
    assert result.error is not None and result.error.kind == "configuration"


def test_invalid_header_text_is_an_error_result() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail("A non-ASCII header must be rejected before transport.")

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.create_expense(GROUP_ID, EXPENSE_PAYLOAD, "key-\u00e9")
    assert result.error is not None and result.error.kind == "configuration"
    assert result.status_code is None


def test_typed_data_keeps_money_currency_activity_and_plan_fields() -> None:
    user_balances = [
        BALANCE,
        {
            **BALANCE,
            "group_id": GROUP_ID_2,
            "currency": "USD",
            "net_balance": "75.0",
        },
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        responses = {
            f"/groups/{GROUP_ID}": GROUP,
            f"/groups/{GROUP_ID}/expenses": [VOID_EXPENSE],
            f"/users/{USER_ID_2}/balances": user_balances,
            f"/groups/{GROUP_ID}/simplify": [TRANSFER],
        }
        return httpx.Response(200, json=responses[request.url.path])

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        group = api.get_group(GROUP_ID)
        expenses = api.list_expenses(GROUP_ID)
        balances = api.get_user_balances(USER_ID_2)
        plan = api.simplify_group(GROUP_ID)
    assert group.data is not None and group.data.members[0].name == "Asha"
    assert expenses.data is not None and expenses.data[0].amount == "100.5"
    assert expenses.data[0].status == "VOID" and expenses.data[0].voided_at == TIMESTAMP
    assert expenses.data[0].splits[0].amount == "50.3"
    assert balances.data is not None and len(balances.data) == 2
    assert balances.data[0].net_balance == "-50.2" and not balances.data[0].is_active
    assert balances.data[1].currency == "USD"
    assert plan.data is not None and plan.data[0].amount == "50.2"
    assert plan.body == [TRANSFER]


def test_empty_plan_is_a_successful_read() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == f"/groups/{GROUP_ID}/simplify"
        return httpx.Response(200, json=[])

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.simplify_group(GROUP_ID)
    assert result.ok and result.data == [] and result.body == []


def test_list_groups_passes_requested_pagination() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/groups"
        assert request.url.params["limit"] == "7"
        assert request.url.params["offset"] == "2"
        return httpx.Response(200, json=[GROUP])

    with ApiClient(transport=httpx.MockTransport(handle)) as api:
        result = api.list_groups(limit=7, offset=2)
    assert result.ok and result.data is not None
    assert [group.id for group in result.data] == [GROUP_ID]


def test_unexpected_json_numbers_are_parsed_as_decimal() -> None:
    with ApiClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(500, content=b'{"detail":"Failure","value":0.1}')
        )
    ) as api:
        result = api.get_group(GROUP_ID)
    assert result.body == {"detail": "Failure", "value": Decimal("0.1")}


def test_context_manager_reuses_transport_and_closes_on_error() -> None:
    class TrackedTransport(httpx.MockTransport):
        closed = False

        def close(self) -> None:
            self.closed = True
            super().close()

    transport = TrackedTransport(lambda request: httpx.Response(200, json=[]))
    with (
        pytest.raises(RuntimeError, match="Stop screen rendering"),
        ApiClient(transport=transport) as api,
    ):
        assert api.list_users().ok and api.list_users().ok
        assert not transport.closed
        raise RuntimeError("Stop screen rendering")
    assert transport.closed
    result = api.list_users()
    assert result.error is not None and result.error.kind == "configuration"
