"""Reusable Pydantic amount types for the request and response schemas."""

from decimal import Decimal
from typing import Annotated

from pydantic import BeforeValidator, PlainSerializer

from app.domain.money import format_units, to_units, validate_amount
from app.domain.splits import validate_percentage


def _nonnegative_amount(value: object) -> Decimal:
    return validate_amount(value, allow_zero=True)


def _serialize_amount(value: Decimal) -> str:
    return format_units(to_units(value, allow_zero=True))


PositiveAmount = Annotated[
    Decimal,
    BeforeValidator(validate_amount, json_schema_input_type=str | int),
    PlainSerializer(_serialize_amount, return_type=str, when_used="json"),
]
NonNegativeAmount = Annotated[
    Decimal,
    BeforeValidator(_nonnegative_amount, json_schema_input_type=str | int),
    PlainSerializer(_serialize_amount, return_type=str, when_used="json"),
]
Percentage = Annotated[
    Decimal,
    BeforeValidator(validate_percentage, json_schema_input_type=str | int),
]
