from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from siegescope.memory import ProjectProfileStore
from siegescope.repository import RunNotFoundError, RunRepository
from siegescope.service import ScanService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OWNER_ID = "local-user"


class SiegeScopeToolset:
    """Framework-neutral tool implementation for tests and MCP registration."""

    def __init__(
        self,
        *,
        repository: Any,
        scan_service: Any,
        profile_store: Any,
    ) -> None:
        self.repository = repository
        self.scan_service = scan_service
        self.profile_store = profile_store

    def list_recent_runs(self, limit: int = 5) -> dict[str, Any]:
        if not 1 <= limit <= 20:
            raise ValueError("limit 必须在 1 到 20 之间")
        summaries = self.repository.list_summaries(limit=limit)
        return {
            "runs": [item.model_dump(mode="json") for item in summaries],
            "count": len(summaries),
        }

    def get_competitor_update(self, run_id: str = "latest") -> dict[str, Any]:
        resolved = self._resolve_run_id(run_id)
        payload = self.repository.get(resolved)
        return {"run_id": resolved, **payload}

    def get_run_report(self, run_id: str = "latest") -> dict[str, Any]:
        resolved = self._resolve_run_id(run_id)
        markdown = self.repository.get_report(resolved)
        max_chars = 60_000
        return {
            "run_id": resolved,
            "markdown": markdown[:max_chars],
            "truncated": len(markdown) > max_chars,
        }

    def get_project_profile(self, project_id: str = "cf-reference") -> dict[str, Any]:
        profile = self.profile_store.get_active(project_id)
        return profile.model_dump(mode="json")

    def run_competitor_scan(
        self,
        source_set_id: str = "rainbow-six-y11s22",
        profile_id: str = "cf-reference",
        max_calls: int | None = None,
        update_limit: int = 5,
    ) -> dict[str, Any]:
        artifact = self.scan_service.run(
            source_set_id=source_set_id,
            profile_id=profile_id,
            max_calls=max_calls,
            update_limit=update_limit,
        )
        summary = artifact.summary.model_dump(mode="json")
        return {
            **summary,
            "model_call_budget": max_calls,
            "requested_update_count": update_limit,
            "message_zh": "扫描完成；已生成结构化轨迹与 Markdown 报告",
        }

    def _resolve_run_id(self, run_id: str) -> str:
        if run_id == "latest":
            latest = self.repository.latest_summary()
            if latest is None:
                raise RunNotFoundError("尚无运行记录，请先执行一次扫描")
            return latest.run_id
        return run_id


_repository = RunRepository(PROJECT_ROOT)
_service = ScanService(PROJECT_ROOT)
_profile_store = ProjectProfileStore(
    PROJECT_ROOT / "data" / "project_profiles.json",
    owner_id=OWNER_ID,
)
_tools = SiegeScopeToolset(
    repository=_repository,
    scan_service=_service,
    profile_store=_profile_store,
)

mcp = FastMCP(
    "SiegeScope",
    instructions=(
        "SiegeScope provides evidence-backed shooter competitor updates. "
        "Use read-only tools first. run_competitor_scan fetches official pages, "
        "invokes DeepSeek at least 3 times, and writes local artifacts; ask the user "
        "before calling it. Facts, official intent, and Agent inference are separate layers."
    ),
    log_level="WARNING",
)


@mcp.tool(
    title="List recent SiegeScope runs",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
)
def list_recent_runs(limit: int = 5) -> dict[str, Any]:
    """List recent local run summaries, newest first."""
    return _tools.list_recent_runs(limit)


@mcp.tool(
    title="Get a structured competitor update",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
)
def get_competitor_update(run_id: str = "latest") -> dict[str, Any]:
    """Return facts, official intent, analysis, review, and trace for one run."""
    return _tools.get_competitor_update(run_id)


@mcp.tool(
    title="Get a Markdown competitor report",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
)
def get_run_report(run_id: str = "latest") -> dict[str, Any]:
    """Return a presentation-ready Markdown report for one run."""
    return _tools.get_run_report(run_id)


@mcp.tool(
    title="Read the active project profile",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    ),
)
def get_project_profile(project_id: str = "cf-reference") -> dict[str, Any]:
    """Read the active version of SiegeScope's durable project profile."""
    return _tools.get_project_profile(project_id)


@mcp.tool(
    title="Run a new competitor scan",
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
)
def run_competitor_scan(
    source_set_id: str = "rainbow-six-y11s22",
    profile_id: str = "cf-reference",
    max_calls: int | None = None,
    update_limit: int = 5,
) -> dict[str, Any]:
    """Run the Agent loop. Total calls are uncapped unless max_calls is provided."""
    return _tools.run_competitor_scan(
        source_set_id,
        profile_id,
        max_calls,
        update_limit,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
