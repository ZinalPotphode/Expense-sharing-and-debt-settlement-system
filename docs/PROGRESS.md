```markdown
# Progress and Design Tradeoffs

Completed: backend Phases 1 to 6, UI Phases 7A to 7C, and production-readiness upgrades Phases 8 to 11 (Poetry, PostgreSQL + Alembic, UUIDv7 primary keys, 17 HTTP endpoints, structured JSON logging, CORS, retry backoff with jitter, and the upgraded four-tab Streamlit UI).
Progress timestamps use Asia/Calcutta (UTC+05:30). Stored application timestamps use UTC.

---

## Phase 1: Project Layout and Database

Sets up the folder structure, Python dependencies, initial SQLite database connection, and all eight database tables.

**Files Built:**
- `app/` packages (`domain`, `repositories`, `services`, `api`): Separates business rules, database queries, workflows, and HTTP routes.
- `app/database.py`: Database connection setup, session factory (`SessionLocal`), table setup (`init_db()`), and local init/reset CLI.
- `app/models.py`: All eight database tables (`User`, `Group`, `GroupMember`, `Expense`, `ExpenseSplit`, `GroupMemberBalance`, `Settlement`, `IdempotencyRecord`).
- `pyproject.toml`, `.gitignore`: Code quality config and git ignores.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: Setup guide and design log.

**How It Works:**
- **Exact money storage:** Money is never stored as floating-point numbers. Every amount is stored as a whole number of minor units (for example, `100.5` is stored as `1005` at `SCALE = 10`). Positive balances mean the group owes that user; negative balances mean the user owes the group.
  - *How it's done:* Integer `units` columns on ledger tables and `net_balance` on `group_member_balances`, so changing the decimal scale later never requires renaming columns.
- **Safe table links:** Expenses, settlements, and balances must link to real group members. Old ledger rows are never automatically deleted if something else changes, and expenses track whether they are `ACTIVE` or `VOID` along with a void timestamp.
  - *How it's done:* Composite foreign keys pointing to `group_members`, no `ON DELETE CASCADE` on ledger tables, check constraints keeping `ACTIVE`/`VOID` status and timestamps consistent, and indexes on `(group_id, id)` and `user_id`.
- **Built-in concurrency and retry fields:** Every group keeps a `version` number to stop overlapping edits from overwriting each other. A separate table saves each request's retry key, a fingerprint of the request, and the saved answer so network retries never double-charge.
  - *How it's done:* `groups.version` integer column and `idempotency_records` table with a `UNIQUE (group_id, operation, key)` constraint.

**Key Tradeoffs:**
- **Whole-number minor units over floating-point numbers (`float`):** Binary floats cause rounding errors like `0.1 + 0.2 != 0.3`. Whole numbers keep every balance exact.
- **Ledger tables + summary balance table over scanning full history:** Reading a group's balances checks one row per member (`O(N)`) instead of summing every expense ever recorded (`O(E * K)`).
- **One group `version` counter over per-member versions:** A single expense changes several members' balances at once. Guarding one counter on the group protects membership checks and all balance updates together.
- **Keeping inactive member rows over deleting them:** If someone leaves a group, old expenses and future voids still need valid links to that user.
- **Saving exact response copies over rebuilding them on retry:** If an expense is created and later voided, retrying the original creation request still returns the exact answer from when it first succeeded.
- *(Initial SQLite setup and `create_all()` were later upgraded to PostgreSQL and Alembic in Phase 8.)*

---

## Phase 2: Money Handling and Split Strategies

Adds exact 1-decimal money math, strict input checks, and pluggable split calculators (`EQUAL`, `EXACT`, `PERCENTAGE`) that never lose or create money.

**Files Built:**
- `app/domain/money.py`: Single `SCALE = 10` constant, input checks, `to_units()`, and signed `format_units()`.
- `app/domain/enums.py`: Shared `SplitType` enum used by both domain code and database tables.
- `app/domain/splits.py`: Locked `SplitParticipant` and `Split` records, base `SplitStrategy`, `EqualSplitStrategy`, `ExactSplitStrategy`, `PercentageSplitStrategy`, and `SplitStrategyFactory`.
- `app/api/types.py`: Custom Pydantic money and percentage types (`PositiveAmount`, `NonNegativeAmount`, `Percentage`) that check inputs before conversion and format outputs cleanly.

**How It Works:**
- **Strict 1-decimal money rules:** Expense totals must be greater than zero, while exact shares can be zero. Inputs with more than 1 decimal place (even `"10.00"` with an extra zero) are rejected, along with booleans, NaN, or numbers exceeding signed 64-bit integer limits. Fractional money comes in as quoted text (whole integers also work) and always goes out as fixed 1-decimal text.
  - *How it's done:* `SCALE = 10`, Python `Decimal` exponent inspection before conversion, signed 64-bit integer cap `(1 << 63) - 1`, and Pydantic `BeforeValidator` + `PlainSerializer`.
- **Pluggable split calculation:** Every split checks that participant IDs are valid, non-empty, and unique, then returns one non-negative integer share per person sorted by `user_id` that adds up to the exact total. Adding a new split type later only requires registering one new class without editing existing expense code.
  - *How it's done:* Abstract Base Class (`SplitStrategy`) with a registry-based Factory Pattern (`SplitStrategyFactory`) returning frozen dataclasses and tuples.
- **Fair leftover allocation (no lost `0.1`):**
  - For `EQUAL`, divide `total // k` and give `+0.1` (`+1` unit) to the first `remainder` people sorted by `user_id`.
  - For `PERCENTAGE`, percentages must add up to `100`. Calculate each person's exact fractional share, take the whole-number floor, and give `+0.1` to whoever had the biggest leftover fraction (breaking ties by lowest `user_id`).
  - *How it's done:* Largest Remainder Method (Hamilton Method) inside a dynamic `decimal.localcontext()` sized to the inputs so small remainders are never rounded away. Runs in `O(K log K)` time and `O(K)` space for `K` participants.
