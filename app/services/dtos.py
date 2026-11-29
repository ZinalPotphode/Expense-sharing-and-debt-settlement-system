"""Typed commands, detached read records, and stored write-response bodies."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, cast
from uuid import UUID

from app.domain.enums import ExpenseStatus, SplitType
from app.domain.money import format_units
from app.domain.splits import SplitParticipant

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.models import Expense, ExpenseSplit, Group, Settlement, User


@dataclass(frozen=True, slots=True)
class ExpenseCommand:
    payer_id: UUID
    amount: Decimal
    split_type: SplitType
    participants: tuple[SplitParticipant, ...]
    currency: str = "INR"
    description: str = ""


@dataclass(frozen=True, slots=True)
class SettlementCommand:
    from_user_id: UUID
    to_user_id: UUID
    amount: Decimal
    currency: str = "INR"


@dataclass(frozen=True, slots=True)
class UserData:
    id: UUID
    name: str
    email: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class GroupData:
    id: UUID
    name: str
    currency: str
    members: tuple[UserData, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ExpenseSplitData:
    user_id: UUID
    amount: str


@dataclass(frozen=True, slots=True)
class ExpenseData:
    id: UUID
    group_id: UUID
    payer_id: UUID
    description: str
    amount: str
    currency: str
    split_type: SplitType
    status: ExpenseStatus
    splits: tuple[ExpenseSplitData, ...]
    created_at: datetime
    voided_at: datetime | None


@dataclass(frozen=True, slots=True)
class SettlementData:
    id: UUID
    group_id: UUID
    from_user_id: UUID
    to_user_id: UUID
    amount: str
    currency: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemberBalanceData:
    group_id: UUID
    user_id: UUID
    currency: str
    net_balance: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class WriteResult:
    status_code: int
    body: dict[str, object]


def user_data(user: User) -> UserData:
    return UserData(user.id, user.name, user.email, user.created_at)


def group_data(group: Group, members: Sequence[User]) -> GroupData:
    return GroupData(
        group.id,
        group.name,
        group.currency,
        tuple(user_data(user) for user in members),
        group.created_at,
    )


def expense_data(expense: Expense, splits: Sequence[ExpenseSplit], currency: str) -> ExpenseData:
    return ExpenseData(
        id=expense.id,
        group_id=expense.group_id,
        payer_id=expense.payer_id,
        description=expense.description,
        amount=format_units(expense.total_units),
        currency=currency,
        split_type=expense.split_type,
        status=expense.status,
        splits=tuple(
            ExpenseSplitData(split.user_id, format_units(split.amount_units)) for split in splits
        ),
        created_at=expense.created_at,
        voided_at=expense.voided_at,
    )


def settlement_data(settlement: Settlement, currency: str) -> SettlementData:
    return SettlementData(
        settlement.id,
        settlement.group_id,
        settlement.from_user_id,
        settlement.to_user_id,
        format_units(settlement.amount_units),
        currency,
        settlement.created_at,
    )


def _serialize_json_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError("Write responses must contain JSON values or timestamps.")


def response_body(value: ExpenseData | SettlementData) -> dict[str, object]:
    return cast(
        dict[str, object], json.loads(json.dumps(asdict(value), default=_serialize_json_value))
    )
