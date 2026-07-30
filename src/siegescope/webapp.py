from __future__ import annotations

import logging
import secrets
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from siegescope.catalog import CompetitorCatalogStore
from siegescope.config import ConfigError
from siegescope.fetcher import FetchError
from siegescope.llm_runtime import (
    CallBudgetExceeded,
    ModelConnectionError,
    ModelOutputError,
)
from siegescope.memory import ProjectProfileStore
from siegescope.repository import (
    InvalidRunIdError,
    RunNotFoundError,
    RunRepository,
)
from siegescope.service import ProgressUpdate, ScanService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = Path(__file__).resolve().parent / "static"
OWNER_ID = "local-user"
LOGGER = logging.getLogger(__name__)


class ScanRequest(BaseModel):
    source_set_id: str = Field(
        default="rainbow-six-y11s22",
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    profile_id: str = Field(
        default="cf-reference",
        min_length=1,
        max_length=80,
        pattern=r"^[a-z0-9_-]+$",
    )
    max_calls: int | None = Field(default=None, ge=3, le=30)
    update_limit: int = Field(default=5, ge=1, le=50)


class ScanController:
    """Owns one background job per competitor source set."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._latest_source_set_id: str | None = None

    @staticmethod
    def _idle_job(source_set_id: str | None = None) -> dict[str, Any]:
        return {
            "job_id": None,
            "status": "idle",
            "stage": "idle",
            "message_zh": "等待下一次扫描",
            "round": 0,
            "started_at": None,
            "finished_at": None,
            "run_id": None,
            "source_set_id": source_set_id,
            "failed_stage": None,
            "error_code": None,
            "error_detail_zh": None,
            "source_total": None,
            "source_completed": 0,
            "current_source_id": None,
            "current_source_title": None,
            "attempt": None,
            "max_attempts": None,
            "model_calls_used": 0,
            "max_calls": None,
            "update_limit": 5,
        }

    def start(
        self,
        source_set_id: str,
        profile_id: str,
        max_calls: int | None = None,
        update_limit: int = 5,
    ) -> bool:
        with self._lock:
            current = self._jobs.get(source_set_id)
            if current and current["status"] == "running":
                return False
            self._jobs[source_set_id] = {
                "job_id": uuid.uuid4().hex,
                "status": "running",
                "stage": "queued",
                "message_zh": "扫描任务已进入本机队列",
                "round": 0,
                "started_at": datetime.now(UTC).isoformat(),
                "finished_at": None,
                "run_id": None,
                "source_set_id": source_set_id,
                "failed_stage": None,
                "error_code": None,
                "error_detail_zh": None,
                "source_total": None,
                "source_completed": 0,
                "current_source_id": None,
                "current_source_title": None,
                "attempt": None,
                "max_attempts": None,
                "model_calls_used": 0,
                "max_calls": max_calls,
                "update_limit": update_limit,
            }
            self._latest_source_set_id = source_set_id
        thread = threading.Thread(
            target=self._run,
            args=(source_set_id, profile_id, max_calls, update_limit),
            daemon=True,
            name=f"siegescope-scan-{source_set_id}",
        )
        thread.start()
        return True

    def snapshot(self, source_set_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            key = source_set_id or self._latest_source_set_id
            if key is None:
                return self._idle_job()
            return dict(self._jobs.get(key, self._idle_job(key)))

    def snapshots(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                source_set_id: dict(job)
                for source_set_id, job in self._jobs.items()
            }

    def _run(
        self,
        source_set_id: str,
        profile_id: str,
        max_calls: int | None,
        update_limit: int,
    ) -> None:
        try:
            artifact = self.service.run(
                source_set_id=source_set_id,
                profile_id=profile_id,
                max_calls=max_calls,
                update_limit=update_limit,
                on_progress=lambda update: self._update_progress(
                    source_set_id,
                    update,
                ),
            )
        except Exception as exc:  # API exposes only allowlisted, sanitized errors.
            LOGGER.exception(
                "Scan job failed for source_set_id=%s",
                source_set_id,
            )
            error_code, error_detail = _safe_scan_failure(exc)
            with self._lock:
                job = self._jobs[source_set_id]
                failed_stage = job.get("stage") or "unknown"
                if (
                    error_code == "model_output_invalid"
                    and failed_stage == "extractor"
                    and job.get("source_total")
                ):
                    total = int(job["source_total"])
                    completed = int(job.get("source_completed") or 0)
                    current = min(completed + 1, total)
                    attempts = int(job.get("attempt") or 1)
                    calls = int(job.get("model_calls_used") or 0)
                    message = (
                        f"Extractor 在第 {current}/{total} 个版本失败："
                        f"模型输出格式连续 {attempts} 次未通过校验；"
                        f"本次已调用 {calls} 次"
                    )
                else:
                    message = f"{_stage_label(failed_stage)}失败：{error_detail}"
                job.update(
                    {
                        "status": "failed",
                        "stage": "failed",
                        "message_zh": message,
                        "finished_at": datetime.now(UTC).isoformat(),
                        "failed_stage": failed_stage,
                        "error_code": error_code,
                        "error_detail_zh": error_detail,
                    }
                )
            return
        with self._lock:
            self._jobs[source_set_id].update(
                {
                    "status": "completed",
                    "stage": "completed",
                    "message_zh": "扫描完成，网页已载入最新报告",
                    "finished_at": datetime.now(UTC).isoformat(),
                    "run_id": artifact.summary.run_id,
                    "failed_stage": None,
                    "error_code": None,
                    "error_detail_zh": None,
                }
            )

    def _update_progress(
        self,
        source_set_id: str,
        update: ProgressUpdate,
    ) -> None:
        with self._lock:
            values = {
                "stage": update.stage,
                "message_zh": update.message_zh,
                "round": update.round,
                "source_total": update.source_total,
                "source_completed": update.source_completed,
                "current_source_id": update.current_source_id,
                "current_source_title": update.current_source_title,
                "attempt": update.attempt,
                "max_attempts": update.max_attempts,
                "model_calls_used": update.model_calls_used,
            }
            self._jobs[source_set_id].update(
                {
                    key: value
                    for key, value in values.items()
                    if value is not None
                }
            )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, strict_csp: bool = True) -> None:
        super().__init__(app)
        self.strict_csp = strict_csp

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        if self.strict_csp:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=(), payment=()"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response


class AccessTokenMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str | None = None) -> None:
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next) -> Response:
        if self.token and request.url.path.startswith("/api/"):
            provided = request.headers.get("X-SiegeScope-Token", "")
            if not secrets.compare_digest(provided, self.token):
                return _error(401, "unauthorized", "需要有效的团队访问码")
        return await call_next(request)


def create_app(
    *,
    project_root: Path = PROJECT_ROOT,
    access_token: str | None = None,
    repository: Any | None = None,
    scan_service: Any | None = None,
    catalog_store: Any | None = None,
    allow_browser_annotations: bool = True,
) -> Starlette:
    root = Path(project_root).resolve()
    run_repository = repository or RunRepository(root)
    service = scan_service or ScanService(root)
    catalog = catalog_store or CompetitorCatalogStore(root / "data" / "competitor_catalog.json")
    controller = ScanController(service)

    async def homepage(request: Request) -> Response:
        return FileResponse(STATIC_DIR / "index.html")

    async def get_status(request: Request) -> Response:
        latest = run_repository.latest_summary()
        return _data(
            {
                "server_time": datetime.now(UTC).isoformat(),
                "refresh_interval_seconds": 3,
                "job": controller.snapshot(),
                "jobs": controller.snapshots(),
                "latest": latest.model_dump(mode="json") if latest else None,
            }
        )

    async def list_runs(request: Request) -> Response:
        try:
            limit = int(request.query_params.get("limit", "10"))
            summaries = run_repository.list_summaries(limit=limit)
        except (TypeError, ValueError):
            return _error(422, "validation_error", "limit 必须是 1 到 50 的整数")
        return _data([item.model_dump(mode="json") for item in summaries])

    async def list_games(request: Request) -> Response:
        try:
            summaries = run_repository.list_summaries(limit=50)
            games = catalog.as_api_payload(summaries)
        except (OSError, ValueError, TypeError):
            return _error(500, "catalog_error", "竞品更新目录读取失败")
        return _data(games)

    async def get_run(request: Request) -> Response:
        run_id = request.path_params["run_id"]
        try:
            payload = run_repository.get(run_id)
        except InvalidRunIdError:
            return _error(422, "validation_error", "运行 ID 格式无效")
        except RunNotFoundError:
            return _error(404, "not_found", "未找到该运行记录")
        return _data({"run_id": run_id, **payload})

    async def get_report(request: Request) -> Response:
        run_id = request.path_params["run_id"]
        try:
            report = run_repository.get_report(run_id)
        except InvalidRunIdError:
            return _error(422, "validation_error", "运行 ID 格式无效")
        except RunNotFoundError:
            return _error(404, "not_found", "未找到该报告")
        return PlainTextResponse(
            report,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'inline; filename="{run_id}.md"'},
        )

    async def get_profile(request: Request) -> Response:
        project_id = request.query_params.get("project_id", "cf-reference")
        if not project_id or len(project_id) > 80:
            return _error(422, "validation_error", "project_id 格式无效")
        try:
            store = ProjectProfileStore(
                root / "data" / "project_profiles.json",
                owner_id=OWNER_ID,
            )
            profile = store.get_active(project_id)
        except Exception as exc:
            return _error(404, "not_found", f"未找到活跃画像（{type(exc).__name__}）")
        return _data(profile.model_dump(mode="json"))

    async def create_scan(request: Request) -> Response:
        try:
            payload = await request.json()
        except Exception:
            return _error(400, "invalid_json", "请求正文必须是 JSON 对象")
        try:
            scan_request = ScanRequest.model_validate(payload)
        except ValidationError as exc:
            details = [
                {
                    "field": ".".join(str(part) for part in item["loc"]),
                    "code": item["type"],
                }
                for item in exc.errors()[:6]
            ]
            return _error(
                422,
                "validation_error",
                "扫描参数未通过校验",
                details=details,
            )
        started = controller.start(
            scan_request.source_set_id,
            scan_request.profile_id,
            scan_request.max_calls,
            scan_request.update_limit,
        )
        if not started:
            return _error(409, "scan_in_progress", "该竞品已有一个扫描正在运行")
        return _data(
            controller.snapshot(scan_request.source_set_id),
            status_code=202,
        )

    routes = [
        Route("/", endpoint=homepage, methods=["GET"]),
        Route("/api/v1/status", endpoint=get_status, methods=["GET"]),
        Route("/api/v1/runs", endpoint=list_runs, methods=["GET"]),
        Route("/api/v1/games", endpoint=list_games, methods=["GET"]),
        Route("/api/v1/runs/{run_id:str}/report", endpoint=get_report, methods=["GET"]),
        Route("/api/v1/runs/{run_id:str}", endpoint=get_run, methods=["GET"]),
        Route("/api/v1/profiles/active", endpoint=get_profile, methods=["GET"]),
        Route("/api/v1/scans", endpoint=create_scan, methods=["POST"]),
        Mount("/static", app=StaticFiles(directory=STATIC_DIR), name="static"),
    ]
    middleware = [
        Middleware(AccessTokenMiddleware, token=access_token),
        Middleware(
            SecurityHeadersMiddleware,
            strict_csp=not allow_browser_annotations,
        ),
    ]
    app = Starlette(routes=routes, middleware=middleware)
    app.state.scan_controller = controller
    return app


def main() -> None:
    import argparse
    import os

    parser = argparse.ArgumentParser(description="SiegeScope local dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    access_token = os.environ.get("SIEGESCOPE_ACCESS_TOKEN")
    is_loopback = args.host in {"127.0.0.1", "localhost", "::1"}
    if not is_loopback and not access_token:
        raise SystemExit("LAN 模式必须设置 SIEGESCOPE_ACCESS_TOKEN")
    app = create_app(
        access_token=access_token,
        allow_browser_annotations=is_loopback,
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


def _data(value: Any, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse({"data": value}, status_code=status_code)


def _error(
    status_code: int,
    code: str,
    message: str,
    *,
    details: list[dict[str, str]] | None = None,
) -> JSONResponse:
    payload: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        payload["error"]["details"] = details
    return JSONResponse(payload, status_code=status_code)


def _stage_label(stage: str) -> str:
    return {
        "queued": "Source Scout",
        "preparing": "Source Scout",
        "extractor": "Extractor",
        "analyst": "Trend Analyst",
        "reviewer": "Evidence Reviewer",
        "workflow": "Quality Gate",
    }.get(stage, "Multi-Agent")


def _safe_scan_failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, ModelOutputError):
        detail = " ".join(str(exc).split())[:500]
        return "model_output_invalid", detail
    if isinstance(exc, ModelConnectionError):
        return "model_connection_failed", str(exc)[:500]
    if isinstance(exc, CallBudgetExceeded):
        return "call_budget_exceeded", str(exc)[:500]
    if isinstance(exc, FetchError):
        return "source_fetch_failed", str(exc)[:500]
    if isinstance(exc, ConfigError):
        return "configuration_error", str(exc)[:500]
    return "unexpected_error", "发生未预期错误；详细信息仅保留在本机日志中"


if __name__ == "__main__":
    main()
