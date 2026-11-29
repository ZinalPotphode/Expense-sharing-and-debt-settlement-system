"""Group creation, details, and membership lifecycle."""

from fastapi import APIRouter, Response

from app.api.dependencies import Groups, Page, PathId
from app.api.schemas import GroupCreate, GroupResponse, MemberCreate
from app.services.dtos import GroupData

router = APIRouter(prefix="/groups", tags=["Groups"])


@router.post("", response_model=GroupResponse, status_code=201)
def create_group(payload: GroupCreate, groups: Groups) -> GroupData:
    return groups.create(payload.name, payload.member_ids, payload.currency)


@router.get("", response_model=list[GroupResponse])
def list_groups(groups: Groups, page: Page) -> tuple[GroupData, ...]:
    return groups.list(page.limit, page.offset)


@router.get("/{group_id}", response_model=GroupResponse)
def get_group(group_id: PathId, groups: Groups) -> GroupData:
    return groups.get(group_id)


@router.post("/{group_id}/members", response_model=GroupResponse, status_code=201)
def add_member(group_id: PathId, payload: MemberCreate, groups: Groups) -> GroupData:
    return groups.add_member(group_id, payload.user_id)


@router.delete("/{group_id}/members/{user_id}", status_code=204)
def remove_member(group_id: PathId, user_id: PathId, groups: Groups) -> Response:
    groups.remove_member(group_id, user_id)
    return Response(status_code=204)
