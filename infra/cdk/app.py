#!/usr/bin/env python3
"""CDK app entrypoint — synthesizes the Gherkin pipeline stack."""

from __future__ import annotations

import os

import aws_cdk as cdk

from gherkin_pipeline.stack import GherkinPipelineStack


app = cdk.App()

GherkinPipelineStack(
    app,
    "GherkinPipelineStack",
    llm_provider=os.environ.get("GHERKIN_LLM_PROVIDER", "anthropic"),
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
    ),
    description="Gherkin-from-PRD pipeline (Phase 3) — Step Functions + Lambda + S3 + DynamoDB",
)

app.synth()
