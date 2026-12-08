"""Alembic environment. Run through app.db.migrate, which sets sqlalchemy.url."""

from __future__ import annotations

from alembic import context

from app.db.engine import make_engine
from app.db.models import Base

config = context.config
url = config.get_main_option("sqlalchemy.url")

engine = make_engine(url)
with engine.connect() as connection:
    # render_as_batch: SQLite cannot ALTER most columns in place; batch mode copies the table.
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
