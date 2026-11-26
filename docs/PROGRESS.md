# Progress and Design Tradeoffs

Completed: all six phases. The backend MVP and demo seed are complete.
Progress timestamps use Asia/Calcutta (UTC+05:30). Stored application timestamps use UTC.

## 2026-11-26 22:26: Phase 1, project layout and database

Verified with Python 3.12.4:

- `python -m pytest -q`: 57 passed.
- `python -m ruff check .`: passed.
- `python -m ruff format --check .`: passed.
- `python -m mypy`: no issues in 9 source files.
- `python -m pip check`: no broken requirements.
- `python -m app.database`: created the local `expense_app.db` with all eight tables.
- Initialization preserves existing data. Reset behavior was verified only against temporary test files.
- Python 3.11 syntax and dependency Python requirements were checked. A Python 3.11 interpreter
  is not installed locally, so runtime tests used Python 3.12.4.
- Source contains no floating-point literals. The docs retain the requested 10-line syntax reference.

Implemented files:

- `app/__init__.py`, `app/domain/__init__.py`, `app/repositories/__init__.py`,
  `app/services/__init__.py`, `app/api/__init__.py`: package layout for later phases.
- `app/database.py`: shared `Base`, engine factory, `SessionLocal`, close-only `get_db()`,
  `init_db()`, initialization/reset CLI, connection-level foreign keys, a 5000 ms busy timeout,
  and explicit `BEGIN` handling.
- `app/models.py`: `User`, `Group`, `GroupMember`, `Expense`, `ExpenseSplit`,
  `GroupMemberBalance`, `Settlement`, `IdempotencyRecord`, persistence enums, and UTC timestamps.
- `tests/conftest.py`, `tests/test_database.py`: isolated SQLite fixtures, schema constraints,
  transaction rollback, savepoint rollback, transactional DDL, session cleanup, and CLI behavior.
- `requirements.txt`: runtime, testing, and quality dependencies.
- `pyproject.toml`: pytest configuration, Python 3.11 Ruff rules, and strict mypy configuration.
- `.gitignore`: environments, caches, secrets, and local SQLite files.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: setup, syntax reference, phase status, and tradeoffs.

Schema decisions:

- Money columns store integer minor units. Column names use `units` so changing the scale later
  will not require renaming schema fields. Balances use the required `net_balance` column.
- Payers, settlement participants, and balance rows reference group membership through composite
  foreign keys. Expense splits reference their expense and user. Phase 4 will validate that split
  participants belong to the expense's group.
- Positive balances mean money owed to a user; negative balances mean money the user owes.
- Currency belongs to a group, defaults to `INR`, and has three uppercase letters. Request currency
  matching and currency immutability will be enforced in Phase 4.
- Membership rows and balances remain after deactivation to preserve historical references.
- Ledger tables have no cascading deletes. Service APIs will allow only expense creation, expense
  voiding, and settlement creation. Append-only behavior and balance reversal arrive in Phase 4;
  direct database access can still modify rows.
- `groups.version` prepares for group-level conditional updates. Optimistic retries arrive in Phase 4.
- Idempotency has a unique `(group_id, operation, key)`, a request hash, and a stored successful response.
  Request matching, response replay, and atomic recording with ledger writes arrive in Phase 4.
- Expense status is `ACTIVE` or `VOID`; void status and timestamp must be consistent. Split types are
  `EQUAL`, `EXACT`, and `PERCENTAGE`.
- Expenses and settlements have `(group_id, id)` history indexes. Balances have a `user_id` index.
- Aggregate rules such as split totals, group zero-sum balances, and ledger reconciliation belong to
  the transactional service layer in Phase 4.

Tradeoffs:

- Chose SQLite over PostgreSQL because the demo needs one local file and no database server.
  SQLite permits one writer at a time; the busy timeout handles short waits, with bounded retries
  for conflicts planned in Phase 4.
