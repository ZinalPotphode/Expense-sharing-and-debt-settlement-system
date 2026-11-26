"""User persistence queries; transaction ownership stays with the service."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError, NotFoundError
from app.domain.money import MAX_UNITS
from app.models import User


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: int) -> User:
        if type(user_id) is not int or not 0 < user_id <= MAX_UNITS:
            raise BusinessRuleError("User ID must be a positive SQLite integer.")
        user = self.session.get(User, user_id)
        if user is None:
            raise NotFoundError(f"User {user_id} was not found.")
        return user

    def list(self) -> list[User]:
        return list(self.session.scalars(select(User).order_by(User.id)))

    def create(self, name: str, email: str) -> User:
        user = User(name=name, email=email)
        self.session.add(user)
        self.session.flush()
        return user
