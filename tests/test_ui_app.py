"""Drive Streamlit widgets while all backend traffic uses a mock HTTP transport."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from ui.api_client import ApiClient
from ui.views import ViewState

API_URL = "http://demo.test:8000"
APP_PATH = Path(__file__).resolve().parents[1] / "ui" / "app.py"
TIMESTAMP = "2026-11-27T18:00:00+00:00"
U1 = "00000000-0000-7000-8000-000000000001"
U2 = "00000000-0000-7000-8000-000000000002"
U3 = "00000000-0000-7000-8000-000000000003"
G1 = "00000000-0000-7000-8000-000000000101"
G2 = "00000000-0000-7000-8000-000000000102"
G3 = "00000000-0000-7000-8000-000000000103"
E10 = "00000000-0000-7000-8000-000000000210"
E9 = "00000000-0000-7000-8000-000000000209"


def uid(value: int) -> str:
    return f"00000000-0000-7000-8000-{value:012x}"


USERS: list[dict[str, object]] = [
    {"id": user_id, "name": name, "email": f"{name.lower()}@example.com", "created_at": TIMESTAMP}
    for user_id, name in zip((U1, U2, U3), ("Asha", "Kabir", "Meera"), strict=True)
]
GROUP: dict[str, object] = {
    "id": G1,
    "name": "Goa Trip Demo",
    "currency": "INR",
    "members": USERS[:2],
    "created_at": TIMESTAMP,
}
BALANCES = [
    {"group_id": G1, "user_id": U1, "currency": "INR", "net_balance": "-50.2", "is_active": True},
    {"group_id": G1, "user_id": U2, "currency": "INR", "net_balance": "50.2", "is_active": True},
    {"group_id": G1, "user_id": U3, "currency": "INR", "net_balance": "0.0", "is_active": False},
]
EXPENSE: dict[str, object] = {
    "id": E10,
    "group_id": G1,
    "payer_id": U2,
    "description": "Taxi",
    "amount": "100.5",
    "currency": "INR",
    "split_type": "EQUAL",
    "status": "ACTIVE",
    "splits": [{"user_id": U1, "amount": "50.2"}, {"user_id": U2, "amount": "50.3"}],
    "created_at": TIMESTAMP,
    "voided_at": None,
}
TRANSFER = {"from_user_id": U1, "to_user_id": U2, "amount": "50.2"}


class DemoBackend:
    """Scripted HTTP replies; accounting algorithms are tested in backend tests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.users: list[dict[str, object]] = deepcopy(USERS)
        self.groups: dict[str, dict[str, object]] = {
            G1: deepcopy(GROUP),
            G2: {**deepcopy(GROUP), "id": G2, "name": "Work Lunch", "currency": "USD"},
        }
        self.discovered_ids = [G1, G2]
        self.retained_members = {G1: {U1, U2, U3}, G2: {U1, U2}}
        self.settlements: list[dict[str, object]] = []
        self.expenses: list[dict[str, object]] = [
            deepcopy(EXPENSE),
            {**deepcopy(EXPENSE), "id": E9, "status": "VOID", "voided_at": TIMESTAMP},
        ]
        self.overrides: dict[tuple[str, str], tuple[int, object]] = {}
        self.transport_error: type[httpx.RequestError] | None = None
        self.saved: dict[tuple[str, str, str], tuple[bytes, dict[str, object]]] = {}
        self.settled = False
        self.created = False

    def balances(self, group_id: str) -> list[dict[str, object]]:
        group = self.groups[group_id]
        members = group["members"]
        assert isinstance(members, list)
        active_ids = {member["id"] for member in members}
        rows = []
        for user_id in sorted(self.retained_members.get(group_id, active_ids)):
            amount = "0.0"
            if group_id == G1 and not self.settled:
                amount = (
                    {U1: "-75.0", U2: "75.0"}.get(user_id, "0.0")
                    if self.created
                    else {U1: "-50.2", U2: "50.2"}.get(user_id, "0.0")
                )
            rows.append(
                {
                    "group_id": group_id,
                    "user_id": user_id,
                    "currency": group["currency"],
                    "net_balance": amount,
                    "is_active": user_id in active_ids,
                }
            )
        return rows

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.transport_error is not None:
            raise self.transport_error("Simulated failure", request=request)
        method, path = request.method, request.url.path
        override = self.overrides.get((method, path))
        if override is not None:
            status, body = override
            return httpx.Response(status, json=body)
        if path == "/users" and method == "GET":
            return httpx.Response(200, json=self.users)
        if path == "/users" and method == "POST":
            user_payload: dict[str, object] = json.loads(request.content)
            user = {**user_payload, "id": uid(len(self.users) + 1), "created_at": TIMESTAMP}
            self.users.append(user)
            return httpx.Response(201, json=user)
        if path == "/groups" and method == "GET":
            assert request.url.params["limit"] == "100"
            assert request.url.params["offset"] == "0"
            return httpx.Response(200, json=list(self.groups.values()))
        if path.startswith("/users/") and path.endswith("/balances") and method == "GET":
            user_id = path.split("/")[2]
            return httpx.Response(
                200,
                json=[
                    row
                    for group_id in self.discovered_ids
                    if group_id in self.groups
                    for row in self.balances(group_id)
                    if row["user_id"] == user_id
                ],
            )
        if path.startswith("/users/") and method == "GET":
            user_id = path.split("/")[2]
            user = next(user for user in self.users if user["id"] == user_id)
            return httpx.Response(200, json=user)
        if path == "/groups" and method == "POST":
            group_payload: dict[str, object] = json.loads(request.content)
            new_group_id = G3
            member_ids = group_payload["member_ids"]
            assert isinstance(member_ids, list)
            new_group = {
                "id": new_group_id,
                "name": group_payload["name"],
                "currency": group_payload["currency"],
                "members": [user for user in self.users if user["id"] in member_ids],
                "created_at": TIMESTAMP,
            }
            self.groups[new_group_id] = new_group
            self.retained_members[new_group_id] = set(member_ids)
            self.discovered_ids.append(new_group_id)
            return httpx.Response(201, json=new_group)
        parts = path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "groups":
            pytest.fail(f"Unexpected endpoint: {method} {path}")
        group_id = parts[1]
        if len(parts) == 2 and method == "GET":
            if group_id in self.groups:
                return httpx.Response(200, json=self.groups[group_id])
            return httpx.Response(404, json={"detail": "Group not found."})
        if path.endswith("/balances") and method == "GET":
            return httpx.Response(200, json=self.balances(group_id))
        if path.endswith("/simplify") and method == "GET":
            return httpx.Response(200, json=[] if self.settled else [TRANSFER])
        if path.endswith("/expenses") and method == "GET":
            return httpx.Response(200, json=self.expenses if group_id == G1 else [])
        if path.endswith("/expenses") and method == "POST":
            payload: dict[str, object] = json.loads(request.content)
            request_key = request.headers.get("Idempotency-Key")
            saved_key = (group_id, "expense", request_key or "")
            if request_key is not None and saved_key in self.saved:
                original, snapshot = self.saved[saved_key]
                if request.content == original:
                    return httpx.Response(201, json=snapshot)
                return httpx.Response(
                    409, json={"detail": "Idempotency key was used with different data."}
                )
            if payload["amount"] == "10.00":
                return httpx.Response(
                    422,
                    json={
                        "detail": [
                            {
                                "loc": ["body", "amount"],
                                "msg": "At most 1 decimal place.",
                                "type": "value_error",
                            }
                        ]
                    },
                )
            if payload["currency"] != "INR":
                return httpx.Response(400, json={"detail": "Currency must match the group."})
            expense: dict[str, object] = {
                **deepcopy(EXPENSE),
                "id": uid(300 + len(self.expenses)),
                "description": payload["description"],
                "amount": payload["amount"],
                "payer_id": payload["payer_id"],
                "split_type": payload["split_type"],
            }
            self.expenses.append(expense)
            self.created = True
            if request_key is not None:
                self.saved[saved_key] = (request.content, deepcopy(expense))
            return httpx.Response(201, json=expense)
        if path.endswith("/void") and method == "POST":
            expense_id = parts[3]
            expense = next(item for item in self.expenses if item["id"] == expense_id)
            expense.update(status="VOID", voided_at=TIMESTAMP)
            self.settled = True
            return httpx.Response(200, json=expense)
        if path.endswith("/settlements") and method == "GET":
            return httpx.Response(
                200, json=[row for row in self.settlements if row["group_id"] == group_id]
            )
        if path.endswith("/settlements") and method == "POST":
            payment_payload: dict[str, object] = json.loads(request.content)
            payment_key = request.headers.get("Idempotency-Key")
            saved_key = (group_id, "settlement", payment_key or "")
            if payment_key is not None and saved_key in self.saved:
                original, snapshot = self.saved[saved_key]
                if original == request.content:
                    return httpx.Response(201, json=snapshot)
                return httpx.Response(
                    409, json={"detail": "Idempotency key was used with different data."}
                )
            if payment_payload["amount"] == "10.00":
                return httpx.Response(
                    422,
                    json={
                        "detail": [
                            {
                                "loc": ["body", "amount"],
                                "msg": "At most 1 decimal place.",
                                "type": "value_error",
                            }
                        ]
                    },
                )
            if payment_payload["currency"] != self.groups[group_id]["currency"]:
                return httpx.Response(400, json={"detail": "Currency must match the group."})
            if payment_payload["from_user_id"] == payment_payload["to_user_id"]:
                return httpx.Response(
                    422, json={"detail": "Settlement sender and recipient must differ."}
                )
            payment = {
                **payment_payload,
                "id": uid(400 + len(self.settlements)),
                "group_id": group_id,
                "created_at": TIMESTAMP,
            }
            self.settlements.append(payment)
            self.settled = True
            if payment_key is not None:
                self.saved[saved_key] = (request.content, deepcopy(payment))
            return httpx.Response(201, json=payment)
        if path.endswith("/members") and method == "POST":
            member_payload: dict[str, str] = json.loads(request.content)
            members = self.groups[group_id]["members"]
            assert isinstance(members, list)
            members.append(
                next(user for user in self.users if user["id"] == member_payload["user_id"])
            )
            self.retained_members[group_id].add(member_payload["user_id"])
            return httpx.Response(201, json=self.groups[group_id])
        if len(parts) == 4 and parts[2] == "members" and method == "DELETE":
            member_id = parts[3]
            if group_id == G1 and member_id in (U1, U2) and not self.settled:
                return httpx.Response(409, json={"detail": "Member has a non-zero balance."})
            members = self.groups[group_id]["members"]
            assert isinstance(members, list)
            self.groups[group_id]["members"] = [
                member for member in members if member["id"] != member_id
            ]
            return httpx.Response(204)
        pytest.fail(f"Unexpected endpoint: {method} {path}")

    @property
    def writes(self) -> list[httpx.Request]:
        return [request for request in self.requests if request.method != "GET"]


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> DemoBackend:
    demo = DemoBackend()

    def client(base_url: str | None = None) -> ApiClient:
        return ApiClient(base_url, transport=httpx.MockTransport(demo.handle))

    monkeypatch.setenv("API_BASE_URL", API_URL)
    monkeypatch.setattr("ui.api_client.ApiClient", client)
    return demo


