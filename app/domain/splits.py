"""Split strategies with deterministic, conserved allocations in minor units."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from uuid import UUID

from app.domain.enums import SplitType
from app.domain.money import MAX_UNITS, parse_decimal, to_units


@dataclass(frozen=True, slots=True)
class SplitParticipant:
    user_id: UUID
    amount: Decimal | None = None
    percentage: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Split:
    user_id: UUID
    amount_units: int


def validate_percentage(value: object) -> Decimal:
    percentage = parse_decimal(value)
    if percentage < 0 or percentage > 100:
        raise ValueError("Percentage must be between 0 and 100.")
    return Decimal(0) if percentage == 0 else percentage


class SplitStrategy(ABC):
    def split(
        self, total_units: int, participants: Sequence[SplitParticipant]
    ) -> tuple[Split, ...]:
        """Validate shared inputs and enforce allocation invariants for every strategy."""
        if type(total_units) is not int or not 0 < total_units <= MAX_UNITS:
            raise ValueError("Total minor units must be a positive 64-bit integer.")
        if not participants:
            raise ValueError("At least one participant is required.")
        user_ids = [participant.user_id for participant in participants]
        if any(not isinstance(user_id, UUID) for user_id in user_ids):
            raise ValueError("Participant user IDs must be UUIDs.")
        if len(set(user_ids)) != len(user_ids):
            raise ValueError("Participant user IDs must be unique.")
        ordered = tuple(sorted(participants, key=lambda participant: participant.user_id))
        splits = self._allocate(total_units, ordered)
        if (
            [split.user_id for split in splits] != [participant.user_id for participant in ordered]
            or any(
                type(split.amount_units) is not int or split.amount_units < 0 for split in splits
            )
            or sum(split.amount_units for split in splits) != total_units
        ):
            raise RuntimeError("Strategy must allocate the full total to the ordered participants.")
        return splits

    @abstractmethod
    def _allocate(
        self, total_units: int, participants: tuple[SplitParticipant, ...]
    ) -> tuple[Split, ...]:
        """Return one nonnegative allocation per participant in the supplied order."""


class EqualSplitStrategy(SplitStrategy):
    def _allocate(
        self, total_units: int, participants: tuple[SplitParticipant, ...]
    ) -> tuple[Split, ...]:
        if any(p.amount is not None or p.percentage is not None for p in participants):
            raise ValueError("Equal splits must not include amounts or percentages.")
        base, remainder = divmod(total_units, len(participants))
        return tuple(
            Split(participant.user_id, base + (1 if index < remainder else 0))
            for index, participant in enumerate(participants)
        )


class ExactSplitStrategy(SplitStrategy):
    def _allocate(
        self, total_units: int, participants: tuple[SplitParticipant, ...]
    ) -> tuple[Split, ...]:
        splits: list[Split] = []
        for participant in participants:
            if participant.amount is None or participant.percentage is not None:
                raise ValueError(
                    "Exact splits require an amount and no percentage per participant."
                )
            splits.append(Split(participant.user_id, to_units(participant.amount, allow_zero=True)))
        if sum(split.amount_units for split in splits) != total_units:
            raise ValueError("Exact split amounts must sum to the expense total.")
        return tuple(splits)


class PercentageSplitStrategy(SplitStrategy):
    def _allocate(
        self, total_units: int, participants: tuple[SplitParticipant, ...]
    ) -> tuple[Split, ...]:
        percentages: list[Decimal] = []
        for participant in participants:
            if participant.percentage is None or participant.amount is not None:
                raise ValueError(
                    "Percentage splits require a percentage and no amount per participant."
                )
            percentages.append(validate_percentage(participant.percentage))
        # Include every fractional place and product digit so quotas and sums stay exact.
        places = max(max(0, -int(percentage.as_tuple().exponent)) for percentage in percentages)
        precision = len(str(total_units)) + places + len(str(len(participants))) + 4
        with localcontext(prec=precision):
            if sum(percentages, Decimal(0)) != Decimal(100):
                raise ValueError("Percentages must sum to 100.")
            quotas = [
                Decimal(total_units) * percentage / Decimal(100) for percentage in percentages
            ]
            allocations = [int(quota) for quota in quotas]
            remainder = total_units - sum(allocations)
            ranked = sorted(
                range(len(participants)),
                key=lambda index: (
                    -(quotas[index] - allocations[index]),
                    participants[index].user_id,
                ),
            )
            for index in ranked[:remainder]:
                allocations[index] += 1
        return tuple(
            Split(participant.user_id, allocation)
            for participant, allocation in zip(participants, allocations, strict=True)
        )


class SplitStrategyFactory:
    """Resolve stateless strategies through an instance-owned registry."""

    def __init__(self, strategies: Mapping[str, SplitStrategy] | None = None) -> None:
        self._registry: dict[str, SplitStrategy] = (
            {
                SplitType.EQUAL: EqualSplitStrategy(),
                SplitType.EXACT: ExactSplitStrategy(),
                SplitType.PERCENTAGE: PercentageSplitStrategy(),
            }
            if strategies is None
            else dict(strategies)
        )

    def register(self, split_type: str, strategy: SplitStrategy) -> None:
        if not split_type or split_type in self._registry:
            raise ValueError("Strategy key must be nonempty and not already registered.")
        self._registry[split_type] = strategy

    def create(self, split_type: str) -> SplitStrategy:
        try:
            return self._registry[split_type]
        except KeyError as error:
            raise ValueError(f"Unsupported split type: {split_type}.") from error
