"""Apply database migrations: `python -m app.db.migrate` (uses config/settings.yaml + env).

Alembic is configured in code, so there is no alembic.ini. To add a migration after changing
app/db/models.py:
    python -m app.db.migrate revision "add something"   # autogenerate, then review the file
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.core.config import get_settings
from app.db.engine import make_engine

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def upgrade(url: str, revision: str = "head") -> None:
    make_engine(url).dispose()  # creates the SQLite parent folder
    command.upgrade(alembic_config(url), revision)


def main(argv: list[str]) -> int:
    url = get_settings().database_url
    if argv[:1] == ["revision"] and len(argv) == 2:
        command.revision(alembic_config(url), message=argv[1], autogenerate=True)
    elif not argv:
        upgrade(url)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