def start() -> AppTest:
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    return app


def key(name: str, group_id: str | None = G1, base_url: str = API_URL) -> str:
    return f"{base_url}:{group_id if group_id is not None else 'global'}:{name}"


def state_for(app: AppTest, base_url: str = API_URL) -> ViewState:
    state: object = app.session_state[f"demo:{base_url}"]
    assert isinstance(state, ViewState)
    return state


def submit_expense(app: AppTest) -> AppTest:
    next(button for button in app.button if button.label == "Record Expense").click().run()
    assert not app.exception
    return app


def test_initial_dashboard_shows_exact_balances_inactive_members_and_history(
    backend: DemoBackend,
) -> None:
    app = start()
    assert [tab.label for tab in app.tabs] == [
        "Group Dashboard",
        "Expenses",
        "Settlements",
        "Users and Groups",
    ]
    assert any(header.value == "Goa Trip Demo" for header in app.header)
    assert any(item.value == "Connected" for item in app.sidebar.success)
    rows = app.dataframe[0].value.to_dict("records")
    assert rows[0] == {
        "Name": "Asha",
        "User ID": U1,
        "Membership": "Active",
        "Net Balance": '"-50.2" INR',
        "Status": "Owes money",
    }
    assert rows[1]["Status"] == "Owed money"
    assert rows[2]["Membership"] == "Inactive" and rows[2]["Status"] == "Settled"
    assert app.selectbox(key=key("expense_payer")).options == [
        f"Asha (ID {U1})",
        f"Kabir (ID {U2})",
    ]
    history = app.dataframe[1].value.to_dict("records")
    assert [row["Status"] for row in history] == ["ACTIVE", "VOID"]
    assert history[0]["Amount"] == '"100.5" INR'
    assert f'Asha (ID {U1}): "50.2" INR' in history[0]["Participant Splits"]
    assert len([button for button in app.button if button.label == "Void Expense"]) == 1
    assert not backend.writes
    assert len([request for request in backend.requests if request.url.path == "/users"]) == 1
    assert (
        len(
            [
                request
                for request in backend.requests
                if request.method == "GET" and request.url.path == "/groups"
            ]
        )
        == 1
    )
    assert (
        len(
            [
                request
                for request in backend.requests
                if request.url.path.startswith("/users/") and request.url.path.endswith("/balances")
            ]
        )
        == 1
    )


