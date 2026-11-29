"""Resolve request services from the app's session factory without sharing sessions."""

from dataclasses import dataclass
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Header, Path, Query, Request
from sqlalchemy.orm import Session, sessionmaker

from app.services.balances import BalanceService
from app.services.expenses import ExpenseService
from app.services.groups import GroupService
from app.services.settlements import SettlementService
from app.services.transactions import TransactionRunner
from app.services.users import UserService

PathId = Annotated[UUID, Path()]
IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=1, max_length=255)
]


@dataclass(frozen=True, slots=True)
class Pagination:
    limit: int
    offset: int


def get_pagination(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Pagination:
    return Pagination(limit, offset)


Page = Annotated[Pagination, Depends(get_pagination)]


def get_transactions(request: Request) -> TransactionRunner:
    sessions = cast(sessionmaker[Session], request.app.state.session_factory)
    return TransactionRunner(sessions)


Transactions = Annotated[TransactionRunner, Depends(get_transactions)]


def get_users(transactions: Transactions) -> UserService:
    return UserService(transactions)


def get_groups(transactions: Transactions) -> GroupService:
    return GroupService(transactions)


def get_expenses(transactions: Transactions) -> ExpenseService:
    return ExpenseService(transactions)


def get_settlements(transactions: Transactions) -> SettlementService:
    return SettlementService(transactions)


def get_balances(transactions: Transactions) -> BalanceService:
    return BalanceService(transactions)


Users = Annotated[UserService, Depends(get_users)]
Groups = Annotated[GroupService, Depends(get_groups)]
Expenses = Annotated[ExpenseService, Depends(get_expenses)]
Settlements = Annotated[SettlementService, Depends(get_settlements)]
Balances = Annotated[BalanceService, Depends(get_balances)]
