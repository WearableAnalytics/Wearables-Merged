from ..settings import Settings
from . import command


@command("web", "chat API and page: submit questions about a patient, read tasks")
def web(settings: Settings, args: list[str]) -> int:
    import uvicorn
    from psycopg_pool import ConnectionPool

    from ..vitals.pg import PgVitalsReader
    from ..web.app import create_app

    with ConnectionPool(settings.dsn, kwargs={"autocommit": True}) as pool:
        uvicorn.run(create_app(pool, PgVitalsReader(pool)), host=settings.web_host, port=settings.web_port)
    return 0
