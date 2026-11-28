"""Expense inputs, explicit request retries, and immutable expense history."""

from collections.abc import Mapping

import streamlit as st

from ui.api_client import ApiClient, ExpensePayload, Group, ParticipantPayload, SplitType, User
from ui.views import (
    ViewState,
    money_text,
    request_key_controls,
    show_error,
    show_result,
    user_label,
    user_name,
)

SPLIT_TYPES: tuple[SplitType, ...] = ("EQUAL", "EXACT", "PERCENTAGE")


def _create_expense(
    api: ApiClient, group: Group, users: Mapping[int, User], state: ViewState
) -> None:
    st.subheader("Add Expense")
    member_ids = [member.id for member in group.members]
    if not member_ids:
        st.info("Add an active member before recording an expense.")
        return

    split_type = st.selectbox(
        "Split Type", SPLIT_TYPES, key=state.key("expense_split_type", group.id)
    )
    participant_ids = st.multiselect(
        "Participants",
        member_ids,
        default=member_ids,
        format_func=lambda user_id: user_label(users, user_id),
        key=state.key("expense_participants", group.id),
    )

    request_key, keep_key = request_key_controls(state, group.id, "expense")

    with st.form(state.key("expense_form", group.id)):
        payer_id = st.selectbox(
            "Payer",
            member_ids,
            format_func=lambda user_id: user_label(users, user_id),
            key=state.key("expense_payer", group.id),
        )
        description = st.text_input("Description", key=state.key("expense_description", group.id))
        amount = st.text_input("Amount", value="100.5", key=state.key("expense_amount", group.id))
        currency = st.text_input(
            "Currency", value=group.currency, key=state.key("expense_currency", group.id)
        )
        participants: list[ParticipantPayload] = []
        for user_id in participant_ids:
            participant: ParticipantPayload = {"user_id": user_id}
            if split_type == "EXACT":
                participant["amount"] = st.text_input(
                    f"Exact amount for {user_label(users, user_id)}",
                    placeholder="50.0",
                    key=state.key(f"expense_exact:{user_id}", group.id),
                )
            elif split_type == "PERCENTAGE":
                participant["percentage"] = st.text_input(
                    f"Percentage for {user_label(users, user_id)}",
                    placeholder="33.33",
                    key=state.key(f"expense_percentage:{user_id}", group.id),
                )
            participants.append(participant)
        submitted = st.form_submit_button("Record Expense")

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


def _history(api: ApiClient, group: Group, users: Mapping[int, User], state: ViewState) -> None:
    st.subheader("Expense History")
    history = api.list_expenses(group.id)
    if history.data is None:
        show_error(history, "Could not load expense history")
        return
    if not history.data:
        st.info("No expenses recorded.")
        return
    st.dataframe(
        [
            {
                "ID": expense.id,
                "Description": expense.description,
                "Payer": user_label(users, expense.payer_id),
                "Amount": money_text(expense.amount, expense.currency),
                "Split Type": expense.split_type,
                "Status": expense.status,
                "Participant Splits": "; ".join(
                    f"{user_name(users, split.user_id)} (ID {split.user_id}): "
                    f"{money_text(split.amount, expense.currency)}"
                    for split in expense.splits
                ),
            }
            for expense in history.data
        ],
        hide_index=True,
        width="stretch",
    )
    for expense in history.data:
        if expense.status == "ACTIVE":
            description, action = st.columns([4, 1])
            description.text(f"Expense {expense.id}: {expense.description}")
            if action.button("Void Expense", key=state.key(f"expense_void:{expense.id}", group.id)):
                result = api.void_expense(group.id, expense.id)
                state.last_results[(group.id, "void")] = result
                if result.ok:
                    st.rerun()


def render(api: ApiClient, group: Group, users: Mapping[int, User], state: ViewState) -> None:
    _create_expense(api, group, users, state)
    created = state.last_results.get((group.id, "expense"))
    if created is not None:
        show_result(created, "Expense Request Result")
    _history(api, group, users, state)
    voided = state.last_results.get((group.id, "void"))
    if voided is not None:
        show_result(voided, "Void Request Result")
