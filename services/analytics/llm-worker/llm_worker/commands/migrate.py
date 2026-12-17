import psycopg

from ..settings import Settings
from ..sql import migrate as apply_schema
from . import command


@command("migrate", "create or upgrade every schema (idempotent)")
def migrate(settings: Settings, args: list[str]) -> int:
    with psycopg.connect(settings.dsn, autocommit=True) as conn:
        apply_schema(conn)
    return 0
