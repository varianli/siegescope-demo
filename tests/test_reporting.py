from datetime import UTC, datetime

from siegescope.models import (
    AnalysisItem,
    AnalysisResult,
    Evidence,
    ExtractionResult,
    Fact,
    ProjectProfile,
    ReviewResult,
    ReviewStatus,
    SourceBundle,
    SourceDocument,
    TraceEvent,
    TrendSignal,
    WorkflowResult,
)
from siegescope.reporting import render_markdown_report


def test_report_separates_fact_intent_and_inference_layers() -> None:
    source_bundle = SourceBundle(
        case_id="r6-report",
        documents=[
            SourceDocument(
                source_id="patch",
                role="patch_fact",
                url="https://www.ubisoft.com/en-gb/game/rainbow-six/siege/news-updates/test",
                title="Patch",
                retrieved_at=datetime.now(UTC),
                content="Wamai cooldown changed from 40 to 20.",
            )
        ],
    )
    extraction = ExtractionResult(
        summary_zh="事实摘要",
        facts=[
            Fact(
                id="F-001",
                category="balance",
                entity="Wamai",
                field="cooldown",
                before=40,
                after=20,
                evidence=[Evidence(source_id="patch", locator="WAMAI")],
            )
        ],
    )
    analysis = AnalysisResult(
        executive_summary_zh="分析摘要",
        items=[
            AnalysisItem(
                id="A-001",
                title_zh="设计启示",
                conclusion_zh="提高持续存在感。",
                fact_ids=["F-001"],
                confidence="high",
            )
        ],
        trend_summary_zh="连续版本都在缩短防守资源等待时间。",
        trend_signals=[
            TrendSignal(
                dimension="competitive_balance",
                label_zh="竞技平衡",
                direction="strengthening",
                summary_zh="持续调整反应式防守资源。",
                fact_ids=["F-001"],
                update_count=2,
            )
        ],
        known_fact_ids={"F-001"},
    )
    result = WorkflowResult(
        case_id="r6-report",
        status="passed",
        revision_rounds=0,
        extraction=extraction,
        analysis=analysis,
        review=ReviewResult(status=ReviewStatus.PASS, summary_zh="通过"),
        trace=[
            TraceEvent(
                stage="reviewer",
                action="review",
                round=0,
                summary_zh="通过",
                recorded_at=datetime.now(UTC),
            )
        ],
    )
    profile = ProjectProfile(
        project_id="cf-reference",
        version="0.1",
        name="CF虚拟画像",
        summary_zh="参考画像",
        core_rules=["爆破"],
        design_priorities=["枪法反馈"],
        constraints=["非真实内部资料"],
    )

    report = render_markdown_report(result, source_bundle, profile)

    assert "## 1. 已核验更新事实" in report
    assert "## 2. 官方设计意图" in report
    assert "## 3. Agent 分析与迁移判断" in report
    assert "## 4. 跨版本趋势" in report
    assert "竞技平衡" in report
    assert "[patch · WAMAI]" in report
    assert "AI 辅助生成" in report
