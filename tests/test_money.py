"""Money validation, lossless conversions, and the Pydantic boundary contract."""

from decimal import Decimal, localcontext

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.api.types import NonNegativeAmount, Percentage, PositiveAmount
from app.domain import money
from app.domain.money import MAX_UNITS, format_units, parse_decimal, to_units

POSITIVE_AMOUNT: TypeAdapter[Decimal] = TypeAdapter(PositiveAmount)
NONNEGATIVE_AMOUNT: TypeAdapter[Decimal] = TypeAdapter(NonNegativeAmount)
PERCENTAGE: TypeAdapter[Decimal] = TypeAdapter(Percentage)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("100.5", 1005), (Decimal("0.1"), 1), (100, 1000), ("10", 100), ("1E+2", 1000)],
)
def test_to_units_is_exact(value: object, expected: int) -> None:
    assert to_units(value) == expected
    assert POSITIVE_AMOUNT.validate_python(value) == Decimal(expected) / 10


@pytest.mark.parametrize("value", ["0", "0.0", "-0.0", 0, Decimal(0)])
def test_positive_money_rejects_zero(value: object) -> None:
    with pytest.raises(ValueError, match="positive"):
        to_units(value)
    with pytest.raises(ValidationError, match="positive"):
        POSITIVE_AMOUNT.validate_python(value)


@pytest.mark.parametrize("value", ["-0.1", "-100", -1, Decimal("-100.5")])
def test_negative_money_is_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="positive"):
        to_units(value)
    with pytest.raises(ValidationError):
        NONNEGATIVE_AMOUNT.validate_python(value)


@pytest.mark.parametrize("value", ["0.01", "1.00", "10.50", "1e-2", Decimal("0.000")])
def test_extra_decimal_places_are_rejected_without_rounding(value: object) -> None:
    with pytest.raises(ValueError, match="at most 1 decimal places"):
        to_units(value, allow_zero=True)
    with pytest.raises(ValidationError, match="at most 1 decimal places"):
        NONNEGATIVE_AMOUNT.validate_python(value)


@pytest.mark.parametrize(
    "value",
    ["", "not money", "NaN", "sNaN", "Infinity", "-Infinity", True, False, None, b"10.5", []],
)
def test_invalid_decimal_inputs_are_rejected(value: object) -> None:
    with pytest.raises(ValueError):
        parse_decimal(value)
    with pytest.raises(ValidationError):
        POSITIVE_AMOUNT.validate_python(value)


def test_zero_is_valid_for_individual_splits() -> None:
    assert to_units("0.0", allow_zero=True) == 0
    assert NONNEGATIVE_AMOUNT.validate_python("0.0") == Decimal(0)
    assert NONNEGATIVE_AMOUNT.dump_json(Decimal(0)) == b'"0.0"'


def test_postgresql_bigint_limit_is_respected_exactly() -> None:
    largest_amount = "922337203685477580.7"
    assert to_units(largest_amount) == MAX_UNITS
    assert format_units(MAX_UNITS) == largest_amount
    with pytest.raises(ValueError, match="signed 64-bit integer capacity"):
        to_units("922337203685477580.8")
    with pytest.raises(ValidationError, match="signed 64-bit integer capacity"):
        POSITIVE_AMOUNT.validate_python("922337203685477580.8")


@pytest.mark.parametrize("value", ["1E+1000000", "1E-1000000"])
def test_extreme_amounts_fail_validation_before_arithmetic(value: str) -> None:
    with pytest.raises(ValueError):
        to_units(value)


@pytest.mark.parametrize(
    ("units", "expected"),
    [(0, "0.0"), (1, "0.1"), (10, "1.0"), (1005, "100.5"), (-1, "-0.1"), (-1005, "-100.5")],
)
def test_signed_amounts_are_formatted_with_one_decimal_place(units: int, expected: str) -> None:
    assert format_units(units) == expected


def test_boolean_is_not_an_integer_monetary_amount() -> None:
    with pytest.raises(ValueError, match="integer"):
        format_units(True)


def test_conversion_and_formatting_do_not_depend_on_ambient_precision() -> None:
    with localcontext(prec=2) as context:
        assert to_units("922337203685477580.7") == MAX_UNITS
        assert format_units(-MAX_UNITS) == "-922337203685477580.7"
        assert context.prec == 2


@pytest.mark.parametrize(
    ("json_value", "expected"),
    [('"100.5"', Decimal("100.5")), ('"100"', Decimal(100)), ("100", Decimal(100))],
)
def test_json_money_accepts_decimal_strings_and_whole_integers(
    json_value: str, expected: Decimal
) -> None:
    assert POSITIVE_AMOUNT.validate_json(json_value) == expected


@pytest.mark.parametrize("json_value", ["100.5", "100.0", "true", "null", '"100.50"'])
def test_json_money_rejects_fractional_numbers_and_invalid_values(json_value: str) -> None:
    with pytest.raises(ValidationError):
        POSITIVE_AMOUNT.validate_json(json_value)


def test_money_is_serialized_as_fixed_precision_json_text() -> None:
    amount = POSITIVE_AMOUNT.validate_python("10")
    assert POSITIVE_AMOUNT.dump_python(amount) == Decimal(10)
    assert POSITIVE_AMOUNT.dump_json(amount) == b'"10.0"'
    assert POSITIVE_AMOUNT.json_schema() == {"anyOf": [{"type": "string"}, {"type": "integer"}]}
    assert POSITIVE_AMOUNT.json_schema(mode="serialization") == {"type": "string"}


def test_pydantic_reports_the_invalid_field() -> None:
    class AmountRequest(BaseModel):
        amount: PositiveAmount

    with pytest.raises(ValidationError) as captured:
        AmountRequest.model_validate({"amount": "1.01"})
    assert captured.value.errors()[0]["loc"] == ("amount",)


@pytest.mark.parametrize("value", ["0", "33.333", "50.00", 100])
def test_percentage_precision_is_independent_of_money_precision(value: object) -> None:
    assert PERCENTAGE.validate_python(value) == Decimal(str(value))


@pytest.mark.parametrize("value", ["-0.1", "100.1", "NaN", True])
def test_invalid_percentages_are_rejected_at_the_pydantic_boundary(value: object) -> None:
    with pytest.raises(ValidationError):
        PERCENTAGE.validate_python(value)


def test_changing_only_scale_supports_two_decimal_places(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(money, "SCALE", 100)
    amount = POSITIVE_AMOUNT.validate_python("100.55")
    assert money.decimal_places() == 2
    assert to_units(amount) == 10055
    assert format_units(-10055) == "-100.55"
    assert POSITIVE_AMOUNT.dump_json(amount) == b'"100.55"'
    assert NONNEGATIVE_AMOUNT.dump_json(Decimal(0)) == b'"0.00"'
    with pytest.raises(ValidationError, match="at most 2 decimal places"):
        POSITIVE_AMOUNT.validate_python("100.555")
