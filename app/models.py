"""Ledger and balance schema. Monetary values are integer minor units."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.database import Base as Base
from app.domain.enums import ExpenseStatus as ExpenseStatus
from app.domain.enums import IdempotencyOperation as IdempotencyOperation
from app.domain.enums import SplitType as SplitType
from app.domain.ids import new_uuid


def utc_now() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Store timezone-aware UTC timestamps and restore aware UTC on reads."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamps must be timezone-aware.")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 100", name="ck_users_name"),
        CheckConstraint("length(email) BETWEEN 3 AND 254", name="ck_users_email_length"),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class Group(Base):
    __tablename__ = "groups"
    __table_args__ = (
        CheckConstraint("length(trim(name)) BETWEEN 1 AND 100", name="ck_groups_name"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_groups_currency"),
        CheckConstraint("version >= 0", name="ck_groups_version"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default=text("'INR'"))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class GroupMember(Base):
    __tablename__ = "group_members"

    group_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("groups.id"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), primary_key=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="ck_group_members_is_active"),
        default=True,
        server_default=text("true"),
    )
    joined_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["group_id", "payer_id"],
            ["group_members.group_id", "group_members.user_id"],
            name="fk_expenses_payer_membership",
        ),
        CheckConstraint("total_units > 0", name="ck_expenses_total_units"),
        CheckConstraint(
            "(status = 'ACTIVE' AND voided_at IS NULL) OR "
            "(status = 'VOID' AND voided_at IS NOT NULL)",
            name="ck_expenses_void_state",
        ),
        CheckConstraint("length(description) <= 500", name="ck_expenses_description"),
        Index("ix_expenses_group_id_id", "group_id", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    group_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("groups.id"))
    payer_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True))
    description: Mapped[str] = mapped_column(String(500), default="", server_default=text("''"))
    total_units: Mapped[int] = mapped_column(BigInteger)
    split_type: Mapped[SplitType] = mapped_column(
        SQLEnum(SplitType, native_enum=False, create_constraint=True, name="ck_expenses_split_type")
    )
    status: Mapped[ExpenseStatus] = mapped_column(
        SQLEnum(
            ExpenseStatus, native_enum=False, create_constraint=True, name="ck_expenses_status"
        ),
        default=ExpenseStatus.ACTIVE,
        server_default=text("'ACTIVE'"),
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    voided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ExpenseSplit(Base):
    __tablename__ = "expense_splits"
    __table_args__ = (
        CheckConstraint(
            "amount_units >= 0",
            name="ck_expense_splits_amount_units",
        ),
    )

    expense_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("expenses.id"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id"), primary_key=True
    )
    amount_units: Mapped[int] = mapped_column(BigInteger)


class GroupMemberBalance(Base):
    __tablename__ = "group_member_balances"
    __table_args__ = (
        ForeignKeyConstraint(
            ["group_id", "user_id"],
            ["group_members.group_id", "group_members.user_id"],
            name="fk_balances_membership",
        ),
        Index("ix_group_member_balances_user_id", "user_id"),
    )

    group_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    net_balance: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))


class Settlement(Base):
    __tablename__ = "settlements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["group_id", "from_user_id"],
            ["group_members.group_id", "group_members.user_id"],
            name="fk_settlements_sender_membership",
        ),
        ForeignKeyConstraint(
            ["group_id", "to_user_id"],
            ["group_members.group_id", "group_members.user_id"],
            name="fk_settlements_recipient_membership",
        ),
        CheckConstraint("from_user_id <> to_user_id", name="ck_settlements_different_users"),
        CheckConstraint(
            "amount_units > 0",
            name="ck_settlements_amount_units",
        ),
        Index("ix_settlements_group_id_id", "group_id", "id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    group_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("groups.id"))
    from_user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True))
    to_user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True))
    amount_units: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("group_id", "operation", "key", name="uq_idempotency_scope_key"),
        CheckConstraint("length(key) BETWEEN 1 AND 255", name="ck_idempotency_key_length"),
        CheckConstraint("length(request_hash) = 64", name="ck_idempotency_hash_length"),
        CheckConstraint("response_status BETWEEN 200 AND 299", name="ck_idempotency_success"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=new_uuid)
    group_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("groups.id"))
    operation: Mapped[IdempotencyOperation] = mapped_column(
        SQLEnum(
            IdempotencyOperation,
            native_enum=False,
            create_constraint=True,
            name="ck_idempotency_operation",
        )
    )
    key: Mapped[str] = mapped_column(String(255))
    request_hash: Mapped[str] = mapped_column(String(64))
    response_status: Mapped[int] = mapped_column(Integer)
    response_body: Mapped[dict[str, object]] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
