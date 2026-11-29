"""Shared display helpers and browser-session data for the demo screens."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import streamlit as st

from ui.api_client import ApiResult, SettlementPayload, User


@dataclass(slots=True)
class ViewState:
    base_url: str
    known_groups: dict[str, str] = field(default_factory=dict)
    payment_drafts: dict[str, SettlementPayload] = field(default_factory=dict)
    pending_payment_prefill: set[str] = field(default_factory=set)
    pending_group_id: str | None = None
    developer_mode: bool = False
    last_results: dict[tuple[str | None, str], ApiResult[object]] = field(default_factory=dict)
    rotate_keys: set[tuple[str, str]] = field(default_factory=set)

    def key(self, name: str, group_id: str | None = None) -> str:
        return f"{self.base_url}:{group_id if group_id is not None else 'global'}:{name}"


def session_for(base_url: str) -> ViewState:
    key = f"demo:{base_url}"
    existing: object = st.session_state.get(key)
    if not isinstance(existing, ViewState):
        existing = ViewState(base_url)
        st.session_state[key] = existing
    return existing


def user_name(users: Mapping[str, User], user_id: str) -> str:
    user = users.get(user_id)
    return user.name if user is not None else f"User {user_id}"


def user_label(users: Mapping[str, User], user_id: str, *, developer_mode: bool = False) -> str:
    user = users.get(user_id)
    if user is None:
        return f"User {user_id[:8]}" if developer_mode else f"User {user_id}"
    if developer_mode:
        return f"{user.name} ({user_id[:8]})"
    duplicate_name = sum(other.name == user.name for other in users.values()) >= 2
    return f"{user.name} ({user.email})" if duplicate_name else user.name


def format_money(amount: str, currency: str) -> str:
    try:
        value = Decimal(amount)
        if not value.is_finite():
            return f"{amount} {currency}"
        return f"{format(value, ',f')} {currency}"
    except (InvalidOperation, ValueError):
        return f"{amount} {currency}"


def format_signed_balance(amount: str, currency: str) -> str:
    try:
        value = Decimal(amount)
        if not value.is_finite():
            return format_money(amount, currency)
        if value == 0:
            return f"0.0 {currency}"
        formatted = format(abs(value), ",f")
        sign = "+" if value > 0 else "-"
        return f"{sign}{formatted} {currency}"
    except (InvalidOperation, ValueError):
        return format_money(amount, currency)


def money_text(amount: str, currency: str) -> str:
    """Backward-compatible alias for callers migrating to format_money."""
    return format_money(amount, currency)


def format_timestamp(iso_timestamp: str) -> str:
    try:
        parsed = datetime.fromisoformat(
            iso_timestamp[:-1] + "+00:00" if iso_timestamp.endswith("Z") else iso_timestamp
        )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        parsed = parsed.astimezone(UTC)
        return parsed.strftime("%d %b %Y, %H:%M UTC")
    except (TypeError, ValueError, OverflowError):
        return iso_timestamp


def request_key_controls(
    state: ViewState, group_id: str, operation: str
) -> tuple[str | None, bool]:
    key_field = state.key(f"{operation}_key", group_id)
    if key_field not in st.session_state or (group_id, operation) in state.rotate_keys:
        st.session_state[key_field] = str(uuid4())
        state.rotate_keys.discard((group_id, operation))
    if st.button("Generate New Key", key=state.key(f"{operation}_generate_key", group_id)):
        st.session_state[key_field] = str(uuid4())
    request_key = st.text_input("Idempotency-Key (optional)", key=key_field)
    keep_key = st.checkbox(
        "Keep Same Key", value=True, key=state.key(f"{operation}_keep_key", group_id)
    )
    st.caption("Keep the key to replay a request. Uncheck to get a new key after success.")
    return request_key if request_key else None, keep_key


def show_error(result: ApiResult[object], context: str) -> None:
    if result.error is not None:
        status = f"HTTP {result.status_code}: " if result.status_code is not None else ""
        st.error(f"{context}: {status}{result.error.message}")


def show_result(
    result: ApiResult[object],
    label: str,
    *,
    developer_mode: bool = False,
    success_message: str | None = None,
) -> None:
    if result.error is not None:
        show_error(result, label)
        if result.body is not None:
            with st.expander("API Response Details", expanded=developer_mode):
                st.json(result.body, expanded=developer_mode)
    else:
        st.success(success_message or f"{label} succeeded.")
        if result.body is not None:
            with st.expander("API Response Details", expanded=developer_mode):
                st.caption(f"HTTP {result.status_code}")
                st.json(result.body, expanded=developer_mode)
