from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Protocol

from siegescope.models import (
    AnalysisResult,
    ExtractionResult,
    ProjectProfile,
    ReviewIssue,
    ReviewResult,
    ReviewStatus,
    SourceBundle,
    TraceEvent,
    WorkflowResult,
)


class ExtractorAgent(Protocol):
    def run(
        self, source_bundle: SourceBundle, feedback: Sequence[ReviewIssue]
    ) -> ExtractionResult: ...


class AnalystAgent(Protocol):
    def run(
        self,
        result: ExtractionResult,
        project_profile: ProjectProfile,
        feedback: Sequence[ReviewIssue],
        source_bundle: SourceBundle,
    ) -> AnalysisResult: ...


class ReviewerAgent(Protocol):
    def run(
        self,
        source_bundle: SourceBundle,
        result: ExtractionResult,
        analysis_result: AnalysisResult,
    ) -> ReviewResult: ...


class WorkflowOrchestrator:
    """A deterministic manager that bounds the multi-agent review loop."""

    def __init__(
        self,
        extractor: ExtractorAgent,
        analyst: AnalystAgent,
        reviewer: ReviewerAgent,
        *,
        max_revision_rounds: int = 3,
    ) -> None:
        if not 0 <= max_revision_rounds <= 3:
            raise ValueError("max_revision_rounds must be between 0 and 3")
        self.extractor = extractor
        self.analyst = analyst
        self.reviewer = reviewer
        self.max_revision_rounds = max_revision_rounds

    def run(
        self,
        source_bundle: SourceBundle,
        project_profile: ProjectProfile,
        *,
        sensitive_values: Sequence[str] = (),
        on_trace: Callable[[TraceEvent], None] | None = None,
        on_stage_start: Callable[[str, int, str], None] | None = None,
    ) -> WorkflowResult:
        trace: list[TraceEvent] = []
        self._notify_stage_start(
            on_stage_start,
            "extractor",
            0,
            "Extractor 开始逐版本抽取",
        )
        extraction = self.extractor.run(source_bundle, ())
        self._record(
            trace,
            "extractor",
            "initial_extract",
            0,
            "完成事实与官方意图抽取",
            on_trace=on_trace,
        )
        self._notify_stage_start(
            on_stage_start,
            "analyst",
            0,
            "Trend Analyst 开始生成趋势与项目判断",
        )
        analysis = self.analyst.run(
            extraction,
            project_profile,
            (),
            source_bundle,
        )
        self._record(
            trace,
            "analyst",
            "initial_analysis",
            0,
            "完成项目适配分析",
            on_trace=on_trace,
        )
        self._notify_stage_start(
            on_stage_start,
            "reviewer",
            0,
            "Evidence Reviewer 开始独立审核",
        )
        review = self.reviewer.run(source_bundle, extraction, analysis)
        self._record(
            trace,
            "reviewer",
            "review",
            0,
            review.summary_zh,
            sensitive_values,
            on_trace=on_trace,
        )

        revision_rounds = 0
        while review.status == ReviewStatus.REVISE and revision_rounds < self.max_revision_rounds:
            revision_rounds += 1
            extractor_issues = [issue for issue in review.issues if issue.target == "extractor"]
            analyst_issues = [issue for issue in review.issues if issue.target == "analyst"]

            if extractor_issues:
                self._notify_stage_start(
                    on_stage_start,
                    "extractor",
                    revision_rounds,
                    f"Extractor 开始第 {revision_rounds}/3 轮定向返工",
                )
                extraction = self.extractor.run(source_bundle, extractor_issues)
                self._record(
                    trace,
                    "extractor",
                    "revision",
                    revision_rounds,
                    f"根据 {len(extractor_issues)} 条审核意见修订抽取结果",
                    on_trace=on_trace,
                )
                self._notify_stage_start(
                    on_stage_start,
                    "analyst",
                    revision_rounds,
                    f"Trend Analyst 基于修订事实重新分析（{revision_rounds}/3）",
                )
                analysis = self.analyst.run(
                    extraction,
                    project_profile,
                    review.issues,
                    source_bundle,
                )
                self._record(
                    trace,
                    "analyst",
                    "revision_after_extraction",
                    revision_rounds,
                    "基于修订后的事实重新分析",
                    on_trace=on_trace,
                )
            elif analyst_issues:
                self._notify_stage_start(
                    on_stage_start,
                    "analyst",
                    revision_rounds,
                    f"Trend Analyst 开始第 {revision_rounds}/3 轮定向返工",
                )
                analysis = self.analyst.run(
                    extraction,
                    project_profile,
                    analyst_issues,
                    source_bundle,
                )
                self._record(
                    trace,
                    "analyst",
                    "revision",
                    revision_rounds,
                    f"根据 {len(analyst_issues)} 条审核意见修订分析",
                    on_trace=on_trace,
                )

            self._notify_stage_start(
                on_stage_start,
                "reviewer",
                revision_rounds,
                f"Evidence Reviewer 开始第 {revision_rounds}/3 轮复核",
            )
            review = self.reviewer.run(source_bundle, extraction, analysis)
            self._record(
                trace,
                "reviewer",
                "review",
                revision_rounds,
                review.summary_zh,
                sensitive_values,
                on_trace=on_trace,
            )

        status = "passed" if review.status == ReviewStatus.PASS else "manual_review"
        if status == "manual_review":
            self._record(
                trace,
                "workflow",
                "manual_review_required",
                revision_rounds,
                "达到自动修订上限，转人工复核",
                on_trace=on_trace,
            )
        return WorkflowResult(
            case_id=source_bundle.case_id,
            status=status,
            revision_rounds=revision_rounds,
            extraction=extraction,
            analysis=analysis,
            review=review,
            trace=trace,
        )

    @staticmethod
    def _notify_stage_start(
        callback: Callable[[str, int, str], None] | None,
        stage: str,
        round_number: int,
        message: str,
    ) -> None:
        if callback is not None:
            callback(stage, round_number, message)

    @staticmethod
    def _record(
        trace: list[TraceEvent],
        stage: str,
        action: str,
        round_number: int,
        summary: str,
        sensitive_values: Sequence[str] = (),
        *,
        on_trace: Callable[[TraceEvent], None] | None = None,
    ) -> None:
        safe_summary = summary
        for value in sensitive_values:
            if value:
                safe_summary = safe_summary.replace(value, "[REDACTED]")
        event = TraceEvent(
            stage=stage,
            action=action,
            round=round_number,
            summary_zh=safe_summary[:500],
            recorded_at=datetime.now(UTC),
        )
        trace.append(event)
        if on_trace is not None:
            on_trace(event)
