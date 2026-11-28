# Quickstart

Needs Python 3.11 or newer. Run all PowerShell commands from the project root folder.
For design choices and algorithms, read [PROGRESS.md](PROGRESS.md).

## 1. Setup (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.database
python seed.py
```

If PowerShell blocks `Activate.ps1`, use `.\.venv\Scripts\python.exe` instead of `python` in every command.

## 2. Run the Backend and UI

Terminal 1, start FastAPI:

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open Swagger UI at `http://127.0.0.1:8000/docs`.
Starting the server creates missing tables automatically without wiping saved data.

Streamlit builds a browser UI from Python code. All four tabs are ready: Group Dashboard, Expenses, Settlements, and Users and Groups.

Terminal 2, start Streamlit from the same project folder:

```powershell
.\.venv\Scripts\Activate.ps1
# Optional. This is already the default backend URL.
$env:API_BASE_URL = "http://127.0.0.1:8000"
streamlit run ui/app.py
```

Open the UI at `http://127.0.0.1:8501`. The backend stays on port `8000`.
If activation is blocked, use `.\.venv\Scripts\python.exe -m streamlit run ui/app.py`.
The client uses an explicit URL first, then `API_BASE_URL`, then `http://127.0.0.1:8000`.

## 3. Live Demo Guide

### Seeded Data (`Goa Trip Demo`, INR)

`python seed.py` adds 4 users (Asha, Kabir, Meera, Ravi), 3 expenses (EQUAL taxi `1200.5`, EXACT stay `4800.0`, PERCENTAGE dinner `3000.5`), and 1 partial payment (Ravi paid Kabir `500.0`). Check the terminal output for the exact user and group IDs.

Starting balances:

| User | Balance (INR) |
|---|---:|
| Asha | -899.8 |
| Kabir | 2499.8 |
| Meera | 600.3 |
| Ravi | -2200.3 |

Suggested payments from `GET /groups/{group_id}/simplify`:
1. Ravi pays Kabir `2200.3`
2. Asha pays Meera `600.3`
3. Asha pays Kabir `299.5`

Demo order in Swagger:
1. Run `GET /groups/{group_id}`, `/expenses`, `/balances`, and `/simplify`.
2. Add an expense with an `Idempotency-Key` header, send the same request again (returns the saved answer without double-charging), then void it using `POST /groups/{group_id}/expenses/{expense_id}/void`.
3. Record all 3 suggested payments via `POST /groups/{group_id}/settlements` using a different `Idempotency-Key` for each payment.
4. Check `/balances` (all `"0.0"`) and `/simplify` (returns `[]`).

### Streamlit Demo

1. Check the sidebar connection and select the group ID printed by `python seed.py` (default `1`). Quick Refresh discovers groups and reloads balances, history, and the settlement plan.
2. Open Group Dashboard to review member balances. Prepare Payment fills the Settlements form without sending a payment. Review the sender, recipient, and amount, then click Record Settlement.
3. Open Expenses, choose EQUAL, EXACT, or PERCENTAGE, and enter money and percentages as text.
4. Keep Same Key checked, record an expense twice, and compare the `HTTP 201` responses and saved JSON. Change its amount with the same key to show `HTTP 409`. Generate New Key starts another request.
5. Send `10.00` to show `HTTP 422`, or change currency to show `HTTP 400`. Void an active expense to refresh its status, balances, and plan.
6. Open Users and Groups to create users and groups, check a user's balances by currency, and add or remove members. Removing a member with a non-zero balance shows the backend error. A newly created group becomes the active group.
7. Record the remaining suggested payments in Settlements, then check that the Dashboard balances are all `"0.0"` and the plan is empty.

If no groups exist yet, use Users and Groups to create the first user and group.

### Input Rules

- Put decimal money and percentages in quotes (like `"100.5"` or `"33.33"`). Whole numbers also work.
- Money allows at most 1 decimal place (`"10.00"` is rejected) and always comes back in quotes like `"10.0"`.
- Expense totals must be above `0`; exact shares can be `"0.0"`; percentages must add up to `100`.

### Copy-Paste JSON Payloads

`EQUAL` expense (`POST /groups/{group_id}/expenses`, header `Idempotency-Key: demo-lunch`):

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

`EXACT` expense:

```json
{
  "payer_id": 1,
  "amount": "100.5",
  "currency": "INR",
  "description": "Groceries",
  "split_type": "EXACT",
  "participants": [{"user_id": 1, "amount": "60.5"}, {"user_id": 2, "amount": "40.0"}]
}
```

`PERCENTAGE` expense:

```json
{
  "payer_id": 1,
  "amount": "100.5",
  "currency": "INR",
  "description": "Dinner",
  "split_type": "PERCENTAGE",
  "participants": [{"user_id": 1, "percentage": "60"}, {"user_id": 2, "percentage": "40"}]
}
```

Settlement (`POST /groups/{group_id}/settlements`, header `Idempotency-Key: settle-1`):

```json
{
  "from_user_id": 4,
  "to_user_id": 2,
  "amount": "2200.3",
  "currency": "INR"
}
```

## 4. Reset or Use a Practice Database

Default database file: `sqlite:///./expense_app.db`.
Running `python seed.py` again is safe and keeps any payments or voids you already made.

Wipe everything and reseed fresh (stop Uvicorn first):

```powershell
python -m app.database --reset
python seed.py
```

Practice on a separate database file so `expense_app.db` stays untouched:

```powershell
$env:DATABASE_URL = "sqlite:///./rehearsal.db"
python -m app.database
python seed.py
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Go back to the default database when done:

```powershell
Remove-Item Env:DATABASE_URL
```

## 5. Run Tests and Code Checks

Tests use temporary files and never touch `expense_app.db`.
The live UI test starts and stops its own seeded FastAPI server on a free local port. It needs no manually running server.

```powershell
python -m pytest
python -m pytest tests/test_seed.py -q
python -m pytest tests/test_ui_client.py -q
python -m pytest tests/test_ui_app.py -q
python -m pytest tests/test_ui_live.py -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

## 6. HTTP Status Codes

| Code | Meaning |
|---|---|
| `201` | Created a new user, group, expense, or settlement |
| `200` | Read succeeded, or expense was voided |
| `204` | Member removed from group (empty response) |
| `400` | Rule broken (wrong split total, wrong currency, leaving with non-zero balance) |
| `404` | User, group, or expense not found |
| `409` | Conflict (email already used, two edits collided, same retry key used with different data) |
| `422` | Bad input format (extra decimal places, missing or unknown JSON field) |
| `500` | Unexpected server error (logged on the server, hides database details) |

## 7. Python + SQLAlchemy + FastAPI Cheat Sheet

```python
from fastapi import Depends, FastAPI
from sqlalchemy import create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

# 1. Connect to SQLite and create a session maker
# In app/database.py, we also turn on foreign keys and explicit BEGIN transactions.
engine = create_engine("sqlite:///./expense_app.db")
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


# 2. Define a database table
class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


# 3. Save inside a transaction (commits if it works, undoes everything if it fails)
# Each retry in our services opens a brand-new session so stale data is never reused.
with SessionLocal.begin() as session:
    session.add(User(name="Asha"))

# 4. Read rows from a table
with SessionLocal() as session:
    users = session.scalars(select(User).order_by(User.id)).all()

# 5. Connect a FastAPI URL to a service class
app = FastAPI()


def get_user_service():
    return UserService(SessionLocal)


@app.get("/users/{user_id}")
def get_user(user_id: int, service=Depends(get_user_service)):
    return service.get(user_id)
```
