"""Reads wearable telemetry and reports, per patient and UTC day, that data arrived.

It sends only `status` messages, no analysis results. Message format:
gitops/apps/platform/clickhouse-telemetry/derived-message.md
"""

import json
import logging
import os
import signal
import time

DAY_NS = 86_400 * 10**9


def status_messages(payloads, plugin, version, now_ns):
    """One message per patient and day. A repeated input gives the same message again,
    and the platform keeps only the newest one."""
    days = set()
    for payload in payloads:
        try:
            event = json.loads(payload)
            if event["schema_version"] != 1:
                raise ValueError("unknown schema_version")
            start = event["storage_time_ns"] // DAY_NS * DAY_NS
            days.add((event["scope_id"], event["dataset_id"], event["patient_id"], start))
        except (KeyError, TypeError, ValueError) as error:
            logging.warning("skipped a message: %s", type(error).__name__)
    return [
        {
            "schema_version": 1,
            "scope_id": scope,
            "dataset_id": dataset,
            "patient_id": patient,
            "plugin": plugin,
            "plugin_version": version,
            "kind": "status",
            "analysis_id": "hello",
            "metric": "data_received",
            "label": "",
            "window_start_ns": start,
            "window_end_ns": start + DAY_NS,
            "computed_at_ns": now_ns,
            "unit": "",
            "attributes": {},
        }
        for scope, dataset, patient, start in sorted(days)
    ]


def main():
    from confluent_kafka import Consumer, KafkaException, Producer

    logging.basicConfig(level=logging.INFO)
    kafka = {
        "bootstrap.servers": os.environ["KAFKA_BOOTSTRAP_SERVERS"],
        "security.protocol": "SASL_SSL",
        "sasl.mechanism": "SCRAM-SHA-512",
        "sasl.username": os.environ["KAFKA_USERNAME"],
        "sasl.password": os.environ["KAFKA_PASSWORD"],
        "ssl.ca.location": os.environ["KAFKA_CA_FILE"],
    }
    producer = Producer({**kafka, "enable.idempotence": True, "partitioner": "murmur2"})
    consumer = Consumer(
        {
            **kafka,
            "group.id": os.environ["KAFKA_GROUP_ID"],
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        }
    )
    consumer.subscribe([os.environ["KAFKA_INPUT_TOPIC"]])
    running = True

    def stop(_signal, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    failed = []
    while running:
        batch = consumer.consume(num_messages=500, timeout=1)
        if not batch:
            continue
        for message in batch:
            if message.error():
                raise KafkaException(message.error())
        payloads = [message.value() for message in batch]
        for result in status_messages(payloads, os.environ["PLUGIN_NAME"], os.environ["PLUGIN_VERSION"], time.time_ns()):
            producer.produce(
                os.environ["KAFKA_OUTPUT_TOPIC"],
                key=result["patient_id"],
                value=json.dumps(result),
                on_delivery=lambda error, _message: failed.append(error) if error else None,
            )
        # Commit only what is safely written; after a crash the batch is read again.
        if producer.flush(30) or failed:
            raise SystemExit("Kafka did not confirm the results")
        consumer.commit(asynchronous=False)
    consumer.close()


if __name__ == "__main__":
    main()
