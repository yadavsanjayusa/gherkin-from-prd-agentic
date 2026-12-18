"""Critic sub-agent — cheap quality check on Claude Haiku 4.5.

Uses tool-use forcing for guaranteed structured output: the model MUST call
`record_critique` with the right fields, so we never have to parse free-form
JSON out of a text response. Returns a Critique. The main agent uses
confidence to decide whether to refine (max N rounds) or escalate to HITL.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
from rich.console import Console

from .llm_client import LLMClient
from .models import Critique
from .prompts import CRITIC_SYSTEM_PROMPT


_log = Console(stderr=True)


_CRITIQUE_TOOL = {
    "name": "record_critique",
    "description": (
        "Record your structured critique of the generated Gherkin feature file. "
        "You MUST call this tool exactly once. Do not respond with prose."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "coverage": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Fraction of PRD acceptance criteria represented by scenarios (0-1).",
            },
            "clarity": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Are Given/When/Then steps unambiguous and testable? (0-1)",
            },
            "atomicity": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Does each scenario test exactly one behavior? (0-1)",
            },
            "duplication": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Higher = less duplication across scenarios (0-1).",
            },
            "confidence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Overall confidence the feature is production-ready (0-1).",
            },
            "issues": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Concrete problems, one per item. Empty array if none.",
            },
            "suggestions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Concrete improvements, one per item. Empty array if none.",
            },
        },
        "required": [
            "coverage",
            "clarity",
            "atomicity",
            "duplication",
            "confidence",
            "issues",
            "suggestions",
        ],
    },
}


_NEUTRAL_CRITIQUE = Critique(
    coverage=0.5,
    clarity=0.5,
    atomicity=0.5,
    duplication=0.5,
    confidence=0.5,
    issues=["Critic did not produce a valid tool call — falling back to neutral score"],
    suggestions=[],
)


async def critique_feature(
    *,
    client: LLMClient,
    model: str,
    prd_path: Path,
    feature_body: str,
) -> Critique:
    if not feature_body.strip():
        return Critique(
            coverage=0,
            clarity=0,
            atomicity=0,
            duplication=0,
            confidence=0,
            issues=["No feature file was produced"],
            suggestions=["Re-run with a longer max_tokens or simpler PRD"],
        )

    prd_excerpt = (
        prd_path.read_text(encoding="utf-8")[:8000]
        if prd_path.exists() and prd_path.suffix in {".md", ".txt"}
        else f"(PRD at {prd_path} — non-text format, only feature body reviewed)"
    )

    user_msg = (
        "PRD:\n```\n"
        + prd_excerpt
        + "\n```\n\nGenerated feature file:\n```gherkin\n"
        + feature_body
        + "\n```\n\nCall record_critique with your assessment."
    )

    response = await client.messages.create(
        model=model,
        max_tokens=2048,
        system=CRITIC_SYSTEM_PROMPT,
        tools=[_CRITIQUE_TOOL],
        tool_choice={"type": "tool", "name": "record_critique"},
        messages=[{"role": "user", "content": user_msg}],
    )

    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == "record_critique":
            try:
                return Critique.model_validate(block.input)
            except ValidationError as exc:
                _log.log(f"[critic] tool input failed schema validation: {exc}")
                _log.log(f"[critic] raw input: {block.input!r}")
                return _NEUTRAL_CRITIQUE

    # Tool-use forcing should make this unreachable, but log if it ever happens.
    text_blocks = [
        getattr(b, "text", "") for b in response.content if getattr(b, "type", None) == "text"
    ]
    _log.log(
        f"[critic] model did not emit record_critique tool_use; stop_reason="
        f"{response.stop_reason}"
    )
    if text_blocks:
        snippet = "".join(text_blocks)[:500]
        _log.log(f"[critic] text fallback (first 500 chars): {snippet}", soft_wrap=True)
    return _NEUTRAL_CRITIQUE
