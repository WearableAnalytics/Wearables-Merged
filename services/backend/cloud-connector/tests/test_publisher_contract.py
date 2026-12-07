from app.kafka_publisher import CloudKafkaPublisher


def test_publisher_preserves_method_identity_and_offsets():
    original = {
        "measurements": {"instantaneous": [
            {"type": "HEART_RATE_VARIABILITY_RMSSD", "timestamp": "2026-11-12T10:00:00.123456+01:00"},
        ], "duration": [{"type": "SLEEP_LIGHT", "startTime": "2026-11-12T09:00:00Z"}]},
    }
    assert CloudKafkaPublisher._normalize_for_fhir_mapper(original) == original


def test_kafka_confirmation_requires_delivery_callback():
    class Producer:
        def __init__(self):
            self.report = None

        def produce(self, *, on_delivery, **kwargs):
            if self.report is not None:
                on_delivery(self.report or None, object())

        def poll(self, timeout):
            pass

        def flush(self, timeout):
            return 0

    publisher = CloudKafkaPublisher()
    publisher.producer = Producer()
    assert not publisher.publish_payload({"participantId": "fixture"})
    publisher.producer.report = "broker failure"
    assert not publisher.publish_payload({"participantId": "fixture"})
    publisher.producer.report = ""
    assert publisher.publish_payload({"participantId": "fixture"})


def test_batch_only_discards_a_contiguous_acknowledged_prefix():
    class Producer:
        def produce(self, *, key, on_delivery, **kwargs):
            on_delivery("broker error" if key == b"two" else None, None)

        def poll(self, timeout):
            pass

        def flush(self, timeout):
            return 0

    publisher = CloudKafkaPublisher()
    publisher.producer = Producer()
    batch = [{"participantId": key} for key in ("one", "two", "three")]
    assert publisher.publish_batch(batch) == 1
