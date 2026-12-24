"""Alembic entry point. Online runs need a connection passed in by `polarops.db`."""

from alembic import context

connection = context.config.attributes.get("connection")

if context.is_offline_mode():
    context.configure(url=context.config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif connection is not None:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
else:
    raise SystemExit("run migrations with: uv run python -m polarops.db")
