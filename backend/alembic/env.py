"""Alembic environment: uses the app's own engine, so migrations run against DATABASE_URL."""
from alembic import context

from app.database.connection import Base, engine
from app import models  # noqa: F401  (register all tables on Base.metadata)

target_metadata = Base.metadata


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=connection.dialect.name == "sqlite",   # SQLite can't ALTER most things in place
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
