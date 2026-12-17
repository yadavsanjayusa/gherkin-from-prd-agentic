from __future__ import annotations

from pydantic import BaseModel, Field


class ParsedPRD(BaseModel):
    title: str
    summary: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    raw_text: str
    has_diagrams: bool = False
    requires_deep_reasoning: bool = False


class SimilarTest(BaseModel):
    feature_path: str
    snippet: str
    similarity: float


class GherkinDraft(BaseModel):
    feature_title: str
    feature_body: str
    scenarios_count: int


class Critique(BaseModel):
    coverage: float = Field(ge=0, le=1, description="Acceptance criteria covered by scenarios")
    clarity: float = Field(ge=0, le=1)
    atomicity: float = Field(ge=0, le=1, description="One behavior per scenario")
    duplication: float = Field(ge=0, le=1, description="Higher = less duplication")
    confidence: float = Field(ge=0, le=1, description="Overall confidence")
    issues: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)


class AgentResult(BaseModel):
    prd_path: str
    feature_path: str
    feature_body: str
    critique: Critique
    model_used: str
    provider: str
    refinement_rounds: int
    hitl_required: bool
