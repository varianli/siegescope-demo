from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

Scalar = str | int | float | bool | None
SourceRole = Literal["patch_fact", "official_intent"]
Confidence = Literal["high", "medium", "low"]


class StrictModel(BaseModel):
    """Base model that rejects unexpected LLM fields."""

    model_config = ConfigDict(extra="forbid")


class SourceDocument(StrictModel):
    source_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_-]+$")
    role: SourceRole
    url: HttpUrl
    title: str = Field(min_length=1, max_length=300)
    retrieved_at: datetime
    content: str = Field(min_length=1, max_length=180_000)

    @field_validator("url")
    @classmethod
    def require_https(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https":
            raise ValueError("source URL must use HTTPS")
        return value


class QualityGate(StrictModel):
    """Optional regression criteria for a manually reviewed historical sample."""

    min_fact_count: int = Field(ge=1, le=120)
    required_terms: list[str] = Field(default_factory=list, max_length=40)


class SourceBundle(StrictModel):
    case_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    documents: list[SourceDocument] = Field(min_length=1, max_length=50)
    quality_gate: QualityGate | None = None
    update_limit: int | None = Field(default=None, ge=1, le=50)

    @model_validator(mode="after")
    def require_unique_source_ids(self) -> SourceBundle:
        source_ids = [document.source_id for document in self.documents]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("source IDs must be unique")
        return self


class Evidence(StrictModel):
    source_id: str = Field(min_length=1, max_length=80)
    locator: str = Field(min_length=1, max_length=300)
    excerpt: str | None = None


class Fact(StrictModel):
    id: str = Field(pattern=r"^F-\d{3,}$")
    update_key: str | None = Field(default=None, min_length=1, max_length=300)
    category: str = Field(min_length=1, max_length=80)
    entity: str = Field(min_length=1, max_length=160)
    field: str = Field(min_length=1, max_length=120)
    before: Scalar = None
    after: Scalar = None
    evidence: list[Evidence] = Field(min_length=1, max_length=8)
    display_group: Literal["main", "appendix"] = "main"

    @model_validator(mode="after")
    def require_change_value(self) -> Fact:
        if isinstance(self.before, str):
            normalized = self.before.strip().lower()
            unknown_values = {
                "unknown",
                "unspecified",
                "not stated",
                "not disclosed",
                "n/a",
                "none",
                "未知",
                "未说明",
                "未披露",
            }
            if normalized in unknown_values or normalized.startswith("previous "):
                self.before = None
            elif normalized.startswith(("not ", "no ")):
                excerpts = [
                    evidence.excerpt.lower() for evidence in self.evidence if evidence.excerpt
                ]
                if excerpts and not any(normalized in excerpt for excerpt in excerpts):
                    self.before = None
        if self.before is None and self.after is None:
            raise ValueError("a fact needs a before or after value")
        return self


class OfficialIntent(StrictModel):
    id: str = Field(pattern=r"^I-\d{3,}$")
    summary_zh: str = Field(min_length=1, max_length=800)
    fact_ids: list[str] = Field(min_length=1, max_length=30)
    evidence: list[Evidence] = Field(min_length=1, max_length=8)


class ExtractionResult(StrictModel):
    summary_zh: str = Field(min_length=1, max_length=1_500)
    facts: list[Fact] = Field(min_length=1)
    official_intents: list[OfficialIntent] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_identifiers(self) -> ExtractionResult:
        fact_ids = [fact.id for fact in self.facts]
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("fact IDs must be unique")
        known_ids = set(fact_ids)
        intent_ids = [intent.id for intent in self.official_intents]
        if len(intent_ids) != len(set(intent_ids)):
            raise ValueError("intent IDs must be unique")
        unknown = {
            fact_id
            for intent in self.official_intents
            for fact_id in intent.fact_ids
            if fact_id not in known_ids
        }
        if unknown:
            raise ValueError(f"intent contains unknown fact IDs: {sorted(unknown)}")
        return self


class AnalysisItem(StrictModel):
    id: str = Field(pattern=r"^[ANH]-\d{3,}$")
    title_zh: str = Field(min_length=1, max_length=160)
    conclusion_zh: str = Field(min_length=1, max_length=1_200)
    fact_ids: list[str] = Field(min_length=1, max_length=30)
    confidence: Confidence
    transferability: Literal["transferable", "conditional", "not_transferable"] = "conditional"
    rationale_zh: str | None = Field(default=None, max_length=1_200)


class TrendSignal(StrictModel):
    dimension: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_]+$")
    label_zh: str = Field(min_length=1, max_length=80)
    direction: Literal["strengthening", "stable", "mixed", "weakening"]
    summary_zh: str = Field(min_length=1, max_length=1_000)
    fact_ids: list[str] = Field(min_length=1, max_length=30)
    update_count: int = Field(ge=1, le=20)


