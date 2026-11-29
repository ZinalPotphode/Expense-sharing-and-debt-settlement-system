"""Atomicity, conditional versions, bounded retries, and PostgreSQL contention."""

from collections.abc import Mapping
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.domain.enums import IdempotencyOperation
from app.domain.errors import ConflictError, InvariantError, VersionConflict
from app.models import Expense, Group, GroupMember, IdempotencyRecord, Settlement, User
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.idempotency import IdempotencyRepository
from app.repositories.users import UserRepository
from app.services.balances import BalanceService
from app.services.dtos import ExpenseCommand, SettlementCommand, user_data
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.settlements import SettlementService
from app.services.transactions import TransactionRunner


def test_stale_version_is_rejected_by_the_database_condition(
    session_factory: sessionmaker[Session], trip: tuple[UUID, tuple[UUID, ...], UUID]
) -> None:
    group_id, _, _ = trip
    with session_factory() as first, session_factory() as second:
        expected = GroupRepository(first).get(group_id).version
        first.rollback()
        with second.begin():
            GroupRepository(second).advance_version(group_id, expected)
        with pytest.raises(VersionConflict), first.begin():
            GroupRepository(first).advance_version(group_id, expected)
    with session_factory() as session:
        assert GroupRepository(session).get(group_id).version == expected + 1


def test_retry_uses_fresh_sessions_and_rolls_back_failed_attempts(
    transactions: TransactionRunner, session_factory: sessionmaker[Session]
) -> None:
    attempts: list[Session] = []

    def operation(session: Session) -> UUID:
        attempts.append(session)
        user = UserRepository(session).create("Retry", "retry@example.com")
        if len(attempts) < 3:
            raise VersionConflict("Injected conflict after a flushed insert.")
        return user.id

    user_id = transactions.run(operation)
    assert len(attempts) == 3 and len({id(session) for session in attempts}) == 3
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert UserRepository(session).get(user_id).email == "retry@example.com"


def test_retry_backoff_uses_increasing_delays(
    monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]
) -> None:
    delays: list[float] = []
    attempts = 0

    def no_jitter(lower: float, upper: float) -> float:
        return 0.0

    def operation(session: Session) -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 4:
            raise VersionConflict("Injected conflict.")
        return "complete"

    monkeypatch.setattr("app.services.transactions.time.sleep", delays.append)
    monkeypatch.setattr("app.services.transactions.random.uniform", no_jitter)
    runner = TransactionRunner(session_factory, base_backoff_seconds=0.01)
    assert runner.run(operation) == "complete"
    assert delays == pytest.approx([0.01, 0.02, 0.04])


def test_three_retries_after_initial_attempt_end_in_conflict_without_writes(
    transactions: TransactionRunner, session_factory: sessionmaker[Session]
) -> None:
    attempts = 0

    def operation(session: Session) -> None:
        nonlocal attempts
        attempts += 1
        UserRepository(session).create("Retry", "retry@example.com")
        raise VersionConflict("Injected conflict.")

    with pytest.raises(ConflictError, match="Concurrent group update"):
        transactions.run(operation)
    assert attempts == 4
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0


def test_retry_also_handles_a_failure_when_the_transaction_exits(
    transactions: TransactionRunner, session_factory: sessionmaker[Session]
) -> None:
    attempts = 0

    def fail_commit(session: Session) -> None:
        raise VersionConflict("Injected commit conflict.")

    def operation(session: Session) -> UUID:
        nonlocal attempts
        attempts += 1
        user = UserRepository(session).create("Retry", "retry@example.com")
        if attempts == 1:
            event.listen(session, "before_commit", fail_commit, once=True)
        return user.id

    user_id = transactions.run(operation)
    assert attempts == 2
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 1
        assert UserRepository(session).get(user_id).name == "Retry"