- **Easy 2-decimal upgrade:** Changing only `SCALE = 100` updates conversion, validation, output formatting, and all three split algorithms to 2 decimal places.

**Key Tradeoffs:**
- **Decimal strings and whole integers over JSON float numbers:** JSON parsers can turn decimal numbers into binary floats before checks run. Strings keep exact digits from the API boundary onward.
- **Checking raw decimal places over silently rounding inputs:** Enforces the 1-decimal rule strictly instead of quietly altering what the caller sent.
- **Checking 64-bit limits upfront over accepting huge numbers:** Fails fast during input validation rather than crashing later during a database write.
- **Largest Remainder over dumping the leftover on one person:** Keeps everyone within `0.1` of their exact share with repeatable tie-breaking.
- **Separate strategy classes over `if/elif` blocks in the service:** Follows the Open/Closed Principle so adding a new split type never touches core expense orchestration.
- **Locked (immutable) records over plain dicts:** Prevents accidental mutation between calculation and persistence.

---

##  Phase 3: Debt Simplification

Turns everyone's net balance in a group into a short list of "Person A pays Person B" transfers so all debts clear to zero.

**Files Built:**
- `app/domain/debts.py`: Pure debt simplification engine (`simplify_balances()`) and the immutable `Transfer` record.

**How It Works:**
- **Checking the inputs first:** Validates user IDs, signed 64-bit integer bounds, and the zero-sum invariant (`sum(balances) == 0`). Zero balances are skipped.
- **Step 1 - Cancel exact matches directly:** If Alice owes 50 and Bob is owed 50, they settle directly in one payment instead of getting mixed into larger calculations.
  - *How it's done:* `O(N)` exact-opposite pre-pass using hash-map amount buckets and FIFO queues (`collections.deque.popleft()`), ordered by ascending user ID.
- **Step 2 - Match biggest debtor with biggest creditor:** Repeatedly pair the largest remaining debtor with the largest remaining creditor, settle the smaller amount, and push any leftover back until all balances reach zero.
  - *How it's done:* Greedy Two-Heap algorithm using Python's `heapq` (min-heaps storing negated amounts to act as max-heaps, with `user_id` as a tie-breaker).
- **Speed and guarantees:** Runs in `O(N log N)` time and `O(N)` memory for `N` active members. Produces at most `N - 1` transfers, never overpays, and never mutates the caller's mapping.

**Key Tradeoffs:**
- **Greedy Two-Heap over Bitmask DP:** Global minimum transfer count is NP-hard (`O(3^N)` or `O(N * 2^N)`). Greedy Two-Heap runs in `O(N log N)` and guarantees at most `N - 1` transfers.
  - *Known limit:* Not globally minimal on every input (for example, `[60, 40, 40, -80, -30, -30]` produces 5 transfers instead of 4).
