# Gherkin-from-PRD

An AI pipeline that turns PRD (Product Requirements Document) files into executable Gherkin `.feature` files using Claude, running on serverless AWS infrastructure with human-in-the-loop review for low-confidence output.

---

## 1. Architecture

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

**Key design points worth being able to explain:**

- **Distributed Map** (`Mode: DISTRIBUTED`) — each PRD runs as an *independent child execution*, up to 10 concurrent, so one bad PRD can't kill the batch (`ToleratedFailurePercentage: 20`). The manifest lives in S3 (`ItemReader`), results are written back to S3 (`ResultWriter`) — this scales to thousands of items, unlike an inline Map which is limited by the 256 KB state payload.
- **`waitForTaskToken`** — the HITL pause costs nothing while waiting. Step Functions hands the state a task token; the notifier stores it in DynamoDB and returns immediately. The execution sleeps (up to 24 h) until something calls `SendTaskSuccess(token, {"action": "approve"|"reject"})`. No polling, no compute.
- **Confidence gating** — the agent's critic model scores each generated feature file; below `CRITIC_CONFIDENCE_THRESHOLD` (0.7) the pipeline routes to human review instead of auto-PR.
- **Failures are data, not crashes** — every state catches errors into `$.error` and routes to `SendToDLQ`; the child execution still ends "successfully," and the DLQ record (+ CloudWatch alarm) carries the diagnosis.

## 2. Deploy

```bash
cd infra/cdk
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # first time only
npx cdk bootstrap                                                     # first time only per account/region
npx cdk deploy --require-approval never
```

`cdk.json` runs the app with `.venv/bin/python`, so no venv activation is needed.

Populate the Anthropic API key secret (required before any run):

```bash
SECRET_ARN=$(aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='AnthropicSecretArn'].OutputValue" --output text)

aws secretsmanager put-secret-value --secret-id "$SECRET_ARN" --secret-string 'sk-ant-...'
```

## 3. Running the pipeline end to end

### 3.1 Get the deployment outputs

```bash
INBOUND=$(aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='InboundBucketName'].OutputValue" --output text)
RESULTS=$(aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='ResultsBucketName'].OutputValue" --output text)
SFN_ARN=$(aws cloudformation describe-stacks --stack-name GherkinPipelineStack \
  --query "Stacks[0].Outputs[?OutputKey=='StateMachineArn'].OutputValue" --output text)
```

### 3.2 Upload PRDs and start an execution

```bash
aws s3 cp examples/prds/sample.md "s3://$INBOUND/drop/e2e-test/sample.md"

aws stepfunctions start-execution \
  --state-machine-arn "$SFN_ARN" \
  --name my-test-run \
  --input '{
    "source_bucket": "'$INBOUND'",
    "source_prefix": "drop/e2e-test/",
    "run_id": "run-my-test-001"
  }'
```

### 3.3 Watch and inspect

```bash
aws stepfunctions describe-execution --execution-arn "<arn from start-execution>" \
  --query '{status: status, error: error, cause: cause}'

aws s3 ls "s3://$RESULTS/runs/run-my-test-001/" --recursive
```

The sample PRD completes in ~2 minutes and produces `submit-expense-report.feature` (tagged scenarios + scenario outlines), a `report.json` (confidence, critique, models used), and a PR marker.

### 3.4 Testing the HITL path (verified working)

Force low confidence by raising the threshold, run, then approve by hand:

```bash
# 1. Raise threshold so hitl_required becomes true (sample scores ~0.8)
#    (fetch existing env vars, set CRITIC_CONFIDENCE_THRESHOLD=0.95, update-function-configuration)

# 2. Run the pipeline — the child execution pauses at HumanApproval,
#    and the token appears in the HitlTokens table:
aws dynamodb get-item --table-name <HitlTableName output> \
  --key '{"prd_key": {"S": "drop/e2e-test/sample.md"}}'

# 3. Approve (this is what the reviewer's API would do):
aws stepfunctions send-task-success \
  --task-token "<task_token from the item>" \
  --task-output '{"action": "approve"}'

# 4. Execution resumes → OpenPullRequest → SUCCEEDED. Restore the threshold.
```

### 3.5 Testing the DLQ path (verified working)

Upload a corrupt file (e.g. a fake `.docx`) and run — the agent fails, the Catch routes to
`SendToDLQ`, and a failure record with `prd_key`, `run_id`, and the error appears in the DLQ
bucket. The parent execution still SUCCEEDS (the failure was handled, not fatal).

### 3.6 Debugging a failed Distributed Map run

Child executions are separate from the parent — drill in with:

```bash
MAP_RUN=$(aws stepfunctions list-map-runs --execution-arn "<parent-arn>" \
  --query 'mapRuns[0].mapRunArn' --output text)
CHILD=$(aws stepfunctions list-executions --map-run-arn "$MAP_RUN" \
  --query 'executions[0].executionArn' --output text)
aws stepfunctions get-execution-history --execution-arn "$CHILD" --reverse-order --max-items 20
```

## 4. Issues found & fixed while getting this working

Real bugs, in the order they surfaced. Each one is a good interview story — the *why* matters more than the fix.

### 4.1 Lambda bundle exceeded the 250 MB unzipped limit

