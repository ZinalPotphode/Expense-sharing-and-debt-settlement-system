"""Deterministic split examples, invalid inputs, and conservation properties."""

from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import permutations
from typing import cast
from uuid import UUID

import pytest

from app.domain import money
from app.domain.enums import SplitType
from app.domain.money import MAX_UNITS, to_units
from app.domain.splits import (
    EqualSplitStrategy,
    ExactSplitStrategy,
    PercentageSplitStrategy,
    Split,
    SplitParticipant,
    SplitStrategy,
    SplitStrategyFactory,
)


def uid(value: int) -> UUID:
    return UUID(int=value)


@pytest.mark.parametrize(
    ("total_units", "user_ids", "expected"),
    [
        (
            1000,
            [uid(3), uid(1), uid(2)],
            (Split(uid(1), 334), Split(uid(2), 333), Split(uid(3), 333)),
        ),
        (
            1005,
            [uid(4), uid(2), uid(1), uid(3)],
            (Split(uid(1), 252), Split(uid(2), 251), Split(uid(3), 251), Split(uid(4), 251)),
        ),
        (1, [uid(9), uid(5), uid(7)], (Split(uid(5), 1), Split(uid(7), 0), Split(uid(9), 0))),
        (60, [uid(2), uid(1), uid(3)], (Split(uid(1), 20), Split(uid(2), 20), Split(uid(3), 20))),
        (27, [uid(8)], (Split(uid(8), 27),)),
    ],
)
def test_equal_split_examples(
    total_units: int, user_ids: list[UUID], expected: tuple[Split, ...]
) -> None:
    participants = [SplitParticipant(user_id) for user_id in user_ids]
    assert EqualSplitStrategy().split(total_units, participants) == expected
    assert [participant.user_id for participant in participants] == user_ids


def test_equal_split_conserves_totals_across_small_amounts_and_group_sizes() -> None:
    strategy = EqualSplitStrategy()
    for total in range(1, 101):
        for count in range(1, 8):
            splits = strategy.split(
                total, [SplitParticipant(uid(user_id)) for user_id in range(1, count + 1)]
            )
            amounts = [split.amount_units for split in splits]
            assert sum(amounts) == total
            assert min(amounts) >= 0
            assert max(amounts) - min(amounts) <= 1


@pytest.mark.parametrize(
    "participant",
    [
        SplitParticipant(uid(1), amount=Decimal(1)),
        SplitParticipant(uid(1), percentage=Decimal(100)),
    ],
)
def test_equal_split_rejects_strategy_specific_values(participant: SplitParticipant) -> None:
    with pytest.raises(ValueError, match="must not include"):
        EqualSplitStrategy().split(10, [participant])


def test_exact_split_conserves_valid_amounts_and_allows_zero_shares() -> None:
    participants = [
        SplitParticipant(uid(3), amount=Decimal("0.0")),
        SplitParticipant(uid(1), amount=Decimal("7.5")),
        SplitParticipant(uid(2), amount=Decimal("3.0")),
    ]
    assert ExactSplitStrategy().split(105, participants) == (
        Split(uid(1), 75),
        Split(uid(2), 30),
        Split(uid(3), 0),
    )


@pytest.mark.parametrize(
    "participants",
    [
        [SplitParticipant(uid(1))],
        [SplitParticipant(uid(1), amount=Decimal(10), percentage=Decimal(100))],
        [SplitParticipant(uid(1), amount=Decimal("-10.0"))],
        [SplitParticipant(uid(1), amount=Decimal("10.01"))],
        [SplitParticipant(uid(1), amount=Decimal("NaN"))],
        [SplitParticipant(uid(1), amount=Decimal("9.9"))],
        [SplitParticipant(uid(1), amount=Decimal("10.1"))],
    ],
)
def test_exact_split_rejects_invalid_amounts_and_mismatched_totals(
    participants: list[SplitParticipant],
) -> None:
    with pytest.raises(ValueError):
        ExactSplitStrategy().split(100, participants)


@pytest.mark.parametrize(
    ("total_units", "percentages", "expected"),
    [
        (10, ["33.3", "33.3", "33.4"], (Split(uid(1), 3), Split(uid(2), 3), Split(uid(3), 4))),
        (1, ["50", "50"], (Split(uid(1), 1), Split(uid(2), 0))),
        (2, ["33.3", "33.3", "33.4"], (Split(uid(1), 1), Split(uid(2), 0), Split(uid(3), 1))),
        (
            1000,
            ["33.33", "33.33", "33.34"],
            (Split(uid(1), 333), Split(uid(2), 333), Split(uid(3), 334)),
        ),
        (19, ["0", "100"], (Split(uid(1), 0), Split(uid(2), 19))),
        (7, ["100"], (Split(uid(1), 7),)),
    ],
)
def test_percentage_split_uses_largest_remainders(
    total_units: int, percentages: list[str], expected: tuple[Split, ...]
) -> None:
    participants = [
        SplitParticipant(uid(user_id), percentage=Decimal(percentage))
        for user_id, percentage in enumerate(percentages, start=1)
    ]
    assert PercentageSplitStrategy().split(total_units, participants) == expected