- **Exact-pair pre-pass over straight Two-Heap:** Clears equal opposite balances in one transfer instead of splitting them across larger debts.
- **Sorting by `user_id` over dictionary order:** Guarantees deterministic output regardless of database row order.
- **Pure function over writing directly to the database:** Separates settlement planning from recording real payments.

---

## Phase 4: Repositories and Transactional Services

Connects the database tables and domain algorithms into full backend workflows for users, groups, expenses, voids, settlements, balances, concurrency retries, idempotency, and ledger auditing.

**Files Built:**
- `app/domain/errors.py`: Custom error classes (`NotFoundError`, `BusinessRuleError`, `ConflictError`, `VersionConflict`, `InvariantError`).
- `app/domain/enums.py`, `app/models.py`: Shared enums for expense status and idempotency operations.
- `app/repositories/` (`users.py`, `groups.py`, `ledger.py`, `balances.py`, `idempotency.py`): All SQLAlchemy queries for reading data, inserting ledger rows, voiding expenses, updating versions, updating balances, and saving retry snapshots.
- `app/services/` (`users.py`, `groups.py`, `expenses.py`, `settlements.py`, `balances.py`, `transactions.py`, `dtos.py`): Business workflows, transaction retry wrapper, and frozen output DTOs.

**How It Works:**
- **Stopping overlapping group edits (Concurrency):** Every group mutation executes `UPDATE groups SET version = version + 1 WHERE id = :id AND version = :expected RETURNING version`. If another request changed the group first, 0 rows update. The runner rolls back, opens a fresh session, and retries up to 3 times before returning a conflict error.
  - *How it's done:* Group-level Optimistic Concurrency Control (OCC) wrapped in `TransactionRunner` (1 initial try + up to 3 retries).
- **All-or-nothing saves and safe voiding:** Saving an expense or settlement, updating every affected member's balance, bumping `groups.version`, and storing the idempotency record all commit in one ACID transaction. Expenses cannot be edited or deleted; voiding marks the expense `VOID` and applies exact opposite balance deltas.
- **Users, groups, and leaving a group:** Emails are normalized to lowercase. Payers and split participants must be active members (a payer can pay without being in the split). Members can only leave at `0.0` balance and are marked `is_active = False` so historical foreign keys and future voids stay valid.
- **Real settlements and cross-group balances:** Settlements record real payments between two active members and allow overpayments (turning the balance positive). Cross-group user balances keep different currencies separate.
- **Stopping duplicate charges (Idempotency):** Expense and settlement requests accept an `Idempotency-Key` scoped to `(group_id, operation, key)`. A canonical SHA-256 request fingerprint ignores participant order and trailing zero differences (`10` vs `10.0`). Replays return the saved original response even after a later void; reusing a key with different data raises `ConflictError`.
- **Proving balances never drift (Reconciliation):** `BalanceService.reconcile()` ignores `group_member_balances`, replays every active expense, split, and settlement from scratch, and raises `InvariantError` on any mismatch.

**Key Tradeoffs:**
- **Retrying with a fresh session over reusing old objects:** Guarantees retries read current membership, group versions, and idempotency records after rollback.
- **Saving response snapshots in the DB over an in-memory cache:** Survives server restarts, works across multiple workers, and preserves the original response even after later voids.
- **Separate audit math over reusing save code:** Prevents a bug in posting math from masking itself during reconciliation.
- **Plain frozen DTOs over returning live ORM objects:** Keeps data safe to read after the session closes with zero lazy-loading surprises.

---

## Phase 5: FastAPI and HTTP Integration

Turns the service layer into a live HTTP API with strict input validation, clean JSON errors, and interactive Swagger UI on port `8000`.

**Files Built:**
- `app/main.py`: FastAPI application factory (`create_app(db_engine)`), lifespan startup/shutdown, and router wiring.
- `app/api/dependencies.py`: Path ID validation, optional `Idempotency-Key` header reading, and per-request service injection.
- `app/api/schemas.py`: Strict Pydantic v2 request/response contracts with unknown-field rejection and whitespace stripping.
- `app/api/routers/` (`users.py`, `groups.py`, `expenses.py`, `balances.py`, `settlements.py`): Core HTTP routes.
- `app/api/errors.py`: Central exception handlers mapping domain and validation errors to consistent JSON responses.

