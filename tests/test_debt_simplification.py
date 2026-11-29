"""Debt planner examples, validation, conservation, and transfer-count bounds."""

from collections.abc import Mapping
from decimal import Decimal
from itertools import permutations, product
from types import MappingProxyType
from typing import cast
from uuid import UUID

import pytest

from app.domain import money
from app.domain.debts import Transfer as DebtTransfer
from app.domain.debts import simplify_balances as debt_simplify_balances
from app.domain.money import MAX_UNITS, format_units, to_units


def uid(value: int) -> UUID:
    return UUID(int=value)


def Transfer(from_user_id: int, to_user_id: int, amount_units: int) -> DebtTransfer:
    return DebtTransfer(uid(from_user_id), uid(to_user_id), amount_units)


def simplify_balances(balances: Mapping[int, int]) -> tuple[DebtTransfer, ...]:
    return debt_simplify_balances({uid(user_id): balance for user_id, balance in balances.items()})


def assert_clears_balances(
    balances: Mapping[int, int], transfers: tuple[DebtTransfer, ...]
) -> None:
    """Apply payments independently, checking that every payment reduces both positions."""
    remaining = {uid(user_id): balance for user_id, balance in balances.items()}
    for transfer in transfers:
        sender, recipient, amount = (
            transfer.from_user_id,
            transfer.to_user_id,
            transfer.amount_units,
        )
        assert sender != recipient
        assert type(amount) is int and 0 < amount <= MAX_UNITS
        assert remaining[sender] < 0 < remaining[recipient]
        assert amount <= min(-remaining[sender], remaining[recipient])
        remaining[sender] += amount
        remaining[recipient] -= amount
    assert all(balance == 0 for balance in remaining.values())
    assert sum(transfer.amount_units for transfer in transfers) == sum(
        balance for balance in balances.values() if balance > 0
    )
    unsettled = sum(balance != 0 for balance in balances.values())
    assert len(transfers) <= max(0, unsettled - 1)


def test_simple_chain_becomes_one_direct_payment() -> None:
    balances = {1: -1000, 2: 0, 3: 1000}
    transfers = simplify_balances(balances)
    assert transfers == (Transfer(1, 3, 1000),)
    assert_clears_balances(balances, transfers)


def test_cyclic_debts_cancel_to_zero() -> None:
    balances = {1: 0, 2: 0, 3: 0}
    cycle = ((1, 2, 100), (2, 3, 100), (3, 1, 100))
    for debtor_id, creditor_id, amount in cycle:
        balances[debtor_id] -= amount
        balances[creditor_id] += amount
    assert simplify_balances(balances) == ()


@pytest.mark.parametrize("balances", [{}, {1: 0}, {1: 0, 2: 0, 3: 0}])
def test_empty_or_settled_group_has_no_transfers(balances: dict[int, int]) -> None:
    assert simplify_balances(balances) == ()


@pytest.mark.parametrize(
    ("balances", "expected"),
    [
        ({1: 50, 2: -50}, (Transfer(2, 1, 50),)),
        ({1: -50, 2: 50}, (Transfer(1, 2, 50),)),
        ({6: -50, 3: 50, 5: -50, 2: 50}, (Transfer(5, 2, 50), Transfer(6, 3, 50))),
        (
            {9: 0, 6: -10, 2: 10, 4: 50, 5: -50},
            (Transfer(5, 4, 50), Transfer(6, 2, 10)),
        ),
    ],
)
def test_exact_pairs_use_ascending_debtor_and_creditor_ids(
    balances: dict[int, int], expected: tuple[DebtTransfer, ...]
) -> None:
    transfers = simplify_balances(balances)
    assert transfers == expected
    assert_clears_balances(balances, transfers)


def test_exact_pair_prepass_avoids_splitting_a_matching_payment() -> None:
    balances = {1: 80, 2: 50, 3: -50, 4: -40, 5: -40}
    transfers = simplify_balances(balances)
    assert transfers == (Transfer(3, 2, 50), Transfer(4, 1, 40), Transfer(5, 1, 40))
    assert_clears_balances(balances, transfers)


@pytest.mark.parametrize(
    ("balances", "expected"),
    [
        (
            {1: 80, 2: 50, 3: -70, 4: -60},
            (Transfer(3, 1, 70), Transfer(4, 2, 50), Transfer(4, 1, 10)),
        ),
        (
            {1: 50, 2: 50, 3: -60, 4: -40},
            (Transfer(3, 1, 50), Transfer(4, 2, 40), Transfer(3, 2, 10)),
        ),
        (
            {1: 60, 2: 40, 3: -50, 4: -50},
            (Transfer(3, 1, 50), Transfer(4, 2, 40), Transfer(4, 1, 10)),
        ),
        (
            {1: 20, 2: 30, 3: 40, 4: -90},
            (Transfer(4, 3, 40), Transfer(4, 2, 30), Transfer(4, 1, 20)),
        ),
        (
            {1: 90, 2: -20, 3: -30, 4: -40},
            (Transfer(4, 1, 40), Transfer(3, 1, 30), Transfer(2, 1, 20)),
        ),
    ],
)
def test_heaps_match_largest_positions_and_resolve_ties_by_user_id(
    balances: dict[int, int], expected: tuple[DebtTransfer, ...]
) -> None:
    transfers = simplify_balances(balances)
    assert transfers == expected
    assert_clears_balances(balances, transfers)


