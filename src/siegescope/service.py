from __future__ import annotations

import inspect
import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field

from siegescope.config import AppConfig
from siegescope.deepseek_agents import DeepSeekAgentRuntime
from siegescope.fetcher import FetchError, OfficialSourceFetcher
from siegescope.llm_runtime import CallBudget
from siegescope.memory import ProjectProfileStore
from siegescope.models import SourceBundle, TraceEvent
from siegescope.orchestration import WorkflowOrchestrator
from siegescope.reporting import render_markdown_report
from siegescope.repository import RunRepository, RunSummary

OWNER_ID = "local-user"


class RuntimeFactory(Protocol):
    def __call__(self, *, config: AppConfig, budget: CallBudget) -> Any: ...


class ScanBusyError(RuntimeError):
    """Raised when another process is already running an expensive scan."""


class ProgressUpdate(BaseModel):
    stage: str = Field(min_length=1, max_length=80)
    message_zh: str = Field(min_length=1, max_length=500)
    round: int = Field(default=0, ge=0, le=10)
    source_total: int | None = Field(default=None, ge=1, le=20)
    source_completed: int | None = Field(default=None, ge=0, le=20)
    current_source_id: str | None = Field(default=None, max_length=100)
    current_source_title: str | None = Field(default=None, max_length=300)
    attempt: int | None = Field(default=None, ge=1, le=10)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    model_calls_used: int | None = Field(default=None, ge=0, le=1_000)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ScanArtifact(BaseModel):
    run_id: str
    run_path: Path
    report_path: Path
    summary: RunSummary


