import json
from pathlib import Path
from types import SimpleNamespace

from siegescope.demo_export import export_demo


class FakeSummary:
    run_id = "demo-run"

    def model_dump(self, *, mode: str) -> dict:
        assert mode == "json"
        return {
            "run_id": self.run_id,
            "case_id": "demo-case",
            "source_set_id": "demo-recent",
            "game_id": "demo",
            "status": "passed",
            "facts": 2,
            "trend_available": True,
        }


class FakeRepository:
    def list_summaries(self, *, limit: int):
        assert limit == 50
        return [FakeSummary()]

    def latest_summary(self):
        return FakeSummary()

    def get(self, run_id: str) -> dict:
        assert run_id == "demo-run"
        return {"workflow": {"extraction": {"facts": []}}}

    def get_report(self, run_id: str) -> str:
        assert run_id == "demo-run"
        return "# Shared report"


class FakeCatalog:
    def as_api_payload(self, summaries) -> list[dict]:
        assert len(summaries) == 1
        return [
            {
                "game_id": "demo",
                "name": "Demo Game",
                "latest_run_id": "demo-run",
            }
        ]


class FakeProfileStore:
    def get_active(self, project_id: str):
        assert project_id == "cf-reference"
        return SimpleNamespace(
            model_dump=lambda mode: {
                "project_id": "cf-reference",
                "display_name": "Shared profile",
            }
        )


def test_export_demo_builds_a_self_contained_read_only_pages_bundle(
    tmp_path: Path,
) -> None:
    output_dir = tmp_path / "docs"
    handbook_dir = tmp_path / "handbook"
    handbook_dir.mkdir()
    (handbook_dir / "agent-architecture.md").write_text(
        "# Agent architecture",
        encoding="utf-8",
    )

    export_demo(
        project_root=tmp_path,
        output_dir=output_dir,
        repository=FakeRepository(),
        catalog_store=FakeCatalog(),
        profile_store=FakeProfileStore(),
    )

    index = (output_dir / "index.html").read_text(encoding="utf-8")
    assert "SIEGESCOPE_STATIC_DEMO = true" in index
    assert 'href="./static/app.css' in index
    assert "SHARED DEMO" in index
    run_payload = json.loads(
        (output_dir / "demo-data" / "runs" / "demo-run.json").read_text(
            encoding="utf-8"
        )
    )
    assert run_payload["data"]["run_id"] == "demo-run"
    assert (
        output_dir / "demo-data" / "reports" / "demo-run.md"
    ).read_text(encoding="utf-8") == "# Shared report"
    assert (
        output_dir / "handbook" / "agent-architecture.md"
    ).read_text(encoding="utf-8") == "# Agent architecture"
    exported_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in output_dir.rglob("*")
        if path.is_file() and path.suffix in {".html", ".js", ".json", ".md"}
    )
    assert "DEEPSEEK_API_KEY" not in exported_text
