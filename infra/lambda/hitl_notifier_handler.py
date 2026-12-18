"""HITL notifier — sends a Slack/SES message with an approve/reject link and
parks the Step Functions task token in DynamoDB until the reviewer responds.

The reviewer's click hits an API Gateway endpoint that calls
SendTaskSuccess(task_token, {"action": "approve"|"reject"}) which resumes the
state machine at EvaluateHitlDecision. That endpoint should also delete the
item from the table; the `ttl` attribute is the backstop that expires tokens
the reviewer never acted on (the table has TTL enabled on `ttl`).

This file is intentionally a stub of the *handler shape* — wire your team's
preferred notifier (SES email, Slack MCP, Teams) inside _notify().
"""

from __future__ import annotations

import json
import os
import time
from functools import lru_cache

import boto3

# HumanApproval waits at most 24h (TimeoutSeconds in state-machine.asl.json);
# keep the token slightly longer so it can't expire under a live wait.
TOKEN_TTL_SECONDS = 25 * 3600


@lru_cache(maxsize=1)
def _table():
    name = os.environ["HITL_TOKEN_TABLE"]
    return boto3.resource("dynamodb").Table(name)


def lambda_handler(event: dict, _context) -> dict:
    task_token = event["task_token"]
    prd_key = event["prd_key"]
    feature_uri = event["feature_s3_uri"]
    confidence = event["confidence"]

    # Park the task token so the reviewer's response API can look it up.
    _table().put_item(
        Item={
            "prd_key": prd_key,
            "task_token": task_token,
            "feature_s3_uri": feature_uri,
            "confidence": str(confidence),
            "ttl": int(time.time()) + TOKEN_TTL_SECONDS,
        }
    )

    _notify(prd_key=prd_key, feature_uri=feature_uri, confidence=confidence)

    # No SendTaskSuccess here — the state machine waits on the token until the
    # reviewer's API handler fires it. Returning normally keeps the Lambda
    # invocation short while Step Functions holds the execution open.
    return {"status": "awaiting_reviewer"}


def _notify(*, prd_key: str, feature_uri: str, confidence: float) -> None:
    """Replace with your team's notifier (SES, Slack MCP, Teams)."""
    print(
        json.dumps(
            {
                "msg": "HITL review needed",
                "prd_key": prd_key,
                "feature_s3_uri": feature_uri,
                "confidence": confidence,
                "review_url": f"https://review.internal/prd?key={prd_key}",
            }
        )
    )
