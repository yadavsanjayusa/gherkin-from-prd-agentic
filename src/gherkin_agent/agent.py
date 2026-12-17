"""Test Generation Agent — Claude tool-use loop with escalation + critic.

Implemented against the Anthropic Messages API directly so it runs anywhere
(local dev, AWS Lambda, ECS, Bedrock AgentCore). The tool-call dispatch table
is the seam where we swap local stubs for MCP servers in Phase 3.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Awaitable

from rich.console import Console

from .config import Settings
from .critic import critique_feature
from .llm_client import LLMClient, build_async_client
from .models import AgentResult
from .prompts import build_system_prompt
from .tools import (
    parse_prd,
    retrieve,
    generate_gherkin,
    validate_gherkin,
    write_feature,
)


console = Console(stderr=True)

ToolFn = Callable[..., Awaitable[Any]]

MAX_TURNS_PER_LOOP = 20


@dataclass
class LoopState:
    """Mutable state captured across one or more tool-use loops.

    Refinement re-enters the loop, so this state survives across rounds.
    """

    messages: list[dict] = field(default_factory=list)
    model: str = ""
    escalated: bool = False
    last_draft_text: str = ""
    last_feature_path: str = ""


def _tool_registry() -> tuple[list[dict], dict[str, ToolFn]]:
    """Return Anthropic tool schemas + a name->callable dispatch map."""
    tools = [
        parse_prd.schema(),
        retrieve.bdd_rules_schema(),
        retrieve.similar_tests_schema(),
        generate_gherkin.schema(),
        validate_gherkin.schema(),
        write_feature.schema(),
    ]
    dispatch: dict[str, ToolFn] = {
        "parse_prd": parse_prd.run,
        "retrieve_bdd_rules": retrieve.run_bdd_rules,
        "retrieve_similar_tests": retrieve.run_similar_tests,
        "generate_gherkin": generate_gherkin.run,
        "validate_gherkin": validate_gherkin.run,
        "write_feature_file": write_feature.run,
    }
    return tools, dispatch


async def _run_tool_loop(
    *,
    client: LLMClient,
    settings: Settings,
    system_blocks: list[dict],
    tools: list[dict],
    dispatch: dict[str, ToolFn],
    state: LoopState,
    trace: bool,
) -> None:
    """Run the tool-use loop until the model emits end_turn or we cap turns.

    Mutates `state`. Re-entrant: refinement calls this again with the same state.
    """

    for turn in range(MAX_TURNS_PER_LOOP):
        response = await client.messages.create(
            model=state.model,
            max_tokens=8192,
            system=system_blocks,
            tools=tools,
            messages=state.messages,
        )

        if trace:
            console.log(f"[turn {turn}] stop_reason={response.stop_reason} model={state.model}")

        state.messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            return

        if response.stop_reason != "tool_use":
            console.log(f"[warn] unexpected stop_reason={response.stop_reason}")
            return

        tool_results: list[dict] = []
        for block in response.content:
            if block.type != "tool_use":
                continue

            fn = dispatch.get(block.name)
            if fn is None:
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": f"Unknown tool: {block.name}",
                        "is_error": True,
                    }
                )
                continue

            try:
                result = await fn(**block.input)
            except Exception as exc:
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": f"Tool error: {exc!r}",
                        "is_error": True,
                    }
                )
                continue

            # Side-effect capture for the final result object
            if block.name == "generate_gherkin":
                state.last_draft_text = result.get("feature_body", state.last_draft_text)
            elif block.name == "write_feature_file":
                state.last_feature_path = result.get("feature_path", state.last_feature_path)
            elif block.name == "parse_prd" and result.get("requires_deep_reasoning"):
                if not state.escalated:
                    if trace:
                        console.log(
                            f"[escalate] swapping {state.model} -> {settings.model_escalation}"
                        )
                    state.model = settings.model_escalation
                    state.escalated = True

            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(result, default=str),
                }
            )

        state.messages.append({"role": "user", "content": tool_results})

    if trace:
        console.log(f"[warn] hit MAX_TURNS_PER_LOOP={MAX_TURNS_PER_LOOP}; loop terminated")


async def run_agent(
    prd_path: Path,
    settings: Settings,
    *,
    trace: bool = False,
) -> AgentResult:
    """Drive the Test Generation Agent for one PRD end-to-end."""

    client = build_async_client(settings)
    tools, dispatch = _tool_registry()
    system_prompt = build_system_prompt(settings.bdd_rules_path)

    # Prompt caching marker — BDD rules + system instructions only need to be
    # tokenized once across many PRDs. Saves ~90% on shared-context tokens.
    system_blocks = [
        {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}},
    ]

    state = LoopState(
        messages=[
            {
                "role": "user",
                "content": f"Generate a Gherkin .feature file for the PRD at: {prd_path}",
            }
        ],
        model=settings.model_primary,
    )

    # Initial generation pass
    await _run_tool_loop(
        client=client,
        settings=settings,
        system_blocks=system_blocks,
        tools=tools,
        dispatch=dispatch,
        state=state,
        trace=trace,
    )

    # Critic + refinement loop
    refinement_rounds = 0
    critique = await critique_feature(
        client=client,
        model=settings.model_critic,
        prd_path=prd_path,
        feature_body=state.last_draft_text,
    )

    while (
        critique.confidence < settings.critic_confidence_threshold
        and refinement_rounds < settings.max_refinement_rounds
        and state.last_draft_text
    ):
        refinement_rounds += 1
        if trace:
            console.log(
                f"[refine] round {refinement_rounds} confidence={critique.confidence:.2f}"
            )

        state.messages.append(
            {
                "role": "user",
                "content": (
                    "The Critic returned the following issues. Revise the feature "
                    "file to address them. Re-call generate_gherkin with the revised "
                    "text, then validate_gherkin, then write_feature_file. Do not "
                    "ask clarifying questions — make your best revision.\n\n"
                    + json.dumps(critique.model_dump(), indent=2)
                ),
            }
        )

        # Re-enter the full tool loop so the agent can re-validate + re-write.
        await _run_tool_loop(
            client=client,
            settings=settings,
            system_blocks=system_blocks,
            tools=tools,
            dispatch=dispatch,
            state=state,
            trace=trace,
        )

        critique = await critique_feature(
            client=client,
            model=settings.model_critic,
            prd_path=prd_path,
            feature_body=state.last_draft_text,
        )

    hitl_required = critique.confidence < settings.critic_confidence_threshold

    return AgentResult(
        prd_path=str(prd_path),
        feature_path=state.last_feature_path,
        feature_body=state.last_draft_text,
        critique=critique,
        model_used=state.model,
        provider=settings.llm_provider,
        refinement_rounds=refinement_rounds,
        hitl_required=hitl_required,
    )