class AnalysisResult(StrictModel):
    executive_summary_zh: str = Field(min_length=1, max_length=2_000)
    items: list[AnalysisItem] = Field(min_length=1, max_length=50)
    trend_summary_zh: str | None = Field(default=None, max_length=2_000)
    trend_signals: list[TrendSignal] = Field(default_factory=list, max_length=8)
    known_fact_ids: set[str] = Field(exclude=True)

    @model_validator(mode="after")
    def require_known_fact_references(self) -> AnalysisResult:
        unknown = {
            fact_id
            for item in [*self.items, *self.trend_signals]
            for fact_id in item.fact_ids
            if fact_id not in self.known_fact_ids
        }
        if unknown:
            raise ValueError(f"analysis contains unknown fact IDs: {sorted(unknown)}")
        item_ids = [item.id for item in self.items]
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("analysis item IDs must be unique")
        return self


class ReviewStatus(StrEnum):
    PASS = "pass"  # nosec B105
    REVISE = "revise"


class ReviewIssue(StrictModel):
    code: str = Field(min_length=1, max_length=80)
    target: Literal["extractor", "analyst"]
    severity: Literal["blocking", "warning"]
    message_zh: str = Field(min_length=1, max_length=800)
    related_ids: list[str] = Field(min_length=1, max_length=30)


class ReviewResult(StrictModel):
    status: ReviewStatus
    summary_zh: str = Field(min_length=1, max_length=1_500)
    issues: list[ReviewIssue] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def pass_has_no_blockers(self) -> ReviewResult:
        if self.status == ReviewStatus.PASS and any(
            issue.severity == "blocking" for issue in self.issues
        ):
            raise ValueError("passed review cannot contain blocking issues")
        if self.status == ReviewStatus.REVISE and not self.issues:
            raise ValueError("revise review must contain at least one issue")
        return self


class ProjectProfile(StrictModel):
    project_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_-]+$")
    version: str = Field(min_length=1, max_length=30, pattern=r"^[0-9]+(?:\.[0-9]+){1,2}$")
    name: str = Field(min_length=1, max_length=200)
    summary_zh: str = Field(min_length=1, max_length=3_000)
    core_rules: list[str] = Field(min_length=1, max_length=30)
    design_priorities: list[str] = Field(min_length=1, max_length=30)
    constraints: list[str] = Field(min_length=1, max_length=30)


class TraceEvent(StrictModel):
    stage: Literal["extractor", "analyst", "reviewer", "workflow"]
    action: str = Field(min_length=1, max_length=80)
    round: int = Field(ge=0, le=10)
    summary_zh: str = Field(min_length=1, max_length=500)
    recorded_at: datetime


class WorkflowResult(StrictModel):
    case_id: str
    status: Literal["passed", "manual_review"]
    revision_rounds: int = Field(ge=0, le=10)
    extraction: ExtractionResult
    analysis: AnalysisResult
    review: ReviewResult
    trace: list[TraceEvent]