**Symptom:** `cdk deploy` failed: *"Unzipped size must be smaller than 262144000 bytes"*.
**Cause:** `claude-agent-sdk` was in `pyproject.toml` but unused by any code. It vendors the entire Claude Code CLI binary (~250 MB), and `RunAgentFn` bundles the package with all deps.
**Fix:** removed the unused dependency; the client actually used is the plain `anthropic` SDK.
**Lesson:** Lambda zip deployments cap at 250 MB unzipped — audit transitive weight; a single dependency can be 75× the size of everything else combined. (Alternatives if the dep were real: container-image Lambda, up to 10 GB.)

### 4.2 IAM policy silently didn't match — ARN colon vs. slash format

**Symptom:** first execution failed instantly: the state machine's role *"is not authorized to perform states:StartExecution"* — on **itself**.
**Cause:** a Distributed Map starts child executions, so the role needs `states:StartExecution` on its own state machine. The policy existed, but was built with CDK's `format_arn` default (slash format → `...stateMachine/*`), while Step Functions ARNs are colon-format (`...stateMachine:Name`). The pattern never matched — IAM doesn't warn about that.
**Fix:** `arn_format=ArnFormat.COLON_RESOURCE_NAME`.
**Lesson:** ARN resource separators vary by service (S3 uses `/`, SFN and Lambda use `:`); a policy with a wrong-format resource is valid, deployable, and useless.

### 4.3 `$$.Execution.Input` means something different inside a Distributed Map

**Symptom:** child execution failed: JSONPath `$$.Execution.Input.run_id` not found.
**Cause:** in an *inline* Map, `$$.Execution.Input` is the input to the whole state machine. In a *Distributed* Map, each item is a **separate child execution**, so `$$.Execution.Input` is the child's input — just `{bucket, key}` from the manifest. The `run_id` lived in the parent's input only.
**Fix:** an `ItemSelector` that injects `run_id` into every item, making it part of each child's execution input.
**Lesson:** Distributed Map children are real executions with their own context. Anything from the parent's scope must be passed explicitly.

### 4.4 Error-path state shape mismatch (the DLQ bug)

**Symptom (latent — found by reading, confirmed by reasoning about paths):** `SendToDLQ` read `$.key`, but only the RunAgent-failure path still has `key` in its state. If `HumanApproval` or `OpenPullRequest` failed, the state had already been replaced by RunAgent's `ResultSelector` (which outputs `prd_key`, not `key`) — the DLQ state itself would crash exactly when needed.
**Fix:** RunAgent's Catch routes through a `NormalizeAgentFailure` Pass state mapping `key` → `prd_key`; `SendToDLQ` reads `$.prd_key`, which every path now provides.
**Verified live:** corrupt `.docx` → agent Lambda timed out (`States.Timeout`) → correct DLQ record; child + parent still SUCCEEDED.
**Lesson:** `ResultSelector` without `ResultPath` *replaces* state. Every Catch target must be checked against the state shape of *each* path that can reach it — error paths are code too, and they're the least-tested code.

### 4.5 HITL tokens never expired

**Symptom:** the `HitlTokens` table accumulated dead tokens (found one from a failed run days-old-in-spirit).
**Cause:** the table had TTL *enabled* on a `ttl` attribute — but the notifier never wrote that attribute. TTL on a missing field does nothing, silently.
**Fix:** the notifier stamps `ttl = now + 25 h` — deliberately just past the `HumanApproval` state's 24 h `TimeoutSeconds`, so a token can never expire under a live wait. The future reviewer API should still delete tokens on decision; TTL is the backstop.
**Lesson:** DynamoDB TTL is a two-part contract (table config + attribute on every item); also note TTL deletion is lazy (minutes to ~48 h), so readers must treat expired-but-present items as dead.

## 5. Known remaining gaps

- Corrupt/unparseable PRDs hang `RunAgentFn` for its full 15-min timeout instead of failing fast (error swallowed in the agent loop) — needs early parse validation.
- `open_pr_handler` and `hitl_notifier_handler` are stubs (S3 marker / log line) — no real GitHub PR or Slack/SES notification yet.
- The DLQ alarm watches S3 `NumberOfObjects`, which AWS emits **once per day** — alerting can lag ~24 h. An SQS-based DLQ or S3 event notification would alert in seconds.
- IAM for Bedrock is `resources: ["*"]` — scope to model ARNs for production.

## 6. Interview crib sheet — concepts this project demonstrates

- **Step Functions Distributed Map** vs inline Map: S3-backed item reader/writer, child executions, `MaxConcurrency`, `ToleratedFailurePercentage`, map-run debugging (`list-map-runs` → `list-executions`).
- **Callback pattern** (`waitForTaskToken` + `SendTaskSuccess`) for human-in-the-loop with zero idle compute; token custody in DynamoDB with TTL hygiene.
- **LLM quality gating**: generator + critic models, confidence threshold, bounded refinement rounds, escalation model — and routing low confidence to humans instead of shipping it.
- **Serverless failure design**: retries with backoff/jitter per error class, Catch-to-DLQ so failures are recorded data, alarms on the DLQ.
- **CDK (Python)**: asset bundling in Docker for Lambda deps, `definition_substitutions` to inject ARNs into raw ASL, grants vs hand-rolled `PolicyStatement`s, `RemovalPolicy`, stack outputs as the API between infra and ops.
- **Debugging methodology**: reproduce → read the actual error → find the layer (deps vs IAM vs ASL semantics vs data shape) → smallest fix → verify live → write it down (CLAUDE.md / this README).
