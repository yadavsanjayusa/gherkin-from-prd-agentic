"""generate_gherkin — produce a Gherkin .feature draft from a scenario plan.

The agent does the planning in its own reasoning context, then calls this tool
with the finalized plan. We keep this as a tool (rather than letting the agent
emit the file directly) so we can lint and version the output independently.
"""

from __future__ import annotations

from typing import Any


def schema() -> dict:
    return {
        "name": "generate_gherkin",
        "description": (
            "Materialize a Gherkin .feature file from a planned set of scenarios. "
            "Provide the full feature text including 'Feature:' header and all "
            "Scenario / Scenario Outline blocks."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "feature_title": {"type": "string"},
                "feature_body": {
                    "type": "string",
                    "description": "Full Gherkin text starting with 'Feature: ...'",
                },
            },
            "required": ["feature_title", "feature_body"],
        },
    }


async def run(feature_title: str, feature_body: str) -> dict[str, Any]:
    # Count scenarios for the agent's situational awareness
    scenarios_count = sum(
        1 for ln in feature_body.splitlines() if ln.strip().startswith("Scenario")
    )
    return {
        "feature_title": feature_title,
        "feature_body": feature_body,
        "scenarios_count": scenarios_count,
    }
