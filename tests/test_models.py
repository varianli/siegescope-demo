from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from siegescope.models import (
    AnalysisItem,
    AnalysisResult,
    Evidence,
    ExtractionResult,
    Fact,
    QualityGate,
    ReviewIssue,
    ReviewResult,
    ReviewStatus,
    SourceDocument,
    TrendSignal,
)


def test_source_document_requires_https_and_supported_role() -> None:
    with pytest.raises(ValidationError):
        SourceDocument(
            source_id="patch",
            role="patch_fact",
            url="http://example.com/update",
            title="Patch",
            retrieved_at=datetime.now(UTC),
            content="content",
        )


def test_historical_quality_gate_requires_positive_fact_count() -> None:
    with pytest.raises(ValidationError):
        QualityGate(min_fact_count=0)


def test_fact_requires_a_before_or_after_value() -> None:
    with pytest.raises(ValidationError):
        Fact(
            id="F-001",
            category="balance",
            entity="Wamai",
            field="cooldown",
            before=None,
            after=None,
            evidence=[Evidence(source_id="patch", locator="WAMAI")],
        )


def test_fact_normalizes_unknown_or_inferred_before_value_to_null() -> None:
    unknown = Fact(
        id="F-001",
        category="mode",
        entity="Operator pool",
        field="exception_list",
        before="unknown",
        after="four operators excluded",
        evidence=[Evidence(source_id="patch", locator="SETTINGS")],
    )
    inferred_inverse = Fact(
        id="F-002",
        category="mode",
        entity="Objective",
        field="reveal_timing",
        before="not revealed at round start",
        after="revealed at round start",
        evidence=[
            Evidence(
                source_id="patch",
                locator="SETTINGS",
                excerpt="Objective site location is revealed at the beginning of the round.",
            )
        ],
    )

    assert unknown.before is None
    assert inferred_inverse.before is None


def test_extraction_rejects_duplicate_fact_ids() -> None:
    fact = Fact(
        id="F-001",
        category="balance",
        entity="Wamai",
        field="cooldown",
        before=40,
        after=20,
        evidence=[Evidence(source_id="patch", locator="WAMAI")],
    )
    with pytest.raises(ValidationError):
        ExtractionResult(summary_zh="测试", facts=[fact, fact])


def test_analysis_item_requires_valid_fact_references() -> None:
    with pytest.raises(ValidationError):
        AnalysisResult(
            executive_summary_zh="摘要",
            items=[
                AnalysisItem(
                    id="A-001",
                    title_zh="结论",
                    conclusion_zh="测试",
                    fact_ids=["F-999"],
                    confidence="high",
                )
            ],
            known_fact_ids={"F-001"},
        )


def test_trend_signal_requires_known_fact_references() -> None:
    with pytest.raises(ValidationError, match="unknown fact IDs"):
        AnalysisResult(
            executive_summary_zh="摘要",
            items=[
                AnalysisItem(
                    id="A-001",
                    title_zh="结论",
                    conclusion_zh="测试",
                    fact_ids=["F-001"],
                    confidence="high",
                )
            ],
            trend_summary_zh="连续加强竞技平衡。",
            trend_signals=[
                TrendSignal(
                    dimension="competitive_balance",
                    label_zh="竞技平衡",
                    direction="strengthening",
                    summary_zh="多次调整竞技规则。",
                    fact_ids=["F-999"],
                    update_count=3,
                )
            ],
            known_fact_ids={"F-001"},
        )


def test_review_issue_requires_target_and_related_ids() -> None:
    with pytest.raises(ValidationError):
        ReviewIssue(
            code="missing_evidence",
            target="extractor",
            severity="blocking",
            message_zh="缺证据",
            related_ids=[],
        )


def test_review_pass_cannot_contain_blocking_issue() -> None:
    with pytest.raises(ValidationError):
        ReviewResult(
            status=ReviewStatus.PASS,
            summary_zh="不应通过",
            issues=[
                ReviewIssue(
                    code="missing_evidence",
                    target="extractor",
                    severity="blocking",
                    message_zh="缺证据",
                    related_ids=["F-001"],
                )
            ],
        )
