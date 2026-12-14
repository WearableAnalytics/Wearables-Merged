"""The database schema, one file per schema, applied in name order by `migrate`. Every file is idempotent, so
`migrate` creates a new database and upgrades an existing one."""

from importlib.resources import files
from importlib.resources.abc import Traversable

from psycopg import Connection


def sql_files() -> list[Traversable]:
    return sorted((f for f in files(__name__).iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)


def migrate(conn: Connection) -> None:
    for f in sql_files():
        conn.execute(f.read_bytes())