class ScanService:
    """Reusable application service shared by CLI, web, and MCP entrypoints."""

    def __init__(
        self,
        project_root: Path,
        *,
        source_loader: Callable[..., SourceBundle] | None = None,
        config_factory: Callable[[], AppConfig] = AppConfig.from_environment,
        runtime_factory: RuntimeFactory = DeepSeekAgentRuntime,
        owner_id: str = OWNER_ID,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.data_dir = self.project_root / "data"
        self.profile_store_path = self.data_dir / "project_profiles.json"
        self.source_sets_path = self.data_dir / "source_sets.json"
        self.owner_id = owner_id
        self.config_factory = config_factory
        self.runtime_factory = runtime_factory
        self.repository = RunRepository(self.project_root)
        self.source_loader = source_loader or self._load_source_set

    def run(
        self,
        *,
        source_set_id: str,
        profile_id: str,
        max_calls: int | None = None,
        update_limit: int = 5,
        on_progress: Callable[[ProgressUpdate], None] | None = None,
    ) -> ScanArtifact:
        if max_calls is not None and not 3 <= max_calls <= 30:
            raise ValueError("max_calls 必须在 3 到 30 之间")
        if not source_set_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", source_set_id):
            raise ValueError("source_set_id 格式无效")
        if not profile_id or len(profile_id) > 80:
            raise ValueError("profile_id 格式无效")
        if not 1 <= update_limit <= 50:
            raise ValueError("update_limit 必须在 1 到 50 之间")

        runs_dir = self.project_root / "runs"
        reports_dir = self.project_root / "reports"
        runs_dir.mkdir(parents=True, exist_ok=True)
        reports_dir.mkdir(parents=True, exist_ok=True)

        with _exclusive_scan_lock(runs_dir / f".scan.{source_set_id}.lock"):
            self._progress(on_progress, "preparing", "读取长期画像与官方来源")
            config = self.config_factory()
            store = ProjectProfileStore(self.profile_store_path, owner_id=self.owner_id)
            profile = store.get_active(profile_id)
            source_bundle = self._invoke_source_loader(source_set_id, update_limit)
            source_bundle = source_bundle.model_copy(
                update={"update_limit": update_limit}
            )
            source_metadata = self._source_set_metadata(source_set_id)
            budget = CallBudget(max_calls=max_calls)
            runtime = self.runtime_factory(config=config, budget=budget)
            failure_timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            failure_trace_path = (
                runs_dir
                / "failures"
                / f"{source_set_id}_{failure_timestamp}.jsonl"
            )

            def record_failure(event: dict[str, Any]) -> None:
                failure_trace_path.parent.mkdir(parents=True, exist_ok=True)
                serialized = json.dumps(
                    {
                        "recorded_at": datetime.now(UTC).isoformat(),
                        "stage": "extractor",
                        **event,
                    },
                    ensure_ascii=False,
                )
                secret = config.api_key.get_secret_value()
                if secret:
                    serialized = serialized.replace(secret, "[REDACTED]")
                with failure_trace_path.open("a", encoding="utf-8") as handle:
                    handle.write(f"{serialized}\n")

            def extraction_progress(event: dict[str, Any]) -> None:
                completed = int(event.get("source_completed", 0))
                total = int(event.get("source_total", 1))
                title = str(event.get("current_source_title", "当前版本"))
                attempt = event.get("attempt")
                maximum = event.get("max_attempts")
                used = int(event.get("model_calls_used", budget.used_calls))
                if attempt is None:
                    message = (
                        f"Extractor · 已完成 {completed}/{total} · "
                        f"模型调用 {used}"
                    )
                else:
                    message = (
                        f"Extractor · {min(completed + 1, total)}/{total} "
                        f"正在抽取 {title}（第 {attempt}/{maximum} 次）"
                    )
                self._progress(
                    on_progress,
                    "extractor",
                    message,
                    source_total=total,
                    source_completed=completed,
                    current_source_id=str(event.get("current_source_id", "")),
                    current_source_title=title,
                    attempt=attempt,
                    max_attempts=maximum,
                    model_calls_used=used,
                )

            set_progress_callback = getattr(
                runtime.extractor,
                "set_progress_callback",
                None,
            )
            if callable(set_progress_callback):
                set_progress_callback(extraction_progress)
            set_failure_recorder = getattr(
                runtime.extractor,
                "set_failure_recorder",
                None,
            )
            if callable(set_failure_recorder):
                set_failure_recorder(record_failure)
            workflow = WorkflowOrchestrator(
                runtime.extractor,
                runtime.analyst,
                runtime.reviewer,
                max_revision_rounds=config.max_revision_rounds,
            )
            self._progress(
                on_progress,
                "extractor",
                f"Extractor 正在抽取最近 {update_limit} 次更新",
            )

            def handle_trace(event: TraceEvent) -> None:
                self._progress(
                    on_progress,
                    event.stage,
                    event.summary_zh,
                    round_number=event.round,
                    model_calls_used=budget.used_calls,
                )

            def handle_stage_start(
                stage: str,
                round_number: int,
                message: str,
            ) -> None:
                self._progress(
                    on_progress,
                    stage,
                    message,
                    round_number=round_number,
                    model_calls_used=budget.used_calls,
                )

            result = workflow.run(
                source_bundle,
                profile,
                sensitive_values=[config.api_key.get_secret_value()],
                on_trace=handle_trace,
                on_stage_start=handle_stage_start,
            )
            timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            run_id = f"{source_bundle.case_id}_{timestamp}"
            report_path = reports_dir / f"{run_id}.md"
            run_path = runs_dir / f"{run_id}.json"
            report_path.write_text(
                render_markdown_report(result, source_bundle, profile),
                encoding="utf-8",
            )
            run_payload = {
                "generated_at": datetime.now(UTC).isoformat(),
                "model": config.model,
                "model_calls": budget.used_calls,
                "failure_trace": (
                    str(failure_trace_path.relative_to(self.project_root))
                    if failure_trace_path.exists()
                    else None
                ),
                "source_set_id": source_set_id,
                "update_limit": update_limit,
                "game_id": source_metadata.get("game_id"),
                "source_metadata": [
                    {
                        "source_id": document.source_id,
                        "role": document.role,
                        "title": document.title,
                        "url": str(document.url),
                        "retrieved_at": document.retrieved_at.isoformat(),
                    }
                    for document in source_bundle.documents
                ],
                "project_profile": profile.model_dump(mode="json"),
                "workflow": result.model_dump(mode="json"),
            }
            run_path.write_text(
                json.dumps(run_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            summary = self.repository.get_summary(run_id)
            self._progress(
                on_progress,
                "completed",
                "报告与执行轨迹已写入本地",
                model_calls_used=budget.used_calls,
            )
            return ScanArtifact(
                run_id=run_id,
                run_path=run_path,
                report_path=report_path,
                summary=summary,
            )

    def _source_set_metadata(self, source_set_id: str) -> dict[str, Any]:
        if not self.source_sets_path.is_file():
            return {}
        source_sets = _load_json(self.source_sets_path).get("source_sets", {})
        value = source_sets.get(source_set_id, {})
        return value if isinstance(value, dict) else {}

    def _invoke_source_loader(
        self,
        source_set_id: str,
        update_limit: int,
    ) -> SourceBundle:
        try:
            parameters = inspect.signature(self.source_loader).parameters.values()
        except (TypeError, ValueError):
            parameters = ()
        supports_limit = any(
            parameter.name == "update_limit"
            or parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in parameters
        )
        if supports_limit:
            return self.source_loader(source_set_id, update_limit=update_limit)
        return self.source_loader(source_set_id)

    def _load_source_set(
        self,
        source_set_id: str,
        *,
        update_limit: int = 5,
    ) -> SourceBundle:
        payload = _load_json(self.source_sets_path)
        source_set = payload.get("source_sets", {}).get(source_set_id)
        if not isinstance(source_set, dict):
            raise FetchError(f"未找到来源组：{source_set_id}")
        sources = source_set.get("sources", [])
        is_aggregated_feed = (
            len(sources) == 1
            and "api.steampowered.com" in str(sources[0].get("url", ""))
        )
        if not is_aggregated_feed and update_limit > len(sources):
            raise FetchError(
                f"该竞品的官方来源目录目前只发现 {len(sources)} 次更新，"
                f"不足请求的 {update_limit} 次"
            )
        documents = []
        fetcher = OfficialSourceFetcher()
        for source in sources[:update_limit]:
            fetch_kwargs = {
                "source_id": source["source_id"],
                "role": source["role"],
                "url": source["url"],
            }
            if is_aggregated_feed:
                fetch_kwargs["update_limit"] = update_limit
            documents.append(fetcher.fetch(**fetch_kwargs))
        return SourceBundle(
            case_id=source_set["case_id"],
            documents=documents,
            quality_gate=source_set.get("quality_gate"),
        )

    @staticmethod
    def _progress(
        callback: Callable[[ProgressUpdate], None] | None,
        stage: str,
        message_zh: str,
        *,
        round_number: int = 0,
        source_total: int | None = None,
        source_completed: int | None = None,
        current_source_id: str | None = None,
        current_source_title: str | None = None,
        attempt: int | None = None,
        max_attempts: int | None = None,
        model_calls_used: int | None = None,
    ) -> None:
        if callback is not None:
            callback(
                ProgressUpdate(
                    stage=stage,
                    message_zh=message_zh,
                    round=round_number,
                    source_total=source_total,
                    source_completed=source_completed,
                    current_source_id=current_source_id,
                    current_source_title=current_source_title,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    model_calls_used=model_calls_used,
                )
            )


@contextmanager
def _exclusive_scan_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise ScanBusyError("已有一个竞品扫描正在运行") from exc

    try:
        yield
    finally:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} 顶层必须是 JSON 对象")
    return payload
