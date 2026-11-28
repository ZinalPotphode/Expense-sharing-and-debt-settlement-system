# Progress and Design Tradeoffs

Completed: all six backend phases and UI Phases 7A, 7B, and 7C. All four Streamlit tabs and the live API workflow are ready.
Progress timestamps use Asia/Calcutta (UTC+05:30). Stored application timestamps use UTC.

---

## 2026-11-26 22:26 - Phase 1: Project Layout and Database

Sets up the folder structure, Python dependencies, SQLite database connection, and all eight database tables.

**Files Built:**
- `app/` packages (`domain`, `repositories`, `services`, `api`): Separates business rules, database queries, workflows, and HTTP routes.
- `app/database.py`: Database connection setup, session factory (`SessionLocal`), FastAPI session helper (`get_db()`), table setup (`init_db()`), and local init/reset CLI.
- `app/models.py`: All eight database tables (`User`, `Group`, `GroupMember`, `Expense`, `ExpenseSplit`, `GroupMemberBalance`, `Settlement`, `IdempotencyRecord`).
- `requirements.txt`, `pyproject.toml`, `.gitignore`: Packages, code quality config, and git ignores.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: Setup guide and design log.

**How It Works:**
- **Database connection rules:** Every SQLite connection turns on foreign key checks, waits up to 5 seconds if another write is already running instead of crashing right away, and wraps writes in explicit transactions so changes only save when we commit them.
  - *How it's done:* SQLAlchemy 2.0 connection hooks running `PRAGMA foreign_keys=ON`, a 5000 ms SQLite busy timeout, and explicit `BEGIN` transaction boundaries.
- **Exact money storage:** Money is never stored as decimals with floating-point rounding errors. Every amount is stored as a whole number of tenths (for example, `100.5` is stored as `1005`). Positive balances mean the group owes that user; negative balances mean the user owes the group.
  - *How it's done:* Integer `units` columns on ledger tables and `net_balance` on `group_member_balances`, so changing the decimal scale later never requires renaming columns.
- **Safe table links:** Expenses, settlements, and balances must link to real group members. Old ledger rows are never automatically deleted if something else changes, and expenses track whether they are `ACTIVE` or `VOID` along with a void timestamp.
  - *How it's done:* Composite foreign keys pointing to `group_members`, no `ON DELETE CASCADE` on ledger tables, check constraints keeping `ACTIVE`/`VOID` status and timestamps consistent, and indexes on `(group_id, id)` and `user_id`.
- **Built-in concurrency and retry fields:** Every group keeps a `version` number to stop overlapping edits from overwriting each other. A separate table saves each request's retry key, a fingerprint of the request, and the saved answer so network retries never double-charge.
  - *How it's done:* `groups.version` integer column and `idempotency_records` table with a `UNIQUE (group_id, operation, key)` constraint.