def test_real_postgresql_writer_contention_is_bounded_and_can_be_retried_later(
    transactions: TransactionRunner,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    group_id, _, _ = trip
    attempts = 0

    def operation(session: Session) -> str:
        nonlocal attempts
        attempts += 1
        session.execute(text("SET LOCAL lock_timeout = '50ms'"))
        GroupRepository(session).advance_version(group_id, 0)
        return UserRepository(session).create("Busy", "busy@example.com").email

    with session_factory() as writer:
        writer.execute(select(Group).where(Group.id == group_id).with_for_update()).scalar_one()
        with pytest.raises(ConflictError, match="Database is busy"):
            transactions.run(operation)
        assert attempts == 4
        writer.rollback()
    assert transactions.run(operation) == "busy@example.com"
    assert attempts == 5


def test_noncontention_database_failures_are_not_retried(transactions: TransactionRunner) -> None:
    attempts = 0

    def operation(session: Session) -> None:
        nonlocal attempts
        attempts += 1
        session.execute(text("SELECT * FROM missing_table"))

    with pytest.raises(ProgrammingError):
        transactions.run(operation)
    assert attempts == 1


def test_unexpected_reference_failure_becomes_an_invariant_error(
    transactions: TransactionRunner, trip: tuple[UUID, tuple[UUID, ...], UUID]
) -> None:
    def operation(session: Session) -> None:
        GroupRepository(session).add_member(trip[0], UUID(int=99999))

    with pytest.raises(InvariantError):
        transactions.run(operation)


def test_expense_retry_does_not_duplicate_ledger_or_advance_version_twice(
    monkeypatch: pytest.MonkeyPatch,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    original = GroupRepository.advance_version
    attempts = 0

    def conflict_once(repository: GroupRepository, group_id: UUID, version: int) -> None:
        nonlocal attempts
        attempts += 1
        original(repository, group_id, version)
        if attempts == 1:
            raise VersionConflict("Injected after a successful conditional update.")

    monkeypatch.setattr(GroupRepository, "advance_version", conflict_once)
    result = expense_service.create(trip[0], expense_command, "retry")
    assert result.status_code == 201 and attempts == 2
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Expense)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
        assert GroupRepository(session).get(trip[0]).version == 1
    balance_service.reconcile(trip[0])


@pytest.mark.parametrize("kind", ["expense", "settlement"])
def test_failure_after_idempotency_insert_rolls_back_the_entire_write(
    monkeypatch: pytest.MonkeyPatch,
    expense_service: ExpenseService,
    settlement_service: SettlementService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
    kind: str,
) -> None:
    original = IdempotencyRepository.store

    def fail_after_store(
        repository: IdempotencyRepository,
        group_id: UUID,
        operation: IdempotencyOperation,
        key: str | None,
        fingerprint: str,
        status_code: int,
        body: dict[str, object],
    ) -> None:
        original(repository, group_id, operation, key, fingerprint, status_code, body)
        raise RuntimeError("Injected failure after every write has flushed.")

    monkeypatch.setattr(IdempotencyRepository, "store", fail_after_store)
    group_id, members, _ = trip
    with pytest.raises(RuntimeError, match="Injected failure"):
        if kind == "expense":
            expense_service.create(group_id, expense_command, "rollback")
        else:
            settlement_service.create(
                group_id, SettlementCommand(members[1], members[0], Decimal(1)), "rollback"
            )
    with session_factory() as session:
        for model in (Expense, Settlement, IdempotencyRecord):
            assert session.scalar(select(func.count()).select_from(model)) == 0
        assert GroupRepository(session).get(group_id).version == 0
    assert all(row.net_balance == "0.0" for row in balance_service.group_balances(group_id))
    balance_service.reconcile(group_id)


def test_failed_void_restores_active_status_original_balances_and_version(
    monkeypatch: pytest.MonkeyPatch,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    result = expense_service.create(trip[0], expense_command, "original")
    before = balance_service.group_balances(trip[0])
    original = BalanceRepository.apply_deltas

    def fail_after_postings(
        repository: BalanceRepository, group_id: UUID, deltas: Mapping[UUID, int]
    ) -> None:
        original(repository, group_id, deltas)
        raise RuntimeError("Injected after reversal postings.")

    monkeypatch.setattr(BalanceRepository, "apply_deltas", fail_after_postings)
    with pytest.raises(RuntimeError, match="after reversal"):
        expense_service.void(trip[0], UUID(str(result.body["id"])))
    assert expense_service.list(trip[0])[0].status == "ACTIVE"
    assert expense_service.list(trip[0])[0].voided_at is None
    assert balance_service.group_balances(trip[0]) == before
    with session_factory() as session:
        assert GroupRepository(session).get(trip[0]).version == 1
    balance_service.reconcile(trip[0])


def test_unique_idempotency_collision_rolls_back_new_postings_then_replays_original(
    monkeypatch: pytest.MonkeyPatch,
    expense_service: ExpenseService,
    balance_service: BalanceService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
    expense_command: ExpenseCommand,
) -> None:
    original_result = expense_service.create(trip[0], expense_command, "collision")
    before = balance_service.group_balances(trip[0])
    original_replay = IdempotencyRepository.replay
    lookups = 0

    def miss_once(
        repository: IdempotencyRepository,
        group_id: UUID,
        operation: IdempotencyOperation,
        key: str | None,
        fingerprint: str,
    ) -> tuple[int, dict[str, object]] | None:
        nonlocal lookups
        lookups += 1
        if lookups == 1:
            return None
        return original_replay(repository, group_id, operation, key, fingerprint)

    monkeypatch.setattr(IdempotencyRepository, "replay", miss_once)
    assert expense_service.create(trip[0], expense_command, "collision") == original_result
    assert lookups == 2
    assert balance_service.group_balances(trip[0]) == before
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Expense)) == 1
        assert session.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1
        assert GroupRepository(session).get(trip[0]).version == 1
    balance_service.reconcile(trip[0])


def test_membership_insert_and_version_are_rolled_back_when_balance_creation_fails(
    monkeypatch: pytest.MonkeyPatch,
    group_service: GroupService,
    session_factory: sessionmaker[Session],
    trip: tuple[UUID, tuple[UUID, ...], UUID],
) -> None:
    original = BalanceRepository.create

    def fail(repository: BalanceRepository, group_id: UUID, user_id: UUID) -> None:
        original(repository, group_id, user_id)
        raise RuntimeError("Injected balance creation failure.")

    monkeypatch.setattr(BalanceRepository, "create", fail)
    with pytest.raises(RuntimeError):
        group_service.add_member(trip[0], trip[2])
    with session_factory() as session:
        assert session.get(GroupMember, (trip[0], trip[2])) is None
        assert GroupRepository(session).get(trip[0]).version == 0


def test_read_result_is_detached_before_session_closes(
    transactions: TransactionRunner, session_factory: sessionmaker[Session]
) -> None:
    result = transactions.run(
        lambda session: user_data(UserRepository(session).create("Asha", "asha@example.com"))
    )
    assert result.name == "Asha" and result.created_at.tzinfo is not None
    with session_factory() as session:
        assert UserRepository(session).get(result.id).email == result.email
