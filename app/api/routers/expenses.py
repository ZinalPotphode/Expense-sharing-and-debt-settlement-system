"""Expense writes preserve the committed response snapshot for network retries."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.dependencies import Expenses, IdempotencyKey, Page, PathId
from app.api.schemas import ExpenseCreate, ExpenseResponse
from app.services.dtos import ExpenseData

router = APIRouter(prefix="/groups/{group_id}/expenses", tags=["Expenses"])


@router.post("", response_model=ExpenseResponse, status_code=201)
def create_expense(
    group_id: PathId,
    payload: ExpenseCreate,
    expenses: Expenses,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    result = expenses.create(group_id, payload.to_command(), idempotency_key)
    return JSONResponse(status_code=result.status_code, content=result.body)


@router.get("", response_model=list[ExpenseResponse])
def list_expenses(group_id: PathId, expenses: Expenses, page: Page) -> tuple[ExpenseData, ...]:
    return expenses.list(group_id, page.limit, page.offset)


@router.post("/{expense_id}/void", response_model=ExpenseResponse)
def void_expense(group_id: PathId, expense_id: PathId, expenses: Expenses) -> ExpenseData:
    return expenses.void(group_id, expense_id)
