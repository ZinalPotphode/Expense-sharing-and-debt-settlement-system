"""Switch primary and foreign keys to UUIDv7.

Revision ID: f17a0c9d3e61
Revises: 404638938334
"""

from collections.abc import Mapping, Sequence
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from uuid6 import uuid7

from alembic import op

revision: str = "f17a0c9d3e61"
down_revision: str | Sequence[str] | None = "404638938334"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("id",),
    "groups": ("id",),
    "group_members": ("group_id", "user_id"),
    "expenses": ("id", "group_id", "payer_id"),
    "expense_splits": ("expense_id", "user_id"),
    "group_member_balances": ("group_id", "user_id"),
    "settlements": ("id", "group_id", "from_user_id", "to_user_id"),
    "idempotency_records": ("id", "group_id"),
}
PRIMARY_ID_TABLES = ("users", "groups", "expenses", "settlements", "idempotency_records")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _backfill_columns(
    connection: sa.Connection,
    table: str,
    key_columns: tuple[str, ...],
    mapped_columns: Mapping[str, str],
    id_maps: Mapping[str, Mapping[int, UUID]],
) -> None:
    columns = tuple(dict.fromkeys((*key_columns, *mapped_columns)))
    rows = connection.execute(
        sa.text(f"SELECT {', '.join(_quote(column) for column in columns)} FROM {_quote(table)}")
    ).mappings()
    assignments = ", ".join(
        f"{_quote(column + '_uuid')} = :new_{column}" for column in mapped_columns
    )
    predicate = " AND ".join(f"{_quote(column)} = :old_{column}" for column in key_columns)
    statement = sa.text(f"UPDATE {_quote(table)} SET {assignments} WHERE {predicate}")
    parameters: list[dict[str, object]] = []
    for row in rows:
        values = {f"old_{column}": row[column] for column in key_columns}
        values.update(
            {
                f"new_{column}": id_maps[entity][row[column]]
                for column, entity in mapped_columns.items()
            }
        )
        parameters.append(values)
    if parameters:
        connection.execute(statement, parameters)


def _migrate_response_snapshots(
    connection: sa.Connection,
    id_maps: Mapping[str, Mapping[int, UUID]],
) -> None:
    rows = connection.execute(
        sa.text(
            "SELECT id, operation, response_body FROM idempotency_records "
            "WHERE response_body IS NOT NULL"
        )
    ).mappings()
    statement = sa.text(
        "UPDATE idempotency_records SET response_body = :body WHERE id = :id"
    ).bindparams(sa.bindparam("body", type_=postgresql.JSONB()))
    updates: list[dict[str, object]] = []
    for row in rows:
        body = dict(row["response_body"])
        entity = "expenses" if row["operation"] == "EXPENSE_CREATE" else "settlements"
        body["id"] = str(id_maps[entity][body["id"]])
        body["group_id"] = str(id_maps["groups"][body["group_id"]])
        if row["operation"] == "EXPENSE_CREATE":
            body["payer_id"] = str(id_maps["users"][body["payer_id"]])
            body["splits"] = [
                {**split, "user_id": str(id_maps["users"][split["user_id"]])}
                for split in body["splits"]
            ]
        else:
            body["from_user_id"] = str(id_maps["users"][body["from_user_id"]])
            body["to_user_id"] = str(id_maps["users"][body["to_user_id"]])
        updates.append({"id": row["id"], "body": body})
    if updates:
        connection.execute(statement, updates)


