"""Manage identities and memberships without duplicating backend validation."""

from collections.abc import Mapping

import streamlit as st

from ui.api_client import ApiClient, Balance, Group, User
from ui.views import (
    ViewState,
    format_signed_balance,
    show_error,
    show_result,
    user_label,
)


def _create_user(api: ApiClient, state: ViewState) -> None:
    st.subheader("Create User")
    with st.form(state.key("user_form")):
        name = st.text_input("Name", key=state.key("user_name"))
        email = st.text_input("Email", key=state.key("user_email"))
        submitted = st.form_submit_button("Create User")
    if submitted:
        result = api.create_user(name, email)
        state.last_results[(None, "user")] = result
        if result.ok:
            st.rerun()
    created = state.last_results.get((None, "user"))
    if created is not None:
        show_result(created, "User", developer_mode=state.developer_mode)


def _create_group(api: ApiClient, users: Mapping[str, User], state: ViewState) -> None:
    st.subheader("Create Group")
    with st.form(state.key("group_form")):
        name = st.text_input("Group Name", key=state.key("group_name"))
        currency = st.text_input(
            "Group Currency",
            value="INR",
            key=state.key("group_currency"),
        )
        members = st.multiselect(
            "Initial Members",
            sorted(users),
            format_func=lambda user_id: user_label(
                users, user_id, developer_mode=state.developer_mode
            ),
            key=state.key("group_members"),
        )
        submitted = st.form_submit_button("Create Group")
    if submitted:
        result = api.create_group(name, members, currency)
        state.last_results[(None, "group")] = result
        if result.data is not None:
            state.known_groups[result.data.id] = result.data.name
            state.pending_group_id = result.data.id
            st.rerun()
    created = state.last_results.get((None, "group"))
    if created is not None:
        show_result(created, "Group", developer_mode=state.developer_mode)


def _members(api: ApiClient, group: Group, users: Mapping[str, User], state: ViewState) -> None:
    st.subheader("Manage Active Group Members")
    active_ids = [member.id for member in group.members]
    available_ids = sorted(set(users) - set(active_ids))
    if available_ids:
        add_id = st.selectbox(
            "Member to Add",
            available_ids,
            format_func=lambda user_id: user_label(
                users, user_id, developer_mode=state.developer_mode
            ),
            key=state.key("member_to_add", group.id),
        )
        if st.button("Add Member", key=state.key("member_add", group.id)):
            added = api.add_member(group.id, add_id)
            state.last_results[(group.id, "member")] = added
            if added.ok:
                st.rerun()
    else:
        st.caption("All users are active members of this group.")

    if active_ids:
        remove_id = st.selectbox(
            "Member to Remove",
            active_ids,
            format_func=lambda user_id: user_label(
                users, user_id, developer_mode=state.developer_mode
            ),
            key=state.key("member_to_remove", group.id),
        )
        if st.button("Remove Member", key=state.key("member_remove", group.id)):
            removed = api.remove_member(group.id, remove_id)
            state.last_results[(group.id, "member")] = removed
            if removed.ok:
                st.rerun()

    result = state.last_results.get((group.id, "member"))
    if result is not None:
        show_result(
            result,
            "Membership",
            developer_mode=state.developer_mode,
        )


def _users(api: ApiClient, users: Mapping[str, User], state: ViewState) -> None:
    st.subheader("Users")
    if not users:
        st.info("Create a user to start a group.")
        return

    user_rows: list[dict[str, object]] = []
    for user in users.values():
        user_row: dict[str, object] = {"Name": user.name, "Email": user.email}
        if state.developer_mode:
            user_row["ID"] = user.id
        user_rows.append(user_row)
    st.dataframe(user_rows, hide_index=True, width="stretch")

    st.subheader("User Cross-Group Balances")
    user_id = st.selectbox(
        "User",
        sorted(users),
        format_func=lambda selected_id: user_label(
            users, selected_id, developer_mode=state.developer_mode
        ),
        key=state.key("balance_user"),
    )
    selected = users.get(user_id)
    if selected is not None:
        st.caption(selected.email)

    balances = api.get_user_balances(user_id)
    if balances.data is None:
        show_error(balances, "Could not load user balances")
    elif not balances.data:
        st.info("This user has no group balances.")
    else:
        by_currency: dict[str, list[Balance]] = {}
        for balance in balances.data:
            state.known_groups.setdefault(balance.group_id, f"Group {balance.group_id}")
            by_currency.setdefault(balance.currency, []).append(balance)
        for currency, currency_rows in sorted(by_currency.items()):
            st.markdown(f"**{currency}**")
            table_rows: list[dict[str, object]] = []
            for balance_row in currency_rows:
                table_row: dict[str, object] = {
                    "Group": state.known_groups.get(
                        balance_row.group_id,
                        f"Group {balance_row.group_id}",
                    ),
                    "Status": "Active" if balance_row.is_active else "Former",
                    "Net Balance": format_signed_balance(
                        balance_row.net_balance,
                        currency,
                    ),
                }
                if state.developer_mode:
                    table_row["Group ID"] = balance_row.group_id
                table_rows.append(table_row)
            st.dataframe(table_rows, hide_index=True, width="stretch")


def render(
    api: ApiClient, group: Group | None, users: Mapping[str, User], state: ViewState
) -> None:
    left, right = st.columns(2)
    with left:
        st.subheader("Groups & Membership")
        _create_group(api, users, state)
        if group is not None:
            _members(api, group, users, state)
    with right:
        st.subheader("Users & Cross-Group Balances")
        _create_user(api, state)
        _users(api, users, state)