@pytest.mark.parametrize(
    "percentages", [("0", "100"), ("33.3", "33.3", "33.4"), ("0.1", "0.2", "99.7")]
)
def test_percentage_split_conserves_totals_and_stays_within_exact_quotas(
    percentages: tuple[str, ...],
) -> None:
    participants = [
        SplitParticipant(uid(user_id), percentage=Decimal(percentage))
        for user_id, percentage in enumerate(percentages, start=1)
    ]
    for total in range(1, 101):
        splits = PercentageSplitStrategy().split(total, participants)
        assert sum(split.amount_units for split in splits) == total
        for split, percentage in zip(splits, percentages, strict=True):
            quota = Fraction(total) * Fraction(percentage) / 100
            floor = quota.numerator // quota.denominator
            ceiling = -(-quota.numerator // quota.denominator)
            assert floor <= split.amount_units <= ceiling


@pytest.mark.parametrize(
    "participants",
    [
        [SplitParticipant(uid(1))],
        [SplitParticipant(uid(1), amount=Decimal(10), percentage=Decimal(100))],
        [SplitParticipant(uid(1), percentage=Decimal("-1"))],
        [SplitParticipant(uid(1), percentage=Decimal("101"))],
        [SplitParticipant(uid(1), percentage=Decimal("NaN"))],
        [SplitParticipant(uid(1), percentage=Decimal("Infinity"))],
        [SplitParticipant(uid(1), percentage=Decimal("99.9"))],
        [
            SplitParticipant(uid(1), percentage=Decimal("50.1")),
            SplitParticipant(uid(2), percentage=Decimal(50)),
        ],
    ],
)
def test_percentage_split_rejects_invalid_inputs(participants: list[SplitParticipant]) -> None:
    with pytest.raises(ValueError):
        PercentageSplitStrategy().split(100, participants)


def test_percentage_sum_does_not_silently_discard_small_values() -> None:
    with pytest.raises(ValueError, match="sum to 100"):
        PercentageSplitStrategy().split(
            10,
            [
                SplitParticipant(uid(1), percentage=Decimal(100)),
                SplitParticipant(uid(2), percentage=Decimal("1E-50")),
            ],
        )


def test_fractional_remainder_order_is_exact_beyond_default_decimal_precision() -> None:
    participants = [
        SplitParticipant(uid(1), percentage=Decimal("49." + "9" * 49)),
        SplitParticipant(uid(2), percentage=Decimal("50." + "0" * 48 + "1")),
    ]
    assert PercentageSplitStrategy().split(1, participants) == (
        Split(uid(1), 0),
        Split(uid(2), 1),
    )


def test_percentage_allocation_supports_bigint_limit_and_low_ambient_precision() -> None:
    participants = [
        SplitParticipant(uid(2), percentage=Decimal(50)),
        SplitParticipant(uid(1), percentage=Decimal(50)),
    ]
    with localcontext(prec=2) as context:
        assert PercentageSplitStrategy().split(MAX_UNITS, participants) == (
            Split(uid(1), 4611686018427387904),
            Split(uid(2), 4611686018427387903),
        )
        assert context.prec == 2


@pytest.mark.parametrize("split_type", list(SplitType))
def test_participant_input_order_does_not_change_results(split_type: SplitType) -> None:
    participants_by_type = {
        SplitType.EQUAL: [
            SplitParticipant(uid(1)),
            SplitParticipant(uid(2)),
            SplitParticipant(uid(3)),
        ],
        SplitType.EXACT: [
            SplitParticipant(uid(1), amount=Decimal("0.1")),
            SplitParticipant(uid(2), amount=Decimal("0.1")),
            SplitParticipant(uid(3), amount=Decimal("0.0")),
        ],
        SplitType.PERCENTAGE: [
            SplitParticipant(uid(1), percentage=Decimal("33.3")),
            SplitParticipant(uid(2), percentage=Decimal("33.3")),
            SplitParticipant(uid(3), percentage=Decimal("33.4")),
        ],
    }
    strategy = SplitStrategyFactory().create(split_type)
    participants = participants_by_type[split_type]
    expected = strategy.split(2, participants)
    for ordering in permutations(participants):
        assert strategy.split(2, ordering) == expected


@pytest.mark.parametrize("split_type", list(SplitType))
@pytest.mark.parametrize("total", [0, -1, True, MAX_UNITS + 1])
def test_all_strategies_reject_invalid_totals(split_type: SplitType, total: int) -> None:
    with pytest.raises(ValueError, match="Total minor units"):
        SplitStrategyFactory().create(split_type).split(total, [SplitParticipant(uid(1))])


@pytest.mark.parametrize("split_type", list(SplitType))
@pytest.mark.parametrize(
    "participants",
    [
        [],
        [SplitParticipant(uid(1)), SplitParticipant(uid(1))],
        [SplitParticipant(cast(UUID, 0))],
        [SplitParticipant(cast(UUID, -1))],
        [SplitParticipant(cast(UUID, True))],
    ],
)
def test_all_strategies_reject_invalid_participants(
    split_type: SplitType, participants: list[SplitParticipant]
) -> None:
    with pytest.raises(ValueError):
        SplitStrategyFactory().create(split_type).split(10, participants)


class FixedAllocationStrategy(SplitStrategy):
    """A test extension used to exercise registration and the shared contract."""

    def __init__(self, allocations: tuple[Split, ...]) -> None:
        self._allocations = allocations

    def _allocate(
        self, total_units: int, participants: tuple[SplitParticipant, ...]
    ) -> tuple[Split, ...]:
        return self._allocations


def test_factory_supports_extensions_without_changing_its_lookup_logic() -> None:
    factory = SplitStrategyFactory()
    factory.register("CUSTOM", FixedAllocationStrategy((Split(uid(1), 7), Split(uid(2), 3))))
    assert factory.create("CUSTOM").split(
        10, [SplitParticipant(uid(2)), SplitParticipant(uid(1))]
    ) == (
        Split(uid(1), 7),
        Split(uid(2), 3),
    )
    with pytest.raises(ValueError, match="Unsupported split type"):
        SplitStrategyFactory().create("CUSTOM")


def test_factory_rejects_duplicate_or_empty_keys_and_unknown_types() -> None:
    factory = SplitStrategyFactory()
    for key in ("", SplitType.EQUAL):
        with pytest.raises(ValueError, match="not already registered"):
            factory.register(key, EqualSplitStrategy())
    with pytest.raises(ValueError, match="Unsupported split type"):
        factory.create("UNKNOWN")


def test_factory_accepts_an_explicit_empty_registry() -> None:
    factory = SplitStrategyFactory({})
    with pytest.raises(ValueError, match="Unsupported split type"):
        factory.create(SplitType.EQUAL)
    factory.register(SplitType.EQUAL, EqualSplitStrategy())
    assert factory.create(SplitType.EQUAL).split(1, [SplitParticipant(uid(1))]) == (
        Split(uid(1), 1),
    )


@pytest.mark.parametrize(
    "allocations",
    [
        (Split(uid(1), 5), Split(uid(2), 4)),
        (Split(uid(1), 10),),
        (Split(uid(1), -1), Split(uid(2), 11)),
        (Split(uid(1), 5), Split(uid(3), 5)),
        (Split(uid(2), 5), Split(uid(1), 5)),
        (Split(uid(1), True), Split(uid(2), 9)),
    ],
)
def test_shared_contract_blocks_faulty_custom_strategies(allocations: tuple[Split, ...]) -> None:
    with pytest.raises(RuntimeError, match="allocate the full total"):
        FixedAllocationStrategy(allocations).split(
            10, [SplitParticipant(uid(1)), SplitParticipant(uid(2))]
        )


def test_all_split_algorithms_work_without_changes_at_scale_100(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(money, "SCALE", 100)
    total = to_units("10.01")
    factory = SplitStrategyFactory()
    assert factory.create(SplitType.EQUAL).split(
        total, [SplitParticipant(uid(2)), SplitParticipant(uid(1))]
    ) == (Split(uid(1), 501), Split(uid(2), 500))
    assert factory.create(SplitType.EXACT).split(
        total,
        [
            SplitParticipant(uid(1), amount=Decimal("5.01")),
            SplitParticipant(uid(2), amount=Decimal("5.00")),
        ],
    ) == (Split(uid(1), 501), Split(uid(2), 500))
    assert factory.create(SplitType.PERCENTAGE).split(
        total,
        [
            SplitParticipant(uid(1), percentage=Decimal(50)),
            SplitParticipant(uid(2), percentage=Decimal(50)),
        ],
    ) == (Split(uid(1), 501), Split(uid(2), 500))
