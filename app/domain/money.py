"""Exact conversion between decimal amounts and integer minor units."""

from decimal import Decimal, InvalidOperation, localcontext

SCALE = 10
MAX_UNITS = (1 << 63) - 1


def decimal_places() -> int:
    """SCALE must be a power of ten; derive precision without logarithms."""
    return len(str(SCALE)) - 1


def parse_decimal(value: object) -> Decimal:
    """Accept decimal text, Decimal, or whole integers, and reject non-finite values."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("Use a decimal string, Decimal, or whole integer.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError("Value must be a valid decimal.") from error
    if not amount.is_finite():
        raise ValueError("Value must be finite.")
    return amount


def validate_amount(value: object, *, allow_zero: bool = False) -> Decimal:
    """Validate sign, declared decimal places, and SQLite integer storage limits."""
    amount = parse_decimal(value)
    places = decimal_places()
    exponent = amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -places:
        raise ValueError(f"Amount must have at most {places} decimal places.")
    if amount < 0 or (not allow_zero and amount == 0):
        requirement = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"Amount must be {requirement}.")
    if amount == 0:
        return Decimal(0)
    if amount > MAX_UNITS:
        raise ValueError("Amount exceeds SQLite integer storage capacity.")
    with localcontext(prec=len(str(MAX_UNITS)) + places + 1):
        if amount * SCALE > MAX_UNITS:
            raise ValueError("Amount exceeds SQLite integer storage capacity.")
    return amount


def to_units(value: object, *, allow_zero: bool = False) -> int:
    """Convert a validated amount exactly, without rounding or truncating fractions."""
    amount = validate_amount(value, allow_zero=allow_zero)
    with localcontext(prec=len(str(MAX_UNITS)) + decimal_places() + 1):
        return int(Decimal(str(amount)) * SCALE)


def format_units(units: int) -> str:
    """Format signed balances or amounts using the precision implied by SCALE."""
    if type(units) is not int:
        raise ValueError("Minor units must be an integer.")
    whole, fractional = divmod(abs(units), SCALE)
    sign = "-" if units < 0 else ""
    places = decimal_places()
    if places == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{fractional:0{places}d}"