def test_plan_prepares_exact_draft_without_recording_payment(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"prepare:{U1}:{U2}")).click().run()
    assert not app.exception
    assert state_for(app).payment_drafts[G1] == {**TRANSFER, "currency": "INR"}
    assert any("No payment recorded" in item.value for item in app.info)
    assert not backend.writes


def test_already_settled_group_has_no_prepare_action(backend: DemoBackend) -> None:
    backend.settled = True
    app = start()
    assert any("All balances are settled" in item.value for item in app.success)
    assert not any(button.label == "Prepare Payment" for button in app.button)


@pytest.mark.parametrize("split_type", ["EQUAL", "EXACT", "PERCENTAGE"])
def test_dynamic_split_form_sends_only_expected_participant_fields(
    backend: DemoBackend, split_type: str
) -> None:
    app = start()
    app.selectbox(key=key("expense_split_type")).select(split_type).run()
    app.text_input(key=key("expense_description")).set_value("Lunch")
    app.text_input(key=key("expense_amount")).set_value("100.5")
    if split_type == "EXACT":
        app.text_input(key=key(f"expense_exact:{U1}")).set_value("0.0")
        app.text_input(key=key(f"expense_exact:{U2}")).set_value("100.5")
        expected = [{"user_id": U1, "amount": "0.0"}, {"user_id": U2, "amount": "100.5"}]
    elif split_type == "PERCENTAGE":
        app.text_input(key=key(f"expense_percentage:{U1}")).set_value("33.33")
        app.text_input(key=key(f"expense_percentage:{U2}")).set_value("66.67")
        expected = [
            {"user_id": U1, "percentage": "33.33"},
            {"user_id": U2, "percentage": "66.67"},
        ]
    else:
        expected = [{"user_id": U1}, {"user_id": U2}]
    submit_expense(app)
    assert json.loads(backend.writes[-1].content) == {
        "payer_id": U1,
        "description": "Lunch",
        "amount": "100.5",
        "currency": "INR",
        "split_type": split_type,
        "participants": expected,
    }
    assert any(item.value == "HTTP 201" for item in app.success)
    assert app.dataframe[0].value.to_dict("records")[0]["Net Balance"] == '"-75.0" INR'
    assert len(app.dataframe[1].value) == 3