- Chose SQLAlchemy-controlled transactions over the SQLite driver's legacy mode because reads,
  savepoints, and schema changes must participate in explicit commit/rollback boundaries.
  Reference: [SQLAlchemy SQLite transaction guidance](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#enabling-non-legacy-sqlite-transactional-modes-with-the-sqlite3-or-aiosqlite-driver).
- Chose integer minor units over binary floating-point storage because every ledger amount and
  balance delta must remain exact. `SCALE = 10` and monetary input validation arrive in Phase 2.
- Chose ledger tables plus materialized balances over scanning all historical rows because group
  balance reads should depend on member count. Atomic updates and reconciliation arrive in Phase 4.
- Chose a group version over per-member versions because a single expense updates several balances
  and one counter can protect group membership and ledger mutations together.
- Chose retained membership rows over deleting memberships because old ledger entries must keep
  valid references after a member leaves.
- Chose persisted response snapshots over reconstructing idempotent responses because a later void
  must not change the response returned for an earlier successful request.
- Chose `create_all()` over migrations for the local MVP. Schema changes require a local reset;
  existing tables are not automatically updated.
- Chose temporary database files over one shared in-memory connection because tests need independent
  connections and the same transaction behavior as the demo database.

## 2026-11-26 22:38: Phase 2, money and split strategies

Verified with Python 3.12.4:

- `python -m pytest -q`: 194 passed, including 137 new money and split tests.
- `python -m ruff check .` and `python -m ruff format --check .`: passed.
- `python -m mypy`: no issues in 15 source files.
- Python 3.11 syntax, absence of floating-point types/literals, punctuation rules, and the
  10-line QUICKSTART syntax reference were checked.

Implemented files:

- `app/domain/money.py`: the single `SCALE = 10`, scale-derived decimal precision, finite decimal
  parsing, sign/precision/storage validation, `to_units()`, and signed `format_units()`.
- `app/domain/enums.py`: shared `SplitType`, moved out of the ORM module.
- `app/domain/splits.py`: frozen `SplitParticipant` and `Split` dataclasses, abstract `SplitStrategy`,
  `EqualSplitStrategy`, `ExactSplitStrategy`, `PercentageSplitStrategy`, percentage validation,
  and the extensible `SplitStrategyFactory` registry.
- `app/api/types.py`: `PositiveAmount`, `NonNegativeAmount`, and `Percentage` Pydantic types.
  Before validators check original inputs; money serializers return fixed-precision JSON strings.
- `app/models.py`, `tests/test_database.py`: use the shared domain enum with the same stored values.
- `tests/test_money.py`, `tests/test_split_strategies.py`: conversion, Pydantic validation and JSON
  serialization, Hamilton tie-breaking, permutation stability, conservation, factory extensions,
  faulty allocation rejection, large values, low Decimal precision, and scale changes.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: amount contracts, focused test command, and design choices.

Behavior:

- Totals must be positive. Exact shares can be zero. Inputs such as `"10.00"` are rejected at scale 10
  even when trailing zeros do not change the numeric value. Non-finite values and booleans are rejected.
- Fractional money and percentages use JSON strings. Whole JSON integers are also accepted.
  Money outputs always include the configured number of decimal places.
- Input amounts are bounded by `(1 << 63) - 1` minor units for SQLite storage.
- Every strategy validates nonempty, unique, positive participant IDs. Results contain exactly one
  nonnegative integer share per participant, sorted by ID, and sum to the full expense total.
- EQUAL distributes one extra unit to the first remainder participants by user ID. PERCENTAGE uses
  exact Decimal quotas, floors, descending fractional remainders, then ascending user ID for ties.
- Percentages may use more decimal places than money and must total exactly 100. A local Decimal
  precision derived from the inputs prevents small contributions or remainder differences being lost.
- Strategy-specific fields are validated: equal has no values, exact requires amounts, percentage
  requires percentages. Registering a strategy needs no changes to the factory lookup or future service.
- Changing only `SCALE` to 100 passes conversion, Pydantic, serialization, and all three algorithm tests.
  Existing stored amounts need a data conversion or local reset if the scale changes.

Tradeoffs:

- Chose decimal text and integers over fractional JSON numbers because request parsers may convert
  fractions before validation. This keeps accepted values exact from the API boundary onward.
- Chose checking the original Decimal exponent over rounding or trimming zeros because the requirement
  rejects every input declaring more than the configured number of decimal places.
- Chose explicit SQLite integer limits over accepting unbounded amounts because a validated request
  must fit its eventual ledger column.
- Chose Largest Remainder over assigning all leftover units to one participant because each allocation
  stays within its quota floor and ceiling, with reproducible user-ID tie-breaking.
- Chose an abstract strategy and registry over service `if/elif` branches because allocation behavior
  can be extended without changing expense orchestration.
- Chose immutable dataclasses and tuples over mutable allocation records because callers should not
  change a checked result before persistence.
- Chose input-derived local Decimal precision over the default 28 digits because percentage sums and
  remainder ordering must also be exact for large totals and long fractional inputs.
- Participant ordering costs O(k log k). Percentage remainder ranking also costs O(k log k).
  Each strategy uses O(k) allocation storage for k participants.

References: [Pydantic validators](https://docs.pydantic.dev/latest/concepts/validators/#field-validators),
[Pydantic serializers](https://docs.pydantic.dev/latest/api/functional_serializers/#pydantic.functional_serializers.PlainSerializer),
and [Decimal contexts](https://docs.python.org/3/library/decimal.html#decimal.localcontext).

## 2026-11-26 22:47: Phase 3, debt simplification

Verified with Python 3.12.4:

- `python -m pytest -q`: 233 passed, including 39 new debt planner tests.
- `python -m ruff check .` and `python -m ruff format --check .`: passed.
- `python -m mypy`: no issues in 17 source files.
- Python 3.11 syntax, absence of floating-point types/literals, punctuation rules, and the
  10-line QUICKSTART syntax reference were checked.

Implemented files:

- `app/domain/debts.py`: frozen `Transfer` dataclass and pure `simplify_balances()` function.
  Validates positive integer user IDs, signed SQLite integer balances, and the zero-sum invariant.
  Copies nonzero balances in user-ID order, matches exact opposites through amount buckets and
  FIFO queues, then uses `heapq` for largest-credit/largest-debt matching.
- `tests/test_debt_simplification.py`: chain simplification, cycle cancellation, empty/settled groups,
  duplicate exact amounts, pre-pass behavior, heap tie-breaking and remainders, invalid inputs,
  SQLite bounds, aggregate totals exceeding one SQLite integer, input immutability, scale changes,
  and the distinction between the greedy bound and global optimality.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: focused debt test command, function contract, and tradeoffs.

Behavior and guarantees:

- Positive balances are receivables; negative balances are payables. Each proposed payment increases
  the sender's net balance and decreases the recipient's net balance by the same integer amount.
- Exact matches are ordered by ascending debtor ID, with ascending creditor ID for duplicate amounts.
  Remaining heap entries use negative outstanding amounts and user IDs as deterministic priority keys.
- Transfers are positive, connect distinct members, and never exceed either remaining position.
  Read-only mappings are accepted and the caller's balances remain unchanged.
- Sorting costs O(N log N), the exact-pair pass costs O(N), and heap matching costs O(N log N).
  Working memory is O(N) for N group members.
- For K nonzero balances, the plan uses at most K - 1 transfers. Each greedy transfer clears at least
  one position and the final transfer clears both remaining positions. Exact pairs clear two at once.
  An empty or already-settled group returns an empty tuple.
- Tests independently apply every transfer and verify zero final balances, no overpayment,
  conservation, and the transfer bound. This includes all 343 small four-member zero-sum vectors
  and all 120 insertion orders of a five-member example.
- Greedy is not globally optimal. For balances `[60, 40, 40, -80, -30, -30]`, the implemented algorithm
  produces five transfers; a valid four-transfer plan is verified in the same test.

Tradeoffs:

- Chose greedy two heaps over bitmask DP because O(N log N) planning and an N - 1 transfer bound
  keep the implementation small. Bitmask DP considers exponentially many subsets to optimize count.
- Chose an exact-pair pass over immediately splitting the largest balances because equal opposite
  positions can be cleared directly. Amount buckets and `deque.popleft()` keep this pass linear
  after the initial user-ID sort.
- Chose sorting plus user-ID priority keys over depending on mapping insertion order because the
  same balance snapshot must produce the same plan regardless of query or input ordering.
- Chose a pure function with immutable transfer records over database writes inside the algorithm
  because planning and recording actual payments have separate responsibilities. Phase 4 will own
  the database transaction for each recorded settlement.
- Chose Python integer sums over fixed-width intermediate arithmetic because a valid group's total
  credits can exceed one SQLite integer even when every stored balance fits its column.

## 2026-11-26 23:09: Phase 4, repositories and transactional services

Verified with Python 3.12.4:

- `python -m pytest -q`: 298 passed, including 65 new service, transaction, and reconciliation tests.
- `python -m ruff check .` and `python -m ruff format --check .`: passed.
- `python -m mypy`: no issues in 33 source files.
- Python 3.11 syntax, absence of floating-point types/literals, punctuation rules, and the
  10-line QUICKSTART reference were checked.

Implemented files:

- `app/domain/errors.py`: business validation, not-found, conflict, retryable version-conflict,
  and accounting-invariant failures. HTTP translation is reserved for Phase 5.
- `app/domain/enums.py`, `app/models.py`: share expense status and idempotency operation enums
  without changing persisted values or the schema.
- `app/repositories/users.py`, `groups.py`, `ledger.py`, `balances.py`, `idempotency.py`:
  typed SQLAlchemy queries, ledger inserts, void transitions, conditional versions, materialized
  balance reads, bounded postings, and persistent response snapshots.
- `app/services/users.py`, `groups.py`, `expenses.py`, `settlements.py`, `balances.py`:
  complete service use cases, strategy injection, membership/currency validation, expense reversal,
  real payments, cross-group user balances, debt planning, and ledger reconciliation.
- `app/services/transactions.py`: one initial attempt and at most three retries, each using a new
  session and transaction. Commit failures are handled before returning the result.
- `app/services/dtos.py`: frozen commands and detached read records, JSON-safe write responses,
  UTC timestamps, and money formatting through the shared helpers.
- `tests/conftest.py`, `tests/test_services.py`, `tests/test_transactions.py`,
  `tests/test_reconciliation.py`: reusable service fixtures and database integration tests.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: service contracts, focused verification, and tradeoffs.

Behavior:

- Users have normalized, case-insensitive emails with local syntax validation. Groups require
  nonempty, unique initial members and a three-letter uppercase currency.
- A group mutation uses `UPDATE groups SET version = version + 1 WHERE id = ... AND version = ...`.
  Membership changes, expense creation/voiding, and settlements use this same guard.
- Ledger rows, exact balance postings, the group version, and any idempotency response commit in one
  ACID transaction. Exceptions roll everything back. Ledger amounts and splits have no edit/delete
  service methods; voiding changes status and applies the exact inverse of the original postings.
- Expense participants and payers must be active members. Payers may fund expenses without sharing
  their cost. Currency must match the group. Postings must sum to zero and fit signed SQLite integers.
- Removal requires zero net balance and deactivates membership. Retained balances are included in
  reads and reconciliation. A later void can create a nonzero former-member balance; rejoining
  preserves it. New expenses and settlements require active members.
- Settlements record positive real payments between distinct members. Overpayments are retained as
  credit, so balances may change sign. Different currencies are never summed across groups.
- Idempotency is scoped to `(group_id, operation, key)`. Canonical request hashes ignore participant
  order and equivalent decimal formatting. Changed payloads conflict. Successful retries return
  the original status and response, including after a later void. Returned bodies cannot mutate
  the persisted snapshot.
- Version conflicts, SQLite busy/locked errors, and idempotency uniqueness races retry after rollback.
  Other unique violations become conflicts; unexpected reference/check failures become invariant
  errors. Unrelated operational failures are propagated without retrying.
- Reconciliation independently rebuilds balances from active expenses, their raw splits, and all
  recorded settlements. It checks membership references, split totals, row coverage, and exact equality.
  Balance reads and debt planning never scan the historical ledger.

Tradeoffs:

- Chose one conditional group version over per-member versions because every group mutation can
  protect its membership checks and several balance updates with one counter.
- Chose complete transaction retries with fresh sessions over reusing stale ORM objects because
  failed attempts must reread membership, versions, and idempotency state.
- Chose SQLite error codes over matching lock-error text because extended busy/locked codes share
  stable primary codes. The existing database busy timeout supplies waiting; no Python mutex is used.
- Chose persisted response bodies plus a unique constraint over an in-memory request cache because
  replay must survive restarts and remain unchanged after an expense is voided.
- Chose independent ledger recomputation over reusing the write-posting helper because an audit
  must be able to detect a bug in the write calculation itself.
- Chose detached dataclasses over returning ORM instances because service results must remain
  readable after their transaction session closes.
- Chose retained membership rows over deletion because expense reversal must still reach every
  original participant. Rejoining restores active membership without resetting their balance.
- Chose recording actual overpayments over enforcing the suggested plan because real payment
  history must reflect the amount transferred, including a resulting credit.

Validation includes all split types, a partial payment followed by full settlement, zero-balance
removal, double-void rejection, currency/membership failures, replay after voiding, hash conflicts,
response-copy isolation, stale versions across separate sessions, four-attempt exhaustion, actual
SQLite writer contention, commit-stage failure, rollback after flushed writes, a real unique-key
collision followed by replay, ledger/cache corruption detection, integer overflow, and SCALE = 100.

References: [SQLAlchemy transaction contexts](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html),
[conditional ORM updates](https://docs.sqlalchemy.org/en/20/orm/queryguide/dml.html#selecting-a-synchronization-strategy),
and [SQLite result codes](https://www.sqlite.org/rescode.html).

## 2026-11-26 23:28: Phase 5, FastAPI and HTTP integration

Verified with Python 3.12.4:

- `python -m pytest -q`: 379 passed, including 81 new HTTP integration tests.
- `python -m ruff check .`, `python -m ruff format --check .`, and `python -m pip check`: passed.
- `python -m mypy`: no issues in 46 source files.
- Live Uvicorn on `127.0.0.1:8000`: Swagger returned 200, OpenAPI contained all 15 operations,
  and `/users` returned 200. The check used a temporary database and stopped the process afterward.
- Python 3.11 syntax and package requirements, absence of floating-point types/literals,
  punctuation rules, and the 10-line QUICKSTART reference were checked.

Implemented files:

- `app/main.py`: `create_app(db_engine)`, startup table initialization through lifespan, session-factory
  injection, engine disposal on shutdown, router registration, and `app.main:app` for Uvicorn.
  Constructing or importing the application does not open a database connection.
- `app/api/dependencies.py`: bounded path IDs, the optional `Idempotency-Key` header, and request-level
  service providers using the app's session factory. Each service transaction still gets a fresh session.
- `app/api/schemas.py`: Pydantic v2 inputs and outputs, strict positive payload IDs, unknown-field
  rejection, trimmed text, membership/participant uniqueness, strategy-specific participant fields,
  shared monetary validation, and consistent UTC timestamp serialization.
- `app/api/routers/__init__.py`, `users.py`, `groups.py`, `expenses.py`, `balances.py`, `settlements.py`:
  all 15 requested operations, including member removal, expense voiding, per-user balances, and plans.
- `app/api/errors.py`: consistent JSON errors for schema validation, business rules, missing records,
  conflicts, and internal failures. Internal responses omit SQL and accounting details.
- `tests/conftest.py`, `tests/test_api.py`, `tests/test_api_validation.py`,
  `tests/test_api_transactions.py`: TestClient fixtures, lifecycle and schema cases, error mapping,
  retry exhaustion, rollback, original-response replay, lifespan initialization, and database isolation.
- `requirements.txt`: explicitly pins the already verified Starlette 1.10.0 compatibility dependency.
- `pyproject.toml`: ignores only the exact Starlette warning recommending httpx2 for TestClient.
  The requested httpx backend remains in use; all other warnings are still errors.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: working server command, Swagger payload example,
  HTTP statuses, API test command, and current dependency/transaction behavior.

HTTP behavior:

- Resource creation returns 201. Reads and expense voiding return 200. Membership removal returns 204
  with an empty body. IDs identify users through request payloads, within the MVP's authentication scope.
- Schema errors return 422, business-rule failures 400, missing resources 404, and conflicts 409.
  Unexpected failures return 500 with a generic message and are logged on the server.
- Fractional money and percentages use quoted text. Money validation rejects extra decimal places,
  non-finite values, booleans, and unquoted fractional numbers before a ledger write. Whole JSON
  integer amounts remain accepted. JSON money and signed balances are always strings.
- Payload IDs are strict integers; path IDs are parsed from URL text and then range-checked.
  Exact zero shares and percentage precision beyond money precision are supported.
- Pydantic checks participant field shape. Split totals and percentage sums remain domain rules
  enforced by the existing strategies. Currency and active membership remain service checks.
- Expense and settlement writes return the stored JSON body directly, preserving the original
  response bytes on retries, including after voiding or removal. Reads use declared response models.
- API tests perform the full multi-user lifecycle with all three split types, a partial payment,
  simplification, actual settlement, zero final balances, and independent ledger reconciliation.

Tradeoffs:

- Chose an application factory with an injected engine over one fixed application database because
  TestClient must exercise the same stack against isolated temporary files.
- Chose lifespan initialization over import-time `create_all()` because imports must not open or
  modify the demo database. Startup initializes only the engine supplied to that application.
- Chose thin synchronous routers over placing ORM operations in request handlers because the
  existing services own transaction boundaries, retries, membership checks, and accounting rules.
- Chose direct stored-response replay over serializing a current ORM object because later state
  changes must not alter a successful network retry. Read timestamps match stored write timestamps.
- Chose JSON-safe validation issues without raw input/context over echoing rejected values because
  invalid non-finite numbers and exception objects must not break error response serialization.
- Chose strict payload IDs over coercing booleans or numeric strings because `true` must not select
  user 1. URL IDs still use normal integer parsing.
- Chose the requested httpx TestClient backend over adding httpx2. The pinned Starlette version
  supports that backend but emits a deprecation warning, handled with one exact pytest filter.

References: [FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/),
[direct responses](https://fastapi.tiangolo.com/advanced/response-directly/),
[error handling](https://fastapi.tiangolo.com/tutorial/handling-errors/), and
[Starlette compatibility notes](https://starlette.dev/release-notes/).

## 2026-11-26 23:47: Phase 6, repeatable demo and final review

Verified with Python 3.12.4:

- `python -m pytest -q`: 389 passed, including 10 new seed integration tests.
- `python -m ruff check .`, `python -m ruff format --check .`, and `python -m pip check`: passed.
- `python -m mypy`: no issues in 48 source files, including the root seed script.
- Ran `python seed.py` twice against the local `expense_app.db`: group 1, four demo users,
  three expenses, and one partial settlement. The second run preserved IDs, balances, and row counts.
- Live Uvicorn verification on port 8000 returned the seeded expense history, exact balances,
  partial settlement, and three-payment plan. Swagger returned 200. Reconciliation passed.
  The verification server was stopped; the seeded database is retained for the interview demo.
- All 48 source files parse with Python 3.11 syntax. Installed dependency pins and their Python
  requirements were checked. No monetary floating-point types/literals or disallowed punctuation
  were found; there is one production SCALE definition and the syntax reference has ten lines.

Implemented files:

- `seed.py`: `seed_demo(db_engine)`, frozen `DemoResult`, transactional identity/group bootstrap,
  three expense commands through production services, an idempotent partial payment, reconciliation,
  and CLI output containing actual IDs, current balances, suggested payments, and API paths.
- `tests/test_seed.py`: complete scenario and HTTP reads, repeatability, interrupted-run recovery,
  reuse of existing demo users, preservation of unrelated groups, reserved-name/currency/membership
  conflicts, ambiguous group names, reruns after voiding, SCALE = 100, and two actual CLI executions.
- `pyproject.toml`: includes `seed.py` in the default strict mypy command.
- `docs/QUICKSTART.md`, `docs/PROGRESS.md`: final setup/reset/seed/run/check commands, fresh-demo
  balances, Swagger demo order, and completed phase status. Removed obsolete future-phase setup text.

Demo scenario:

- Asha, Kabir, Meera, and Ravi use demo-specific emails in the INR `Goa Trip Demo` group.
- Asha pays `1200.5` for an EQUAL airport taxi. Kabir pays `4800.0` for EXACT accommodation shares
  of `1500.0`, `900.0`, `1200.0`, and `1200.0`.
- Meera pays `3000.5` for dinner and activities split by `10`, `20`, `30`, and `40` percent.
  The seed exercises fractional quotas and user-ID tie-breaking.
- Ravi pays Kabir `500.0` as a partial settlement. On a fresh database, net balances are Asha
  `-899.8`, Kabir `2499.8`, Meera `600.3`, and Ravi `-2200.3`.
- Suggested payments are Ravi to Kabir `2200.3`, Asha to Meera `600.3`, and Asha to Kabir `299.5`.
  These remain suggestions until recorded as actual settlements through the API.

Tradeoffs:

- Chose stable demo emails and a reserved group name over fixed database IDs because seeding must
  coexist with existing users and groups. Actual IDs are looked up and printed for Swagger.
- Chose one bootstrap transaction over separate identity commits because a conflicting demo group
  must roll back newly created demo identities as well.
- Chose existing accounting services over bulk ledger inserts because seeding must exercise the same
  strategies, balances, version guards, idempotency constraints, and reconciliation as the API.
- Chose resumable per-use-case transactions over one transaction covering the entire demo because
  committed operations can be replayed safely after interruption using fixed versioned keys.
- Chose preserving later demo changes over resetting records on every run because recorded payments
  and voids must remain ledger history. Reset is an explicit database command that deletes all app data.
- Chose rejecting name/currency/membership collisions over adopting an unrelated group because the
  seed must not add financial activity to a group it cannot identify as its demo.

Final review: all 15 required endpoints are implemented. The six approved phases include domain
unit tests, database/service tests, TestClient integration tests, a reconciled seed, strict typing,
linting, formatting, and human-readable setup and interview tradeoffs. Runtime scope remains the
local FastAPI and SQLite backend with Swagger UI and the documented greedy settlement guarantee.

## 2026-11-26 23:55: Craft presentation preparation

- Prepared a ten-minute walkthrough in the conversation: scope, LLD, exact money and Hamilton
  allocation, atomic transactions, optimistic retries, idempotency, greedy planning, and test evidence.
- Included exact Swagger requests for expense creation/replay, changed-payload conflict, voiding,
  double-void rejection, three actual payments, and zero final balances.
- Checked the code paths in `app/services/expenses.py`, `app/services/transactions.py`,
  `app/repositories/groups.py`, `app/domain/splits.py`, and `app/domain/debts.py`.
- Read-only verification confirmed group 1's four expected balances, three active expense strategies,
  and one settlement. Application code and setup commands are unchanged.
- Chose a separate SQLite file for rehearsals over resetting the existing demo because the seed
  preserves later payments and voids. The walkthrough uses the existing DATABASE_URL override.
