"""Expense inputs, explicit request retries, and immutable expense history."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import cast

import streamlit as st

from ui.api_client import (
    ApiClient,
    ExpensePayload,
    Group,
    ParticipantPayload,
    SplitType,
    User,
)
from ui.views import (
    ViewState,
    format_money,
    format_timestamp,
    request_key_controls,
    show_error,
    show_result,
    user_label,
    user_name,
)


def _create_expense(
    api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState
) -> None:
    st.subheader("Add Expense")
    member_ids = [member.id for member in group.members]
    if not member_ids:
        st.info("Add an active member before recording an expense.")
        return

    split_type = cast(
        SplitType,
        st.selectbox(
            "Split Type",
            ("EQUAL", "EXACT", "PERCENTAGE"),
            format_func=lambda value: {
                "EQUAL": "Equal",
                "EXACT": "Exact",
                "PERCENTAGE": "Percentage",
            }[value],
            key=state.key("expense_split_type", group.id),
        ),
    )
    participant_ids = st.multiselect(
        "Participants",
        member_ids,
        default=member_ids,
        format_func=lambda user_id: user_label(users, user_id, developer_mode=state.developer_mode),
        key=state.key("expense_participants", group.id),
    )

    participants: list[ParticipantPayload] = []
    with st.form(state.key("expense_form", group.id)):
        description_column, amount_column = st.columns(2)
        description = description_column.text_input(
            "Description",
            placeholder="e.g. Airport taxi",
            key=state.key("expense_description", group.id),
        )
        amount = amount_column.text_input(
            "Amount",
            value="",
            placeholder="120.5",
            help="Up to 1 decimal place",
            key=state.key("expense_amount", group.id),
        )

        payer_id = st.selectbox(
            "Payer",
            member_ids,
            format_func=lambda user_id: user_label(
                users, user_id, developer_mode=state.developer_mode
            ),
            key=state.key("expense_payer", group.id),
        )

        if split_type in ("EXACT", "PERCENTAGE"):
            participant_values: dict[str, str] = {}
            for row_start in range(0, len(participant_ids), 2):
                columns = st.columns(2)
                for column, user_id in zip(
                    columns, participant_ids[row_start : row_start + 2], strict=False
                ):
                    label = (
                        f"Exact amount for "
                        f"{user_label(users, user_id, developer_mode=state.developer_mode)}"
                        if split_type == "EXACT"
                        else f"Percentage for "
                        f"{user_label(users, user_id, developer_mode=state.developer_mode)}"
                    )
                    value = column.text_input(
                        label,
                        placeholder="50.0" if split_type == "EXACT" else "33.33",
                        key=state.key(
                            f"expense_{split_type.lower()}:{user_id}",
                            group.id,
                        ),
                    )
                    participant_values[user_id] = value
            for user_id in participant_ids:
                participant: ParticipantPayload = {"user_id": user_id}
                if split_type == "EXACT":
                    participant["amount"] = participant_values[user_id]
                else:
                    participant["percentage"] = participant_values[user_id]
                participants.append(participant)
        else:
            participants = [{"user_id": user_id} for user_id in participant_ids]

        submitted = st.form_submit_button("Record Expense")

    with st.expander(
        "Advanced / Retry Options",
        expanded=state.developer_mode,
    ):
        currency = st.text_input(
            "Currency",
            value=group.currency,
            key=state.key("expense_currency", group.id),
        )
        request_key, keep_key = request_key_controls(state, group.id, "expense")

    if split_type in ("EXACT", "PERCENTAGE"):
        parsed_values: list[Decimal] = []
        for user_id in participant_ids:
            key_name = f"expense_{split_type.lower()}:{user_id}"
            value = st.session_state.get(state.key(key_name, group.id), "")
            try:
                parsed_values.append(Decimal(str(value)))
            except (InvalidOperation, ValueError):
                parsed_values = []
                break
        if parsed_values:
            unit = "amount" if split_type == "EXACT" else "percentage"
            st.caption(f"Entered {unit} sum: {sum(parsed_values, Decimal('0'))}")

    if submitted:
        payload: ExpensePayload = {
            "payer_id": payer_id,
            "description": description,
            "amount": amount,
            "currency": currency,
            "split_type": split_type,
            "participants": participants,
        }
        result = api.create_expense(group.id, payload, request_key)
        state.last_results[(group.id, "expense")] = result
        if result.ok:
            if not keep_key:
                state.rotate_keys.add((group.id, "expense"))
            st.rerun()


def _history(api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState) -> None:
    st.subheader("Expense History")
    history = api.list_expenses(group.id)
    if history.data is None:
        show_error(history, "Could not load expense history")
        return
    if not history.data:
        st.info("No expenses recorded.")
        return

    status_column, search_column = st.columns([1, 2])
    status_filter = status_column.radio(
        "Status",
        ("All", "Active", "Void"),
        horizontal=True,
        key=state.key("expense_status_filter", group.id),
    )
    search_text = search_column.text_input(
        "Search description",
        placeholder="Filter by description...",
        key=state.key("expense_search", group.id),
    )

    filtered_expenses = [
        expense
        for expense in history.data
        if (
            status_filter == "All"
            or (status_filter == "Active" and expense.status == "ACTIVE")
            or (status_filter == "Void" and expense.status == "VOID")
        )
        and search_text.lower() in expense.description.lower()
    ]

    rows: list[dict[str, object]] = []
    for expense in filtered_expenses:
        row: dict[str, object] = {
            "Date": format_timestamp(expense.created_at),
            "Description": expense.description,
            "Paid By": user_name(users, expense.payer_id),
            "Amount": format_money(expense.amount, expense.currency),
            "Split": expense.split_type,
            "Status": expense.status,
            "Breakdown": ", ".join(
                f"{user_name(users, split.user_id)}: {format_money(split.amount, expense.currency)}"
                for split in expense.splits
            ),
        }
        if state.developer_mode:
            row["ID"] = expense.id
        rows.append(row)
    st.dataframe(rows, hide_index=True, width="stretch")

    active_expenses = [expense for expense in filtered_expenses if expense.status == "ACTIVE"]
    if active_expenses:
        st.subheader("Void Expense")
        select_column, action_column = st.columns([4, 1])
        selected_expense_id = select_column.selectbox(
            "Expense",
            [expense.id for expense in active_expenses],
            format_func=lambda expense_id: next(
                f"{expense.description or 'Untitled'} - "
                f"{format_money(expense.amount, expense.currency)} "
                f"(paid by {user_name(users, expense.payer_id)})"
                for expense in active_expenses
                if expense.id == expense_id
            ),
            key=state.key("expense_void_select", group.id),
        )
        if action_column.button(
            "Void Selected Expense",
            key=state.key("expense_void_selected", group.id),
            use_container_width=True,
        ):
            result = api.void_expense(group.id, selected_expense_id)
            state.last_results[(group.id, "void")] = result
            if result.ok:
                st.rerun()


def render(api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState) -> None:
    _create_expense(api, group, users, state)
    created = state.last_results.get((group.id, "expense"))
    if created is not None:
        show_result(
            created,
            "Expense",
            developer_mode=state.developer_mode,
        )
    _history(api, group, users, state)
    voided = state.last_results.get((group.id, "void"))
    if voided is not None:
        show_result(
            voided,
            "Void Expense",
            developer_mode=state.developer_mode,
        )