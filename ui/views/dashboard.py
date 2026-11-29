"""Display group balances and suggested payments without recording a payment."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

import streamlit as st

from ui.api_client import ApiClient, Group, User
from ui.views import ViewState, money_text, show_error, user_name


def _balance_label(value: str) -> str:
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return "Invalid balance"
    if not amount.is_finite():
        return "Invalid balance"
    if amount > 0:
        return "Owed money"
    if amount < 0:
        return "Owes money"
    return "Settled"


def render(api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState) -> None:
    st.subheader("Net Balances")
    balances = api.get_group_balances(group.id)
    if balances.data is None:
        show_error(balances, "Could not load balances")
    elif not balances.data:
        st.info("No group members yet.")
    else:
        st.dataframe(
            [
                {
                    "Name": user_name(users, balance.user_id),
                    "User ID": balance.user_id,
                    "Membership": "Active" if balance.is_active else "Inactive",
                    "Net Balance": money_text(balance.net_balance, balance.currency),
                    "Status": _balance_label(balance.net_balance),
                }
                for balance in balances.data
            ],
            hide_index=True,
            width="stretch",
        )

    st.subheader("Simplified Settlement Plan")
    st.caption("Suggested payments clear the current balances when recorded.")
    plan = api.simplify_group(group.id)
    if plan.data is None:
        show_error(plan, "Could not load the settlement plan")
    elif not plan.data:
        st.success("All balances are settled. No payments needed.")
    else:
        for transfer in plan.data:
            description, action = st.columns([4, 1])
            description.text(
                f"{user_name(users, transfer.from_user_id)} pays "
                f"{user_name(users, transfer.to_user_id)} "
                f"{money_text(transfer.amount, group.currency)}"
            )
            if action.button(
                "Prepare Payment",
                key=state.key(f"prepare:{transfer.from_user_id}:{transfer.to_user_id}", group.id),
            ):
                state.payment_drafts[group.id] = {
                    "from_user_id": transfer.from_user_id,
                    "to_user_id": transfer.to_user_id,
                    "amount": transfer.amount,
                    "currency": group.currency,
                }
                state.pending_payment_prefill.add(group.id)

    draft = state.payment_drafts.get(group.id)
    if draft is not None:
        st.info(
            f"Payment draft: {user_name(users, draft['from_user_id'])} pays "
            f"{user_name(users, draft['to_user_id'])} "
            f"{money_text(draft['amount'], group.currency)}. No payment recorded. "
            "Open Settlements to review and record it."
        )
