"""Intake validator — first state in the Step Functions pipeline.

Accepts either:
  {"manifest_bucket": "...", "manifest_key": "...", "run_id": "..."}
  -> passes through after light validation

Or:
  {"source_bucket": "...", "source_prefix": "drop/2026-06-22/", "run_id": "..."}
  -> lists the prefix, builds a manifest JSON, uploads it, and returns its location

The Distributed Map's ItemReader then reads the manifest from S3.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone

import boto3


_s3 = boto3.client("s3")

MANIFESTS_BUCKET = os.environ["MANIFESTS_BUCKET"]


def lambda_handler(event: dict, _context) -> dict:
    run_id = event.get("run_id") or f"run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"

    if "manifest_bucket" in event and "manifest_key" in event:
        # Pre-built manifest path — trust it after a HEAD check
        _s3.head_object(Bucket=event["manifest_bucket"], Key=event["manifest_key"])
        return {
            "manifest_bucket": event["manifest_bucket"],
            "manifest_key": event["manifest_key"],
            "run_id": run_id,
        }

    if "source_bucket" in event and "source_prefix" in event:
        items = _build_manifest_from_prefix(event["source_bucket"], event["source_prefix"])
        if not items:
            raise ValueError(
                f"No PRDs found at s3://{event['source_bucket']}/{event['source_prefix']}"
            )
        manifest_key = f"manifests/{run_id}.json"
        _s3.put_object(
            Bucket=MANIFESTS_BUCKET,
            Key=manifest_key,
            Body=json.dumps(items).encode("utf-8"),
            ContentType="application/json",
        )
        return {
            "manifest_bucket": MANIFESTS_BUCKET,
            "manifest_key": manifest_key,
            "run_id": run_id,
        }

    raise ValueError(
        "Input must provide either (manifest_bucket + manifest_key) or "
        "(source_bucket + source_prefix)"
    )


_SUPPORTED_SUFFIXES = (".md", ".txt", ".pdf", ".docx", ".png", ".jpg", ".jpeg")


def _build_manifest_from_prefix(bucket: str, prefix: str) -> list[dict]:
    paginator = _s3.get_paginator("list_objects_v2")
    items: list[dict] = []
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.lower().endswith(_SUPPORTED_SUFFIXES):
                items.append({"bucket": bucket, "key": key})
    return items
