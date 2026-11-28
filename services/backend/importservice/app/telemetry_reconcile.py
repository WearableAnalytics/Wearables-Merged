"""Attach verified clinical identity to a landed receipt without republishing readings."""

import json
import os
import sys
from uuid import UUID

import httpx
import psycopg

from .telemetry_adapter import Catalog


def reconcile(client, catalog, receipt_id):
    reply = client.post(
        "/",
        params={
            "param_scope": str(catalog.scope_id),
            "param_dataset": str(catalog.dataset),
            "param_receipt": str(receipt_id),
            "wait_end_of_query": 1,
        },
        content="""
            SELECT * FROM analytics.telemetry_unresolved_receipts
            WHERE scope_id = {scope:UUID} AND dataset_id = {dataset:UUID} AND receipt_id = {receipt:UUID}
            LIMIT 2 FORMAT JSONEachRow
        """,
    )
    reply.raise_for_status()
    candidates = [json.loads(line) for line in reply.text.splitlines()]
    if not candidates:
        return "no unresolved delivery"
    if len(candidates) != 1:
        raise ValueError("Receipt has ambiguous deliveries")
    event = candidates[0]
    event["storage_time_ns"] = int(event["storage_time_ns"])
    identity = catalog.resolve_receipt(
        event,
        {
            "device-id-reference": event["patient_reference"],
            "device-id": event["patient_selector"],
        },
    )
    if identity is None:
        return "clinical pair is still missing"
    subject, case = identity
    result = client.post(
        "/",
        params={
            "query": """
            INSERT INTO analytics.telemetry_identity_repairs
            (scope_id, dataset_id, delivery_id, receipt_id, subject_key, case_key)
            FORMAT JSONEachRow
        """
        },
        content=json.dumps(
            {
                **{key: event[key] for key in ("scope_id", "dataset_id", "delivery_id", "receipt_id")},
                "subject_key": str(subject),
                "case_key": str(case),
            }
        ),
    )
    result.raise_for_status()
    return "clinical identity attached"


def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.telemetry_reconcile RECEIPT_RECORD_UUID")
    receipt = UUID(sys.argv[1])
    with (
        psycopg.connect(os.environ["TELEMETRY_CATALOG_DSN"], autocommit=True, connect_timeout=10) as clinical,
        psycopg.connect(os.environ["TELEMETRY_JOURNAL_DSN"], autocommit=True, connect_timeout=10) as journal,
        httpx.Client(
            base_url=os.environ["TELEMETRY_REPAIR_URL"],
            auth=(os.environ["TELEMETRY_REPAIR_USER"], os.environ["TELEMETRY_REPAIR_PASSWORD"]),
            timeout=15,
        ) as client,
    ):
        catalog = Catalog(
            clinical, UUID(os.environ["TELEMETRY_SCOPE_ID"]), os.environ["TELEMETRY_BUCKET_ALIAS"], journal
        )
        print(reconcile(client, catalog, receipt))


if __name__ == "__main__":
    main()
