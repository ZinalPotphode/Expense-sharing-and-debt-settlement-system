"""User persistence queries; transaction ownership stays with the service."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, NotFoundError
from app.models import User


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: UUID) -> User:
        if not isinstance(user_id, UUID):
            raise BusinessRuleError("User ID must be a UUID.")
        user = self.session.get(User, user_id)
        if user is None:
            raise NotFoundError(f"User {user_id} was not found.")
        return user

    def list(self, limit: int = 50, offset: int = 0) -> list[User]:
        return list(
            self.session.scalars(select(User).order_by(User.id).limit(limit).offset(offset))
        )

    def create(self, name: str, email: str) -> User:
        user = User(name=name, email=email)
        self.session.add(user)
        self.session.flush()
        return user
