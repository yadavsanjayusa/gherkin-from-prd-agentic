"""GherkinPipelineStack — one-command deploy of the Phase 3 architecture.

Resources created:
  - 4 S3 buckets (inbound PRDs, run manifests, results, DLQ)
  - 1 DynamoDB table (HITL task tokens)
  - 1 Secrets Manager secret (Anthropic API key — created empty)
  - 5 Lambda functions:
      * RunAgentFn        (heavy, bundled with the gherkin_agent package)
      * IntakeValidatorFn (light, boto3 only)
      * HitlNotifierFn    (light, boto3 only)
      * OpenPrFn          (light, boto3 only)
      * DlqHandlerFn      (light, boto3 only)
  - 1 Step Functions state machine (definition loaded from state-machine.asl.json
    with ${...} placeholders substituted at synth time)
  - 2 CloudWatch alarms (DLQ object count, SFn failed executions)
  - CfnOutputs for the names you need to drive the pipeline
"""

from __future__ import annotations

from pathlib import Path

from aws_cdk import (
    ArnFormat,
    BundlingOptions,
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_cloudwatch as cw,
    aws_dynamodb as ddb,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_secretsmanager as sm,
    aws_stepfunctions as sfn,
)
from constructs import Construct


REPO_ROOT = Path(__file__).resolve().parents[3]
INFRA_DIR = REPO_ROOT / "infra"
LAMBDA_DIR = INFRA_DIR / "lambda"
ASL_PATH = INFRA_DIR / "state-machine.asl.json"


