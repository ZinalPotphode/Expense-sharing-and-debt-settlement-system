# Expense Sharing and Debt Settlement System

A multi-layered expense-sharing and debt-settlement application built with FastAPI, SQLAlchemy 2.0, PostgreSQL, and Streamlit. It uses exact integer accounting, deterministic split and debt-simplification algorithms, optimistic concurrency control, and idempotent writes.

## Key Features

- **Exact Integer Accounting:** Stores all monetary values as signed 64-bit integer minor units (`BigInteger`, configurable `SCALE = 10`) to prevent binary floating-point rounding drift. Group balances always sum to zero.
- **Pluggable Split Strategies:** Supports `EQUAL`, `EXACT`, and `PERCENTAGE` splits via an extensible `SplitStrategyFactory`. Leftover minor units are allocated deterministically using the Largest Remainder (Hamilton) Method with UUID tie-breaking.
- **Deterministic Debt Simplification:** Clears group balances in `O(N log N)` time and `O(N)` space using an `O(N)` exact-opposite pre-pass followed by a greedy two-heap algorithm, producing at most `N - 1` transfers.
- **Append-Only Ledger and Safe Voids:** Expenses are never edited or deleted. Voiding an expense marks it `VOID` with a UTC timestamp and atomically applies exact opposite balance deltas.
- **Concurrency and Idempotency:** Protects group mutations with Optimistic Concurrency Control (`groups.version`), PostgreSQL `SQLSTATE` contention detection, and bounded exponential backoff with random jitter. Write endpoints support `Idempotency-Key` headers backed by SHA-256 request fingerprinting and stored `JSONB` response snapshots.
- **UUIDv7 Identifiers:** Uses time-ordered 128-bit UUIDv7 primary keys across all tables for sequential PostgreSQL B-tree inserts and deterministic ordering.
- **Multi-Currency Separation:** Each group operates in a fixed 3-letter ISO currency (`INR`, `USD`, etc.). Cross-group user balances are always displayed separately per currency.
- **Observability and API Hygiene:** Includes `GET /health` database readiness checks, `limit`/`offset` pagination, structured JSON logging to `stdout`, `X-Request-ID` correlation headers, and explicit `CORSMiddleware`.
- **Streamlit UI:** Four-tab interface (Group Dashboard, Expenses, Settlements, Users and Groups) with KPI metrics, one-click settlement drafts, expense filters, safe client retries, and an opt-in Developer Mode for inspecting UUIDs, idempotency keys, and raw API JSON.

## Tech Stack

- **Backend:** Python 3.11+ (<3.15), FastAPI, Pydantic v2, Uvicorn
- **Database:** PostgreSQL, SQLAlchemy 2.0, `psycopg` v3, Alembic, `uuid6`
- **Frontend:** Streamlit, HTTPX
- **Tooling & Testing:** Poetry, Pytest, Ruff, Mypy (strict mode)

## Project Structure

```text
.
├── alembic/                 # Database migration scripts and Alembic env
├── app/
│   ├── api/                 # FastAPI routers, Pydantic schemas, dependencies, error handlers
│   ├── domain/              # Money math, split strategies, debt simplification, UUIDv7, errors
│   ├── repositories/        # SQLAlchemy queries for users, groups, ledger, balances, idempotency
│   ├── services/            # Transactional workflows, TransactionRunner, DTOs, reconciliation
│   ├── database.py          # PostgreSQL engine, connection pool, init/reset CLI
│   ├── logging_config.py    # Structured JSON formatter and request_id ContextVar
│   ├── main.py              # FastAPI app factory, CORS, and X-Request-ID middleware
│   └── models.py            # SQLAlchemy 2.0 ORM models and constraints
├── docs/
│   ├── QUICKSTART.md        # Setup, demo walkthrough, and sample payloads
│   └── PROGRESS.md          # Phase-by-phase build log and engineering tradeoffs
├── tests/                   # Unit, DB, transaction, API, seed, mock UI, and live UI tests
├── ui/
│   ├── api_client.py        # Typed HTTPX client with safe bounded retries
│   ├── app.py               # Streamlit entrypoint, sidebar, health check, Developer Mode
│   └── views/               # Dashboard, Expenses, Settlements, Users and Groups screens
├── alembic.ini
├── pyproject.toml
└── seed.py                  # Repeatable four-person Goa Trip Demo seeder
```

## Quick Setup (PowerShell)

Ensure PostgreSQL is running locally on `127.0.0.1:5432` with role `expense` (password `expense`) and two databases: `expense_app` and `expense_test`.

```powershell
# 1. Install dependencies
poetry install

# 2. Run database migrations
poetry run alembic upgrade head

# 3. Seed the repeatable demo dataset (Goa Trip Demo)
poetry run python seed.py
```

### Run the Application

Terminal 1 (FastAPI backend on port `8000`):

```powershell
poetry run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 (Streamlit UI on port `8501`):

```powershell
poetry run streamlit run ui/app.py
```

Reset the databse

```powershell
poetry run python -m app.database --reset
poetry run python seed.py
```

- **Streamlit UI:** `http://127.0.0.1:8501`
- **Swagger UI:** `http://127.0.0.1:8000/docs`

### Environment Variables (Optional Defaults)

| Variable | Default |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_app` |
| `TEST_DATABASE_URL` | `postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_test` |
| `CORS_ALLOW_ORIGINS` | `http://127.0.0.1:8501,http://localhost:8501` |
| `API_BASE_URL` | `http://127.0.0.1:8000` |

## API Endpoints (17 Routes)

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Database readiness probe (`200` or `503`) |
| `POST` | `/users` | Register a user (case-insensitive unique email) |
| `GET` | `/users` | List users (`limit`, `offset`) |
| `GET` | `/users/{user_id}` | Get user details |
| `POST` | `/groups` | Create a group with initial members and currency |
| `GET` | `/groups` | List groups with active members (`limit`, `offset`) |
| `GET` | `/groups/{group_id}` | Get group details and active members |
| `POST` | `/groups/{group_id}/members` | Add or reactivate a group member |
| `DELETE` | `/groups/{group_id}/members/{user_id}` | Soft-remove a member (requires `0.0` balance) |
| `POST` | `/groups/{group_id}/expenses` | Record an expense (`Idempotency-Key` supported) |
| `GET` | `/groups/{group_id}/expenses` | List group expenses (`limit`, `offset`) |
| `POST` | `/groups/{group_id}/expenses/{expense_id}/void` | Void an active expense and reverse balances |
| `GET` | `/groups/{group_id}/balances` | Read materialized net balances for a group |
| `GET` | `/users/{user_id}/balances` | Read a user's balances across groups by currency |
| `GET` | `/groups/{group_id}/simplify` | Compute minimal greedy settlement transfer plan |
| `POST` | `/groups/{group_id}/settlements` | Record a real payment (`Idempotency-Key` supported) |
| `GET` | `/groups/{group_id}/settlements` | List group settlements (`limit`, `offset`) |

## Testing and Code Quality

Tests run exclusively against `expense_test` (`TEST_DATABASE_URL`) and never modify `expense_app`. The live UI test spawns and tears down its own seeded Uvicorn server automatically.

```powershell
poetry run pytest
poetry run ruff check .
poetry run ruff format --check .
poetry run mypy
```

## Documentation

- [docs/QUICKSTART.md](docs/QUICKSTART.md): Step-by-step setup, demo guide, database reset commands, and sample JSON payloads.
- [docs/PROGRESS.md](docs/PROGRESS.md): Complete engineering log, architecture decisions, and design tradeoffs across all phases.
````[cite: 2, 3]