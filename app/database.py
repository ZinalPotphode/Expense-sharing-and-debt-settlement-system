"""SQLite connections, sessions, schema initialization, and the database CLI."""

from __future__ import annotations

import argparse
import os
import sqlite3
from collections.abc import Generator
from contextlib import closing

from sqlalchemy import URL, Engine, create_engine, event, make_url
from sqlalchemy.engine import Connection
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./expense_app.db")


class Base(DeclarativeBase):
    """Shared metadata for all ORM models."""


def _configure_sqlite(connection: sqlite3.Connection, _: ConnectionPoolEntry) -> None:
    # SQLAlchemy owns BEGIN so reads, DDL, and savepoints share one transaction.
    connection.isolation_level = None
    with closing(connection.cursor()) as cursor:
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA busy_timeout = 5000")


def _begin_sqlite(connection: Connection) -> None:
    connection.exec_driver_sql("BEGIN")


def create_db_engine(database_url: str | URL = DATABASE_URL) -> Engine:
    """Create an SQLite engine without opening a connection."""
    if make_url(database_url).get_backend_name() != "sqlite":
        raise ValueError("Only SQLite database URLs are supported.")

    db_engine = create_engine(database_url, connect_args={"check_same_thread": False})
    event.listen(db_engine, "connect", _configure_sqlite)
    event.listen(db_engine, "begin", _begin_sqlite)
    return db_engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Yield one session; the calling service owns commit and rollback."""
    with SessionLocal() as session:
        yield session


def init_db(db_engine: Engine = engine) -> None:
    """Register every model and create missing tables without changing existing ones."""
    from app import models

    models.Base.metadata.create_all(bind=db_engine)


def main() -> None:
    """Initialize the database, or discard its tables when --reset is supplied."""
    from app import models

    parser = argparse.ArgumentParser(description="Initialize the expense sharing database.")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Delete all application tables and their data, then recreate the schema.",
    )
    args = parser.parse_args()
    try:
        if args.reset:
            models.Base.metadata.drop_all(bind=engine)
        init_db()
        action = "Reset" if args.reset else "Initialized"
        print(f"{action} database: {engine.url.render_as_string(hide_password=True)}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    # Models import app.database, so the CLI must use that same module instance.
    from app.database import main as database_main

    database_main()