**How It Works:**
- **Thin routes, strong services:** Routes only validate inputs, call a service, and return the result. All transactions, retries, and business rules stay in the service layer.
- **Consistent HTTP status codes:** `201` on creates, `200` on reads and voids, `204` on member removal, `400` on business rule violations, `404` on missing records, `409` on conflicts, `422` on schema errors, and generic `500` on unexpected errors (hiding internal SQL or stack details).
- **Exact retry answers:** Expense and settlement creates return persisted JSON snapshots via `JSONResponse` so replays match the original byte-level contract.

---

## Phase 6: Repeatable Demo Seed

Adds a repeatable demo script (`seed.py`) that loads a realistic 4-person trip through the real services.

**Files Built:**
- `seed.py`: Repeatable demo loader (`seed_demo(db_engine)`), `DemoResult` output, and terminal summary printer.

**Demo Scenario (`Goa Trip Demo`, INR):**
- **Users:** Asha, Kabir, Meera, and Ravi.
- **Expenses:** Asha pays `1200.5` (`EQUAL`, airport taxi); Kabir pays `4800.0` (`EXACT`: `1500.0`, `900.0`, `1200.0`, `1200.0`, beach house); Meera pays `3000.5` (`PERCENTAGE`: `10%`, `20%`, `30%`, `40%`, dinner and activities).
- **Partial settlement:** Ravi pays Kabir `500.0`.
- **Starting balances:** Asha `-899.8`, Kabir `+2499.8`, Meera `+600.3`, Ravi `-2200.3`.
- **Suggested settlement plan (3 transfers):** Ravi pays Kabir `2200.3`, Asha pays Meera `600.3`, Asha pays Kabir `299.5`.

**How It Works:**
- Re-running `seed.py` locates existing demo users and the group by email/name, replays fixed versioned `Idempotency-Key` values, verifies reconciliation, and leaves later live voids or payments untouched.

---

## Phases 7A to 7C: Initial API Client and Four-Tab Streamlit UI

Builds the isolated HTTP client (`ui/api_client.py`) and the initial four-tab Streamlit app (`ui/app.py` and `ui/views/`), backed by mock transport tests (`tests/test_ui_client.py`, `tests/test_ui_app.py`) and an end-to-end live server test (`tests/test_ui_live.py`).

**Key Tradeoffs:**
- **HTTP client over importing backend services:** Forces the UI through the exact same validation, transactions, and ledger behavior as any external client.
- **Unchanged raw text money inputs over numeric widgets:** Preserves exact decimal precision so backend rejection demos (such as `"10.00"`) work accurately.
- **Payment drafts over automatic settlements:** Suggested transfers pre-fill the Settlements form for review instead of immediately mutating the ledger.
- **Separate currency tables over combined net totals:** Prevents mixing INR and USD without exchange rates.

---

## Phase 8: Poetry, PostgreSQL, and Alembic Migrations

Migrates the project from `requirements.txt` and single-file SQLite to Poetry dependency management, a local PostgreSQL server, and versioned Alembic schema migrations.

**Files Built / Updated:**
- `pyproject.toml`, `poetry.lock`: Managed dependencies (`psycopg[binary]`, `alembic`, `uuid6`, `fastapi`, `SQLAlchemy`, `streamlit`, `httpx`) and dev tools (`pytest`, `ruff`, `mypy`).
- `alembic.ini`, `alembic/env.py`, `alembic/versions/404638938334_initial_postgres_schema.py`: Migration setup reading `DATABASE_URL` from `app.database` and targeting `Base.metadata`.
- `app/database.py`: Enforces PostgreSQL URLs only and configures connection pooling (`pool_pre_ping=True`, `pool_size=5`, `max_overflow=10`).
- `app/models.py`: Upgraded monetary columns to 64-bit `BigInteger`, timestamps to native `TIMESTAMPTZ` (`UTCDateTime`), idempotency response snapshots to `JSONB`, email uniqueness to a functional `lower(email)` unique index, and currency validation to PostgreSQL regex `currency ~ '^[A-Z]{3}$'`.
- `app/services/transactions.py`: Replaced SQLite error code inspection with PostgreSQL `SQLSTATE` detection (`40001`, `40P01`, `55P03` for contention; `23505` with constraint name `uq_idempotency_scope_key` for idempotency collisions).
- `tests/conftest.py`, `tests/test_database.py`, `tests/test_transactions.py`: Isolated test runs against `expense_test` (`TEST_DATABASE_URL`) plus real PostgreSQL row-lock contention tests (`SELECT ... FOR UPDATE` with `lock_timeout`).