def upgrade() -> None:
    connection = op.get_bind()
    tables = list(ID_COLUMNS)

    constraints = connection.execute(
        sa.text(
            "SELECT table_name, constraint_name, constraint_type "
            "FROM information_schema.table_constraints "
            "WHERE table_schema = current_schema() AND table_name = ANY(:tables) "
            "AND constraint_type IN ('FOREIGN KEY', 'PRIMARY KEY') "
            "ORDER BY CASE constraint_type WHEN 'FOREIGN KEY' THEN 0 ELSE 1 END"
        ),
        {"tables": tables},
    ).all()
    for table, constraint, _ in constraints:
        connection.exec_driver_sql(
            f"ALTER TABLE {_quote(table)} DROP CONSTRAINT {_quote(constraint)}"
        )
    op.drop_constraint("ck_settlements_different_users", "settlements", type_="check")
    op.drop_constraint("uq_idempotency_scope_key", "idempotency_records", type_="unique")
    op.drop_index("ix_expenses_group_id_id", table_name="expenses")
    op.drop_index("ix_group_member_balances_user_id", table_name="group_member_balances")
    op.drop_index("ix_settlements_group_id_id", table_name="settlements")

    id_maps = {
        table: {
            old_id: uuid7()
            for old_id in connection.scalars(sa.text(f"SELECT id FROM {_quote(table)}"))
        }
        for table in PRIMARY_ID_TABLES
    }

    for table, columns in ID_COLUMNS.items():
        for column in columns:
            op.add_column(
                table,
                sa.Column(column + "_uuid", postgresql.UUID(as_uuid=True), nullable=True),
            )

    for table in PRIMARY_ID_TABLES:
        _backfill_columns(connection, table, ("id",), {"id": table}, id_maps)
    _backfill_columns(
        connection,
        "group_members",
        ("group_id", "user_id"),
        {"group_id": "groups", "user_id": "users"},
        id_maps,
    )
    _backfill_columns(
        connection,
        "expenses",
        ("id",),
        {"id": "expenses", "group_id": "groups", "payer_id": "users"},
        id_maps,
    )
    _backfill_columns(
        connection,
        "expense_splits",
        ("expense_id", "user_id"),
        {"expense_id": "expenses", "user_id": "users"},
        id_maps,
    )
    _backfill_columns(
        connection,
        "group_member_balances",
        ("group_id", "user_id"),
        {"group_id": "groups", "user_id": "users"},
        id_maps,
    )
    _backfill_columns(
        connection,
        "settlements",
        ("id",),
        {
            "id": "settlements",
            "group_id": "groups",
            "from_user_id": "users",
            "to_user_id": "users",
        },
        id_maps,
    )
    _backfill_columns(
        connection,
        "idempotency_records",
        ("id",),
        {"id": "idempotency_records", "group_id": "groups"},
        id_maps,
    )
    _migrate_response_snapshots(connection, id_maps)

    for table, columns in ID_COLUMNS.items():
        for column in columns:
            op.drop_column(table, column)
            op.alter_column(
                table,
                column + "_uuid",
                new_column_name=column,
                nullable=False,
            )

    for table, columns in (
        ("users", ("id",)),
        ("groups", ("id",)),
        ("group_members", ("group_id", "user_id")),
        ("expenses", ("id",)),
        ("expense_splits", ("expense_id", "user_id")),
        ("group_member_balances", ("group_id", "user_id")),
        ("settlements", ("id",)),
        ("idempotency_records", ("id",)),
    ):
        op.create_primary_key(None, table, list(columns))

    op.create_foreign_key(None, "group_members", "groups", ["group_id"], ["id"])
    op.create_foreign_key(None, "group_members", "users", ["user_id"], ["id"])
    op.create_foreign_key(None, "expenses", "groups", ["group_id"], ["id"])
    op.create_foreign_key(
        "fk_expenses_payer_membership",
        "expenses",
        "group_members",
        ["group_id", "payer_id"],
        ["group_id", "user_id"],
    )
    op.create_foreign_key(None, "expense_splits", "expenses", ["expense_id"], ["id"])
    op.create_foreign_key(None, "expense_splits", "users", ["user_id"], ["id"])
    op.create_foreign_key(
        "fk_balances_membership",
        "group_member_balances",
        "group_members",
        ["group_id", "user_id"],
        ["group_id", "user_id"],
    )
    op.create_foreign_key(None, "settlements", "groups", ["group_id"], ["id"])
    op.create_foreign_key(
        "fk_settlements_sender_membership",
        "settlements",
        "group_members",
        ["group_id", "from_user_id"],
        ["group_id", "user_id"],
    )
    op.create_foreign_key(
        "fk_settlements_recipient_membership",
        "settlements",
        "group_members",
        ["group_id", "to_user_id"],
        ["group_id", "user_id"],
    )
    op.create_foreign_key(None, "idempotency_records", "groups", ["group_id"], ["id"])
    op.create_unique_constraint(
        "uq_idempotency_scope_key", "idempotency_records", ["group_id", "operation", "key"]
    )
    op.create_check_constraint(
        "ck_settlements_different_users", "settlements", "from_user_id <> to_user_id"
    )
    op.create_index("ix_expenses_group_id_id", "expenses", ["group_id", "id"])
    op.create_index("ix_group_member_balances_user_id", "group_member_balances", ["user_id"])
    op.create_index("ix_settlements_group_id_id", "settlements", ["group_id", "id"])


def downgrade() -> None:
    raise NotImplementedError("UUIDv7 migration cannot be downgraded safely.")