def test_participant_selection_controls_payload(backend: DemoBackend) -> None:
    app = start()
    app.multiselect(key=key("expense_participants")).set_value([U2]).run()
    submit_expense(app)
    assert json.loads(backend.writes[-1].content)["participants"] == [{"user_id": U2}]


def test_identical_retry_replays_and_changed_amount_reports_conflict(backend: DemoBackend) -> None:
    app = start()
    request_key = app.text_input(key=key("expense_key")).value
    submit_expense(app)
    original_result = state_for(app).last_results[(G1, "expense")].body
    submit_expense(app)
    assert len(backend.expenses) == 3
    assert state_for(app).last_results[(G1, "expense")].body == original_result
    assert any(item.value == "HTTP 201" for item in app.success)
    app.text_input(key=key("expense_amount")).set_value("101.0")
    submit_expense(app)
    assert len(backend.expenses) == 3
    assert all(request.headers["Idempotency-Key"] == request_key for request in backend.writes)
    assert any("HTTP 409" in item.value and "different data" in item.value for item in app.error)
    assert len(app.json) == 1


def test_extra_decimal_places_reach_backend_and_validation_error_is_visible(
    backend: DemoBackend,
) -> None:
    app = start()
    app.text_input(key=key("expense_amount")).set_value("10.00")
    submit_expense(app)
    assert json.loads(backend.writes[-1].content)["amount"] == "10.00"
    assert any("HTTP 422" in item.value and "body.amount" in item.value for item in app.error)
    assert len(backend.expenses) == 2


