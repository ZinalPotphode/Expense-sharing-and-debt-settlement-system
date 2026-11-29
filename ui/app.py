"""Run with streamlit run ui/app.py from the project root."""

import sys
from os import environ
from pathlib import Path

import streamlit as st


def _select_known_group(selection_key: str, manual_key: str) -> None:
    selected: object = st.session_state.get(selection_key)
    if isinstance(selected, str):
        st.session_state[manual_key] = ""


def main() -> None:
    # Streamlit adds ui/ to the import path; package imports also need its parent.
    project_root = str(Path(__file__).resolve().parent.parent)
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

    from ui.api_client import DEFAULT_API_BASE_URL, ApiClient
    from ui.views import session_for, show_error
    from ui.views.dashboard import render as render_dashboard
    from ui.views.expenses import render as render_expenses
    from ui.views.settlements import render as render_settlements
    from ui.views.users_groups import render as render_users_groups

    st.set_page_config(page_title="Expense Sharing", layout="wide")
    st.title("Expense Sharing")
    base_url = st.sidebar.text_input(
        "Backend URL", value=environ.get("API_BASE_URL", DEFAULT_API_BASE_URL), key="backend_url"
    )
    with ApiClient(base_url) as api:
        state = session_for(api.base_url)
        users_result = api.list_users()
        if users_result.data is None:
            st.sidebar.error("Backend unavailable")
            show_error(users_result, "Could not load users")
            return
        st.sidebar.success("Connected")
        groups_result = api.list_groups()
        if groups_result.data is None:
            with st.sidebar:
                show_error(groups_result, "Could not load known groups")
        else:
            state.known_groups.update((group.id, group.name) for group in groups_result.data)

        manual_key = state.key("group_id")
        selection_key = state.key("known_group")
        if state.pending_group_id is not None:
            st.session_state[selection_key] = state.pending_group_id
            state.pending_group_id = None
        selected_id = st.session_state.get(selection_key)
        if not isinstance(selected_id, str) or selected_id not in state.known_groups:
            selected_id = sorted(state.known_groups)[0] if state.known_groups else None
            st.session_state[selection_key] = selected_id
        group_names = dict(state.known_groups)
        selected_group_id = st.sidebar.selectbox(
            "Known Groups",
            sorted(group_names),
            index=None,
            format_func=lambda group_id: f"{group_names[group_id]} ({group_id[:8]})",
            key=selection_key,
            on_change=_select_known_group,
            args=(selection_key, manual_key),
        )
        with st.sidebar.expander("Open by Group ID"):
            manual_group_id = st.text_input("Group ID", key=manual_key)
        group_id = manual_group_id.strip() or selected_group_id
        group_result = api.get_group(group_id) if group_id else None
        group = group_result.data if group_result is not None else None
        users = {user.id: user for user in users_result.data}
        if group is None:
            if group_result is not None:
                show_error(group_result, "Could not load group")
            st.info("Select another group, or create one in Users and Groups.")
        else:
            state.known_groups[group.id] = group.name
            users.update((member.id, member) for member in group.members)
            st.header(group.name)
            st.caption(f"Group {group.id} | {group.currency}")
            if (
                group_result is not None
                and isinstance(group_result.body, dict)
                and "version" in group_result.body
            ):
                st.caption(f"Version: {group_result.body['version']}")
            st.text(
                "Active members: "
                + (
                    ", ".join(f"{member.name} (ID {member.id})" for member in group.members)
                    or "None"
                )
            )
        dashboard, expenses, settlements, users_groups = st.tabs(
            ["Group Dashboard", "Expenses", "Settlements", "Users and Groups"]
        )
        with dashboard:
            if group is not None:
                render_dashboard(api, group, users, state)
            else:
                st.info("Select a group to view balances and payment suggestions.")
        with expenses:
            if group is not None:
                render_expenses(api, group, users, state)
            else:
                st.info("Select a group to record and view expenses.")
        with settlements:
            if group is not None:
                render_settlements(api, group, users, state)
            else:
                st.info("Select a group to record and view settlements.")
        with users_groups:
            render_users_groups(api, group, users, state)


if __name__ == "__main__":
    main()
