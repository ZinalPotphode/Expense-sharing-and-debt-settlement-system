"""HTTP contracts; monetary rules remain in the shared types and domain strategies."""

from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictStr,
    field_serializer,
    field_validator,
    model_validator,
)

from app.api.types import NonNegativeAmount, Percentage, PositiveAmount
from app.domain.enums import ExpenseStatus, SplitType
from app.domain.money import MAX_UNITS
from app.domain.splits import SplitParticipant
from app.services.dtos import ExpenseCommand, SettlementCommand

Identifier = Annotated[int, Field(strict=True, gt=0, le=MAX_UNITS)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Currency = Annotated[str, Field(pattern="^[A-Z]{3}$")]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    @field_serializer("created_at", "voided_at", check_fields=False, when_used="json")
    def serialize_timestamp(self, value: datetime | None) -> str | None:
        # Match timestamps in the persisted write-response snapshots.
        return value.isoformat() if value is not None else None


class UserCreate(RequestModel):
    name: Name
    email: EmailStr


class GroupCreate(RequestModel):
    name: Name
    currency: Currency = "INR"
    member_ids: Annotated[tuple[Identifier, ...], Field(min_length=1)]

    @field_validator("member_ids")
    @classmethod
    def unique_members(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(value)) != len(value):
            raise ValueError("Initial member IDs must be unique.")
        return value


class MemberCreate(RequestModel):
    user_id: Identifier


class ParticipantCreate(RequestModel):
    user_id: Identifier
    amount: NonNegativeAmount | None = None
    percentage: Percentage | None = None


class ExpenseCreate(RequestModel):
    payer_id: Identifier
    amount: PositiveAmount
    currency: Currency = "INR"
    description: Annotated[str, Field(max_length=500)] = ""
    split_type: SplitType
    participants: Annotated[tuple[ParticipantCreate, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_participants(self) -> Self:
        user_ids = [participant.user_id for participant in self.participants]
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("Participant user IDs must be unique.")
        for participant in self.participants:
            if self.split_type is SplitType.EQUAL:
                if participant.amount is not None or participant.percentage is not None:
                    raise ValueError("EQUAL participants require only user_id.")
            elif self.split_type is SplitType.EXACT:
                if participant.amount is None or participant.percentage is not None:
                    raise ValueError("EXACT participants require an amount and no percentage.")
            elif participant.percentage is None or participant.amount is not None:
                raise ValueError("PERCENTAGE participants require a percentage and no amount.")
        return self

    def to_command(self) -> ExpenseCommand:
        return ExpenseCommand(
            payer_id=self.payer_id,
            amount=self.amount,
            split_type=self.split_type,
            participants=tuple(
                SplitParticipant(participant.user_id, participant.amount, participant.percentage)
                for participant in self.participants
            ),
            currency=self.currency,
            description=self.description,
        )


class SettlementCreate(RequestModel):
    from_user_id: Identifier
    to_user_id: Identifier
    amount: PositiveAmount
    currency: Currency = "INR"

    @model_validator(mode="after")
    def distinct_members(self) -> Self:
        if self.from_user_id == self.to_user_id:
            raise ValueError("Settlement sender and recipient must differ.")
        return self

    def to_command(self) -> SettlementCommand:
        return SettlementCommand(self.from_user_id, self.to_user_id, self.amount, self.currency)


class UserResponse(ResponseModel):
    id: Identifier
    name: str
    email: EmailStr
    created_at: datetime


class GroupResponse(ResponseModel):
    id: Identifier
    name: str
    currency: Currency
    members: tuple[UserResponse, ...]
    created_at: datetime


class ExpenseSplitResponse(ResponseModel):
    user_id: Identifier
    amount: StrictStr


class ExpenseResponse(ResponseModel):
    id: Identifier
    group_id: Identifier
    payer_id: Identifier
    description: str
    amount: StrictStr
    currency: Currency
    split_type: SplitType
    status: ExpenseStatus
    splits: tuple[ExpenseSplitResponse, ...]
    created_at: datetime
    voided_at: datetime | None


class SettlementResponse(ResponseModel):
    id: Identifier
    group_id: Identifier
    from_user_id: Identifier
    to_user_id: Identifier
    amount: StrictStr
    currency: Currency
    created_at: datetime


class BalanceResponse(ResponseModel):
    group_id: Identifier
    user_id: Identifier
    currency: Currency
    net_balance: StrictStr
    is_active: bool


class TransferResponse(ResponseModel):
    from_user_id: Identifier
    to_user_id: Identifier
    amount: StrictStr


class ErrorResponse(ResponseModel):
    detail: str


class ValidationIssue(ResponseModel):
    loc: tuple[str | int, ...]
    msg: str
    type: str


class ValidationErrorResponse(ResponseModel):
    detail: tuple[ValidationIssue, ...]