def test_editable_currency_mismatch_is_displayed(backend: DemoBackend) -> None:
    app = start()
    app.text_input(key=key("expense_currency")).set_value("USD")
    submit_expense(app)
    assert json.loads(backend.writes[-1].content)["currency"] == "USD"
    assert any(
        "HTTP 400" in item.value and "Currency must match" in item.value for item in app.error
    )


def test_generate_key_and_success_rotation(backend: DemoBackend) -> None:
    app = start()
    original = app.text_input(key=key("expense_key")).value
    app.button(key=key("expense_generate_key")).click().run()
    generated = app.text_input(key=key("expense_key")).value
    assert generated != original and UUID(generated).version == 4
    app.checkbox(key=key("expense_keep_key")).uncheck().run()
    submit_expense(app)
    assert backend.writes[-1].headers["Idempotency-Key"] == generated
    assert app.text_input(key=key("expense_key")).value != generated


def test_failed_write_keeps_key_when_rotation_is_enabled(backend: DemoBackend) -> None:
    app = start()
    app.checkbox(key=key("expense_keep_key")).uncheck().run()
    request_key = app.text_input(key=key("expense_key")).value
    app.text_input(key=key("expense_amount")).set_value("10.00")
    submit_expense(app)
    assert app.text_input(key=key("expense_key")).value == request_key


def test_empty_idempotency_field_omits_header(backend: DemoBackend) -> None:
    app = start()
    app.text_input(key=key("expense_key")).set_value("").run()
    submit_expense(app)
    assert "Idempotency-Key" not in backend.writes[-1].headers


def test_void_refreshes_history_balances_and_plan(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"expense_void:{E10}")).click().run()
    assert not app.exception
    assert backend.writes[-1].url.path == f"/groups/{G1}/expenses/{E10}/void"
    assert all(row["Status"] == "VOID" for row in app.dataframe[1].value.to_dict("records"))
    assert all(
        row["Net Balance"] == '"0.0" INR' for row in app.dataframe[0].value.to_dict("records")
    )
    assert not any(button.label == "Void Expense" for button in app.button)
    assert any(item.value == "HTTP 200" for item in app.success)
    assert any("All balances are settled" in item.value for item in app.success)