@pytest.mark.parametrize("balances", [{1: 1}, {1: -1}, {1: 10, 2: -9}, {1: 0, 2: -5}])
def test_nonzero_sum_is_rejected(balances: dict[int, int]) -> None:
    with pytest.raises(ValueError, match="sum to zero"):
        simplify_balances(balances)


@pytest.mark.parametrize("user_id", [0, -1, True, "1", None])
def test_invalid_user_ids_are_rejected_even_for_zero_balances(user_id: object) -> None:
    balances = cast(Mapping[UUID, int], {user_id: 0})
    with pytest.raises(ValueError, match="UUIDs"):
        debt_simplify_balances(balances)


@pytest.mark.parametrize("balance", [True, False, "0", None, Decimal(0)])
def test_noninteger_balances_are_rejected(balance: object) -> None:
    balances = cast(Mapping[UUID, int], {uid(1): balance})
    with pytest.raises(ValueError, match="signed 64-bit integers"):
        debt_simplify_balances(balances)


@pytest.mark.parametrize(
    "balances",
    [
        {1: MAX_UNITS + 1, 2: -MAX_UNITS - 1},
        {1: -MAX_UNITS - 2, 2: MAX_UNITS, 3: 2},
    ],
)
def test_balances_outside_64_bit_integer_range_are_rejected(balances: dict[int, int]) -> None:
    with pytest.raises(ValueError, match="signed 64-bit integers"):
        simplify_balances(balances)


@pytest.mark.parametrize(
    ("balances", "expected"),
    [
        ({1: MAX_UNITS, 2: -MAX_UNITS}, (Transfer(2, 1, MAX_UNITS),)),
        (
            {1: -MAX_UNITS - 1, 2: MAX_UNITS, 3: 1},
            (Transfer(1, 2, MAX_UNITS), Transfer(1, 3, 1)),
        ),
        (
            {1: MAX_UNITS, 2: MAX_UNITS, 3: -MAX_UNITS, 4: -MAX_UNITS},
            (Transfer(3, 1, MAX_UNITS), Transfer(4, 2, MAX_UNITS)),
        ),
    ],
)
def test_postgresql_bigint_boundaries_and_large_aggregate_totals_remain_exact(
    balances: dict[int, int], expected: tuple[DebtTransfer, ...]
) -> None:
    transfers = simplify_balances(balances)
    assert transfers == expected
    assert_clears_balances(balances, transfers)


def test_planner_accepts_readonly_mappings_and_leaves_input_unchanged() -> None:
    balances = {1: 80, 2: 50, 3: -70, 4: -60}
    snapshot = dict(balances)
    transfers = simplify_balances(MappingProxyType(balances))
    assert balances == snapshot
    assert_clears_balances(balances, transfers)


def test_mapping_insertion_order_does_not_change_the_transfer_plan() -> None:
    balances = {1: 80, 2: 50, 3: -50, 4: -40, 5: -40}
    expected = simplify_balances(balances)
    for ordering in permutations(balances.items()):
        assert simplify_balances(dict(ordering)) == expected


def test_all_small_four_member_groups_are_cleared_within_the_transfer_bound() -> None:
    for first_three in product(range(-3, 4), repeat=3):
        values = (*first_three, -sum(first_three))
        balances = dict(enumerate(values, start=1))
        snapshot = dict(balances)
        assert_clears_balances(balances, simplify_balances(balances))
        assert balances == snapshot


def test_greedy_plan_respects_the_bound_without_claiming_global_optimality() -> None:
    balances = {1: 60, 2: 40, 3: 40, 4: -80, 5: -30, 6: -30}
    greedy = simplify_balances(balances)
    shorter_plan = (Transfer(4, 2, 40), Transfer(4, 3, 40), Transfer(5, 1, 30), Transfer(6, 1, 30))
    assert len(greedy) == 5
    assert len(shorter_plan) == 4
    assert_clears_balances(balances, greedy)
    assert_clears_balances(balances, shorter_plan)


def test_planner_is_independent_of_currency_scale(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(money, "SCALE", 100)
    amount = to_units("10.01")
    transfers = simplify_balances({1: -amount, 2: amount})
    assert transfers == (Transfer(1, 2, 1001),)
    assert format_units(transfers[0].amount_units) == "10.01"