**Key Tradeoffs:**
- **PostgreSQL over SQLite:** Replaces whole-file write locking with MVCC and row-level locking, enforces strict column types natively, and supports real connection pooling.
- **Alembic migrations over `Base.metadata.create_all()`:** Tracks schema evolution cleanly without wiping live data. (`init_db()` remains for isolated test setups.)
- **`BigInteger` over 32-bit `Integer`:** PostgreSQL `Integer` caps at ~2.14 billion; `BigInteger` gives full 64-bit signed capacity for minor units.
- **`JSONB` over plain `JSON`:** Stores pre-parsed binary JSON for faster idempotency response replays.

---

## Phase 9: UUIDv7 Primary Keys

Replaces sequential integer primary keys (`1, 2, 3`) with time-ordered 128-bit UUIDv7 identifiers across the entire stack.

**Files Built / Updated:**
- `app/domain/ids.py`: `new_uuid()` wrapper around `uuid6.uuid7()`.
- `alembic/versions/f17a0c9d3e61_switch_primary_keys_to_uuid.py`: Full schema and data migration that drops constraints, generates UUIDv7 mappings, backfills all foreign keys, rewrites `idempotency_records.response_body` JSONB snapshots to UUID strings, swaps columns, and recreates all primary keys, foreign keys, constraints, and indexes.
- `app/models.py`, `app/api/dependencies.py`, `app/api/schemas.py`, `app/domain/splits.py`, `app/domain/debts.py`, `app/repositories/`, `app/services/`, `seed.py`, `tests/`: Switched all entity IDs and tie-breaking logic from `int` to `UUID`.

**Key Tradeoffs:**
- **UUIDv7 over auto-increment integers:** Prevents leaking business volume (entity counts) and allows backend-side ID generation before insert.
- **UUIDv7 over random UUIDv4:** Encodes a 48-bit millisecond timestamp in the leading bits so new inserts append sequentially to PostgreSQL B-tree indexes instead of fragmenting index pages, while preserving deterministic sorting for split remainders and debt simplification tie-breakers.
- **Server-side UUIDv7 generation over client-side:** Avoids client clock skew disrupting B-tree insertion order.

---

##  Phase 10: Backend API Polish and Observability

Adds readiness checks, one-call group listing, pagination, structured JSON logging with request correlation, CORS protection, and jittered transaction retries.

**Files Built / Updated:**
- `app/api/routers/health.py`: `GET /health` endpoint running `SELECT 1` against PostgreSQL, returning `200 {"status": "ok", "database": "ok"}` or `503 {"status": "degraded", "database": "unavailable"}`.
- `app/api/routers/groups.py`, `app/repositories/groups.py`, `app/services/groups.py`: `GET /groups` endpoint loading active members for all returned groups in one batched query (`active_members_by_group`), eliminating N+1 discovery calls. Total API surface is now 17 endpoints.
- `app/api/dependencies.py`, `app/api/routers/`: Added `Pagination` dependency (`limit` 1 to 200, default 50; `offset` >= 0, default 0) to `GET /users`, `GET /groups`, `GET /groups/{group_id}/expenses`, and `GET /groups/{group_id}/settlements`.
- `app/logging_config.py`, `app/main.py`: Added `JsonFormatter` writing structured JSON logs to `stdout` with `ContextVar`-scoped `request_id`. Added `X-Request-ID` HTTP middleware that trims and validates incoming IDs (1 to 128 printable ASCII characters, no control chars), generates a fresh UUIDv7 if missing or invalid (never rejecting valid financial requests with 400), echoes `X-Request-ID` in the response, and logs `method`, `path`, `status_code`, and `duration_ms`.
- `app/services/expenses.py`, `app/services/settlements.py`, `app/services/transactions.py`: Added structured log events for creates, replays, voids, retries, and retry exhaustion, plus exponential backoff with random jitter (`base_backoff_seconds * (2**attempt) + random.uniform(0, base_backoff_seconds)`) in `TransactionRunner`.
- `app/main.py`: Added `CORSMiddleware` reading `CORS_ALLOW_ORIGINS` (defaults to `http://127.0.0.1:8501,http://localhost:8501`), explicit methods (`GET`, `POST`, `DELETE`, `OPTIONS`), explicit headers (`Content-Type`, `Idempotency-Key`, `X-Request-ID`), `expose_headers=["X-Request-ID"]`, and `allow_credentials=False`.

