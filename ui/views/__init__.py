"""Shared display helpers and browser-session data for the demo screens."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import uuid4

import streamlit as st

from ui.api_client import ApiResult, SettlementPayload, User


@dataclass(slots=True)
class ViewState:
    base_url: str
    known_groups: dict[int, str] = field(default_factory=lambda: {1: "Group 1"})
    discovered_users: set[int] = field(default_factory=set)
    payment_drafts: dict[int, SettlementPayload] = field(default_factory=dict)
    pending_payment_prefill: set[int] = field(default_factory=set)
    pending_group_id: int | None = None
    last_results: dict[tuple[int | None, str], ApiResult[object]] = field(default_factory=dict)
    rotate_keys: set[tuple[int, str]] = field(default_factory=set)

    def key(self, name: str, group_id: int | None = None) -> str:
        return f"{self.base_url}:{group_id if group_id is not None else 'global'}:{name}"


def session_for(base_url: str) -> ViewState:
    key = f"demo:{base_url}"
    existing: object = st.session_state.get(key)
    if not isinstance(existing, ViewState):
        existing = ViewState(base_url)
        st.session_state[key] = existing
    return existing


def user_name(users: Mapping[int, User], user_id: int) -> str:
    user = users.get(user_id)
    return user.name if user is not None else f"User {user_id}"


def user_label(users: Mapping[int, User], user_id: int) -> str:
    return f"{user_name(users, user_id)} (ID {user_id})"


def money_text(amount: str, currency: str) -> str:
    return f'"{amount}" {currency}'


def request_key_controls(
    state: ViewState, group_id: int, operation: str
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


def show_result(result: ApiResult[object], label: str) -> None:
    st.subheader(label)
    if result.error is not None:
        show_error(result, "Request failed")
    else:
        st.success(f"HTTP {result.status_code}")
    if result.body is not None:
        st.json(result.body, expanded=False)
