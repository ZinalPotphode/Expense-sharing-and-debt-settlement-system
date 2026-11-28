"""Record reviewed payments over HTTP and display the payment ledger."""

from collections.abc import Mapping

import streamlit as st

from ui.api_client import ApiClient, Group, SettlementPayload, User
from ui.views import (
    ViewState,
    money_text,
    request_key_controls,
    show_error,
    show_result,
    user_label,
)


def _record(api: ApiClient, group: Group, users: Mapping[int, User], state: ViewState) -> None:
    st.subheader("Record Settlement")
    member_ids = [member.id for member in group.members]
    draft = state.payment_drafts.get(group.id)
    if draft is not None and (
        draft["from_user_id"] not in member_ids or draft["to_user_id"] not in member_ids
    ):
        st.error(
            "The payment draft includes an inactive member. Add them back before recording it."
        )
        if st.button("Clear Payment Draft", key=state.key("settlement_clear_draft", group.id)):
            state.payment_drafts.pop(group.id, None)
            state.pending_payment_prefill.discard(group.id)
            st.rerun()
        return
    if len(member_ids) < 2:
        st.info("Add at least two active members to record a payment.")
        return
    if draft is not None and group.id in state.pending_payment_prefill:
        st.session_state[state.key("settlement_from", group.id)] = draft["from_user_id"]
        st.session_state[state.key("settlement_to", group.id)] = draft["to_user_id"]
        st.session_state[state.key("settlement_amount", group.id)] = draft["amount"]
        st.session_state[state.key("settlement_currency", group.id)] = draft.get(
            "currency", group.currency
        )
        state.rotate_keys.add((group.id, "settlement"))
        state.pending_payment_prefill.discard(group.id)

    request_key, keep_key = request_key_controls(state, group.id, "settlement")
    with st.form(state.key("settlement_form", group.id)):
        from_user_id = st.selectbox(
            "From User",
            member_ids,
            format_func=lambda user_id: user_label(users, user_id),
            key=state.key("settlement_from", group.id),
        )
        to_user_id = st.selectbox(
            "To User",
            member_ids,
            index=1,
            format_func=lambda user_id: user_label(users, user_id),
            key=state.key("settlement_to", group.id),
        )
        amount = st.text_input(
            "Amount", placeholder="100.5", key=state.key("settlement_amount", group.id)
        )
        currency = st.text_input(
            "Currency", value=group.currency, key=state.key("settlement_currency", group.id)
        )
        submitted = st.form_submit_button("Record Settlement")
    if submitted:
        payload: SettlementPayload = {
            "from_user_id": from_user_id,
            "to_user_id": to_user_id,
            "amount": amount,
            "currency": currency,
        }
        result = api.create_settlement(group.id, payload, request_key)
        state.last_results[(group.id, "settlement")] = result
        if result.ok:
            state.payment_drafts.pop(group.id, None)
            if not keep_key:
                state.rotate_keys.add((group.id, "settlement"))
            st.rerun()


def render(api: ApiClient, group: Group, users: Mapping[int, User], state: ViewState) -> None:
    _record(api, group, users, state)
    result = state.last_results.get((group.id, "settlement"))
    if result is not None:
        show_result(result, "Settlement Request Result")
    st.subheader("Settlement History")
    history = api.list_settlements(group.id)
    if history.data is None:
        show_error(history, "Could not load settlement history")
    elif not history.data:
        st.info("No settlements recorded.")
    else:
        st.dataframe(
            [
                {
                    "ID": payment.id,
                    "From": user_label(users, payment.from_user_id),
                    "To": user_label(users, payment.to_user_id),
                    "Amount": money_text(payment.amount, payment.currency),
                    "Recorded At": payment.created_at,
                }
                for payment in history.data
            ],
            hide_index=True,
            width="stretch",
        )
