from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


_VALID_PROVIDERS = {"anthropic", "bedrock"}


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    anthropic_api_key: str | None
    aws_region: str | None
    model_primary: str
    model_escalation: str
    model_critic: str

    critic_confidence_threshold: float
    max_refinement_rounds: int
    opus_escalation_cap_pct: int

    prd_input_dir: Path
    feature_output_dir: Path
    bdd_rules_path: Path
    golden_set_dir: Path


def load_settings() -> Settings:
    provider = os.environ.get("LLM_PROVIDER", "anthropic").strip().lower()
    if provider not in _VALID_PROVIDERS:
        raise RuntimeError(
            f"LLM_PROVIDER={provider!r} not recognized — must be one of {sorted(_VALID_PROVIDERS)}"
        )

    key = os.environ.get("ANTHROPIC_API_KEY")
    if provider == "anthropic" and not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY not set — copy .env.example to .env and fill it in "
            "(or set LLM_PROVIDER=bedrock to use AWS Bedrock instead)"
        )

    return Settings(
        llm_provider=provider,
        anthropic_api_key=key,
        aws_region=os.environ.get("AWS_REGION") or None,
        model_primary=os.environ.get("GHERKIN_MODEL_PRIMARY", "claude-sonnet-4-6"),
        model_escalation=os.environ.get("GHERKIN_MODEL_ESCALATION", "claude-opus-4-7"),
        model_critic=os.environ.get("GHERKIN_MODEL_CRITIC", "claude-haiku-4-5-20251001"),
        critic_confidence_threshold=float(os.environ.get("CRITIC_CONFIDENCE_THRESHOLD", "0.7")),
        max_refinement_rounds=int(os.environ.get("MAX_REFINEMENT_ROUNDS", "2")),
        opus_escalation_cap_pct=int(os.environ.get("OPUS_ESCALATION_CAP_PCT", "20")),
        prd_input_dir=Path(os.environ.get("PRD_INPUT_DIR", "./examples/prds")),
        feature_output_dir=Path(os.environ.get("FEATURE_OUTPUT_DIR", "./out/features")),
        bdd_rules_path=Path(os.environ.get("BDD_RULES_PATH", "./examples/bdd_rules.md")),
        golden_set_dir=Path(os.environ.get("GOLDEN_SET_DIR", "./examples/golden_set")),
    )
