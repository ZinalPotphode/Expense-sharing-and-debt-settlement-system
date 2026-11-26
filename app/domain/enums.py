"""Domain choices shared by split strategies, persistence, and HTTP schemas."""

from enum import StrEnum


class SplitType(StrEnum):
    EQUAL = "EQUAL"
    EXACT = "EXACT"
    PERCENTAGE = "PERCENTAGE"


class ExpenseStatus(StrEnum):
    ACTIVE = "ACTIVE"
    VOID = "VOID"


class IdempotencyOperation(StrEnum):
    EXPENSE_CREATE = "EXPENSE_CREATE"
    SETTLEMENT_CREATE = "SETTLEMENT_CREATE"
