from collections.abc import Sequence
from datetime import UTC, datetime

from siegescope.models import (
    AnalysisItem,
    AnalysisResult,
    Evidence,
    ExtractionResult,
    Fact,
    ProjectProfile,
    ReviewIssue,
    ReviewResult,
    ReviewStatus,
    SourceBundle,
    SourceDocument,
)
from siegescope.orchestration import WorkflowOrchestrator


def bundle() -> SourceBundle:
    return SourceBundle(
        case_id="r6-test",
        documents=[
            SourceDocument(
                source_id="patch",
                role="patch_fact",
                url="https://www.ubisoft.com/test",
                title="Patch",
                retrieved_at=datetime.now(UTC),
                content="Wamai cooldown changed from 40 to 20.",
            )
        ],
    )


def profile() -> ProjectProfile:
    return ProjectProfile(
        project_id="cf-reference",
        version="0.1",
        name="CF参考画像",
        summary_zh="经典爆破模式",
        core_rules=["回合制爆破"],
        design_priorities=["枪法反馈"],
        constraints=["虚拟画像"],
    )


def extraction() -> ExtractionResult:
    return ExtractionResult(
        summary_zh="Wamai加强",
        facts=[
            Fact(
                id="F-001",
                category="operator_ability",
                entity="Wamai",
                field="cooldown_seconds",
                before=40,
                after=20,
                evidence=[Evidence(source_id="patch", locator="WAMAI")],
            )
        ],
    )


def analysis() -> AnalysisResult:
    return AnalysisResult(
        executive_summary_zh="反应式防守资源更频繁。",
        items=[
            AnalysisItem(
                id="A-001",
                title_zh="资源频率",
                conclusion_zh="设计通过缩短充能周期提高持续存在感。",
                fact_ids=["F-001"],
                confidence="high",
            )
        ],
        known_fact_ids={"F-001"},
    )


class FakeExtractor:
    def __init__(self) -> None:
        self.feedback: list[Sequence[ReviewIssue]] = []

    def run(self, source_bundle: SourceBundle, feedback: Sequence[ReviewIssue]) -> ExtractionResult:
        self.feedback.append(feedback)
        return extraction()


class FakeAnalyst:
    def __init__(self) -> None:
        self.feedback: list[Sequence[ReviewIssue]] = []

    def run(
        self,
        result: ExtractionResult,
        project_profile: ProjectProfile,
        feedback: Sequence[ReviewIssue],
        source_bundle: SourceBundle,
    ) -> AnalysisResult:
        self.feedback.append(feedback)
        assert source_bundle.case_id == "r6-test"
        return analysis()


class FakeReviewer:
    def __init__(self, results: list[ReviewResult]) -> None:
        self.results = iter(results)
        self.calls = 0

    def run(
        self,
        source_bundle: SourceBundle,
        result: ExtractionResult,
        analysis_result: AnalysisResult,
    ) -> ReviewResult:
        self.calls += 1
        return next(self.results)


def failed_review(target: str) -> ReviewResult:
    return ReviewResult(
        status=ReviewStatus.REVISE,
        summary_zh="需要修订",
        issues=[
            ReviewIssue(
                code="review_issue",
                target=target,
                severity="blocking",
                message_zh="请修订",
                related_ids=["F-001" if target == "extractor" else "A-001"],
            )
        ],
    )


def passed_review() -> ReviewResult:
    return ReviewResult(status=ReviewStatus.PASS, summary_zh="通过", issues=[])


def test_workflow_passes_on_first_review() -> None:
    reviewer = FakeReviewer([passed_review()])
    workflow = WorkflowOrchestrator(FakeExtractor(), FakeAnalyst(), reviewer)

    result = workflow.run(bundle(), profile())

    assert result.status == "passed"
    assert result.revision_rounds == 0
    assert reviewer.calls == 1
    assert [event.stage for event in result.trace] == [
        "extractor",
        "analyst",
        "reviewer",
    ]


def test_extractor_issue_repeats_extraction_and_analysis() -> None:
    extractor = FakeExtractor()
    analyst = FakeAnalyst()
    reviewer = FakeReviewer([failed_review("extractor"), passed_review()])
    workflow = WorkflowOrchestrator(extractor, analyst, reviewer, max_revision_rounds=2)

    result = workflow.run(bundle(), profile())

    assert result.status == "passed"
    assert result.revision_rounds == 1
    assert len(extractor.feedback) == 2
    assert len(analyst.feedback) == 2
    assert extractor.feedback[-1][0].target == "extractor"


def test_analyst_issue_only_repeats_analysis() -> None:
    extractor = FakeExtractor()
    analyst = FakeAnalyst()
    reviewer = FakeReviewer([failed_review("analyst"), passed_review()])
    workflow = WorkflowOrchestrator(extractor, analyst, reviewer, max_revision_rounds=2)

    result = workflow.run(bundle(), profile())

    assert result.status == "passed"
    assert len(extractor.feedback) == 1
    assert len(analyst.feedback) == 2
    assert analyst.feedback[-1][0].target == "analyst"


def test_workflow_stops_for_manual_review_after_three_revisions_by_default() -> None:
    reviewer = FakeReviewer(
        [
            failed_review("analyst"),
            failed_review("analyst"),
            failed_review("analyst"),
            failed_review("analyst"),
        ]
    )
    workflow = WorkflowOrchestrator(FakeExtractor(), FakeAnalyst(), reviewer)

    result = workflow.run(bundle(), profile())

    assert result.status == "manual_review"
    assert result.revision_rounds == 3
    assert reviewer.calls == 4
    assert result.review.status == ReviewStatus.REVISE


def test_trace_does_not_leak_secrets() -> None:
    secret = "unit-test-secret"
    workflow = WorkflowOrchestrator(FakeExtractor(), FakeAnalyst(), FakeReviewer([passed_review()]))

    result = workflow.run(bundle(), profile(), sensitive_values=[secret])

    serialized = result.model_dump_json()
    assert secret not in serialized


def test_trace_callback_receives_each_completed_agent_stage() -> None:
    events = []
    workflow = WorkflowOrchestrator(FakeExtractor(), FakeAnalyst(), FakeReviewer([passed_review()]))

    workflow.run(bundle(), profile(), on_trace=events.append)

    assert [event.stage for event in events] == ["extractor", "analyst", "reviewer"]


def test_stage_start_callback_tracks_initial_run_and_targeted_rework() -> None:
    starts: list[tuple[str, int]] = []
    reviewer = FakeReviewer([failed_review("analyst"), passed_review()])
    workflow = WorkflowOrchestrator(
        FakeExtractor(),
        FakeAnalyst(),
        reviewer,
    )

    workflow.run(
        bundle(),
        profile(),
        on_stage_start=lambda stage, round_number, message: starts.append(
            (stage, round_number)
        ),
    )

    assert starts == [
        ("extractor", 0),
        ("analyst", 0),
        ("reviewer", 0),
        ("analyst", 1),
        ("reviewer", 1),
    ]
