"""Display group balances and suggested payments without recording a payment."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

import streamlit as st

from ui.api_client import ApiClient, Group, User
from ui.views import (
    ViewState,
    format_money,
    format_signed_balance,
    show_error,
    user_name,
)


def _balance_label(value: str) -> str:
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        return "Settled"
    if not amount.is_finite():
        return "Settled"
    if amount > 0:
        return "Gets back"
    if amount < 0:
        return "Owes"
    return "Settled"


def render(api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState) -> None:
    balances = api.get_group_balances(group.id)
    plan = api.simplify_group(group.id)
    expenses = api.list_expenses(group.id)

    active_spend = "--"
    if expenses.data is not None:
        try:
            total = sum(
                (
                    Decimal(expense.amount)
                    for expense in expenses.data
                    if expense.status == "ACTIVE"
                ),
                start=Decimal("0"),
            )
            active_spend = format_money(str(total), group.currency)
        except (InvalidOperation, ValueError):
            active_spend = "--"

    unsettled_members = "--"
    if balances.data is not None:
        try:
            unsettled_members = str(
                sum(1 for balance in balances.data if Decimal(balance.net_balance) != 0)
            )
        except (InvalidOperation, ValueError):
            unsettled_members = "--"

    transfers_to_settle = "--"
    if plan.data is not None:
        transfers_to_settle = str(len(plan.data))

    columns = st.columns(4)
    columns[0].metric("Total Active Spend", active_spend)
    columns[1].metric("Active Members", str(len(group.members)))
    columns[2].metric("Unsettled Members", unsettled_members)
    columns[3].metric("Transfers to Settle", transfers_to_settle)

    st.subheader("Net Balances")
    if balances.data is None:
        show_error(balances, "Could not load balances")
    elif not balances.data:
        st.info("No group members yet.")
    else:
        inactive_members = [balance for balance in balances.data if not balance.is_active]
        show_former_default = any(Decimal(balance.net_balance) != 0 for balance in inactive_members)
        show_former = True
        if inactive_members:
            show_former = st.checkbox(
                "Show former members",
                value=show_former_default,
                key=state.key("show_former_members", group.id),
            )

        rows: list[dict[str, object]] = []
        for balance in balances.data:
            if not balance.is_active and not show_former:
                continue
            member_name = user_name(users, balance.user_id)
            if not balance.is_active:
                member_name += " (Former)"
            row: dict[str, object] = {
                "Member": member_name,
                "Net Balance": format_signed_balance(balance.net_balance, group.currency),
                "Status": _balance_label(balance.net_balance),
            }
            if state.developer_mode:
                row["User ID"] = balance.user_id
            rows.append(row)
        st.dataframe(rows, hide_index=True, width="stretch")

    st.subheader("Simplified Settlement Plan")
    if plan.data is None:
        show_error(plan, "Could not load the settlement plan")
    elif not plan.data:
        st.success("All balances are settled. No payments needed.")
    else:
        for transfer in plan.data:
            with st.container(border=True):
                description, action = st.columns([4, 1])
                from_name = user_name(users, transfer.from_user_id)
                to_name = user_name(users, transfer.to_user_id)
                description.markdown(
                    f"**{from_name}** -> **{to_name}** &nbsp;&nbsp; "
                    f"`{format_money(transfer.amount, group.currency)}`"
                )
                if action.button(
                    "Settle Up",
                    key=state.key(
                        f"prepare:{transfer.from_user_id}:{transfer.to_user_id}",
                        group.id,
                    ),
                    use_container_width=True,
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
        from_name = user_name(users, draft["from_user_id"])
        to_name = user_name(users, draft["to_user_id"])
        st.info(
            f"Draft ready: {from_name} pays {to_name} "
            f"{format_money(draft['amount'], group.currency)}. "
            "Open the Settlements tab to review and confirm."
        )
