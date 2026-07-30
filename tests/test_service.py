from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from pydantic import SecretStr

from siegescope.llm_runtime import CallBudget
from siegescope.memory import ProjectProfileStore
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
from siegescope.service import ProgressUpdate, ScanService


def project_profile() -> ProjectProfile:
    return ProjectProfile(
        project_id="cf-reference",
        version="0.1",
        name="CF虚拟画像",
        summary_zh="参考画像",
        core_rules=["爆破"],
        design_priorities=["枪法"],
        constraints=["虚拟"],
    )


def source_bundle() -> SourceBundle:
    return SourceBundle(
        case_id="r6-test",
        documents=[
            SourceDocument(
                source_id="patch",
                role="patch_fact",
                url="https://www.ubisoft.com/example",
                title="Patch",
                retrieved_at=datetime.now(UTC),
                content="Wamai cooldown changed from 40 to 20.",
            )
        ],
    )


class Extractor:
    def run(
        self,
        source_bundle: SourceBundle,
        feedback: Sequence[ReviewIssue],
    ) -> ExtractionResult:
        return ExtractionResult(
            summary_zh="事实摘要",
            facts=[
                Fact(
                    id="F-001",
                    category="operator",
                    entity="Wamai",
                    field="cooldown",
                    before=40,
                    after=20,
                    evidence=[Evidence(source_id="patch", locator="WAMAI")],
                )
            ],
        )


class Analyst:
    def run(
        self,
        result: ExtractionResult,
        project_profile: ProjectProfile,
        feedback: Sequence[ReviewIssue],
        source_bundle: SourceBundle,
    ) -> AnalysisResult:
        return AnalysisResult(
            executive_summary_zh="分析摘要",
            items=[
                AnalysisItem(
                    id="A-001",
                    title_zh="节奏",
                    conclusion_zh="资源循环加快。",
                    fact_ids=["F-001"],
                    confidence="high",
                )
            ],
            known_fact_ids={"F-001"},
        )


class Reviewer:
    def run(
        self,
        source_bundle: SourceBundle,
        result: ExtractionResult,
        analysis_result: AnalysisResult,
    ) -> ReviewResult:
        return ReviewResult(status=ReviewStatus.PASS, summary_zh="通过", issues=[])


def test_source_loader_receives_requested_update_limit(tmp_path: Path) -> None:
    received: list[int] = []

    def loader(source_set_id: str, *, update_limit: int) -> SourceBundle:
        received.append(update_limit)
        return source_bundle()

    service = ScanService(tmp_path, source_loader=loader)

    result = service._invoke_source_loader("rainbow-six", 2)

    assert result.case_id == "r6-test"
    assert received == [2]


def test_scan_service_reuses_core_and_persists_artifacts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    ProjectProfileStore(data_dir / "project_profiles.json", owner_id="local-user").publish(
        project_profile(),
        actor_id="local-user",
    )
    runtime = SimpleNamespace(extractor=Extractor(), analyst=Analyst(), reviewer=Reviewer())
    updates: list[ProgressUpdate] = []
    budget_seen: list[CallBudget] = []

    def runtime_factory(*, config, budget):
        budget_seen.append(budget)
        return runtime

    service = ScanService(
        tmp_path,
        source_loader=lambda source_set_id: source_bundle(),
        config_factory=lambda: SimpleNamespace(
            api_key=SecretStr("sk-test"),
            model="deepseek-v4-flash",
            max_revision_rounds=2,
        ),
        runtime_factory=runtime_factory,
    )

    artifact = service.run(
        source_set_id="rainbow-six",
        profile_id="cf-reference",
        max_calls=None,
        on_progress=updates.append,
    )

    assert artifact.summary.status == "passed"
    assert artifact.summary.facts == 1
    assert artifact.run_path.exists()
    assert artifact.report_path.exists()
    assert (tmp_path / "runs" / ".scan.rainbow-six.lock").exists()
    assert budget_seen[0].max_calls is None
    assert [update.stage for update in updates] == [
        "preparing",
        "extractor",
        "extractor",
        "extractor",
        "analyst",
        "analyst",
        "reviewer",
        "reviewer",
        "completed",
    ]
    assert "sk-test" not in artifact.run_path.read_text(encoding="utf-8")