**Key Tradeoffs:**
- **SQLite over PostgreSQL:** The local demo runs from one file with zero database server setup. SQLite allows one writer at a time, which is handled by the 5-second busy timeout and bounded retries.
- **SQLAlchemy transactions over legacy SQLite driver mode:** Gives full control over `BEGIN`, `COMMIT`, `ROLLBACK`, and savepoints across reads and writes. Reference: [SQLAlchemy SQLite transaction guidance](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#enabling-non-legacy-sqlite-transactional-modes-with-the-sqlite3-or-aiosqlite-driver).
- **Whole-number minor units over floating-point numbers (`float`):** Binary floats cause rounding errors like `0.1 + 0.2 != 0.3`. Whole numbers keep every balance exact.
- **Ledger tables + summary balance table over scanning full history:** Reading a group's balances checks one row per member (`O(N)`) instead of summing every expense ever recorded (`O(E * K)`).
- **One group `version` counter over per-member versions:** A single expense changes several members' balances at once. Guarding one counter on the group protects membership checks and all balance updates together.
- **Keeping inactive member rows over deleting them:** If someone leaves a group, old expenses and future voids still need valid links to that user.
- **Saving exact response copies over rebuilding them on retry:** If an expense is created and later voided, retrying the original creation request still returns the exact answer from when it first succeeded.
- **`Base.metadata.create_all()` over Alembic migrations:** Simpler for an MVP demo; schema changes just reset the local SQLite file.

---

## 2026-11-26 22:38 - Phase 2: Money Handling and Split Strategies

Adds exact 1-decimal money math, strict input checks, and pluggable split calculators (`EQUAL`, `EXACT`, `PERCENTAGE`) that never lose or create money.

**Files Built:**
- `app/domain/money.py`: Single `SCALE = 10` constant, input checks, `to_units()`, and signed `format_units()`.
- `app/domain/enums.py`: Shared `SplitType` enum used by both domain code and database tables.
- `app/domain/splits.py`: Locked `SplitParticipant` and `Split` records, base `SplitStrategy`, `EqualSplitStrategy`, `ExactSplitStrategy`, `PercentageSplitStrategy`, and `SplitStrategyFactory`.
- `app/api/types.py`: Custom Pydantic money and percentage types (`PositiveAmount`, `NonNegativeAmount`, `Percentage`) that check inputs before conversion and format outputs cleanly.

**How It Works:**
- **Strict 1-decimal money rules:** Expense totals must be greater than zero, while exact shares can be zero. Inputs with more than 1 decimal place (even `"10.00"` with an extra zero) are rejected, along with booleans, NaN, or numbers too big for SQLite. Fractional money comes in as quoted text (whole integers also work) and always goes out as fixed 1-decimal text.
  - *How it's done:* `SCALE = 10`, Python `Decimal` exponent inspection before conversion, signed 64-bit SQLite integer cap `(1 << 63) - 1`, and Pydantic `BeforeValidator` + `PlainSerializer`.
- **Pluggable split calculation:** Every split checks that participant IDs are positive, non-empty, and unique, then returns one non-negative integer share per person sorted by `user_id` that adds up to the exact total. Adding a new split type later only requires registering one new class without editing existing expense code.
  - *How it's done:* Abstract Base Class (`SplitStrategy`) with a registry-based Factory Pattern (`SplitStrategyFactory`) returning frozen dataclasses and tuples.
- **Fair leftover allocation (no lost `0.1`):**
  - For `EQUAL`, divide `total // k` and give `+0.1` (`+1` unit) to the first `remainder` people sorted by `user_id`.
  - For `PERCENTAGE`, percentages must add up to `100`. Calculate each person's exact fractional share, take the whole-number floor, and give `+0.1` to whoever had the biggest leftover fraction (breaking ties by lowest `user_id`).
  - *How it's done:* Largest Remainder Method (Hamilton Method) inside a dynamic `decimal.localcontext()` sized to the inputs so small remainders are never rounded away. Runs in `O(K log K)` time and `O(K)` space for `K` participants.
- **Easy 2-decimal upgrade:** Changing only `SCALE = 100` updates conversion, validation, output formatting, and all three split algorithms to 2 decimal places (existing stored DB data just needs conversion or a reset).

**Key Tradeoffs:**
- **Decimal strings and whole integers over JSON float numbers:** JSON parsers can turn decimal numbers into binary floats before our checks run. Strings keep the exact digits from the API boundary onward.
- **Checking raw decimal places over silently rounding inputs:** Enforces the 1-decimal rule strictly instead of quietly altering what the caller sent.
- **Checking SQLite 64-bit limits upfront over accepting huge numbers:** Fails fast during input validation rather than crashing later during a database write.
- **Largest Remainder over dumping the leftover on one person:** At 1 decimal place, each leftover unit is `0.1`. Spreading it by largest fractional remainder keeps everyone within `0.1` of their exact share with repeatable tie-breaking.
- **Separate strategy classes over `if/elif` blocks in the service:** Follows the Open/Closed Principle so adding a new split type never touches core expense orchestration.
- **Locked (immutable) records over plain dicts:** Once a split is calculated and checked, no other part of the code can accidentally change the numbers before saving them.
- **Dynamic Decimal precision over default 28 digits:** Prevents rounding loss on very large totals or long fractional percentages.

References: [Pydantic validators](https://docs.pydantic.dev/latest/concepts/validators/#field-validators), [Pydantic serializers](https://docs.pydantic.dev/latest/api/functional_serializers/#pydantic.functional_serializers.PlainSerializer), and [Python Decimal contexts](https://docs.python.org/3/library/decimal.html#decimal.localcontext).

---

## 2026-11-26 22:47 - Phase 3: Debt Simplification

Turns everyone's net balance in a group into a short list of "Person A pays Person B" transfers so all debts clear to zero.

**Files Built:**
- `app/domain/debts.py`: Pure debt simplification engine (`simplify_balances()`) and the immutable `Transfer` record.

**How It Works:**
- **Checking the inputs first:** Before calculating transfers, the function checks that all user IDs are valid, every balance fits inside SQLite's integer limit, and everyone's balances add up to zero (if one person is owed 50, others must owe 50). Anyone with a 0 balance is skipped.
  - *How it's done:* Input validation, signed 64-bit SQLite integer bounds check, and zero-sum accounting invariant (`sum(balances) == 0`).
- **Step 1 - Cancel exact matches directly:** If Alice owes 50 and Bob is owed 50, they settle directly in one payment instead of getting mixed into bigger calculations. Balances are grouped by amount and matched in ascending user ID order.
  - *How it's done:* `O(N)` exact-opposite pre-pass using hash-map amount buckets and FIFO queues (`collections.deque.popleft()`).
- **Step 2 - Match biggest debtor with biggest creditor:** For everyone left over, repeatedly pick the person who owes the most and pay the person who is owed the most. Whichever amount is smaller gets settled, and if either person still has money left, they go back into the queue until everyone reaches zero.
  - *How it's done:* Greedy Two-Heap algorithm using Python's `heapq` (min-heaps storing negated amounts to act as max-heaps, with `user_id` as a tie-breaker).
- **Speed and guarantees:** For `N` active members, this runs in `O(N log N)` time and `O(N)` memory. It always produces at most `N - 1` transfers, never overpays anyone, and never changes the caller's input dictionary.

**Key Tradeoffs:**
- **Greedy Two-Heap over Bitmask DP:** Finding the absolute fewest possible transfers requires checking every subset of users, which gets exponentially slow (`O(3^N)` or `O(N * 2^N)`) as a group grows. Greedy Two-Heap runs in fast `O(N log N)` time and guarantees at most `N - 1` transfers.
  - *Known limit:* Greedy is not always globally minimal. For balances `[60, 40, 40, -80, -30, -30]`, greedy produces 5 transfers even though a 4-transfer solution exists.
- **Exact-pair pre-pass over straight Two-Heap:** Matching equal opposite amounts first clears two people in one shot instead of splitting them across larger balances.
- **Sorting by `user_id` over dictionary order:** Database queries can return rows in different orders. Sorting first and using `user_id` as a heap tie-breaker guarantees the same balances always produce the exact same transfer list.
- **Pure function over writing directly to the database:** Planning who should pay whom is separate from recording a real payment. Keeping `simplify_balances()` pure makes it easy to reuse and leaves database transactions to the service layer.
- **Python arbitrary-precision integers over fixed-width sums:** Even if each person's balance fits in a 64-bit SQLite integer, summing all credits in a huge group could overflow a 64-bit integer. Standard Python `int` prevents intermediate overflow.

---

## 2026-11-26 23:09 - Phase 4: Repositories and Transactional Services

Connects the database tables and domain algorithms into full backend workflows for users, groups, expenses, voids, settlements, balances, concurrency retries, idempotency, and ledger auditing.

**Files Built:**
- `app/domain/errors.py`: Custom error classes for bad input, missing records, conflicts, retryable version clashes, and accounting errors.
- `app/domain/enums.py`, `app/models.py`: Shared enums for expense status and idempotency operations.
- `app/repositories/` (`users.py`, `groups.py`, `ledger.py`, `balances.py`, `idempotency.py`): All SQLAlchemy queries for reading data, inserting ledger rows, voiding expenses, updating versions, updating balances, and saving retry snapshots.
- `app/services/` (`users.py`, `groups.py`, `expenses.py`, `settlements.py`, `balances.py`, `transactions.py`, `dtos.py`): Business workflows, transaction retry wrapper, and plain locked output records.

**How It Works:**
- **Stopping overlapping group edits (Concurrency):** Whenever a group's members, expenses, or settlements change, the database runs a check-and-update query: `UPDATE groups SET version = version + 1 WHERE id = ? AND version = ?`. If another request changed the group first, 0 rows update. We roll back, open a brand-new database session, and retry up to 3 times before returning a conflict error.
  - *How it's done:* Group-level Optimistic Concurrency Control (OCC) wrapped in `transactions.py` (1 initial try + up to 3 retries) catching version mismatches, SQLite busy/locked error codes, and idempotency unique clashes.
- **All-or-nothing saves and safe voiding:** Saving an expense (or settlement), updating every affected member's balance, bumping `groups.version`, and saving the retry response all commit together. If anything fails, everything rolls back. Expenses cannot be edited or deleted; voiding marks the expense `VOID` and applies the exact opposite balance change (`-total` to payer, `+split` to participants).
  - *How it's done:* Single ACID SQLAlchemy transaction with zero-sum delta validation (`sum(postings) == 0`) and append-only ledger rules.
- **Users, groups, and leaving a group:** Emails are stored in lowercase so `A@b.com` and `a@b.com` cannot create duplicate accounts. Groups need at least one unique member and a 3-letter uppercase currency. Payers and split participants must be active members (a payer can pay a bill without being part of the split). A member can only leave when their balance is `0`, and we mark them inactive instead of deleting their row. If an old expense is voided later, their balance still updates, and rejoining keeps that balance.
  - *How it's done:* Service-layer membership and currency checks paired with soft deactivation on `group_members`.
- **Real settlements and cross-group balances:** Settlements record real payments between two active group members. If someone overpays, the extra amount stays as credit (their balance turns positive). When showing a user's balances across multiple groups, different currencies are kept separate and never added together.
  - *How it's done:* Direct ledger entries in `settlements` with matching balance updates and currency-separated balance DTOs.
- **Stopping duplicate charges (Idempotency):** Expense and settlement requests accept an `Idempotency-Key` tied to `(group_id, operation, key)`. We create a fingerprint of the request (ignoring participant list order and extra zeros like `10.0` vs `10`). Retrying with the same details returns the saved answer from the first run (even if the expense was voided later). Reusing the same key with different details fails with a conflict error.
  - *How it's done:* Canonical request hashing, `UNIQUE (group_id, operation, key)` database constraint, and deep-copied persisted JSON response snapshots.
- **Proving balances never drift (Reconciliation):** A separate audit function ignores the summary balance table, reads every active expense, raw split, and settlement from scratch, and checks that the freshly summed totals match `group_member_balances` down to the last tenth. Normal balance reads and debt simplification never scan the raw history.
  - *How it's done:* Independent ledger recomputation in `balances.py` checking member links, split sums, row coverage, and exact equality against materialized balances.

**Key Tradeoffs:**
- **One group `version` over per-member versions:** Protects membership checks and multiple balance rows in one atomic check without deadlock risk.
- **Retrying with a fresh session over reusing old objects:** After a rollback, old Python database objects hold stale values. Opening a fresh session guarantees the retry reads up-to-date membership, versions, and idempotency rows.
- **Checking SQLite error codes over matching error text:** SQLite busy/locked error codes stay stable across versions, whereas text messages can change. Combined with the 5-second busy timeout, no Python lock/mutex is needed.
- **Saving response snapshots in the DB over an in-memory cache:** Survives server restarts, works across multiple server processes, and returns the exact original answer even after a later void.
- **Separate audit math over reusing the save code:** If the expense-saving code ever has a math bug, checking it with independent math catches the bug instead of repeating it.
- **Plain frozen output records over returning live database objects:** Once the database session closes, plain records stay safe to read and never trigger surprise database queries.
- **Marking members inactive over deleting their rows:** Keeps old foreign keys valid and lets voiding an old expense reverse a former member's share accurately.
- **Recording actual overpayments over forcing exact suggested transfers:** Real payments do not always match the suggested plan; the ledger must record the real money moved.

---

## 2026-11-26 23:28 - Phase 5: FastAPI and HTTP Integration

Turns the service layer into 15 live HTTP endpoints with strict input checks, clean JSON errors, and interactive Swagger UI on port `8000`.

**Files Built:**
- `app/main.py`: Builds the FastAPI app (`create_app(db_engine)`), creates tables on startup, closes the database on shutdown, and connects all routes.
- `app/api/dependencies.py`: URL ID checks, optional `Idempotency-Key` header reading, and per-request service setup.
- `app/api/schemas.py`: Input and output shapes with strict types, trimmed text, and shared money checks.
- `app/api/routers/` (`users.py`, `groups.py`, `expenses.py`, `balances.py`, `settlements.py`): All 15 HTTP routes.
- `app/api/errors.py`: Central error handlers turning domain and input errors into clean JSON responses.

**How It Works:**
- **Clean startup and shutdown:** Simply importing the app in Python does not open or change the database. Tables are created only when the server starts, and connections close cleanly when it stops.
  - *How it's done:* Application factory `create_app(db_engine)` using FastAPI `lifespan` events, injected session factory, and engine disposal on shutdown.
- **Thin routes, strong services:** HTTP routes only check inputs, call a service, and return the result. All database transactions, retries, membership rules, and math stay inside the services, with each transaction opening its own fresh session.
  - *How it's done:* Thin synchronous FastAPI routers using `Depends()` providers in `app/api/dependencies.py`.
- **Strict checks at the API door:** Rejects unknown JSON fields, trims extra spaces, checks unique participant lists, and requires strict integer IDs so a boolean like `true` cannot accidentally act as user `1`. Money and percentages arrive as quoted strings (or whole integers) and always return as fixed 1-decimal strings.
  - *How it's done:* Pydantic v2 schemas in `app/api/schemas.py` with unknown-field rejection, strict integer payload IDs, and shared monetary validators/serializers.
- **Clear HTTP status codes and safe errors:** Creating records returns `201`, reads and voids return `200`, and removing a member returns `204` (empty body). Bad JSON shapes return `422`, business rule errors return `400`, missing items return `404`, and conflicts return `409`. Unexpected crashes log details on the server and return a generic `500` message that hides SQL and internal details.
  - *How it's done:* Centralized exception handlers in `app/api/errors.py` mapping domain errors to consistent JSON payloads.
- **Exact retry answers:** Expense and settlement writes return the exact saved JSON text from the database, so a network retry always receives the exact original response even if the expense was later voided.
  - *How it's done:* Returning stored JSON snapshots via FastAPI direct responses instead of re-serializing live ORM rows.

**Key Tradeoffs:**
- **App builder with injected DB engine over one hardcoded database:** Lets you run the exact same API against the demo file, a rehearsal file, or temporary test files without changing code.
- **Creating tables on server startup over creating them on import:** Stops Python imports from accidentally creating or modifying `expense_app.db`.
- **Thin routes over putting SQL queries in endpoints:** Keeps transaction boundaries, optimistic retries, and business rules in one place instead of repeating them across routes.
- **Returning saved response text over rebuilding from live tables:** Guarantees a retried creation request returns the exact original answer even after later voids or member removals.
- **Clean error messages over echoing raw bad inputs:** If someone sends broken data (like NaN), echoing it back can crash the JSON error builder.
- **Strict JSON payload IDs over auto-converting booleans or strings:** Stops `true` from silently turning into user `1` inside JSON bodies (URL path IDs still parse normal numeric strings).

References: [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/), [FastAPI direct responses](https://fastapi.tiangolo.com/advanced/response-directly/), [FastAPI error handling](https://fastapi.tiangolo.com/tutorial/handling-errors/), and [Starlette release notes](https://starlette.dev/release-notes/).

---

## 2026-11-26 23:47 - Phase 6: Repeatable Demo Seed and Final Review

Adds a repeatable demo script (`seed.py`) that loads a realistic 4-person trip through the real services so Swagger UI is ready to demo immediately.

**Files Built:**
- `seed.py`: Repeatable demo loader (`seed_demo(db_engine)`), locked `DemoResult` output, and terminal summary printer.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: Final setup, reset, seed, run commands, and complete tradeoff log.

**Demo Scenario (`Goa Trip Demo`, INR):**
- **Users:** Asha, Kabir, Meera, and Ravi (using dedicated demo emails).
- **Expenses:**
  1. Asha pays `1200.5` (`EQUAL`, airport taxi).
  2. Kabir pays `4800.0` (`EXACT` shares: `1500.0`, `900.0`, `1200.0`, `1200.0`, accommodation).
  3. Meera pays `3000.5` (`PERCENTAGE`: `10%`, `20%`, `30%`, `40%`, dinner and activities - shows fractional quotas and `user_id` tie-breaking).
- **Partial settlement:** Ravi pays Kabir `500.0`.
- **Fresh balances:** Asha `-899.8`, Kabir `+2499.8`, Meera `+600.3`, Ravi `-2200.3`.
- **Suggested settlement plan (3 transfers):** Ravi pays Kabir `2200.3`, Asha pays Meera `600.3`, Asha pays Kabir `299.5`.

**How It Works:**
- **Safe to run more than once:** Running `python seed.py` again finds the existing demo users and group by email/name, replays the fixed retry keys, runs the ledger reconciliation check, and leaves IDs, balances, and row counts untouched. It prints the real IDs, current balances, suggested payments, and Swagger API paths.
  - *How it's done:* Transactional user/group setup followed by real service calls with fixed versioned `Idempotency-Key` values and a final reconciliation check.

**Key Tradeoffs:**
- **Stable demo emails and reserved group name over hardcoded IDs:** Lets seeding run safely alongside any existing users or groups; actual IDs are looked up and printed for Swagger.
- **Creating demo users and group in one transaction over saving them separately:** If the demo group conflicts with an existing group, newly created demo users roll back cleanly too.
- **Calling real accounting services over raw SQL inserts:** Pushes demo data through the exact same split strategies, version guards, idempotency checks, and reconciliation as live API calls.
- **Saving each demo step in its own transaction over one giant transaction:** If seeding stops halfway, running it again safely picks up where it left off using the fixed idempotency keys.
- **Keeping later demo changes over wiping on every run:** Live payments and voids performed during a demo stay in the ledger; wiping data requires an explicit database reset command.
- **Stopping on name/currency/member conflicts over reusing an unknown group:** Prevents `seed.py` from accidentally adding demo expenses to a real group that happens to share the same name.

---

## 2026-11-28 00:09 - Phase 7A: UI API Client and Setup

Adds a typed HTTP client for all 15 backend operations and installs Streamlit for the next UI phase.

**Files Built:**

- `ui/__init__.py`: Isolated frontend package.
- `ui/api_client.py`: `ApiClient`, typed request payloads and response records, `ApiResult`, and `ApiError`.

**How It Works:**

- **One client for every screen:** UI code can call all 15 existing endpoints through one HTTP client. Each call returns the real status code, original JSON, typed data, or a readable error.
  - *How it's done:* HTTPX connection pooling, a 10-second timeout, explicit cleanup with a context manager, and Pydantic response shape checks. Frontend code imports no backend or database modules.
- **Exact input text:** Money and percentages reach FastAPI unchanged, including deliberately invalid input such as `"10.00"`. Expense and settlement calls pass optional retry keys unchanged.
  - *How it's done:* String fields in `ExpensePayload`, `ParticipantPayload`, and `SettlementPayload`, direct JSON payloads, and an optional `Idempotency-Key` header. Split calculations and input rules remain on the backend.
- **Readable failures:** HTTP errors, validation field paths, connection failures, timeouts, invalid URLs, and malformed responses become error records. Member removal correctly accepts an empty `204` response.
  - *How it's done:* Central response parsing into `ApiError`; `ApiResult.status_code` keeps HTTP failures distinct from requests that received no response. No automatic write retries or redirects.
- **Configurable backend:** The client uses a supplied URL first, then `API_BASE_URL`, then `http://127.0.0.1:8000`.
  - *How it's done:* Constructor configuration, URL validation, and an injectable HTTP transport. `httpx.MockTransport` supplies controlled responses in tests without starting a server.
- **Setup for the next screens:** Streamlit is installed, and strict typing includes the frontend package. The Quickstart shows both terminals and marks the UI entrypoint as pending Phase 7B.
  - *How it's done:* `streamlit==1.67.0` in `requirements.txt`, `ui` in the mypy file list, and client tests in `tests/test_ui_client.py`.

**Key Tradeoffs:**

- **Chose HTTP calls over importing services because** the UI must use the same validation, transactions, and ledger behavior as other API clients.
- **Chose unchanged input strings over local money conversion because** backend validation must see the exact decimal precision entered during the demo.
- **Chose result records over uncaught HTTP exceptions because** screens need to show `201` replay responses, `409` conflicts, and field errors without crashing.
- **Chose manual write retries over automatic retries because** a timed-out request may already have committed. Reusing the same key lets the backend return the saved result.
- **Chose response shape checks over repeating business validation because** malformed replies should be reported while accounting rules stay in FastAPI.
- **Chose skipping NumPy's third-party type files over weakening project checks because** Streamlit installs NumPy with Python 3.12 type syntax on the local Python 3.12 environment. Project code does not use NumPy and remains strictly checked against Python 3.11.

---

## 2026-11-28 00:28 - Phase 7B: Streamlit Dashboard and Expenses

Adds a runnable Streamlit UI for group balances, suggested payments, expense creation, retries, history, and voids.

**Files Built:**

- `ui/app.py`: Streamlit entrypoint, backend connection check, group discovery and selection, refresh, and tab layout.
- `ui/views/__init__.py`: Session data scoped to the backend URL and group, name and money display helpers, and request result display.
- `ui/views/dashboard.py`: Active and inactive member balances, simplified transfers, settled state, and payment drafts.
- `ui/views/expenses.py`: Three split forms, retry key controls, response status and JSON, full expense history, and void actions.

**How It Works:**

- **Find a group without a list endpoint:** The sidebar starts with Group ID 1, accepts another ID, and collects known IDs from each user's cross-group balances. The connection indicator checks the existing users endpoint.
  - *How it's done:* `GET /users`, `GET /users/{user_id}/balances`, and `GET /groups/{group_id}` through `ApiClient`. Session state keeps discovered IDs and names; Quick Refresh repeats discovery and current data reads.
- **Show who owes money:** The Dashboard includes former members and labels positive balances as Owed money, negative balances as Owes money, and zero as Settled. Suggested transfers use the group's currency. An empty plan shows the settled state.
  - *How it's done:* Current balance and simplify endpoints, names from the users list, quoted API money strings, and Decimal comparisons used only to label balance signs. Prepare Payment copies a transfer into a session draft without making an HTTP write.
- **Enter exact split inputs:** The expense form sends only user IDs for EQUAL, per-person amount strings for EXACT, and percentage strings for PERCENTAGE. Payers and participants come from active group members.
  - *How it's done:* Split type and participant widgets sit outside `st.form` so their fields update immediately. The submitted form sends raw text to the API, including `10.00` and editable currency values for validation demos.
- **Show retries and conflicts:** A generated key can stay fixed across submissions or rotate after a success. Errors preserve the key for another attempt. Every request result shows its actual HTTP status and JSON.
  - *How it's done:* UUID request keys, optional `Idempotency-Key` headers, Keep Same Key controls, and `ApiResult` records retained separately for each backend and group.
- **Refresh after a write:** Successful expense and void calls immediately reload balances, plan, and history. Voided rows remain visible and have no void button. HTTP and connection failures show error boxes while the page remains usable.
  - *How it's done:* Streamlit reruns after successful writes, fresh HTTP reads instead of cached financial data, and central error display. AppTest exercises screen interactions with a mock HTTP transport.

**Key Tradeoffs:**

- **Chose native Streamlit widgets over custom browser components because** the demo needs forms and tables that run from the existing Python environment.
- **Chose text inputs over numeric controls for money because** request strings must preserve decimal precision and allow backend rejection demos.
- **Chose split selectors outside the form over putting every field inside because** Streamlit batches form changes until submit; participant fields must update before submission.
- **Chose fresh financial reads over caching balances because** retries and voids need to show the current backend state immediately.
- **Chose payment drafts over automatic settlements because** a suggested transfer must be reviewed before recording real money moved.
- **Chose session data scoped to backend and group over shared global state because** switching groups or servers must not reuse another group's draft or request result. The backend remains the only source of ledger data.

---

## 2026-11-28 00:42 - Phase 7C: Settlements, Users, Groups, and Live Verification

Completes the four-tab UI and verifies the interview demo through a real seeded FastAPI server.

**Files Built:**

- `ui/views/settlements.py`: Payment form, prepared draft values, optional retry keys, response display, and settlement history.
- `ui/views/users_groups.py`: User creation and details, balances by currency, group creation, and member changes.
- `ui/app.py`: Four-tab layout, first-user setup when no group exists, and selection of newly created groups.
- `ui/views/__init__.py`, `ui/views/dashboard.py`, `ui/views/expenses.py`: Shared retry controls and session state, one-time payment pre-fill, and existing expense behavior.

**How It Works:**

- **Review a suggested payment before recording it:** Prepare Payment fills the sender, recipient, amount, and currency in Settlements. The user must click Record Settlement to send a payment. A successful write refreshes balances, plan, and history.
  - *How it's done:* A pending pre-fill flag applies each new draft once before form widgets are created. A fresh key marks the prepared request; retries keep that key and receive the stored backend response. Invalid drafts involving inactive members can be cleared or used after the member is added back.
- **Keep currencies separate:** Selecting a user shows their details and one balance table per currency. The UI displays the API's exact money strings and does not calculate a total across currencies.
  - *How it's done:* `GET /users/{user_id}` and `/balances`, grouped by the response currency field. Discovered group IDs also update the sidebar choices.
- **Create and manage a group:** Users and Groups can create the first user and group on an empty database. New groups become active immediately. Add and Remove Member actions refresh active choices, and a blocked removal shows the backend error.
  - *How it's done:* Existing user, group, and membership endpoints only. A pending group ID is applied before sidebar widgets are created on the next rerun. Users and Groups stays available when the selected group returns `404`.
- **Use the same retry behavior for expenses and payments:** Both forms support generated keys, optional blank keys, reuse, rotation after success, and visible status codes and JSON. Failed writes preserve the key.
  - *How it's done:* Shared `request_key_controls()` and operation-specific state. Monetary fields remain strings; ledger checks, membership rules, concurrency, and idempotency stay in FastAPI.
- **Verify the complete demo over HTTP:** The live test creates all three split types, replays writes, checks validation and conflicts, voids expenses, changes membership, creates a USD group, and records the INR settlement plan to zero.
  - *How it's done:* AppTest drives the real UI against a Uvicorn process seeded by `seed.py` into a temporary database. The fixture stops its process and checks that its local port is closed. Mock HTTP screen tests cover individual errors and empty-database setup.

**Key Tradeoffs:**

- **Chose applying each draft once over restoring it on every rerun because** the user must be able to edit the amount before submitting.
- **Chose separate currency tables over a combined net total because** INR and USD cannot be added without exchange rates and a conversion policy.
- **Chose backend membership checks over repeating balance rules in the UI because** removal must use the current transactional balance.
- **Chose selecting a created group on the next rerun over changing an existing widget mid-render because** Streamlit only permits setting its value before that widget is created.
- **Chose a live HTTP lifecycle test alongside mock tests because** controlled replies cover failures quickly, while the real server verifies payloads, saved retry responses, and final balances together.
- **Chose a temporary seeded database over reusing the demo file because** automated payments and voids must leave the interview's saved data untouched.

---
