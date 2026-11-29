import pytest

import app.kafka_publisher as publisher_module
from app.config import Settings
from app.kafka_publisher import CloudKafkaPublisher


def test_publisher_preserves_method_identity_and_offsets():
    original = {
        "measurements": {"instantaneous": [
            {"type": "HEART_RATE_VARIABILITY_RMSSD", "timestamp": "2026-11-12T10:00:00.123456+01:00"},
        ], "duration": [{"type": "SLEEP_LIGHT", "startTime": "2026-11-12T09:00:00Z"}]},
    }
    assert CloudKafkaPublisher._normalize_for_fhir_mapper(original) == original


def test_kafka_security_settings_reach_the_producer(monkeypatch):
    seen = {}
    monkeypatch.setenv(
        "KAFKA_SECURITY_JSON",
        '{"security.protocol": "SASL_SSL", "sasl.mechanism": "SCRAM-SHA-512", "sasl.username": "u"}',
    )
    monkeypatch.setattr(publisher_module, "get_settings", Settings)
    monkeypatch.setattr(publisher_module, "Producer", lambda conf: seen.update(conf) or object())
    publisher_module.CloudKafkaPublisher()._ensure_producer()
    assert seen["security.protocol"] == "SASL_SSL" and seen["sasl.username"] == "u"


def test_unsupported_kafka_settings_are_rejected(monkeypatch):
    monkeypatch.setenv("KAFKA_SECURITY_JSON", '{"bootstrap.servers": "elsewhere:9092"}')
    with pytest.raises(ValueError, match="unsupported"):
        Settings().kafka_security()