def test_void_conflict_is_shown_without_losing_history(backend: DemoBackend) -> None:
    backend.overrides[("POST", f"/groups/{G1}/expenses/{E10}/void")] = (
        409,
        {"detail": "Expense is already void."},
    )
    app = start()
    app.button(key=key(f"expense_void:{E10}")).click().run()
    assert not app.exception
    assert any("HTTP 409" in item.value for item in app.error)
    assert len(app.dataframe[1].value) == 2


def test_group_discovery_dropdown_manual_selection_and_refresh(backend: DemoBackend) -> None:
    app = start()
    assert set(state_for(app).known_groups) == {G1, G2}
    app.selectbox(key=key("known_group", None)).select(G2).run()
    assert app.text_input(key=key("group_id", None)).value == ""
    assert any(header.value == "Work Lunch" for header in app.header)
    assert app.text_input(key=key("expense_currency", G2)).value == "USD"
    app.selectbox(key=key("known_group", None)).select(G1).run()
    assert any(header.value == "Goa Trip Demo" for header in app.header)
    backend.discovered_ids.append(G3)
    backend.groups[G3] = {**deepcopy(GROUP), "id": G3, "name": "New Trip"}
    backend.retained_members[G3] = {U1, U2}
    assert G3 not in state_for(app).known_groups
    app.run()
    assert G3 in state_for(app).known_groups


def test_drafts_and_request_results_are_scoped_to_group_and_backend(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"prepare:{U1}:{U2}")).click().run()
    submit_expense(app)
    app.selectbox(key=key("known_group", None)).select(G2).run()
    assert not app.json
    assert not any("Payment draft" in item.value for item in app.info)
    app.text_input(key="backend_url").set_value("http://other.test:9000").run()
    assert not app.exception
    assert not state_for(app, "http://other.test:9000").payment_drafts
    assert not state_for(app, "http://other.test:9000").last_results


@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadTimeout])
def test_backend_transport_failure_is_visible_and_stops_dependent_reads(
    backend: DemoBackend, error_type: type[httpx.RequestError]
) -> None:
    backend.transport_error = error_type
    app = start()
    assert any(item.value == "Backend unavailable" for item in app.sidebar.error)
    assert app.error and not app.tabs
    assert len(backend.requests) == 3


@pytest.mark.parametrize("status_code", [400, 404, 409, 422, 500])
def test_dashboard_read_errors_keep_page_usable(backend: DemoBackend, status_code: int) -> None:
    backend.overrides[("GET", f"/groups/{G1}/balances")] = (
        status_code,
        {"detail": "Balance read failed."},
    )
    app = start()
    assert any(f"HTTP {status_code}" in item.value for item in app.error)
    assert len(app.tabs) == 4
    assert not backend.writes


def test_manual_missing_group_reports_404(backend: DemoBackend) -> None:
    app = start()
    app.text_input(key=key("group_id", None)).set_value(uid(999)).run()
    assert not app.exception
    assert any("HTTP 404" in item.value for item in app.error)
    assert uid(999) not in state_for(app).known_groups


def test_invalid_backend_url_is_displayed_without_sending_request(backend: DemoBackend) -> None:
    app = start()
    count = len(backend.requests)
    app.text_input(key="backend_url").set_value("not-a-url").run()
    assert not app.exception and app.error
    assert len(backend.requests) == count


def test_group_without_active_members_keeps_history_but_has_no_expense_form(
    backend: DemoBackend,
) -> None:
    backend.groups[G1]["members"] = []
    app = start()
    assert not any(button.label == "Record Expense" for button in app.button)
    assert any("Add an active member" in item.value for item in app.info)
    assert len(app.dataframe[1].value) == 2


def submit(app: AppTest, label: str) -> AppTest:
    next(button for button in app.button if button.label == label).click().run()
    assert not app.exception
    return app


