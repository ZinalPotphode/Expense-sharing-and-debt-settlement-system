"""Real payments and immutable payment history."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.api.dependencies import IdempotencyKey, Page, PathId, Settlements
from app.api.schemas import SettlementCreate, SettlementResponse
from app.services.dtos import SettlementData

router = APIRouter(prefix="/groups/{group_id}/settlements", tags=["Settlements"])


@router.post("", response_model=SettlementResponse, status_code=201)
def create_settlement(
    group_id: PathId,
    payload: SettlementCreate,
    settlements: Settlements,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    result = settlements.create(group_id, payload.to_command(), idempotency_key)
    return JSONResponse(status_code=result.status_code, content=result.body)


@router.get("", response_model=list[SettlementResponse])
def list_settlements(
    group_id: PathId, settlements: Settlements, page: Page
) -> tuple[SettlementData, ...]:
    return settlements.list(group_id, page.limit, page.offset)
