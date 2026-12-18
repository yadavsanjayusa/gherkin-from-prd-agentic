"""dlq_handler — writes a failure record to the DLQ bucket and (optionally) alerts.

Called from any state's Catch when something unrecoverable happens.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import boto3


_s3 = boto3.client("s3")

DLQ_BUCKET = os.environ["DLQ_BUCKET"]


def lambda_handler(event: dict, _context) -> dict:
    prd_key = event.get("prd_key", "unknown")
    run_id = event.get("run_id", "unknown")

    record_key = f"{run_id}/{prd_key.replace('/', '_')}.json"
    record = {
        "prd_key": prd_key,
        "run_id": run_id,
        "error": event.get("error", {}),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }

    _s3.put_object(
        Bucket=DLQ_BUCKET,
        Key=record_key,
        Body=json.dumps(record, indent=2, default=str).encode("utf-8"),
        ContentType="application/json",
    )

    return {"dlq_uri": f"s3://{DLQ_BUCKET}/{record_key}"}