def test_payment_draft_prefills_once_and_keeps_manual_edits(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"prepare:{U1}:{U2}")).click().run()
    assert app.selectbox(key=key("settlement_from")).value == U1
    assert app.selectbox(key=key("settlement_to")).value == U2
    assert app.text_input(key=key("settlement_amount")).value == "50.2"
    assert app.text_input(key=key("settlement_currency")).value == "INR"
    app.text_input(key=key("settlement_amount")).set_value("25.0")
    submit(app, "Record Settlement")
    assert json.loads(backend.writes[-1].content)["amount"] == "25.0"


def test_settlement_replay_and_conflict_preserve_exact_response(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"prepare:{U1}:{U2}")).click().run()
    submit(app, "Record Settlement")
    snapshot = state_for(app).last_results[(G1, "settlement")].body
    assert not state_for(app).payment_drafts
    submit(app, "Record Settlement")
    assert len(backend.settlements) == 1
    assert state_for(app).last_results[(G1, "settlement")].body == snapshot
    assert any("All balances are settled" in item.value for item in app.success)
    app.text_input(key=key("settlement_amount")).set_value("51.0")
    submit(app, "Record Settlement")
    assert len(backend.settlements) == 1
    assert any("HTTP 409" in item.value for item in app.error)
    history = next(frame.value for frame in app.dataframe if "Recorded At" in frame.value.columns)
    assert history.to_dict("records")[0]["Amount"] == '"50.2" INR'


@pytest.mark.parametrize(
    ("field", "value", "status"), [("amount", "10.00", 422), ("currency", "USD", 400)]
)
def test_settlement_validation_errors_preserve_text_and_key(
    backend: DemoBackend, field: str, value: str, status: int
) -> None:
    app = start()
    app.checkbox(key=key("settlement_keep_key")).uncheck().run()
    request_key = app.text_input(key=key("settlement_key")).value
    app.text_input(key=key("settlement_amount")).set_value("10.0")
    app.text_input(key=key(f"settlement_{field}")).set_value(value)
    submit(app, "Record Settlement")
    assert json.loads(backend.writes[-1].content)[field] == value
    assert any(f"HTTP {status}" in item.value for item in app.error)
    assert app.text_input(key=key("settlement_key")).value == request_key


def test_settlement_key_generation_rotation_and_optional_header(backend: DemoBackend) -> None:
    app = start()
    original = app.text_input(key=key("settlement_key")).value
    app.button(key=key("settlement_generate_key")).click().run()
    generated = app.text_input(key=key("settlement_key")).value
    assert generated != original and UUID(generated).version == 4
    app.checkbox(key=key("settlement_keep_key")).uncheck().run()
    app.text_input(key=key("settlement_amount")).set_value("50.2")
    submit(app, "Record Settlement")
    assert backend.writes[-1].headers["Idempotency-Key"] == generated
    assert app.text_input(key=key("settlement_key")).value != generated
    app.text_input(key=key("settlement_key")).set_value("").run()
    submit(app, "Record Settlement")
    assert "Idempotency-Key" not in backend.writes[-1].headers


def test_inactive_draft_member_blocks_submission_and_can_be_cleared(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key(f"prepare:{U1}:{U2}")).click().run()
    backend.groups[G1]["members"] = [USERS[0], USERS[2]]
    app.run()
    assert not app.exception
    assert any("inactive member" in item.value for item in app.error)
    assert not any(button.label == "Record Settlement" for button in app.button)
    app.button(key=key("settlement_clear_draft")).click().run()
    assert not app.exception and not state_for(app).payment_drafts
    assert any(button.label == "Record Settlement" for button in app.button)
    assert not backend.writes


