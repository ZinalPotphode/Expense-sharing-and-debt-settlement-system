"""Materialized balance reads and zero-sum delta application."""

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, InvariantError
from app.domain.money import MAX_UNITS
from app.models import Group, GroupMember, GroupMemberBalance


class BalanceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, group_id: int, user_id: int) -> None:
        self.session.add(GroupMemberBalance(group_id=group_id, user_id=user_id))
        self.session.flush()

    def group_rows(self, group_id: int) -> list[tuple[GroupMemberBalance, bool]]:
        rows = list(
            self.session.execute(
                select(GroupMemberBalance, GroupMember.is_active)
                .join(
                    GroupMember,
                    (GroupMember.group_id == GroupMemberBalance.group_id)
                    & (GroupMember.user_id == GroupMemberBalance.user_id),
                )
                .where(GroupMemberBalance.group_id == group_id)
                .order_by(GroupMemberBalance.user_id)
            ).tuples()
        )
        balances = {row.user_id: row.net_balance for row, _ in rows}
        member_ids = set(
            self.session.scalars(
                select(GroupMember.user_id).where(GroupMember.group_id == group_id)
            )
        )
        if set(balances) != member_ids or sum(balances.values()) != 0:
            raise InvariantError("Group balances must cover all memberships and sum to zero.")
        return rows

    def snapshot(self, group_id: int) -> dict[int, int]:
        return {row.user_id: row.net_balance for row, _ in self.group_rows(group_id)}

    def user_rows(self, user_id: int) -> list[tuple[GroupMemberBalance, str, bool]]:
        return list(
            self.session.execute(
                select(GroupMemberBalance, Group.currency, GroupMember.is_active)
                .join(Group, Group.id == GroupMemberBalance.group_id)
                .join(
                    GroupMember,
                    (GroupMember.group_id == GroupMemberBalance.group_id)
                    & (GroupMember.user_id == GroupMemberBalance.user_id),
                )
                .where(GroupMemberBalance.user_id == user_id)
                .order_by(GroupMemberBalance.group_id)
            ).tuples()
        )

    def apply_deltas(self, group_id: int, deltas: Mapping[int, int]) -> None:
        """The caller must first acquire the group's expected version in this transaction."""
        rows = {row.user_id: row for row, _ in self.group_rows(group_id)}
        if sum(deltas.values()) != 0 or not set(deltas).issubset(rows):
            raise InvariantError("Postings must sum to zero and reference retained memberships.")
        for user_id, delta in deltas.items():
            if not -MAX_UNITS - 1 <= rows[user_id].net_balance + delta <= MAX_UNITS:
                raise BusinessRuleError(
                    "Resulting balance exceeds SQLite integer storage capacity."
                )
        for user_id, delta in deltas.items():
            rows[user_id].net_balance += delta
        self.session.flush()
