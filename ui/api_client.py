"""Typed HTTP access to the backend, without Streamlit or database dependencies."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from os import environ
from types import TracebackType
from typing import Generic, Literal, NotRequired, Self, TypedDict, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

DEFAULT_API_BASE_URL = "http://127.0.0.1:8000"
SplitType = Literal["EQUAL", "EXACT", "PERCENTAGE"]
T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)


class ParticipantPayload(TypedDict):
    user_id: int
    amount: NotRequired[str]
    percentage: NotRequired[str]


class ExpensePayload(TypedDict):
    payer_id: int
    amount: str
    split_type: SplitType
    participants: list[ParticipantPayload]
    currency: NotRequired[str]
    description: NotRequired[str]


class SettlementPayload(TypedDict):
    from_user_id: int
    to_user_id: int
    amount: str
    currency: NotRequired[str]


class ApiModel(BaseModel):
    """Check response structure, leaving business rules to FastAPI."""

    model_config = ConfigDict(strict=True, frozen=True)


class User(ApiModel):
    id: int
    name: str
    email: str
    created_at: str


class Group(ApiModel):
    id: int
    name: str
    currency: str
    members: list[User]
    created_at: str


class ExpenseSplit(ApiModel):
    user_id: int
    amount: str


class Expense(ApiModel):
    id: int
    group_id: int
    payer_id: int
    description: str
    amount: str
    currency: str
    split_type: SplitType
    status: Literal["ACTIVE", "VOID"]
    splits: list[ExpenseSplit]
    created_at: str
    voided_at: str | None


class Balance(ApiModel):
    group_id: int
    user_id: int
    currency: str
    net_balance: str
    is_active: bool


class Transfer(ApiModel):
    from_user_id: int
    to_user_id: int
    amount: str


class Settlement(ApiModel):
    id: int
    group_id: int
    from_user_id: int
    to_user_id: int
    amount: str
    currency: str
    created_at: str


class ValidationIssue(ApiModel):
    loc: list[str | int]
    msg: str
    type: str


@dataclass(frozen=True, slots=True)
class ApiError:
    kind: Literal["http", "connection", "timeout", "configuration", "invalid_response"]
    message: str
    issues: tuple[ValidationIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class ApiResult(Generic[T_co]):
    """Keep the status and original JSON alongside typed data or a displayable error."""

    status_code: int | None
    data: T_co | None = None
    body: object = None
    error: ApiError | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None and 200 <= self.status_code < 300


_USER = TypeAdapter(User)
_USERS = TypeAdapter(list[User])
_GROUP = TypeAdapter(Group)
_EXPENSE = TypeAdapter(Expense)
_EXPENSES = TypeAdapter(list[Expense])
_BALANCES = TypeAdapter(list[Balance])
_TRANSFERS = TypeAdapter(list[Transfer])
_SETTLEMENT = TypeAdapter(Settlement)
_SETTLEMENTS = TypeAdapter(list[Settlement])
_EMPTY: TypeAdapter[None] = TypeAdapter(type(None))
_ISSUES = TypeAdapter(list[ValidationIssue])


def _http_error(response: httpx.Response, body: object) -> ApiError:
    fallback = f"Backend returned HTTP {response.status_code} {response.reason_phrase}."
    if not isinstance(body, dict):
        return ApiError("http", fallback)
    detail: object = body.get("detail")
    if isinstance(detail, str) and detail.strip():
        return ApiError("http", detail)
    if isinstance(detail, list):
        try:
            issues = _ISSUES.validate_python(detail)
        except ValidationError:
            return ApiError("http", fallback)
        if issues:
            message = "; ".join(
                f"{'.'.join(str(part) for part in issue.loc) or 'request'}: {issue.msg}"
                for issue in issues
            )
            return ApiError("http", message, tuple(issues))
    return ApiError("http", fallback)


class ApiClient:
    """One reusable HTTP connection pool; calls return results instead of HTTP exceptions."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_seconds: int = 10,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        configured = (
            base_url if base_url is not None else environ.get("API_BASE_URL", DEFAULT_API_BASE_URL)
        )
        self.base_url = configured.strip().rstrip("/")
        self._client: httpx.Client | None = None
        try:
            urlsplit(self.base_url)
            url = httpx.URL(self.base_url)
            if url.scheme not in ("http", "https") or not url.host or url.query or url.fragment:
                return
            self._client = httpx.Client(
                base_url=f"{self.base_url}/",
                timeout=timeout_seconds,
                transport=transport,
                follow_redirects=False,
            )
        except (httpx.InvalidURL, ValueError):
            # Keep invalid sidebar configuration displayable through the same result contract.
            return

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def _request(
        self,
        method: str,
        path: str,
        adapter: TypeAdapter[T],
        *,
        payload: Mapping[str, object] | None = None,
        idempotency_key: str | None = None,
    ) -> ApiResult[T]:
        if self._client is None:
            return ApiResult(
                None,
                error=ApiError(
                    "configuration",
                    "Enter an HTTP or HTTPS backend URL, such as http://127.0.0.1:8000.",
                ),
            )
        if self._client.is_closed:
            return ApiResult(None, error=ApiError("configuration", "The API client is closed."))
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key is not None else {}
        try:
            response = self._client.request(method, path.lstrip("/"), json=payload, headers=headers)
        except httpx.TimeoutException:
            return ApiResult(
                None,
                error=ApiError(
                    "timeout",
                    "The backend request timed out. Check its status before retrying. "
                    "Reuse the same Idempotency-Key for an expense or settlement retry.",
                ),
            )
        except httpx.ConnectError:
            return ApiResult(
                None,
                error=ApiError(
                    "connection",
                    f"Cannot reach the backend at {self.base_url}. "
                    "Start FastAPI and check the URL.",
                ),
            )
        except httpx.RequestError:
            return ApiResult(
                None,
                error=ApiError(
                    "connection",
                    "The HTTP request failed. Check the backend connection and request headers. "
                    "Reuse the same Idempotency-Key for an expense or settlement retry.",
                ),
            )
        except (httpx.InvalidURL, ValueError):
            return ApiResult(
                None,
                error=ApiError("configuration", "Check the backend URL and request header values."),
            )
        body: object = None
        if response.status_code != 204:
            try:
                # Unexpected decimal JSON numbers stay exact; money must still be a string.
                body = response.json(parse_float=Decimal, parse_constant=Decimal)
            except ValueError:
                error = (
                    _http_error(response, None)
                    if not response.is_success
                    else ApiError("invalid_response", "The backend returned invalid JSON.")
                )
                return ApiResult(response.status_code, error=error)
        if not response.is_success:
            return ApiResult(response.status_code, body=body, error=_http_error(response, body))
        try:
            data = adapter.validate_python(body)
        except ValidationError:
            return ApiResult(
                response.status_code,
                body=body,
                error=ApiError(
                    "invalid_response", "The backend response has an unexpected structure."
                ),
            )
        return ApiResult(response.status_code, data=data, body=body)

    def create_user(self, name: str, email: str) -> ApiResult[User]:
        return self._request("POST", "/users", _USER, payload={"name": name, "email": email})

    def list_users(self) -> ApiResult[list[User]]:
        return self._request("GET", "/users", _USERS)

    def get_user(self, user_id: int) -> ApiResult[User]:
        return self._request("GET", f"/users/{user_id}", _USER)

    def create_group(
        self, name: str, member_ids: Sequence[int], currency: str = "INR"
    ) -> ApiResult[Group]:
        return self._request(
            "POST",
            "/groups",
            _GROUP,
            payload={"name": name, "currency": currency, "member_ids": list(member_ids)},
        )

    def get_group(self, group_id: int) -> ApiResult[Group]:
        return self._request("GET", f"/groups/{group_id}", _GROUP)

    def add_member(self, group_id: int, user_id: int) -> ApiResult[Group]:
        return self._request(
            "POST", f"/groups/{group_id}/members", _GROUP, payload={"user_id": user_id}
        )

    def remove_member(self, group_id: int, user_id: int) -> ApiResult[None]:
        return self._request("DELETE", f"/groups/{group_id}/members/{user_id}", _EMPTY)

    def create_expense(
        self, group_id: int, payload: ExpensePayload, idempotency_key: str | None = None
    ) -> ApiResult[Expense]:
        return self._request(
            "POST",
            f"/groups/{group_id}/expenses",
            _EXPENSE,
            payload=payload,
            idempotency_key=idempotency_key,
        )

    def list_expenses(self, group_id: int) -> ApiResult[list[Expense]]:
        return self._request("GET", f"/groups/{group_id}/expenses", _EXPENSES)

    def void_expense(self, group_id: int, expense_id: int) -> ApiResult[Expense]:
        return self._request("POST", f"/groups/{group_id}/expenses/{expense_id}/void", _EXPENSE)

    def get_group_balances(self, group_id: int) -> ApiResult[list[Balance]]:
        return self._request("GET", f"/groups/{group_id}/balances", _BALANCES)

    def get_user_balances(self, user_id: int) -> ApiResult[list[Balance]]:
        return self._request("GET", f"/users/{user_id}/balances", _BALANCES)

    def simplify_group(self, group_id: int) -> ApiResult[list[Transfer]]:
        return self._request("GET", f"/groups/{group_id}/simplify", _TRANSFERS)

    def create_settlement(
        self, group_id: int, payload: SettlementPayload, idempotency_key: str | None = None
    ) -> ApiResult[Settlement]:
        return self._request(
            "POST",
            f"/groups/{group_id}/settlements",
            _SETTLEMENT,
            payload=payload,
            idempotency_key=idempotency_key,
        )

    def list_settlements(self, group_id: int) -> ApiResult[list[Settlement]]:
        return self._request("GET", f"/groups/{group_id}/settlements", _SETTLEMENTS)
