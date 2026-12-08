"""Bounded runtime configuration. Secrets have no development defaults."""

import base64
import json
import os
from dataclasses import dataclass, field
from functools import lru_cache


def env(name, default=""):
    return field(default_factory=lambda: os.getenv(name, default), repr=False)


@dataclass
class Settings:
    kafka_bootstrap_servers: str = env("KAFKA_BOOTSTRAP_SERVERS", "kafka-kafka-bootstrap:9092")
    kafka_topic: str = env("KAFKA_TOPIC", "wearables-raw")
    kafka_results_topic: str = env("KAFKA_RESULTS_TOPIC", "wearables-ingestion-results")
    kafka_results_group: str = env("KAFKA_RESULTS_GROUP", "reliable-ingestion-results-v1")
    kafka_output_topic: str = env("KAFKA_OUTPUT_TOPIC", "wearables-lp")
    kafka_client_id: str = env("KAFKA_CLIENT_ID", "import-service")
    kafka_security_json: str = env("KAFKA_SECURITY_JSON", "{}")
    jwt_secret: str = env("JWT_SECRET")
    registration_issuer: str = env("JWT_ISSUER", "registration-service")
    polar_source_url: str = env("POLAR_SOURCE_URL", "http://cloud-connector:8000/polar/source")
    database_url: str = env("INGEST_DATABASE_URL")
    archive_key_b64: str = env("INGEST_ARCHIVE_KEY")
    signing_key_b64: str = env("INGEST_SIGNING_KEY")
    archive_key_id: str = env("INGEST_ARCHIVE_KEY_ID", "initial")
    archive_old_keys_json: str = env("INGEST_ARCHIVE_OLD_KEYS", "{}")
    max_body_bytes: int = field(default_factory=lambda: int(os.getenv("INGEST_MAX_BODY_BYTES", "500000")))
    max_readings: int = field(default_factory=lambda: int(os.getenv("INGEST_MAX_READINGS", "1000")))
    max_inflight: int = field(default_factory=lambda: int(os.getenv("INGEST_MAX_INFLIGHT", "16")))
    delivery_timeout_ms: int = field(default_factory=lambda: int(os.getenv("KAFKA_DELIVERY_TIMEOUT_MS", "10000")))
    lease_seconds: int = 60
    observation_batch_size: int = field(default_factory=lambda: int(os.getenv("INGEST_OBSERVATION_BATCH", "500")))
    observation_poll_seconds: float = field(default_factory=lambda: float(os.getenv("INGEST_OBSERVATION_POLL", "1")))
    observation_retry_seconds: float = field(default_factory=lambda: float(os.getenv("INGEST_OBSERVATION_RETRY", "1")))
    observation_retry_max_seconds: float = field(
        default_factory=lambda: float(os.getenv("INGEST_OBSERVATION_RETRY_MAX", "30"))
    )
    # Stop checking a record this long after it was normalized. Must stay below the
    # 30-day retention of analytics.receipt_index.
    observation_give_up_seconds: float = field(
        default_factory=lambda: float(os.getenv("INGEST_OBSERVATION_GIVE_UP", str(7 * 86400)))
    )
    replay_seconds: int = 300
    max_attempts: int = 12
    influxdb_url: str = env("INFLUXDB_URL", "http://localhost:8086")
    influxdb_token: str = env("INFLUXDB_TOKEN")
    influxdb_org: str = env("INFLUXDB_ORG", "test")
    influxdb_bucket: str = env("INFLUXDB_BUCKET", "gmstest")
    telemetry_storage_backend: str = env("TELEMETRY_STORAGE_BACKEND", "influxdb")
    clickhouse_receipt_url: str = env("CLICKHOUSE_RECEIPT_URL")
    clickhouse_receipt_user: str = env("CLICKHOUSE_RECEIPT_USER")
    clickhouse_receipt_password: str = env("CLICKHOUSE_RECEIPT_PASSWORD")

    @staticmethod
    def decode_key(value):
        try:
            key = base64.b64decode(value, validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("Ingestion keys must be base64-encoded 32-byte keys") from exc
        if len(key) != 32:
            raise ValueError("Ingestion keys must be base64-encoded 32-byte keys")
        return key

    @property
    def is_reliable_configured(self) -> bool:
        """Returns True if the PostgreSQL upload archive and encryption keys are provided"""
        if not self.database_url or len(self.jwt_secret) < 32:
            return False
        if not self.archive_key_b64 or not self.signing_key_b64:
            return False
        try:
            self.decode_key(self.archive_key_b64)
            self.decode_key(self.signing_key_b64)
        except Exception:
            return False
        return True

    def validate(self):
        if self.telemetry_storage_backend not in ("influxdb", "clickhouse"):
            raise ValueError("Invalid telemetry storage backend")
        if self.telemetry_storage_backend == "clickhouse" and not all(
            (
                self.clickhouse_receipt_url,
                self.clickhouse_receipt_user,
                self.clickhouse_receipt_password,
            )
        ):
            raise ValueError("ClickHouse receipt URL and credentials are required")
        if not 1 <= self.observation_batch_size <= 5000 or not 0.1 <= self.observation_poll_seconds <= 60:
            raise ValueError("Invalid storage observation batch or poll interval")
        if not 0.5 <= self.observation_retry_seconds <= self.observation_retry_max_seconds <= 3600:
            raise ValueError("Invalid storage observation retry interval")
        if not 3600 <= self.observation_give_up_seconds <= 20 * 86400:
            raise ValueError("Invalid storage observation give-up age")
        if self.is_reliable_configured:
            if not 1 <= self.max_body_bytes <= 700_000 or not 1 <= self.max_readings <= 10_000:
                raise ValueError("Invalid ingestion body or reading limit")
            if not 1 <= self.max_inflight <= 256 or not 100 <= self.delivery_timeout_ms <= 30_000:
                raise ValueError("Invalid ingestion concurrency or delivery timeout")
            if not self.archive_key_id or len(self.archive_key_id) > 64:
                raise ValueError("Invalid archive key identifier")
            if self.archive_key_b64 == self.signing_key_b64:
                raise ValueError("Archive and signing keys must be different")
            for key in json.loads(self.archive_old_keys_json).values():
                self.decode_key(key)
        elif self.database_url:
            # If database_url was provided but keys or jwt are invalid
            if len(self.jwt_secret) < 32:
                raise ValueError("INGEST_DATABASE_URL and a JWT_SECRET of at least 32 characters are required")
            self.decode_key(self.archive_key_b64)
            self.decode_key(self.signing_key_b64)
        allowed = {
            "security.protocol",
            "ssl.ca.location",
            "ssl.certificate.location",
            "ssl.key.location",
            "ssl.key.password",
            "sasl.mechanism",
            "sasl.username",
            "sasl.password",
        }
        if set(json.loads(self.kafka_security_json)) - allowed:
            raise ValueError("KAFKA_SECURITY_JSON contains unsupported settings")


@lru_cache
def get_settings():
    return Settings()
