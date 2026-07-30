from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from siegescope.mcp_server import SiegeScopeToolset
from siegescope.models import ProjectProfile
from siegescope.repository import RunSummary


def summary() -> RunSummary:
    return RunSummary(
        run_id="r6_demo_20260101T000000Z",
        generated_at=datetime(2026, 1, 1, tzinfo=UTC),
        case_id="r6-demo",
        status="passed",
        model="deepseek-v4-flash",
        model_calls=3,
        facts=31,
        main_facts=27,
        official_intents=9,
        analyses=9,
        revisions=0,
        profile_id="cf-reference",
        profile_version="0.1",
        report_available=True,
    )


class FakeRepository:
    def list_summaries(self, limit=10):
        return [summary()][:limit]

    def latest_summary(self):
        return summary()

    def get(self, run_id):
        assert run_id == summary().run_id
        return {
            "workflow": {
                "case_id": "r6-demo",
                "status": "passed",
                "extraction": {"facts": [{"id": "F-001"}], "official_intents": []},
                "analysis": {"items": [{"id": "A-001"}]},
                "review": {"status": "pass", "issues": []},
                "trace": [],
            }
        }

    def get_report(self, run_id):
        assert run_id == summary().run_id
        return "# SiegeScope report"


class FakeProfileStore:
    def get_active(self, project_id):
        return ProjectProfile(
            project_id=project_id,
            version="0.1",
            name="CF虚拟画像",
            summary_zh="参考",
            core_rules=["爆破"],
            design_priorities=["枪法"],
            constraints=["虚拟"],
        )


class FakeService:
    def run(self, **kwargs):
        return SimpleNamespace(summary=summary())


def test_toolset_exposes_read_tools_with_latest_alias(tmp_path: Path) -> None:
    tools = SiegeScopeToolset(
        repository=FakeRepository(),
        scan_service=FakeService(),
        profile_store=FakeProfileStore(),
    )

    runs = tools.list_recent_runs(limit=5)
    update = tools.get_competitor_update()
    report = tools.get_run_report()
    profile = tools.get_project_profile("cf-reference")

    assert runs["runs"][0]["facts"] == 31
    assert update["run_id"] == summary().run_id
    assert update["workflow"]["analysis"]["items"][0]["id"] == "A-001"
    assert report["markdown"].startswith("# SiegeScope")
    assert profile["version"] == "0.1"


def test_scan_tool_reports_explicit_model_budget(tmp_path: Path) -> None:
    tools = SiegeScopeToolset(
        repository=FakeRepository(),
        scan_service=FakeService(),
        profile_store=FakeProfileStore(),
    )

    result = tools.run_competitor_scan(
        source_set_id="rainbow-six-y11s22",
        profile_id="cf-reference",
        max_calls=12,
    )

    assert result["model_call_budget"] == 12
    assert result["status"] == "passed"

