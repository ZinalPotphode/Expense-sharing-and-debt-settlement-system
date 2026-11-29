"""Group membership queries and the conditional version update for every mutation."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, NotFoundError, VersionConflict
from app.models import Group, GroupMember, User


class GroupRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, group_id: UUID) -> Group:
        if not isinstance(group_id, UUID):
            raise BusinessRuleError("Group ID must be a UUID.")
        group = self.session.get(Group, group_id)
        if group is None:
            raise NotFoundError(f"Group {group_id} was not found.")
        return group

    def create(self, name: str, currency: str) -> Group:
        group = Group(name=name, currency=currency)
        self.session.add(group)
        self.session.flush()
        return group

    def list_groups(self, limit: int, offset: int) -> list[Group]:
        return list(
            self.session.scalars(select(Group).order_by(Group.id).limit(limit).offset(offset))
        )

    def active_members_by_group(self, group_ids: Sequence[UUID]) -> dict[UUID, list[User]]:
        members: dict[UUID, list[User]] = {group_id: [] for group_id in group_ids}
        if not group_ids:
            return members
        rows = self.session.execute(
            select(GroupMember.group_id, User)
            .join(User, User.id == GroupMember.user_id)
            .where(GroupMember.group_id.in_(group_ids), GroupMember.is_active.is_(True))
            .order_by(GroupMember.group_id, User.id)
        ).tuples()
        for group_id, user in rows:
            members[group_id].append(user)
        return members

    def advance_version(self, group_id: UUID, expected_version: int) -> None:
        new_version = self.session.scalar(
            update(Group)
            .where(Group.id == group_id, Group.version == expected_version)
            .values(version=Group.version + 1)
            .returning(Group.version)
            .execution_options(synchronize_session="fetch")
        )
        if new_version is None:
            raise VersionConflict("Group version changed.")

    def members(self, group_id: UUID) -> list[tuple[GroupMember, User]]:
        return list(
            self.session.execute(
                select(GroupMember, User)
                .join(User, User.id == GroupMember.user_id)
                .where(GroupMember.group_id == group_id)
                .order_by(GroupMember.user_id)
            ).tuples()
        )

    def member(self, group_id: UUID, user_id: UUID) -> GroupMember | None:
        if not isinstance(user_id, UUID):
            raise BusinessRuleError("User ID must be a UUID.")
        return self.session.get(GroupMember, (group_id, user_id))

    def require_active_member(self, group_id: UUID, user_id: UUID) -> GroupMember:
        member = self.member(group_id, user_id)
        if member is None or not member.is_active:
            raise BusinessRuleError(f"User {user_id} is not an active group member.")
        return member

    def add_member(self, group_id: UUID, user_id: UUID) -> GroupMember:
        member = GroupMember(group_id=group_id, user_id=user_id)
        self.session.add(member)
        self.session.flush()
        return member