**Key Tradeoffs:**
- **Generating a new UUIDv7 on invalid `X-Request-ID` over returning `400`:** Tracing headers must never break valid accounting writes; strict printable-ASCII filtering still blocks log injection.
- **Exponential backoff with random jitter over immediate tight retries:** Prevents colliding concurrent transactions from waking up at the exact same millisecond and colliding again.
- **Explicit CORS origins without cookie CSRF middleware:** The API is stateless JSON with no cookie session auth, so strict CORS origins and FastAPI's JSON `Content-Type` checks are sufficient without adding unnecessary CSRF token machinery.
- **Structured JSON to `stdout` over log files or heavy APM stacks:** Zero extra infrastructure while remaining machine-parseable for terminals or log collectors.

---

## Phase 11: Client Retries and Streamlit UI/UX Upgrade

Upgrades the HTTP client with safe retry backoff and transforms the Streamlit frontend from a raw developer test harness into a clean, Splitwise-like user interface with an opt-in Developer Mode.

**Files Updated:**
- `ui/api_client.py`: Updated all payload and response models to UUID strings, added `health()` and `list_groups(limit=100, offset=0)`, and added bounded retries with exponential backoff and random jitter on `GET` requests (and opt-in keyed `POST` writes) for transient transport errors and `502`/`503`/`504`.
- `ui/app.py`: Switched connection readiness checks to `api.health()` (tucked inside a collapsed `Settings & Debug` sidebar expander when healthy; surfaced as a clear top error banner when offline or `503`), replaced N+1 group discovery with one-call `api.list_groups()`, restored the `Refresh Data` button, added a `Developer Mode` toggle, cleaned up the group header, and removed the unused `Version:` check.
- `ui/views/__init__.py`: Replaced quoted money strings (`"-50.2" INR`) with human-readable currency formatting (`-50.2 INR`, `+2,499.8 INR`), formatted UTC timestamps cleanly, switched labels to plain names (disambiguating only duplicate names), and moved raw HTTP status / JSON responses behind `Developer Mode` or collapsed expanders.
- `ui/views/dashboard.py`: Added a 4-card KPI summary strip (Total Active Spend, Active Members, Unsettled Members, Transfers to Settle), clean Net Balances table (`Gets back`, `Owes`, `Settled`), and bordered `Settle Up` transfer cards.
- `ui/views/expenses.py`: Built a 2-column Add Expense form with empty placeholder amount input, 2-column grid for `EXACT`/`PERCENTAGE` participant shares with a live sum helper caption, `Advanced / Retry Options` expander for currency overrides and idempotency controls, status (`All`, `Active`, `Void`) and description search filters on Expense History, and a compact Void Expense bar.
- `ui/views/settlements.py`: Added a draft banner with `Clear Draft`, 2-column Record Settlement form with tucked `Advanced / Retry Options`, and clean Settlement History table.
- `ui/views/users_groups.py`: Organized into a 2-column layout separating Groups & Membership from Users & Cross-Group Balances, hiding raw UUID columns unless `Developer Mode` is enabled.
- `tests/test_ui_client.py`, `tests/test_ui_app.py`, `tests/test_ui_live.py`: Updated mock and live tests for UUIDs, `api.health()`, `GET /groups`, jittered retries, filters, KPI metrics, and Developer Mode.

**Key Tradeoffs:**
- **Clean default UX + `Developer Mode` toggle over exposing API internals everywhere:** Makes everyday expense tracking intuitive while still allowing one-click demos of idempotency replays, `409` conflicts, `422` validation, raw UUIDs, and JSON payloads.
- **Silent health check when healthy over a permanent dashboard badge:** Keeps the main workspace uncluttered while immediately catching offline or `503` database states before tabs fire dependent calls.
- **Client retries only on `GET` (and opt-in keyed `POST`) over blind write retries:** Prevents accidental duplicate expenses or settlements when a network timeout occurs after the server already committed.

```