"""Plan debt-clearing transfers using exact pairs and two greedy max-heaps."""

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from uuid import UUID

from app.domain.money import MAX_UNITS


@dataclass(frozen=True, slots=True)
class Transfer:
    from_user_id: UUID
    to_user_id: UUID
    amount_units: int


def _settle_exact_pairs(remaining: dict[UUID, int]) -> list[Transfer]:
    """Match opposite amounts in O(N), using the working copy's ascending ID order."""
    creditors_by_amount: dict[int, deque[UUID]] = defaultdict(deque)
    for user_id, balance in remaining.items():
        if balance > 0:
            creditors_by_amount[balance].append(user_id)

    transfers: list[Transfer] = []
    for debtor_id, balance in remaining.items():
        if balance >= 0:
            continue
        matching_creditors = creditors_by_amount.get(-balance)
        if matching_creditors:
            creditor_id = matching_creditors.popleft()
            transfers.append(Transfer(debtor_id, creditor_id, -balance))
            remaining[debtor_id] = 0
            remaining[creditor_id] = 0
    return transfers


def simplify_balances(balances: Mapping[UUID, int]) -> tuple[Transfer, ...]:
    """Clear zero-sum integer balances without modifying the supplied mapping.

    Positive balances are owed to users; negative balances are owed by users.
    Exact opposite pairs run first, ordered by debtor ID and then creditor ID.
    Remaining transfers match the largest debt with the largest credit, using
    ascending user IDs for equal amounts. For K nonzero balances, at most K - 1
    transfers are needed; an empty or settled group returns no transfers.
    For N group members, time is O(N log N) and space is O(N).
    Global transfer optimality is not guaranteed.
    """
    for user_id, balance in balances.items():
        if not isinstance(user_id, UUID):
            raise ValueError("Balance user IDs must be UUIDs.")
        if type(balance) is not int or not -MAX_UNITS - 1 <= balance <= MAX_UNITS:
            raise ValueError("Balances must be signed 64-bit integers.")
    if sum(balances.values()) != 0:
        raise ValueError("Group balances must sum to zero.")

    remaining = dict(sorted((user_id, balance) for user_id, balance in balances.items() if balance))
    transfers = _settle_exact_pairs(remaining)
    creditors = [(-balance, user_id) for user_id, balance in remaining.items() if balance > 0]
    debtors = [(balance, user_id) for user_id, balance in remaining.items() if balance < 0]
    heapify(creditors)
    heapify(debtors)

    while creditors and debtors:
        negative_credit, creditor_id = heappop(creditors)
        negative_debt, debtor_id = heappop(debtors)
        amount = min(-negative_credit, -negative_debt)
        transfers.append(Transfer(debtor_id, creditor_id, amount))

        credit_remaining = -negative_credit - amount
        debt_remaining = -negative_debt - amount
        if credit_remaining:
            heappush(creditors, (-credit_remaining, creditor_id))
        if debt_remaining:
            heappush(debtors, (-debt_remaining, debtor_id))

    if creditors or debtors:
        raise RuntimeError("Settlement plan did not clear all balances.")
    return tuple(transfers)