class GherkinPipelineStack(Stack):
    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        llm_provider: str = "anthropic",
        **kwargs,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # ----- Storage -----------------------------------------------------

        inbound = s3.Bucket(
            self,
            "InboundBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
        )
        manifests = s3.Bucket(
            self,
            "ManifestsBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
            lifecycle_rules=[
                s3.LifecycleRule(expiration=Duration.days(90), id="expire-old-manifests")
            ],
        )
        results = s3.Bucket(
            self,
            "ResultsBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
        )
        dlq = s3.Bucket(
            self,
            "DlqBucket",
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # ----- HITL token table --------------------------------------------

        hitl_table = ddb.Table(
            self,
            "HitlTokens",
            partition_key=ddb.Attribute(name="prd_key", type=ddb.AttributeType.STRING),
            billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,
        )

        # ----- Anthropic key (created empty; populated out-of-band) --------

        api_key_secret = sm.Secret(
            self,
            "AnthropicApiKey",
            description="Anthropic API key for the Gherkin pipeline",
        )

        # ----- Lambdas -----------------------------------------------------

        common_runtime = lambda_.Runtime.PYTHON_3_12

        # RunAgent: heavy bundling. The asset is the repo root so we can pip
        # install the local package; bundling produces a /asset-output dir
        # with the package + deps + the handler.
        run_agent_fn = lambda_.Function(
            self,
            "RunAgentFn",
            runtime=common_runtime,
            handler="run_agent_handler.lambda_handler",
            code=lambda_.Code.from_asset(
                str(REPO_ROOT),
                exclude=[
                    ".venv",
                    "venv",
                    "**/.venv",
                    "*.zip",
                    ".git",
                    "out",
                    "build",
                    "dist",
                    "**/__pycache__",
                    "**/*.pyc",
                    ".env",
                    ".pytest_cache",
                    ".ruff_cache",
                    ".mypy_cache",
                    "tests",
                    "infra/cdk/cdk.out",
                ],
                bundling=BundlingOptions(
                    image=common_runtime.bundling_image,
                    command=[
                        "bash",
                        "-c",
                        " && ".join(
                            [
                                "pip install --no-cache-dir . -t /asset-output",
                                "cp infra/lambda/run_agent_handler.py /asset-output/",
                                "mkdir -p /asset-output/examples",
                                "cp examples/bdd_rules.md /asset-output/examples/",
                            ]
                        ),
                    ],
                ),
            ),
            timeout=Duration.minutes(15),
            memory_size=2048,
            environment={
                "FEATURE_OUTPUT_BUCKET": results.bucket_name,
                "BDD_RULES_PATH": "/var/task/examples/bdd_rules.md",
                "LLM_PROVIDER": llm_provider,
                "GHERKIN_MODEL_PRIMARY": "claude-sonnet-4-6",
                "GHERKIN_MODEL_ESCALATION": "claude-opus-4-7",
                "GHERKIN_MODEL_CRITIC": "claude-haiku-4-5-20251001",
                "CRITIC_CONFIDENCE_THRESHOLD": "0.7",
                "MAX_REFINEMENT_ROUNDS": "2",
                "ANTHROPIC_API_KEY_SECRET_ARN": api_key_secret.secret_arn,
            },
            tracing=lambda_.Tracing.ACTIVE,
        )
        inbound.grant_read(run_agent_fn)
        results.grant_read_write(run_agent_fn)
        api_key_secret.grant_read(run_agent_fn)
        # Bedrock invoke — scoped to Anthropic foundation models + inference
        # profiles in this region/account. Only InvokeModel is granted: no
        # call site in this codebase streams (stream=True), so
        # InvokeModelWithResponseStream is intentionally omitted.
        run_agent_fn.add_to_role_policy(
            iam.PolicyStatement(
                sid="BedrockInvokeAnthropicModels",
                actions=["bedrock:InvokeModel"],
                resources=[
                    f"arn:aws:bedrock:{self.region}::foundation-model/anthropic.*",
                    f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/*anthropic*",
                ],
            )
        )

        # Small handlers — share a single asset (each picks its handler module).
        small_code = lambda_.Code.from_asset(str(LAMBDA_DIR))

        intake_fn = lambda_.Function(
            self,
            "IntakeValidatorFn",
            runtime=common_runtime,
            handler="intake_validator.lambda_handler",
            code=small_code,
            timeout=Duration.seconds(60),
            memory_size=256,
            environment={"MANIFESTS_BUCKET": manifests.bucket_name},
        )
        inbound.grant_read(intake_fn)
        manifests.grant_read_write(intake_fn)

        hitl_fn = lambda_.Function(
            self,
            "HitlNotifierFn",
            runtime=common_runtime,
            handler="hitl_notifier_handler.lambda_handler",
            code=small_code,
            timeout=Duration.seconds(60),
            memory_size=256,
            environment={"HITL_TOKEN_TABLE": hitl_table.table_name},
        )
        hitl_table.grant_read_write_data(hitl_fn)

        open_pr_fn = lambda_.Function(
            self,
            "OpenPrFn",
            runtime=common_runtime,
            handler="open_pr_handler.lambda_handler",
            code=small_code,
            timeout=Duration.seconds(120),
            memory_size=256,
            environment={"FEATURE_OUTPUT_BUCKET": results.bucket_name},
        )
        results.grant_read_write(open_pr_fn)

        dlq_fn = lambda_.Function(
            self,
            "DlqHandlerFn",
            runtime=common_runtime,
            handler="dlq_handler.lambda_handler",
            code=small_code,
            timeout=Duration.seconds(60),
            memory_size=256,
            environment={"DLQ_BUCKET": dlq.bucket_name},
        )
        dlq.grant_read_write(dlq_fn)

        # ----- Step Functions state machine --------------------------------

        asl_definition = ASL_PATH.read_text(encoding="utf-8")

        sfn_log_group = logs.LogGroup(
            self,
            "GherkinPipelineLogs",
            retention=logs.RetentionDays.ONE_MONTH,
            removal_policy=RemovalPolicy.DESTROY,
        )

        state_machine = sfn.StateMachine(
            self,
            "GherkinPipeline",
            definition_body=sfn.DefinitionBody.from_string(asl_definition),
            definition_substitutions={
                "IntakeValidatorArn": intake_fn.function_arn,
                "RunAgentArn": run_agent_fn.function_arn,
                "HitlNotifierArn": hitl_fn.function_arn,
                "OpenPrArn": open_pr_fn.function_arn,
                "DlqHandlerArn": dlq_fn.function_arn,
                "ResultsBucket": results.bucket_name,
            },
            timeout=Duration.hours(4),
            tracing_enabled=True,
            logs=sfn.LogOptions(
                destination=sfn_log_group,
                level=sfn.LogLevel.ALL,
                include_execution_data=True,
            ),
        )

        # State machine needs to invoke each Lambda
        for fn in (intake_fn, run_agent_fn, hitl_fn, open_pr_fn, dlq_fn):
            fn.grant_invoke(state_machine)

        # Distributed Map's ItemReader and ResultWriter need S3 access
        manifests.grant_read(state_machine)
        results.grant_read_write(state_machine)
        # Distributed Map also needs StartExecution permission on itself
        state_machine.add_to_role_policy(
            iam.PolicyStatement(
                actions=[
                    "states:StartExecution",
                    "states:DescribeExecution",
                    "states:StopExecution",
                    "states:RedriveExecution",
                ],
                resources=[
                    self.format_arn(
                        service="states",
                        resource="stateMachine",
                        resource_name="*",
                        arn_format=ArnFormat.COLON_RESOURCE_NAME,
                    ),
                    self.format_arn(
                        service="states",
                        resource="execution",
                        resource_name="*",
                        arn_format=ArnFormat.COLON_RESOURCE_NAME,
                    ),
                ],
            )
        )

        # ----- Alarms ------------------------------------------------------

        cw.Alarm(
            self,
            "SfnFailedExecutionsAlarm",
            metric=state_machine.metric_failed(period=Duration.minutes(5)),
            threshold=1,
            evaluation_periods=1,
            alarm_description="Step Functions pipeline had a failed execution",
            treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
        )

        cw.Alarm(
            self,
            "DlqObjectsAlarm",
            metric=cw.Metric(
                namespace="AWS/S3",
                metric_name="NumberOfObjects",
                dimensions_map={
                    "BucketName": dlq.bucket_name,
                    "StorageType": "AllStorageTypes",
                },
                statistic="Maximum",
                period=Duration.hours(1),
            ),
            threshold=1,
            evaluation_periods=1,
            alarm_description="One or more PRDs landed in the DLQ",
            treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
        )

        # ----- Outputs -----------------------------------------------------

        CfnOutput(self, "InboundBucketName", value=inbound.bucket_name)
        CfnOutput(self, "ManifestsBucketName", value=manifests.bucket_name)
        CfnOutput(self, "ResultsBucketName", value=results.bucket_name)
        CfnOutput(self, "DlqBucketName", value=dlq.bucket_name)
        CfnOutput(self, "StateMachineArn", value=state_machine.state_machine_arn)
        CfnOutput(self, "AnthropicSecretArn", value=api_key_secret.secret_arn)
        CfnOutput(self, "HitlTableName", value=hitl_table.table_name)
