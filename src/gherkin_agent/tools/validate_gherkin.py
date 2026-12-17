"""validate_gherkin — deterministic syntax check via gherkin-official parser.

Quality (semantic) judgement lives in the Critic sub-agent — this tool only
catches syntax errors so the agent can self-heal them cheaply.
"""

from __future__ import annotations

from typing import Any


def schema() -> dict:
    return {
        "name": "validate_gherkin",
        "description": (
            "Parse the supplied Gherkin text with the official gherkin parser. "
            "Returns {ok, errors[]}. If errors are returned, fix and retry."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "feature_body": {"type": "string"},
            },
            "required": ["feature_body"],
        },
    }


async def run(feature_body: str) -> dict[str, Any]:
    try:
        from gherkin.parser import Parser
        from gherkin.errors import ParserError
    except ImportError:
        return {
            "ok": True,
            "errors": [],
            "note": "gherkin-official not installed — install dev deps to enable",
        }

    parser = Parser()
    try:
        parser.parse(feature_body)
        return {"ok": True, "errors": []}
    except ParserError as exc:
        return {"ok": False, "errors": [str(exc)]}
    except Exception as exc:  # surface unexpected parser errors as tool errors
        return {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}
