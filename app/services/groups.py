"""Group creation and membership changes with preserved historical rows."""

import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, ConflictError
from app.repositories.balances import BalanceRepository
from app.repositories.groups import GroupRepository
from app.repositories.users import UserRepository
from app.services.dtos import GroupData, group_data
from app.services.transactions import TransactionRunner


class GroupService:
    def __init__(self, transactions: TransactionRunner) -> None:
        self.transactions = transactions

    def create(self, name: str, member_ids: Sequence[UUID], currency: str = "INR") -> GroupData:
        name = name.strip()
        if not 1 <= len(name) <= 100:
            raise BusinessRuleError("Group name must contain 1 to 100 characters.")
        if re.fullmatch("[A-Z]{3}", currency) is None:
            raise BusinessRuleError("Currency must contain three uppercase letters.")
        if not member_ids or len(set(member_ids)) != len(member_ids):
            raise BusinessRuleError("Initial members must be nonempty and unique.")

        def create_group(session: Session) -> GroupData:
            users = [UserRepository(session).get(user_id) for user_id in member_ids]
            groups = GroupRepository(session)
            balances = BalanceRepository(session)
            group = groups.create(name, currency)
            for user in users:
                groups.add_member(group.id, user.id)
                balances.create(group.id, user.id)
            return group_data(group, sorted(users, key=lambda user: user.id))

        return self.transactions.run(create_group)

    def get(self, group_id: UUID) -> GroupData:
        def read(session: Session) -> GroupData:
            groups = GroupRepository(session)
            group = groups.get(group_id)
            return group_data(
                group, [user for member, user in groups.members(group_id) if member.is_active]
            )

        return self.transactions.run(read)

    def list(self, limit: int = 50, offset: int = 0) -> tuple[GroupData, ...]:
        def read(session: Session) -> tuple[GroupData, ...]:
            groups = GroupRepository(session)
            rows = groups.list_groups(limit, offset)
            members = groups.active_members_by_group([group.id for group in rows])
            return tuple(group_data(group, members[group.id]) for group in rows)

        return self.transactions.run(read)

    def add_member(self, group_id: UUID, user_id: UUID) -> GroupData:
        def add(session: Session) -> GroupData:
            groups = GroupRepository(session)
            balances = BalanceRepository(session)
            group = groups.get(group_id)
            UserRepository(session).get(user_id)
            member = groups.member(group_id, user_id)
            if member is not None and member.is_active:
                raise ConflictError("User is already an active group member.")
            balances.snapshot(group_id)
            groups.advance_version(group_id, group.version)
            if member is None:
                groups.add_member(group_id, user_id)
                balances.create(group_id, user_id)
            else:
                member.is_active = True
                session.flush()
            return group_data(
                group, [user for row, user in groups.members(group_id) if row.is_active]
            )

        return self.transactions.run(add)

    def remove_member(self, group_id: UUID, user_id: UUID) -> GroupData:
        def remove(session: Session) -> GroupData:
            groups = GroupRepository(session)
            group = groups.get(group_id)
            member = groups.require_active_member(group_id, user_id)
            if BalanceRepository(session).snapshot(group_id)[user_id] != 0:
                raise ConflictError("Member must have a zero balance before removal.")
            groups.advance_version(group_id, group.version)
            member.is_active = False
            session.flush()
            return group_data(
                group, [user for row, user in groups.members(group_id) if row.is_active]
            )

        return self.transactions.run(remove)
