from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Application settings loaded from environment variables.
    Do NOT wrap defaults in os.getenv()... that bypasses Pydantics loading mechanism apperntly.
    All of these setting are pretty random and arbitrary right now. For real deployment they should be adjusted!
    """

    # Postgres
    POSTGRES_SERVER: str = "postgres.postgres.svc.cluster.local"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "db_lord"
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = ""
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1_800
    DB_POOL_PRE_PING: bool = True
    DB_POOL_WARN_THRESHOLD: int = 80

    # Telemetry (ClickHouse)
    # Alias in telemetry.bucket_alias of the dataset that is read when a request names none.
    TELEMETRY_DEFAULT_BUCKET: str = "measurements"
    # Also for the access rules of the patient dashboards.
    TELEMETRY_SCOPE_ID: UUID | None = None
    CLICKHOUSE_URL: str = ""
    CLICKHOUSE_USER: str = ""
    CLICKHOUSE_PASSWORD: str = ""
    CLICKHOUSE_TIMEOUT_SECONDS: float = 60.0
    CLICKHOUSE_EXPORT_TIMEOUT_SECONDS: float = 240.0
    # Memory of one export. Each replica can run one, and with all other reads of db_lord they must fit into
    # max_memory_usage_for_user in the clickhouse-telemetry chart (sql/users.sql).
    CLICKHOUSE_EXPORT_MEMORY_BYTES: int = 1_000_000_000

    # Turns on POST /telemetry/newest.
    NEWEST_VALUES_ENABLED: bool = False

    # Runtime / concurrency
    WEB_CONCURRENCY: int = 4
    GRAPHQL_DB_MAX_CONCURRENCY: int = 8
    GRAPHQL_DATALOADER_MAX_BATCH_SIZE: int = 500
    GRAPHQL_RELAY_MAX_RESULTS: int = 100
    GRAPHQL_MAX_DEPTH: int = 12
    GRAPHQL_MAX_TOKENS: int = 5_000
    GRAPHQL_MAX_ALIASES: int = 15

    # Health
    # Both below the 5 second timeout of the Kubernetes probe, so /readyz can still answer.
    HEALTHCHECK_DB_TIMEOUT_MS: int = 4_000
    HEALTHCHECK_CLICKHOUSE_TIMEOUT_MS: int = 2_000

    # Telemetry GraphQL fanout guards
    TELEMETRY_MAX_IDS_PER_TAG: int = 5_000
    TELEMETRY_MAX_TOTAL_IDS: int = 20_000

    # Staff policy. Keep workload and operator credentials distinct.
    CONTROL_READ_TOKEN: str = ""
    CONTROL_WRITE_TOKEN: str = ""
    CONTROL_BOOTSTRAP_ADMIN_EMAILS: str = ""
    LEGACY_OPERATOR_TOKEN: str = ""
    API_TOKEN_SERVICE_TOKEN: str = ""

    def legacy_capabilities_valid(self) -> bool:
        values = [
            self.CONTROL_READ_TOKEN,
            self.CONTROL_WRITE_TOKEN,
            self.LEGACY_OPERATOR_TOKEN,
            self.API_TOKEN_SERVICE_TOKEN,
        ]
        configured = [v for v in values if v]
        return len(set(configured)) == len(configured) and all(
            v.isascii() and not any(c.isspace() for c in v) for v in configured
        )

    # Misc
    ERRORS_INCLUDE_TECHNICAL_DETAILS: bool = False
    ENVIRONMENT: str = "development"

    @property
    def POSTGRES_URL(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=int(self.POSTGRES_PORT),
            database=self.POSTGRES_DB,
        )

    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True)


settings = Settings()
