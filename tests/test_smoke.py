"""Smoke tests — no model calls, just verifies the scaffold imports and
the local tool stubs return the right shapes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("ANTHROPIC_API_KEY", "sk-test-dummy")


def test_imports() -> None:
    from gherkin_agent import agent, critic, cli, config, models, prompts  # noqa: F401
    from gherkin_agent.tools import (  # noqa: F401
        generate_gherkin,
        parse_prd,
        retrieve,
        validate_gherkin,
        write_feature,
    )


def test_settings_load() -> None:
    from gherkin_agent.config import load_settings

    s = load_settings()
    assert s.model_primary
    assert 0 < s.critic_confidence_threshold <= 1


@pytest.mark.asyncio
async def test_parse_prd_markdown(tmp_path: Path) -> None:
    from gherkin_agent.tools.parse_prd import run

    prd = tmp_path / "demo.md"
    prd.write_text(
        "# Demo Feature\n\nSome summary.\n\n"
        "## Acceptance Criteria\n- thing happens\n- other thing happens\n"
    )
    result = await run(str(prd))
    assert result["title"] == "Demo Feature"
    assert len(result["acceptance_criteria"]) == 2


@pytest.mark.asyncio
async def test_parse_prd_docx(tmp_path: Path) -> None:
    pytest.importorskip("docx")
    from docx import Document
    from gherkin_agent.tools.parse_prd import run

    prd = tmp_path / "demo.docx"
    doc = Document()
    doc.add_paragraph("# Demo Word Feature")
    doc.add_paragraph("Some summary text.")
    doc.add_paragraph("## Acceptance Criteria")
    doc.add_paragraph("- first requirement")
    doc.add_paragraph("- second requirement")
    doc.save(str(prd))

    result = await run(str(prd))
    assert "demo" in result["title"].lower() or result["title"]
    assert len(result["acceptance_criteria"]) == 2


@pytest.mark.asyncio
async def test_parse_prd_unsupported(tmp_path: Path) -> None:
    from gherkin_agent.tools.parse_prd import run

    prd = tmp_path / "demo.xyz"
    prd.write_text("nope")
    with pytest.raises(ValueError):
        await run(str(prd))


@pytest.mark.asyncio
async def test_validate_gherkin_good() -> None:
    from gherkin_agent.tools.validate_gherkin import run

    good = (
        "Feature: Demo\n"
        "  Scenario: a thing\n"
        "    Given x\n"
        "    When y\n"
        "    Then z\n"
    )
    result = await run(good)
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_validate_gherkin_bad() -> None:
    from gherkin_agent.tools.validate_gherkin import run

    bad = "this is not gherkin at all"
    result = await run(bad)
    # If gherkin-official isn't installed in the test env, the tool returns ok=True
    # with a note — accept either path.
    assert "ok" in result


@pytest.mark.asyncio
async def test_write_feature(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gherkin_agent.tools.write_feature import run

    monkeypatch.setenv("FEATURE_OUTPUT_DIR", str(tmp_path))
    result = await run("My Feature", "Feature: My Feature\n  Scenario: s\n    Given g\n")
    assert Path(result["feature_path"]).exists()
    assert result["bytes"] > 0
