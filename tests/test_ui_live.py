"""Run the complete UI workflow against a seeded API using a temporary database."""

import os
import signal
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from time import sleep

import pytest
from streamlit.testing.v1 import AppTest

from ui.api_client import ApiClient, ApiResult
from ui.views import ViewState

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def live_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ApiClient]:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'live.db').as_posix()}"
    subprocess.run(
        [sys.executable, "seed.py"],
        cwd=PROJECT_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("API_BASE_URL", base_url)
    log_path = tmp_path / "api.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        try:
            with ApiClient(base_url, timeout_seconds=2) as api:
                for _ in range(30):
                    if api.list_users().ok:
                        break
                    if process.poll() is not None:
                        pytest.fail(f"Test API exited: {log_path.read_text(encoding='utf-8')}")
                    sleep(1)
                else:
                    pytest.fail(f"Test API did not start: {log_path.read_text(encoding='utf-8')}")
                yield api
        finally:
            if process.poll() is None:
                try:
                    if sys.platform == "win32":
                        process.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        process.terminate()
                    process.wait(timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    if sys.platform == "win32":
                        # Stop only this test's process tree, including the venv launcher child.
                        subprocess.run(
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            check=True,
                            capture_output=True,
                            timeout=10,
                        )
                    else:
                        process.kill()
                    process.wait(timeout=10)
            with socket.socket() as probe:
                probe.settimeout(1)
                assert probe.connect_ex(("127.0.0.1", port)) != 0, "Test API still listening."


def _key(api: ApiClient, name: str, group_id: int | None = 1) -> str:
    return f"{api.base_url}:{group_id if group_id is not None else 'global'}:{name}"


def _submit(app: AppTest, label: str) -> None:
    next(button for button in app.button if button.label == label).click().run()
    assert not app.exception


def _result(
    app: AppTest, api: ApiClient, operation: str, group_id: int | None = 1
) -> ApiResult[object]:
    state: object = app.session_state[f"demo:{api.base_url}"]
    assert isinstance(state, ViewState)
    return state.last_results[(group_id, operation)]


def test_seeded_live_ui_lifecycle(live_api: ApiClient) -> None:
    api = live_api
    app = AppTest.from_file(str(PROJECT_ROOT / "ui" / "app.py"), default_timeout=20).run()
    assert not app.exception and len(app.tabs) == 4
    initial = api.get_group_balances(1).data
    assert initial is not None
    assert [row.net_balance for row in initial] == ["-899.8", "2499.8", "600.3", "-2200.3"]

    for index, split_type in enumerate(("EQUAL", "EXACT", "PERCENTAGE"), start=1):
        app.selectbox(key=_key(api, "expense_split_type")).select(split_type).run()
        app.text_input(key=_key(api, "expense_key")).set_value(f"live-{split_type}").run()
        app.text_input(key=_key(api, "expense_description")).set_value(f"Live {split_type}")
        app.text_input(key=_key(api, "expense_amount")).set_value(
            "100.5" if split_type == "EQUAL" else "20.0"
        )
        for user_id in range(1, 5):
            if split_type == "EXACT":
                app.text_input(key=_key(api, f"expense_exact:{user_id}")).set_value("5.0")
            elif split_type == "PERCENTAGE":
                app.text_input(key=_key(api, f"expense_percentage:{user_id}")).set_value(
                    str(user_id * 10)
                )
        _submit(app, "Record Expense")
        assert _result(app, api, "expense").status_code == 201
        history = api.list_expenses(1).data
        assert history is not None and len(history) == 3 + index
        expense_id = history[-1].id
        if split_type == "EQUAL":
            snapshot = _result(app, api, "expense").body
            _submit(app, "Record Expense")
            assert _result(app, api, "expense").body == snapshot
            app.text_input(key=_key(api, "expense_amount")).set_value("101.0")
            _submit(app, "Record Expense")
            assert _result(app, api, "expense").status_code == 409
        app.button(key=_key(api, f"expense_void:{expense_id}")).click().run()
        assert not app.exception and _result(app, api, "void").status_code == 200
    assert api.get_group_balances(1).data == initial

    app.text_input(key=_key(api, "expense_key")).set_value("live-invalid").run()
    app.text_input(key=_key(api, "expense_amount")).set_value("10.00")
    _submit(app, "Record Expense")
    assert _result(app, api, "expense").status_code == 422
    app.text_input(key=_key(api, "expense_amount")).set_value("10.0")
    app.text_input(key=_key(api, "expense_currency")).set_value("USD")
    _submit(app, "Record Expense")
    assert _result(app, api, "expense").status_code == 400

    app.text_input(key=_key(api, "user_name", None)).set_value("Neha")
    app.text_input(key=_key(api, "user_email", None)).set_value("neha.live@example.com")
    _submit(app, "Create User")
    assert _result(app, api, "user", None).status_code == 201
    app.button(key=_key(api, "member_remove")).click().run()
    assert not app.exception and _result(app, api, "member").status_code in (400, 409)
    app.selectbox(key=_key(api, "member_to_add")).select(5).run()
    app.button(key=_key(api, "member_add")).click().run()
    assert not app.exception and _result(app, api, "member").status_code == 201
    app.selectbox(key=_key(api, "member_to_remove")).select(5).run()
    app.button(key=_key(api, "member_remove")).click().run()
    assert not app.exception and _result(app, api, "member").status_code == 204

    app.text_input(key=_key(api, "group_name", None)).set_value("Work Lunch")
    app.text_input(key=_key(api, "group_currency", None)).set_value("USD")
    app.multiselect(key=_key(api, "group_members", None)).set_value([1, 2])
    _submit(app, "Create Group")
    assert _result(app, api, "group", None).status_code == 201
    assert app.number_input[0].value == 2
    app.text_input(key=_key(api, "expense_amount", 2)).set_value("10.0")
    _submit(app, "Record Expense")
    assert _result(app, api, "expense", 2).status_code == 201
    balances = api.get_user_balances(1).data
    assert balances is not None
    assert {row.currency: row.net_balance for row in balances} == {"INR": "-899.8", "USD": "5.0"}
    assert {item.value for item in app.subheader} >= {"INR Balances", "USD Balances"}

    app.number_input[0].set_value(1).run()
    plan = api.simplify_group(1).data
    assert plan is not None and len(plan) == 3
    for index, transfer in enumerate(plan):
        history_before = api.list_settlements(1).data
        assert history_before is not None
        app.button(
            key=_key(api, f"prepare:{transfer.from_user_id}:{transfer.to_user_id}")
        ).click().run()
        assert not app.exception
        assert app.text_input(key=_key(api, "settlement_amount")).value == transfer.amount
        assert api.list_settlements(1).data == history_before
        _submit(app, "Record Settlement")
        assert _result(app, api, "settlement").status_code == 201
        if index == 0:
            snapshot = _result(app, api, "settlement").body
            _submit(app, "Record Settlement")
            assert _result(app, api, "settlement").body == snapshot
        payments = api.list_settlements(1).data
        assert payments is not None and len(payments) == len(history_before) + 1
    final = api.get_group_balances(1).data
    assert final is not None and all(row.net_balance == "0.0" for row in final)
    assert api.simplify_group(1).data == []
    assert any("All balances are settled" in item.value for item in app.success)
    other_group = api.get_group_balances(2).data
    assert other_group is not None and [row.net_balance for row in other_group] == ["5.0", "-5.0"]
