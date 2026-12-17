"""parse_prd — multimodal PRD ingestion via Claude native PDF/image support.

Supported inputs:
  .md, .txt  -> local heuristic parse (no model call, free + offline)
  .pdf       -> Claude native PDF document block (preserves tables, diagrams, layout)
  .png/.jpg/.jpeg/.webp/.gif -> Claude vision (screenshots, Figma exports)
  .docx      -> python-docx text extraction, then heuristic parse

Phase 3 swap: wrap this module as an MCP server, no caller-side changes.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ..config import load_settings
from ..llm_client import LLMClient, build_async_client
from ..models import ParsedPRD


_EXTRACTION_PROMPT = """\
You are a PRD parser. Read the attached document and return ONLY a JSON object
matching this schema:

{
  "title": "string — the PRD title",
  "summary": "string — 1-3 sentence summary of what is being built",
  "acceptance_criteria": ["string", ...],   // each criterion as one bullet
  "raw_text": "string — full extracted text, preserving headings",
  "has_diagrams": true | false,
  "requires_deep_reasoning": true | false   // true if >50 criteria, ambiguous flows, or cross-system reasoning
}

Rules:
- Do not invent criteria. If the document lacks an acceptance-criteria section,
  derive them ONLY from explicit user-facing requirements; otherwise return [].
- Output ONLY the JSON. No markdown fences, no commentary.
"""


def schema() -> dict:
    return {
        "name": "parse_prd",
        "description": (
            "Parse a PRD file (PDF, Markdown, DOCX, or image) into structured "
            "form. Returns title, summary, acceptance criteria list, and a flag "
            "indicating whether the document requires deep reasoning."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Filesystem path to the PRD"},
            },
            "required": ["path"],
        },
    }


async def run(path: str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"PRD not found at {path}")

    suffix = p.suffix.lower()

    if suffix in {".md", ".txt"}:
        text = p.read_text(encoding="utf-8")
        return _heuristic_parse_text(text).model_dump()

    if suffix == ".pdf":
        return (await _parse_pdf(p)).model_dump()

    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return (await _parse_image(p)).model_dump()

    if suffix == ".docx":
        return _parse_docx(p).model_dump()

    raise ValueError(f"Unsupported PRD format: {suffix}")


# --------------------------------------------------------------------------- #
# Model-backed parsers (PDF + image)
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=1)
def _client() -> LLMClient:
    return build_async_client(load_settings())


def _model() -> str:
    return os.environ.get("GHERKIN_MODEL_PRIMARY", "claude-sonnet-4-6")


async def _parse_pdf(p: Path) -> ParsedPRD:
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    response = await _client().messages.create(
        model=_model(),
        max_tokens=4096,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "document",
                        "source": {
                            "type": "base64",
                            "media_type": "application/pdf",
                            "data": b64,
                        },
                    },
                    {"type": "text", "text": _EXTRACTION_PROMPT},
                ],
            }
        ],
    )
    return _parse_response_to_prd(response, fallback_title=p.stem, has_diagrams=True)


async def _parse_image(p: Path) -> ParsedPRD:
    media_type, _ = mimetypes.guess_type(p.name)
    if media_type is None:
        media_type = "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    response = await _client().messages.create(
        model=_model(),
        max_tokens=4096,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": b64,
                        },
                    },
                    {"type": "text", "text": _EXTRACTION_PROMPT},
                ],
            }
        ],
    )
    return _parse_response_to_prd(response, fallback_title=p.stem, has_diagrams=True)


def _parse_response_to_prd(response: Any, *, fallback_title: str, has_diagrams: bool) -> ParsedPRD:
    raw = "".join(b.text for b in response.content if getattr(b, "type", None) == "text").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        data = json.loads(raw)
        data.setdefault("has_diagrams", has_diagrams)
        return ParsedPRD.model_validate(data)
    except (json.JSONDecodeError, ValidationError):
        return ParsedPRD(
            title=fallback_title,
            summary="(model returned unparseable extraction — see raw_text)",
            acceptance_criteria=[],
            raw_text=raw[:5000],
            has_diagrams=has_diagrams,
            requires_deep_reasoning=True,
        )


# --------------------------------------------------------------------------- #
# Local parsers (no model call)
# --------------------------------------------------------------------------- #


def _parse_docx(p: Path) -> ParsedPRD:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError(
            "python-docx not installed — install project deps to enable .docx parsing"
        ) from exc

    doc = Document(str(p))
    text = "\n".join(para.text for para in doc.paragraphs)
    return _heuristic_parse_text(text)


def _heuristic_parse_text(text: str) -> ParsedPRD:
    """Cheap local heuristic for Markdown / plain-text PRDs."""
    lines = text.splitlines()
    title = next(
        (ln.lstrip("# ").strip() for ln in lines if ln.startswith("# ")),
        "Untitled PRD",
    )

    criteria: list[str] = []
    in_ac = False
    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("#"):
            in_ac = "accept" in stripped.lower()
            continue
        if in_ac and stripped.startswith(("-", "*", "1.", "2.")):
            criteria.append(stripped.lstrip("-*0123456789. ").strip())

    summary_lines: list[str] = []
    for ln in lines:
        if ln.strip() and not ln.startswith("#"):
            summary_lines.append(ln.strip())
        if len(" ".join(summary_lines)) > 400:
            break
    summary = " ".join(summary_lines)[:400]

    requires_deep = len(criteria) > 50 or "cross-system" in text.lower()

    return ParsedPRD(
        title=title,
        summary=summary,
        acceptance_criteria=criteria,
        raw_text=text,
        has_diagrams=False,
        requires_deep_reasoning=requires_deep,
    )
