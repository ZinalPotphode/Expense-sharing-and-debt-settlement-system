"""Create a repeatable four-person trip using the application's accounting services."""

import argparse
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.database import engine, init_db
from app.domain.debts import Transfer
from app.domain.enums import SplitType
from app.domain.errors import AppError, ConflictError
from app.domain.money import format_units
from app.domain.splits import SplitParticipant
from app.models import Group, User
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.users import UserRepository
from app.services.balances import BalanceService
from app.services.dtos import (
    ExpenseCommand,
    ExpenseData,
    MemberBalanceData,
    SettlementCommand,
    SettlementData,
    UserData,
    user_data,
)
from app.services.expenses import ExpenseService
from app.services.settlements import SettlementService
from app.services.transactions import TransactionRunner

DEMO_GROUP_NAME = "Goa Trip Demo"
DEMO_MEMBERS = (
    ("Asha", "asha.demo@example.com"),
    ("Kabir", "kabir.demo@example.com"),
    ("Meera", "meera.demo@example.com"),
    ("Ravi", "ravi.demo@example.com"),
)


@dataclass(frozen=True, slots=True)
class DemoResult:
    group_id: UUID
    users: tuple[UserData, ...]
    expenses: tuple[ExpenseData, ...]
    settlements: tuple[SettlementData, ...]
    balances: tuple[MemberBalanceData, ...]
    transfers: tuple[Transfer, ...]


def _bootstrap(session: Session) -> tuple[UUID, tuple[UserData, ...]]:
    """Find or create demo identities together so partial setup can be rolled back."""
    users = {
        user.email.lower(): user
        for user in session.scalars(
            select(User).where(User.email.in_([email for _, email in DEMO_MEMBERS]))
        )
    }
    for name, email in DEMO_MEMBERS:
        if email not in users:
            users[email] = UserRepository(session).create(name, email)
    ordered = tuple(users[email] for _, email in DEMO_MEMBERS)
    groups = list(session.scalars(select(Group).where(Group.name == DEMO_GROUP_NAME)))
    if len(groups) > 1:
        raise ConflictError("Multiple Goa Trip Demo groups exist; use a separate demo database.")
    repository = GroupRepository(session)
    if groups:
        group = groups[0]
        member_ids = {member.user_id for member, _ in repository.members(group.id)}
        if group.currency != "INR" or member_ids != {user.id for user in ordered}:
            raise ConflictError(
                "Goa Trip Demo currency or membership differs; use a separate demo database."
            )
    else:
        group = repository.create(DEMO_GROUP_NAME, "INR")
        for user in ordered:
            repository.add_member(group.id, user.id)
            BalanceRepository(session).create(group.id, user.id)
    return group.id, tuple(user_data(user) for user in ordered)


def seed_demo(db_engine: Engine = engine) -> DemoResult:
    """Resume the demo without duplicating ledger entries or reversing later user changes."""
    init_db(db_engine)
    transactions = TransactionRunner(
        sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    )
    group_id, users = transactions.run(_bootstrap)
    asha, kabir, meera, ravi = users
    expenses = ExpenseService(transactions)
    settlements = SettlementService(transactions)
    balances = BalanceService(transactions)

    expenses.create(
        group_id,
        ExpenseCommand(
            payer_id=asha.id,
            amount=Decimal("1200.5"),
            split_type=SplitType.EQUAL,
            participants=tuple(SplitParticipant(user.id) for user in users),
            description="Airport taxi",
        ),
        "demo-goa-v1-airport-taxi",
    )
    expenses.create(
        group_id,
        ExpenseCommand(
            payer_id=kabir.id,
            amount=Decimal("4800.0"),
            split_type=SplitType.EXACT,
            participants=tuple(
                SplitParticipant(user.id, amount=Decimal(amount))
                for user, amount in zip(users, ("1500.0", "900.0", "1200.0", "1200.0"), strict=True)
            ),
            description="Beach house",
        ),
        "demo-goa-v1-beach-house",
    )
    expenses.create(
        group_id,
        ExpenseCommand(
            payer_id=meera.id,
            amount=Decimal("3000.5"),
            split_type=SplitType.PERCENTAGE,
            participants=tuple(
                SplitParticipant(user.id, percentage=Decimal(percentage))
                for user, percentage in zip(users, (10, 20, 30, 40), strict=True)
            ),
            description="Dinner and activities",
        ),
        "demo-goa-v1-dinner",
    )
    settlements.create(
        group_id,
        SettlementCommand(from_user_id=ravi.id, to_user_id=kabir.id, amount=Decimal("500.0")),
        "demo-goa-v1-partial-payment",
    )
    balances.reconcile(group_id)
    return DemoResult(
        group_id=group_id,
        users=users,
        expenses=expenses.list(group_id),
        settlements=settlements.list(group_id),
        balances=balances.group_balances(group_id),
        transfers=balances.simplify(group_id),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed the four-person Goa trip demo without duplicate charges."
    )
    parser.parse_args()
    try:
        result = seed_demo()
        names = {user.id: user.name for user in result.users}
        print(f"Group: {DEMO_GROUP_NAME} (id={result.group_id})")
        print(f"Ledger: expenses={len(result.expenses)}, settlements={len(result.settlements)}")
        for balance in result.balances:
            print(
                f"{names[balance.user_id]} (user {balance.user_id}): "
                f"{balance.net_balance} {balance.currency}"
            )
        print("Suggested payments:")
        for transfer in result.transfers:
            print(
                f"  {names[transfer.from_user_id]} -> {names[transfer.to_user_id]}: "
                f"{format_units(transfer.amount_units)} INR"
            )
        if not result.transfers:
            print("  None, all balances are zero.")
        print("Ledger reconciliation: passed")
        print(f"GET /groups/{result.group_id}/balances")
        print(f"GET /groups/{result.group_id}/simplify")
        print("Swagger: http://127.0.0.1:8000/docs")
    except AppError as error:
        parser.exit(status=1, message=f"Seed failed: {error}\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
