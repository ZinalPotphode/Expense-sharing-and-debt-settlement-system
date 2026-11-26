"""Materialized balance reads and debt planning."""

from fastapi import APIRouter

from app.api.dependencies import Balances, PathId
from app.api.schemas import BalanceResponse, TransferResponse
from app.domain.money import format_units
from app.services.dtos import MemberBalanceData

router = APIRouter(tags=["Balances"])


@router.get("/groups/{group_id}/balances", response_model=list[BalanceResponse])
def group_balances(group_id: PathId, balances: Balances) -> tuple[MemberBalanceData, ...]:
    return balances.group_balances(group_id)


@router.get("/users/{user_id}/balances", response_model=list[BalanceResponse])
def user_balances(user_id: PathId, balances: Balances) -> tuple[MemberBalanceData, ...]:
    return balances.user_balances(user_id)


@router.get(
    "/groups/{group_id}/simplify",
    response_model=list[TransferResponse],
    tags=["Debt simplification"],
)
def simplify(group_id: PathId, balances: Balances) -> tuple[TransferResponse, ...]:
    return tuple(
        TransferResponse(
            from_user_id=transfer.from_user_id,
            to_user_id=transfer.to_user_id,
            amount=format_units(transfer.amount_units),
        )
        for transfer in balances.simplify(group_id)
    )
