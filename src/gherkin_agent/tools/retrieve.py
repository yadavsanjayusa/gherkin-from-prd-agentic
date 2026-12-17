"""retrieve_bdd_rules + retrieve_similar_tests.

Phase 1 implementations are file-system based. Phase 3 swap: Bedrock Knowledge
Bases backed by OpenSearch Serverless — same tool signatures, different impl.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def bdd_rules_schema() -> dict:
    return {
        "name": "retrieve_bdd_rules",
        "description": "Return the team's BDD / Gherkin style guide as plain text.",
        "input_schema": {"type": "object", "properties": {}},
    }


def similar_tests_schema() -> dict:
    return {
        "name": "retrieve_similar_tests",
        "description": (
            "Find up to N existing .feature files most similar to the given "
            "PRD title + summary. Phase-1 stub returns an empty list."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 3},
            },
            "required": ["query"],
        },
    }


async def run_bdd_rules() -> dict[str, Any]:
    path = Path(os.environ.get("BDD_RULES_PATH", "./examples/bdd_rules.md"))
    if not path.exists():
        return {"rules": "(no BDD rules file configured)"}
    return {"rules": path.read_text(encoding="utf-8")}


async def run_similar_tests(query: str, limit: int = 3) -> dict[str, Any]:
    # Phase 1 stub. Phase 2 wires Bedrock KB.
    return {"matches": [], "note": "stub — wire Bedrock KB in Phase 2"}
