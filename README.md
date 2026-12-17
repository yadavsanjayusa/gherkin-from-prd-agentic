# Gherkin-from-PRD

An AI pipeline that turns PRD (Product Requirements Document) files into Gherkin `.feature` files using Claude. It runs either as a local CLI or as a serverless AWS pipeline (Step Functions + Lambda) with human-in-the-loop review for low-confidence output.

## Contents

1. [Prerequisites](#prerequisites)
2. [Run locally (CLI)](#run-locally-cli)
3. [Run the tests](#run-the-tests)
4. [Deploy to AWS](#deploy-to-aws)
5. [Run the deployed pipeline](#run-the-deployed-pipeline)
6. [Configuration](#configuration)
7. [Clean up](#clean-up)
8. [Troubleshooting](#troubleshooting)
9. [Architecture](#architecture)
10. [Known gaps](#known-gaps)

## Prerequisites

| Tool | Needed for | Notes |
|---|---|---|
| Python 3.11+ | everything | |
| An Anthropic API key | local runs and the deployed Lambda | or use AWS Bedrock instead (see [Configuration](#configuration)) |
| Node.js 18+ and `npx` | AWS deploy | runs the CDK CLI |
| Docker (running) | AWS deploy | CDK bundles the `RunAgentFn` Lambda dependencies in a container |
| AWS CLI v2, configured | AWS deploy | `aws sts get-caller-identity` must succeed |

## Run locally (CLI)

```bash
git clone https://github.com/yadavsanjayusa/gherkin-from-prd-agentic.git
cd gherkin-from-prd-agentic

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env        # then edit .env and set ANTHROPIC_API_KEY
```

Generate a feature file from the sample PRD:

```bash
gherkin-agent run examples/prds/sample.md --trace
```

Output goes to `out/features/` (git-ignored). The CLI prints the model used, the critic scores and the final confidence. If confidence is below the threshold (default 0.7) it flags that human review is required.

Supported PRD formats for `run`: `.md`, `.txt`, `.pdf`, `.docx` (and images). `eval` picks up `.md`, `.txt` and `.pdf`.

To run over a folder of PRDs, put them in `examples/golden_set/` (or pass `--golden-set <dir>`) and run:

```bash
gherkin-agent eval
```

## Run the tests

```bash
pytest -q
```

The tests do not call the Anthropic API or AWS.

## Deploy to AWS

All commands run from `infra/cdk/`. The stack is `GherkinPipelineStack`, deployed to `us-east-1` unless you set `CDK_DEFAULT_REGION`.

```bash
cd infra/cdk
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt     # CDK dependencies (first time only)

npx cdk bootstrap                              # once per account/region
npx cdk synth                                  # optional: check the template builds
npx cdk deploy --require-approval never
```

`cdk.json` runs the app with `.venv/bin/python`, so you do not need to activate the venv. Docker must be running, because the first deploy builds the Lambda bundle.

Tip: set `JSII_SILENCE_WARNING_UNTESTED_NODE_VERSION=1` to silence the Node version warning from jsii.

### Store your Anthropic API key

The stack creates an empty Secrets Manager secret. Populate it before the first run:

```bash
SECRET_ARN=$(aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='AnthropicSecretArn'].OutputValue" --output text)

aws secretsmanager put-secret-value --secret-id "$SECRET_ARN" --secret-string 'sk-ant-...'
```

## Run the deployed pipeline

Get the stack outputs:

```bash
out() { aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }

INBOUND=$(out InboundBucketName)
RESULTS=$(out ResultsBucketName)
SFN_ARN=$(out StateMachineArn)
```

Upload a PRD and start an execution:

```bash
aws s3 cp examples/prds/sample.md "s3://$INBOUND/drop/demo/sample.md"

aws stepfunctions start-execution \
  --state-machine-arn "$SFN_ARN" \
  --name demo-run-001 \
  --input '{"source_bucket": "'$INBOUND'", "source_prefix": "drop/demo/", "run_id": "run-demo-001"}'
```

Check progress and results (the sample takes about 2 minutes):

```bash
aws stepfunctions describe-execution --execution-arn "<executionArn from above>" \
  --query '{status: status, error: error, cause: cause}'

aws s3 ls "s3://$RESULTS/runs/run-demo-001/" --recursive
```

You should see the `.feature` file, a `report.json` (confidence, critique, models used) and a PR marker.

### Human approval path

If the critic's confidence is below the threshold, the execution pauses at `HumanApproval` and the task token is stored in the DynamoDB `HitlTokens` table (key `prd_key`, output `HitlTableName`). Resume it with:

```bash
aws stepfunctions send-task-success \
  --task-token "<task_token from the DynamoDB item>" \
  --task-output '{"action": "approve"}'      # or "reject"
```

The wait times out after 24 hours.

### Failures

A failed PRD does not stop the batch. A failure record (`prd_key`, `run_id`, error) is written to the DLQ bucket (output `DlqBucketName`).

To debug a failed child execution:

```bash
MAP_RUN=$(aws stepfunctions list-map-runs --execution-arn "<parent-arn>" \
  --query 'mapRuns[0].mapRunArn' --output text)
CHILD=$(aws stepfunctions list-executions --map-run-arn "$MAP_RUN" \
  --query 'executions[0].executionArn' --output text)
aws stepfunctions get-execution-history --execution-arn "$CHILD" --reverse-order --max-items 20
```

## Configuration

Local runs read environment variables (or `.env`, see `.env.example`). In AWS, the same variables are set on `RunAgentFn` by the CDK stack.

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `anthropic` | `anthropic` or `bedrock` |
| `ANTHROPIC_API_KEY` | none | required when provider is `anthropic` (locally) |
| `AWS_REGION` | none | Bedrock region |
| `GHERKIN_MODEL_PRIMARY` | `claude-sonnet-4-6` | generation model |
| `GHERKIN_MODEL_ESCALATION` | `claude-opus-4-7` | used when refinement is needed |
| `GHERKIN_MODEL_CRITIC` | `claude-haiku-4-5-20251001` | scores the output |
| `CRITIC_CONFIDENCE_THRESHOLD` | `0.7` | below this, human review is required |
| `MAX_REFINEMENT_ROUNDS` | `2` | generate, critique, refine loop limit |

To deploy using Bedrock instead of an Anthropic key: `GHERKIN_LLM_PROVIDER=bedrock npx cdk deploy`, and enable model access in the Bedrock console for your region.

## Clean up

```bash
cd infra/cdk
npx cdk destroy
```

The four S3 buckets use `RemovalPolicy.RETAIN`, so `cdk destroy` leaves them (and their contents) in place. Empty and delete them manually if you want a full cleanup, e.g. `aws s3 rb s3://<bucket> --force`. If you redeploy later, you will have to re-populate the API key secret.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `ANTHROPIC_API_KEY not set` | create `.env` from `.env.example`, or export the variable |
| `InvalidClientTokenId` / `ExpiredToken` | refresh your AWS credentials |
| Bundling fails during `cdk deploy` | start Docker |
| `Unzipped size must be smaller than 262144000 bytes` | a heavy dependency was added to `pyproject.toml`; do not add `claude-agent-sdk` (it vendors a ~250 MB binary) |
| Execution fails with `AccessDenied` on `states:StartExecution` | the self-invoke IAM policy must use colon-format ARNs (already handled in the stack) |
| A corrupt PRD runs for 15 minutes | known issue, see below; it ends in the DLQ after the Lambda timeout |

## Architecture

```
                        ┌─────────────────────────────────────────────────────┐
                        │            Step Functions (Distributed Map)          │
                        │                                                     │
 PRDs (S3 inbound) ──▶  │  ValidateIntake ──▶ per-PRD child execution:        │
                        │                      RunAgent (Claude)              │
                        │                        │                            │
                        │                      CheckConfidence                │
                        │                     /              \                │
                        │        confidence ≥ 0.7        confidence < 0.7     │
                        │              │                       │              │
                        │              │                  HumanApproval       │
                        │              │                (waitForTaskToken,    │
                        │              │                 token → DynamoDB)    │
                        │              ▼                       ▼              │
                        │        OpenPullRequest ◀── approve / reject         │
                        │                                                     │
                        │        any failure ──▶ SendToDLQ (S3 DLQ bucket)    │
                        └─────────────────────────────────────────────────────┘
                                          │
                                          ▼
                          Results bucket: .feature + report.json + PR marker
```

**Components (all defined in `infra/cdk/gherkin_pipeline/stack.py`, deployed as `GherkinPipelineStack`):**

| Component | Purpose |
|---|---|
| 4 S3 buckets | inbound PRDs, manifests, results, DLQ |
| `IntakeValidatorFn` | lists the PRD prefix, writes a manifest JSON that the Map's `ItemReader` consumes |
| `RunAgentFn` | the heavy Lambda — bundles the `gherkin_agent` package, calls Claude (generate → critic → refine loop), writes `.feature` + report to S3 |
| `HitlNotifierFn` | parks the Step Functions task token in DynamoDB and notifies a reviewer (stub) |
| `OpenPrFn` | opens a PR with the feature file (stub — writes a marker to S3) |
| `DlqHandlerFn` | writes a failure record to the DLQ bucket |
| DynamoDB `HitlTokens` | task-token store, keyed by `prd_key`, TTL-expired |
| Secrets Manager | Anthropic API key (created empty, populated out-of-band) |
| 2 CloudWatch alarms | failed executions; objects appearing in the DLQ |

**Key design points:**

- **Distributed Map**: each PRD runs as an independent child execution (up to 10 concurrent, 20% failure tolerated), so one bad PRD cannot kill the batch. The manifest and results live in S3, so it scales past the 256 KB state payload limit.
- **`waitForTaskToken`**: the human-approval pause costs no compute. The notifier stores the token in DynamoDB (TTL 25 h) and the execution sleeps until `SendTaskSuccess`.
- **Confidence gating**: the critic model scores each feature file; below `CRITIC_CONFIDENCE_THRESHOLD` the pipeline routes to a human instead of opening a PR.
- **Failures are data**: every state catches errors and routes to `SendToDLQ`, so the child execution ends cleanly with a failure record.

## Known gaps

- Corrupt or unparseable PRDs hang `RunAgentFn` for its full 15-minute timeout instead of failing fast.
- `open_pr_handler` and `hitl_notifier_handler` are stubs (S3 marker and DynamoDB park only); no real GitHub PR or Slack/SES notification yet.
- The DLQ alarm watches S3 `NumberOfObjects`, which AWS reports once a day, so alerts can lag about 24 h.
- Bedrock IAM permissions use `resources: ["*"]`; scope them to model ARNs for production.
