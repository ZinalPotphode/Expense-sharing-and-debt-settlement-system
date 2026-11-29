"""User registration and detached user reads."""

from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from sqlalchemy.orm import Session

from app.domain.errors import BusinessRuleError
from app.repositories.users import UserRepository
from app.services.dtos import UserData, user_data
from app.services.transactions import TransactionRunner


class UserService:
    def __init__(self, transactions: TransactionRunner) -> None:
        self.transactions = transactions

    def create(self, name: str, email: str) -> UserData:
        name = name.strip()
        if not 1 <= len(name) <= 100:
            raise BusinessRuleError("User name must contain 1 to 100 characters.")
        try:
            email = validate_email(email.strip().lower(), check_deliverability=False).normalized
        except EmailNotValidError as error:
            raise BusinessRuleError("Email address is invalid.") from error
        if len(email) > 254:
            raise BusinessRuleError("Email address exceeds 254 characters.")
        return self.transactions.run(
            lambda session: user_data(UserRepository(session).create(name, email))
        )

    def get(self, user_id: UUID) -> UserData:
        return self.transactions.run(
            lambda session: user_data(UserRepository(session).get(user_id))
        )

    def list(self, limit: int = 50, offset: int = 0) -> tuple[UserData, ...]:
        def read(session: Session) -> tuple[UserData, ...]:
            return tuple(user_data(user) for user in UserRepository(session).list(limit, offset))

        return self.transactions.run(read)
