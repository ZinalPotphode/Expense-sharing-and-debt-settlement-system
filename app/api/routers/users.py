"""User registration and reads."""

from fastapi import APIRouter

from app.api.dependencies import Page, PathId, Users
from app.api.schemas import UserCreate, UserResponse
from app.services.dtos import UserData

router = APIRouter(prefix="/users", tags=["Users"])


@router.post("", response_model=UserResponse, status_code=201)
def create_user(payload: UserCreate, users: Users) -> UserData:
    return users.create(payload.name, str(payload.email))


@router.get("", response_model=list[UserResponse])
def list_users(users: Users, page: Page) -> tuple[UserData, ...]:
    return users.list(page.limit, page.offset)


@router.get("/{user_id}", response_model=UserResponse)
def get_user(user_id: PathId, users: Users) -> UserData:
    return users.get(user_id)
