from __future__ import annotations

import argparse
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from siegescope.catalog import CompetitorCatalogStore
from siegescope.memory import ProjectProfileStore
from siegescope.repository import RunRepository

DEFAULT_PROFILE_ID = "cf-reference"


def export_demo(
    project_root: Path,
    output_dir: Path,
    repository: RunRepository | Any | None = None,
    catalog_store: CompetitorCatalogStore | Any | None = None,
    profile_store: ProjectProfileStore | Any | None = None,
) -> None:
    """Export reviewed local artifacts as a secret-free GitHub Pages bundle."""

    root = Path(project_root).resolve()
    destination = Path(output_dir).resolve()
    static_source = Path(__file__).resolve().parent / "static"
    repository = repository or RunRepository(root)
    catalog_store = catalog_store or CompetitorCatalogStore(
        root / "data" / "competitor_catalog.json"
    )
    profile_store = profile_store or ProjectProfileStore(
        root / "data" / "project_profiles.json",
        owner_id="local-user",
    )

    static_destination = destination / "static"
    data_destination = destination / "demo-data"
    runs_destination = data_destination / "runs"
    reports_destination = data_destination / "reports"
    for directory in (
        destination,
        static_destination,
        data_destination,
        runs_destination,
        reports_destination,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    shutil.copytree(static_source, static_destination, dirs_exist_ok=True)
    handbook_source = root / "handbook"
    if handbook_source.is_dir():
        shutil.copytree(
            handbook_source,
            destination / "handbook",
            dirs_exist_ok=True,
        )
    index = (static_source / "index.html").read_text(encoding="utf-8")
    index = index.replace('href="/static/', 'href="./static/')
    index = index.replace('src="/static/', 'src="./static/')
    index = index.replace(
        '<script src="./static/app.js',
        (
            "<script>window.SIEGESCOPE_STATIC_DEMO = true;</script>\n"
            '    <script src="./static/app.js'
        ),
    )
    index = index.replace("LOCAL CORE", "SHARED DEMO")
    index = index.replace(
        "数据、画像与密钥留在本机",
        "只读报告随网页发布，不包含模型密钥",
    )
    (destination / "index.html").write_text(index, encoding="utf-8")
    (destination / ".nojekyll").write_text("", encoding="utf-8")

    summaries = repository.list_summaries(limit=50)
    summary_payloads = [item.model_dump(mode="json") for item in summaries]
    games = catalog_store.as_api_payload(summaries)
    latest = repository.latest_summary()
    latest_payload = latest.model_dump(mode="json") if latest else None
    profile = profile_store.get_active(DEFAULT_PROFILE_ID).model_dump(mode="json")

    _write_json(data_destination / "games.json", {"data": games})
    _write_json(data_destination / "runs.json", {"data": summary_payloads})
    _write_json(data_destination / "profile.json", {"data": profile})
    _write_json(
        data_destination / "status.json",
        {
            "data": {
                "server_time": datetime.now(UTC).isoformat(),
                "refresh_interval_seconds": 300,
                "job": _idle_job(),
                "jobs": {},
                "latest": latest_payload,
            }
        },
    )

    for summary in summaries:
        run_id = summary.run_id
        run_payload = {"run_id": run_id, **repository.get(run_id)}
        _write_json(
            runs_destination / f"{run_id}.json",
            {"data": run_payload},
        )
        if summary.model_dump(mode="json").get("report_available", True):
            try:
                report = repository.get_report(run_id)
            except LookupError:
                continue
            (reports_destination / f"{run_id}.md").write_text(
                report,
                encoding="utf-8",
            )


def _idle_job() -> dict[str, Any]:
    return {
        "status": "idle",
        "stage": "idle",
        "message_zh": "共享 Demo 已加载，可查看已审核结果",
        "source_set_id": None,
        "source_completed": 0,
        "source_total": 0,
        "model_calls_used": 0,
        "run_id": None,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export SiegeScope as a read-only GitHub Pages demo."
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path.cwd(),
        help="SiegeScope project root.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs"),
        help="Output directory for the static demo.",
    )
    args = parser.parse_args()
    output = args.output
    if not output.is_absolute():
        output = args.project_root / output
    export_demo(args.project_root, output)


if __name__ == "__main__":
    main()
