import json
import logging
import time
from typing import Dict, Any, List, Optional

from confluent_kafka import Producer, KafkaException
from .config import get_settings

logger = logging.getLogger(__name__)


_MAX_KAFKA_PAYLOAD_BYTES = 700_000


class CloudKafkaPublisher:
    """Publishes normalized IngestPayloads from cloud providers to Kafka 'wearables-raw'"""

    def __init__(self):
        self._settings = get_settings()
        self.topic = self._settings.kafka_topic
        self.producer: Optional[Producer] = None
        self._connect_retries = self._settings.kafka_connect_retries
        self._connect_backoff = self._settings.kafka_connect_backoff

    def _ensure_producer(self, max_retries: Optional[int] = None):
        if self.producer is not None:
            return

        conf = {
            'bootstrap.servers': self._settings.kafka_bootstrap_servers,
            'client.id': self._settings.kafka_client_id,
        }

        retries = max(1, max_retries if max_retries is not None else self._connect_retries)
        last_exc = None
        for attempt in range(1, retries + 1):
            try:
                self.producer = Producer(conf)
                logger.info("Cloud Connector connected to Kafka at %s", self._settings.kafka_bootstrap_servers)
                return
            except KafkaException as e:
                last_exc = e
                if attempt < retries:
                    wait = self._connect_backoff * (2 ** (attempt - 1))
                    logger.warning(
                        "Kafka not available (attempt %d/%d), retrying in %.1fs...",
                        attempt, retries, wait
                    )
                    time.sleep(wait)
        logger.error("Failed to connect to Kafka after %d attempts: %s", retries, last_exc)

    @staticmethod
    def _normalize_for_fhir_mapper(obj: Any) -> Any:
        """Keep provider metric identity and timestamp offsets unchanged."""
        if isinstance(obj, dict):
            return {key: CloudKafkaPublisher._normalize_for_fhir_mapper(value) for key, value in obj.items()}
        if isinstance(obj, list):
            return [CloudKafkaPublisher._normalize_for_fhir_mapper(value) for value in obj]
        return obj

    @staticmethod
    def _split_payload(payload: Dict[str, Any], max_bytes: int = _MAX_KAFKA_PAYLOAD_BYTES) -> List[Dict[str, Any]]:
        """Split oversized IngestPayloads by measurement items to prevent MSG_SIZE_TOO_LARGE"""
        raw = json.dumps(payload, default=str).encode("utf-8")
        if len(raw) <= max_bytes:
            return [payload]
        measurements = payload.get("measurements")
        if not isinstance(measurements, dict):
            return [payload]

        categories = [k for k, v in measurements.items() if isinstance(v, list) and v]
        if not categories:
            return [payload]

        def make_chunk(items_by_cat: Dict[str, List[Any]]) -> Dict[str, Any]:
            chunk = dict(payload)
            new_m = {k: ([] if isinstance(v, list) else v) for k, v in measurements.items()}
            total = 0
            for cat, arr in items_by_cat.items():
                new_m[cat] = arr
                total += len(arr)
            chunk["measurements"] = new_m
            if isinstance(payload.get("batchInfo"), dict):
                bi = dict(payload["batchInfo"])
                bi["dataPointCount"] = total
                chunk["batchInfo"] = bi
            return chunk

        chunks: List[Dict[str, Any]] = []
        cur_items: Dict[str, List[Any]] = {}
        cur_bytes = len(json.dumps(make_chunk({}), default=str).encode("utf-8"))

        for cat in categories:
            for item in measurements[cat]:
                item_bytes = len(json.dumps(item, default=str).encode("utf-8")) + 2
                if cur_items and cur_bytes + item_bytes > max_bytes:
                    chunks.append(make_chunk(cur_items))
                    cur_items = {}
                    cur_bytes = len(json.dumps(make_chunk({}), default=str).encode("utf-8"))
                cur_items.setdefault(cat, []).append(item)
                cur_bytes += item_bytes

        if cur_items:
            chunks.append(make_chunk(cur_items))
        return chunks or [payload]

    def _produce_one(self, payload: Dict[str, Any], on_delivery) -> None:
        normalized = self._normalize_for_fhir_mapper(payload)
        # Send JSON object for fhir-mapper-validator
        payload_bytes = json.dumps(normalized, default=str).encode("utf-8")
        patient_id = (
            payload.get("participantId")
            or payload.get("deviceInfo", {}).get("deviceId", "unknown")
        )
        self.producer.produce(
            topic=self.topic,
            key=patient_id.encode("utf-8"),
            value=payload_bytes,
            on_delivery=on_delivery,
        )

    def publish_payload(
        self,
        payload: Dict[str, Any],
        flush_timeout: float = 5.0,
        max_connect_retries: Optional[int] = None,
    ) -> bool:
        return (
            self.publish_batch(
                [payload], flush_timeout=flush_timeout, max_connect_retries=max_connect_retries
            )
            == 1
        )

    def publish_batch(
        self,
        payloads: List[Dict[str, Any]],
        flush_timeout: float = 5.0,
        max_connect_retries: Optional[int] = None,
    ) -> int:
        if not payloads:
            return 0
        self._ensure_producer(max_retries=max_connect_retries)
        if not self.producer:
            logger.error("Kafka producer not initialized, dropping %d message(s)", len(payloads))
            return 0

        try:
            chunk_groups = [self._split_payload(p) for p in payloads]
            remaining = [len(g) for g in chunk_groups]
            failed = [False] * len(payloads)

            for index, chunks in enumerate(chunk_groups):
                for chunk in chunks:
                    def on_delivery(error, message, position=index):
                        if error is not None:
                            failed[position] = True
                        remaining[position] -= 1

                    self._produce_one(chunk, on_delivery)

            self.producer.poll(0)
            self.producer.flush(timeout=flush_timeout)
            # Callers queue the remaining suffix. Never skip an unconfirmed message.
            return next(
                (i for i in range(len(payloads)) if failed[i] or remaining[i] > 0),
                len(payloads),
            )
        except Exception as e:
            logger.error("Failed to publish batch to Kafka: %s", e)
            return 0


_publisher_instance = None

def get_publisher() -> CloudKafkaPublisher:
    global _publisher_instance
    if _publisher_instance is None:
        _publisher_instance = CloudKafkaPublisher()
    return _publisher_instance