def test_scan_service_reports_live_and_final_model_call_counts(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    ProjectProfileStore(data_dir / "project_profiles.json", owner_id="local-user").publish(
        project_profile(),
        actor_id="local-user",
    )

    def runtime_factory(*, config, budget):
        class CountingExtractor(Extractor):
            def run(self, source_bundle, feedback):
                budget.consume()
                return super().run(source_bundle, feedback)

        class CountingAnalyst(Analyst):
            def run(self, result, project_profile, feedback, source_bundle):
                budget.consume()
                return super().run(result, project_profile, feedback, source_bundle)

        class CountingReviewer(Reviewer):
            def run(self, source_bundle, result, analysis_result):
                budget.consume()
                return super().run(source_bundle, result, analysis_result)

        return SimpleNamespace(
            extractor=CountingExtractor(),
            analyst=CountingAnalyst(),
            reviewer=CountingReviewer(),
        )

    updates: list[ProgressUpdate] = []
    service = ScanService(
        tmp_path,
        source_loader=lambda source_set_id: source_bundle(),
        config_factory=lambda: SimpleNamespace(
            api_key=SecretStr("sk-test"),
            model="deepseek-v4-flash",
            max_revision_rounds=3,
        ),
        runtime_factory=runtime_factory,
    )

    service.run(
        source_set_id="rainbow-six",
        profile_id="cf-reference",
        on_progress=updates.append,
    )

    analyst_started = next(
        update
        for update in updates
        if update.stage == "analyst" and "开始" in update.message_zh
    )
    reviewer_started = next(
        update
        for update in updates
        if update.stage == "reviewer" and "开始" in update.message_zh
    )
    assert analyst_started.model_calls_used == 1
    assert reviewer_started.model_calls_used == 2
    assert updates[-1].stage == "completed"
    assert updates[-1].model_calls_used == 3


def test_scan_service_records_extractor_progress_and_sanitized_failures(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    ProjectProfileStore(data_dir / "project_profiles.json", owner_id="local-user").publish(
        project_profile(),
        actor_id="local-user",
    )

    class ObservableExtractor(Extractor):
        def set_progress_callback(self, callback) -> None:
            self.progress_callback = callback

        def set_failure_recorder(self, callback) -> None:
            self.failure_recorder = callback

        def run(self, source_bundle, feedback):
            self.progress_callback(
                {
                    "source_total": 5,
                    "source_completed": 1,
                    "current_source_id": "patch",
                    "current_source_title": "Patch 1",
                    "attempt": 1,
                    "max_attempts": 3,
                    "model_calls_used": 1,
                }
            )
            self.failure_recorder(
                {
                    "source_id": "patch",
                    "source_title": "Patch 1",
                    "attempt": 1,
                    "model_calls_used": 1,
                    "error_summary": "missing comma",
                    "raw_output": "broken sk-test output",
                }
            )
            return super().run(source_bundle, feedback)

    runtime = SimpleNamespace(
        extractor=ObservableExtractor(),
        analyst=Analyst(),
        reviewer=Reviewer(),
    )
    updates: list[ProgressUpdate] = []
    service = ScanService(
        tmp_path,
        source_loader=lambda source_set_id: source_bundle(),
        config_factory=lambda: SimpleNamespace(
            api_key=SecretStr("sk-test"),
            model="deepseek-v4-flash",
            max_revision_rounds=2,
        ),
        runtime_factory=lambda **kwargs: runtime,
    )

    service.run(
        source_set_id="rainbow-six",
        profile_id="cf-reference",
        max_calls=12,
        on_progress=updates.append,
    )

    extraction_update = next(
        update for update in updates if update.current_source_id == "patch"
    )
    assert extraction_update.source_total == 5
    assert extraction_update.model_calls_used == 1
    failure_files = list((tmp_path / "runs" / "failures").glob("*.jsonl"))
    assert len(failure_files) == 1
    failure_text = failure_files[0].read_text(encoding="utf-8")
    assert "missing comma" in failure_text
    assert "[REDACTED]" in failure_text
    assert "sk-test" not in failure_text


def test_scan_service_rejects_invalid_call_budget_before_loading_secrets(tmp_path: Path) -> None:
    calls = 0

    def config_factory():
        nonlocal calls
        calls += 1
        raise AssertionError("must not load config")

    service = ScanService(tmp_path, config_factory=config_factory)

    try:
        service.run(source_set_id="rainbow-six", profile_id="cf-reference", max_calls=2)
    except ValueError as exc:
        assert "3 到 30" in str(exc)
    else:
        raise AssertionError("expected invalid budget error")
    assert calls == 0
