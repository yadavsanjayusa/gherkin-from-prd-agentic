"""write_feature_file — persist the validated draft.

Phase 1: writes to local FEATURE_OUTPUT_DIR.
Phase 4: writes to S3 + opens a PR via the GitHub MCP server.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any


def schema() -> dict:
    return {
        "name": "write_feature_file",
        "description": (
            "Persist the validated Gherkin feature file. Returns the absolute path "
            "where it was written."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "feature_title": {"type": "string"},
                "feature_body": {"type": "string"},
            },
            "required": ["feature_title", "feature_body"],
        },
    }


async def run(feature_title: str, feature_body: str) -> dict[str, Any]:
    out_dir = Path(os.environ.get("FEATURE_OUTPUT_DIR", "./out/features"))
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9-]+", "-", feature_title.lower()).strip("-") or "feature"
    out_path = out_dir / f"{slug}.feature"
    out_path.write_text(feature_body, encoding="utf-8")
    return {"feature_path": str(out_path.resolve()), "bytes": out_path.stat().st_size}
