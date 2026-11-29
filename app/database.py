"""PostgreSQL connections, sessions, schema initialization, and the database CLI."""

from __future__ import annotations

import argparse
import os
from collections.abc import Generator

from sqlalchemy import URL, Engine, create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg://expense:expense@127.0.0.1:5432/expense_app",
)


class Base(DeclarativeBase):
    """Shared metadata for all ORM models."""


def create_db_engine(database_url: str | URL = DATABASE_URL) -> Engine:
    """Create a PostgreSQL engine without opening a connection."""
    if make_url(database_url).get_backend_name() != "postgresql":
        raise ValueError("Only PostgreSQL database URLs are supported.")
    return create_engine(database_url, pool_pre_ping=True, pool_size=5, max_overflow=10)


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