def test_create_user_refreshes_users_and_shows_status(backend: DemoBackend) -> None:
    app = start()
    app.text_input(key=key("user_name", None)).set_value("Neha")
    app.text_input(key=key("user_email", None)).set_value("neha@example.com")
    submit(app, "Create User")
    assert json.loads(backend.writes[-1].content) == {"name": "Neha", "email": "neha@example.com"}
    table = next(frame.value for frame in app.dataframe if "Email" in frame.value.columns)
    assert table.to_dict("records")[-1]["Name"] == "Neha"
    assert state_for(app).last_results[(None, "user")].status_code == 201


def test_duplicate_email_is_displayed(backend: DemoBackend) -> None:
    backend.overrides[("POST", "/users")] = (409, {"detail": "Email is already used."})
    app = start()
    submit(app, "Create User")
    assert any("HTTP 409" in item.value and "Email" in item.value for item in app.error)


def test_cross_group_balances_stay_separate_by_currency(backend: DemoBackend) -> None:
    backend.overrides[("GET", f"/users/{U1}/balances")] = (
        200,
        [
            BALANCES[0],
            {**BALANCES[0], "group_id": G2, "currency": "USD", "net_balance": "75.0"},
        ],
    )
    app = start()
    assert any(item.value == "INR Balances" for item in app.subheader)
    assert any(item.value == "USD Balances" for item in app.subheader)
    frames = [
        frame.value.to_dict("records")
        for frame in app.dataframe
        if "Group ID" in frame.value.columns
    ]
    assert len(frames) == 2 and all(len(frame) == 1 for frame in frames)
    assert frames[0][0]["Net Balance"] == '"-50.2" INR'
    assert frames[1][0]["Net Balance"] == '"75.0" USD'
    assert any(request.url.path == f"/users/{U1}" for request in backend.requests)


def test_create_group_updates_selection_and_known_ids(backend: DemoBackend) -> None:
    app = start()
    app.text_input(key=key("group_name", None)).set_value("Office Lunch")
    app.text_input(key=key("group_currency", None)).set_value("USD")
    app.multiselect(key=key("group_members", None)).set_value([U1, U3])
    submit(app, "Create Group")
    assert json.loads(backend.writes[-1].content) == {
        "name": "Office Lunch",
        "currency": "USD",
        "member_ids": [U1, U3],
    }
    assert app.selectbox(key=key("known_group", None)).value == G3
    assert state_for(app).known_groups[G3] == "Office Lunch"
    assert app.text_input(key=key("expense_currency", G3)).value == "USD"


def test_add_and_remove_zero_balance_member_refreshes_active_choices(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key("member_add")).click().run()
    assert not app.exception
    assert f"Meera (ID {U3})" in app.selectbox(key=key("expense_payer")).options
    app.selectbox(key=key("member_to_remove")).select(U3).run()
    app.button(key=key("member_remove")).click().run()
    assert not app.exception
    assert f"Meera (ID {U3})" not in app.selectbox(key=key("expense_payer")).options
    assert state_for(app).last_results[(G1, "member")].status_code == 204
    assert app.dataframe[0].value.to_dict("records")[2]["Membership"] == "Inactive"


def test_remove_member_with_debt_displays_backend_conflict(backend: DemoBackend) -> None:
    app = start()
    app.button(key=key("member_remove")).click().run()
    assert not app.exception
    assert any("HTTP 409" in item.value and "non-zero" in item.value for item in app.error)
    assert f"Asha (ID {U1})" in app.selectbox(key=key("expense_payer")).options


def test_empty_database_can_create_first_user_and_group(backend: DemoBackend) -> None:
    backend.users.clear()
    backend.groups.clear()
    backend.discovered_ids.clear()
    backend.expenses.clear()
    app = start()
    assert len(app.tabs) == 4
    app.text_input(key=key("user_name", None)).set_value("First User")
    app.text_input(key=key("user_email", None)).set_value("first@example.com")
    submit(app, "Create User")
    app.text_input(key=key("group_name", None)).set_value("First Group")
    app.multiselect(key=key("group_members", None)).set_value([U1])
    submit(app, "Create Group")
    assert any(header.value == "First Group" for header in app.header)
    assert not any("Could not load group" in item.value for item in app.error)
