# Quickstart

Python 3.11 or newer, verified with Python 3.12.4. Run commands from the project root.
The backend includes all 15 MVP endpoints and a repeatable four-person demo.

## Setup (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.database
python seed.py
```

Default database: `sqlite:///./expense_app.db`, relative to the current working directory.
Optional override: `$env:DATABASE_URL = "sqlite:///./demo.db"` before running a command.
Remove the override with `Remove-Item Env:DATABASE_URL`.
If activation is unavailable, replace `python` with `.\.venv\Scripts\python.exe` in each command.

## Reset the demo

Stop Uvicorn first. This deletes all application data in the configured database.

```powershell
python -m app.database --reset
python seed.py
```

Initialization creates missing tables and preserves existing data. `create_all()` does not migrate
existing tables; use reset during local schema development.

## Tests and checks

```powershell
python -m pytest
python -m pytest tests/test_seed.py -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m pip check
```

Tests use temporary SQLite files and do not open or reset `expense_app.db`.
Ruff targets Python 3.11. Mypy uses strict mode for `app/`, `tests/`, and `seed.py`.
Pytest filters only Starlette's deprecation of the requested `httpx` test backend; other warnings fail.

## Money and splits

Send fractional money and percentages as quoted JSON strings, for example `"100.5"` and `"33.33"`.
Whole integers are also accepted. Money allows one decimal place; `"10.00"` is rejected.
Expense totals must be positive. Exact shares may be zero. Percentages range from 0 to 100 and must
sum to 100; their precision is independent of money precision. Money is serialized as strings such
as `"10.0"`. The maximum amount is `"922337203685477580.7"`, based on SQLite integer storage.

`to_units("100.5")` returns `1005`; `format_units(-1005)` returns `"-100.5"`.

Change `SCALE` only in `app/domain/money.py` to support two decimal places with `SCALE = 100`.
Existing stored amounts require rescaling or a local reset when the scale changes.

## Debt simplification

Negative balances mean the user owes money; positive balances mean the user is owed money.
The deterministic planner uses exact pairs and two heaps in O(N log N) time and O(N) space.
Unsettled groups need at most K - 1 transfers for K nonzero balances; settled groups return an empty
plan. Global minimum count is not guaranteed.
Plans do not record payments; use `POST /groups/{group_id}/settlements` for actual payments.
`BalanceService.reconcile(group_id)` independently checks the ledger against materialized balances.

## API demo

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open Swagger UI: <http://127.0.0.1:8000/docs>.
Startup creates missing tables through the application lifespan. It preserves existing data.
Uvicorn uses one process by default; no extra workers are needed for the demo.

Create users with `POST /users`, then create a group with `name`, `currency`, and `member_ids`.
Use the returned user IDs in expense payloads. For example, if users 1 and 2 belong to the group,
send this to `POST /groups/{group_id}/expenses` with `Idempotency-Key: demo-lunch`:

```json
{
  "payer_id": 1,
  "amount": "100.5",
  "currency": "INR",
  "description": "Lunch",
  "split_type": "EQUAL",
  "participants": [{"user_id": 1}, {"user_id": 2}]
}
```

For EXACT, each participant supplies `amount`. For PERCENTAGE, each supplies `percentage`.
Omit the unused fields. Send `from_user_id`, `to_user_id`, `amount`, and matching `currency` to
`POST /groups/{group_id}/settlements`; it accepts the same optional idempotency header.
The `/simplify` response has `from_user_id`, `to_user_id`, and quoted `amount` for each suggested payment.

Creates return 201, reads and voids return 200, and successful membership removal returns 204.
Errors use 422 for schema validation, 400 for business rules, 404 for missing records, 409 for
conflicts, and 500 for internal failures. Validation errors return field locations and messages;
internal responses omit database details.

## Seed scenario and demo order

`python seed.py` creates Asha, Kabir, Meera, and Ravi in the `Goa Trip Demo` group:
an EQUAL airport taxi (`1200.5`), EXACT accommodation (`4800.0`), and PERCENTAGE dinner/activities
(`3000.5`). Ravi pays Kabir `500.0` as a partial settlement. The script prints actual IDs and plans.

On a fresh database, the final balances in INR are:

| User | Net balance |
|---|---:|
| Asha | -899.8 |
| Kabir | 2499.8 |
| Meera | 600.3 |
| Ravi | -2200.3 |

Suggested payments: Ravi to Kabir `2200.3`, Asha to Meera `600.3`, and Asha to Kabir `299.5`.
In Swagger, inspect group details, expense history, balances, and `/simplify`, then record those
payments through `/settlements`. Verify every balance is `"0.0"` and `/simplify` returns `[]`.
Use the group's currency in each payment and a distinct `Idempotency-Key` for each real transfer.

Reruns reuse demo users and the group, resume interrupted runs, and preserve later expenses/voids.
Stable keys prevent duplicate charges. The reserved group name must match the demo's four retained
members and INR currency; conflicts leave existing data unchanged. Use an explicit reset or a fresh
`DATABASE_URL` when you need the original scenario again.

## Ten-line syntax reference

These are reference snippets, not one executable program. API service injection is shown in lines 7-8.

```text
class Base(DeclarativeBase): pass  # Shared table metadata.
engine = create_engine("sqlite:///./expense_app.db")  # Use the configured app engine in real code.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
class User(Base): __tablename__ = "users"; id: Mapped[int] = mapped_column(primary_key=True)
def get_db() -> Generator[Session, None, None]:  # One session per request.
    with SessionLocal() as session: yield session
def get_user(user_id: PathId, users: Annotated[UserService, Depends(get_users)]) -> UserData:
    return users.get(user_id)
with SessionLocal.begin() as session: session.add(User(name="Asha", email="asha@example.com"))
users = session.scalars(select(User).order_by(User.id)).all()  # Repository query pattern.
```

`app/database.py` adds foreign-key enforcement and explicit SQLite transactions to the engine.
Services own transaction boundaries; `get_db()` only yields and closes the session.
Routes inject services from the app's session factory so each transaction retry can use a fresh session.
The transaction context commits on success and rolls back on exception.

Transaction behavior and interview tradeoffs: [PROGRESS.md](PROGRESS.md).
