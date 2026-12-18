"""Lambda handler that wraps the Test Generation Agent for Step Functions.

Phase 3 deployment shape:
  - Bundled with its deps via CDK (see infra/cdk/gherkin_pipeline/stack.py)
  - Step Functions invokes this Lambda per PRD via the Distributed Map
  - Phase 3.1 swap: replace the synchronous run_agent call with an
    AgentCore session invocation (same Lambda, different SDK call) to lift
    the 15-min ceiling for very large PRDs

Expected event payload (from Step Functions):
  {
    "bucket": "prds-inbound",
    "key":    "drop/2026-06-22/expense-report.pdf",
    "run_id": "run-2026-06-22T18:00:00Z-abc"
  }

Return payload (consumed by Step Functions ResultSelector in state-machine.asl.json):
  {
    "prd_key": "...",
    "feature_s3_uri": "s3://...",
    "feature_body": "...",
    "confidence": 0.83,
    "hitl_required": false,
    "model_used": "claude-sonnet-4-6",
    "refinement_rounds": 0,
    "trace_id": "..."
  }
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from functools import lru_cache
from pathlib import Path

import boto3


_s3 = boto3.client("s3")
_secrets = boto3.client("secretsmanager")


@lru_cache(maxsize=1)
def _ensure_credentials() -> None:
    """Populate ANTHROPIC_API_KEY from Secrets Manager on cold start.

    Anthropic-direct provider only — no-op when LLM_PROVIDER=bedrock, since
    Bedrock auth comes from this function's IAM execution role and needs no
    secret at all. Cached so warm invocations are free.
    """
    if os.environ.get("LLM_PROVIDER", "anthropic").strip().lower() != "anthropic":
        return
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    secret_arn = os.environ.get("ANTHROPIC_API_KEY_SECRET_ARN")
    if not secret_arn:
        return
    resp = _secrets.get_secret_value(SecretId=secret_arn)
    os.environ["ANTHROPIC_API_KEY"] = resp["SecretString"]


def lambda_handler(event: dict, _context) -> dict:
    _ensure_credentials()

    # Imports happen after secret population so config.load_settings() sees the key
    from gherkin_agent.agent import run_agent
    from gherkin_agent.config import load_settings

    bucket = event["bucket"]
    key = event["key"]
    run_id = event.get("run_id", str(uuid.uuid4()))
    output_bucket = os.environ["FEATURE_OUTPUT_BUCKET"]

    trace_id = f"{run_id}:{uuid.uuid4().hex[:8]}"

    # Download PRD to /tmp so the local parser path works unchanged
    with tempfile.TemporaryDirectory() as tmpdir:
        local_path = Path(tmpdir) / Path(key).name
        _s3.download_file(bucket, key, str(local_path))

        # Route feature output to a Lambda-local dir; we upload to S3 below
        feature_dir = Path(tmpdir) / "features"
        os.environ["FEATURE_OUTPUT_DIR"] = str(feature_dir)

        settings = load_settings()
        result = asyncio.run(run_agent(local_path, settings, trace=False))

        # Upload .feature to results bucket
        feature_key = f"runs/{run_id}/{Path(result.feature_path).name}"
        _s3.put_object(
            Bucket=output_bucket,
            Key=feature_key,
            Body=result.feature_body.encode("utf-8"),
            ContentType="text/plain",
            Metadata={
                "prd-key": key,
                "model-used": result.model_used,
                "provider": result.provider,
                "confidence": f"{result.critique.confidence:.3f}",
                "trace-id": trace_id,
            },
        )

        # Also drop a JSON run-report alongside it for the eval harness
        report_key = f"runs/{run_id}/{Path(result.feature_path).stem}.report.json"
        _s3.put_object(
            Bucket=output_bucket,
            Key=report_key,
            Body=json.dumps(result.model_dump(), indent=2).encode("utf-8"),
            ContentType="application/json",
        )

        return {
            "prd_key": key,
            "feature_s3_uri": f"s3://{output_bucket}/{feature_key}",
            "feature_body": result.feature_body,
            "confidence": result.critique.confidence,
            "hitl_required": result.hitl_required,
            "model_used": result.model_used,
            "provider": result.provider,
            "refinement_rounds": result.refinement_rounds,
            "trace_id": trace_id,
        }
