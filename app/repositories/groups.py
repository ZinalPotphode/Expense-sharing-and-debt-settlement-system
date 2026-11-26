"""Group membership queries and the conditional version update for every mutation."""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, NotFoundError, VersionConflict
from app.domain.money import MAX_UNITS
from app.models import Group, GroupMember, User


class GroupRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, group_id: int) -> Group:
        if type(group_id) is not int or not 0 < group_id <= MAX_UNITS:
            raise BusinessRuleError("Group ID must be a positive SQLite integer.")
        group = self.session.get(Group, group_id)
        if group is None:
            raise NotFoundError(f"Group {group_id} was not found.")
        return group

    def create(self, name: str, currency: str) -> Group:
        group = Group(name=name, currency=currency)
        self.session.add(group)
        self.session.flush()
        return group

    def advance_version(self, group_id: int, expected_version: int) -> None:
        new_version = self.session.scalar(
            update(Group)
            .where(Group.id == group_id, Group.version == expected_version)
            .values(version=Group.version + 1)
            .returning(Group.version)
            .execution_options(synchronize_session="fetch")
        )
        if new_version is None:
            raise VersionConflict("Group version changed.")

    def members(self, group_id: int) -> list[tuple[GroupMember, User]]:
        return list(
            self.session.execute(
                select(GroupMember, User)
                .join(User, User.id == GroupMember.user_id)
                .where(GroupMember.group_id == group_id)
                .order_by(GroupMember.user_id)
            ).tuples()
        )

    def member(self, group_id: int, user_id: int) -> GroupMember | None:
        if type(user_id) is not int or not 0 < user_id <= MAX_UNITS:
            raise BusinessRuleError("User ID must be a positive SQLite integer.")
        return self.session.get(GroupMember, (group_id, user_id))

    def require_active_member(self, group_id: int, user_id: int) -> GroupMember:
        member = self.member(group_id, user_id)
        if member is None or not member.is_active:
            raise BusinessRuleError(f"User {user_id} is not an active group member.")
        return member

    def add_member(self, group_id: int, user_id: int) -> GroupMember:
        member = GroupMember(group_id=group_id, user_id=user_id)
        self.session.add(member)
        self.session.flush()
        return member
