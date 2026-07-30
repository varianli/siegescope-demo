from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from siegescope.llm_runtime import ModelOutputError
from siegescope.repository import RunSummary
from siegescope.service import ProgressUpdate
from siegescope.webapp import ScanController, create_app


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
    def latest_summary(self):
        return summary()

    def list_summaries(self, limit=10):
        return [summary()][:limit]

    def get(self, run_id):
        if run_id != summary().run_id:
            from siegescope.repository import RunNotFoundError

            raise RunNotFoundError(run_id)
        return {
            "generated_at": "2026-01-01T00:00:00+00:00",
            "workflow": {
                "case_id": "r6-demo",
                "status": "passed",
                "extraction": {"facts": [], "official_intents": []},
                "analysis": {"items": []},
                "review": {"status": "pass", "issues": []},
                "trace": [],
            },
        }

    def get_report(self, run_id):
        return "# Report"


class FakeCatalog:
    def as_api_payload(self, summaries):
        return [
            {
                "game_id": "rainbow-six",
                "sigil": "R6",
                "name": "Rainbow Six Siege",
                "source_set_id": "rainbow-six-recent-5",
                "brief_status": "available",
                "trend_status": "pending",
                "latest_run_id": summary().run_id,
                "updates": [{"update_id": f"u-{index}"} for index in range(5)],
            }
        ]


class FakeService:
    def run(self, **kwargs):
        callback = kwargs["on_progress"]
        callback(ProgressUpdate(stage="extractor", message_zh="抽取中"))
        return SimpleNamespace(summary=summary())


def test_shared_dashboard_serves_ui_status_and_strict_security_headers(
    tmp_path: Path,
) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
        catalog_store=FakeCatalog(),
        allow_browser_annotations=False,
    )

    with TestClient(app) as client:
        page = client.get("/")
        status = client.get("/api/v1/status")

    assert page.status_code == 200
    assert "SiegeScope" in page.text
    assert "竞品库" in page.text
    assert "更新演变" in page.text
    assert "一眼看懂" in page.text
    assert "Agent Loop" in page.text
    assert 'class="top-metrics"' in page.text
    assert 'id="update-limit"' in page.text
    assert 'type="number"' in page.text
    assert 'value="5"' in page.text
    assert '<select id="update-limit"' not in page.text
    assert 'id="max-calls"' not in page.text
    assert status.status_code == 200
    assert status.json()["data"]["latest"]["facts"] == 31
    assert page.headers["content-security-policy"].startswith("default-src 'self'")
    assert page.headers["x-content-type-options"] == "nosniff"


def test_agent_pipeline_is_above_version_evolution_for_live_progress(
    tmp_path: Path,
) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
        catalog_store=FakeCatalog(),
    )

    with TestClient(app) as client:
        page = client.get("/")

    assert 'id="pipeline-panel"' in page.text
    assert page.text.index('id="pipeline-panel"') < page.text.index(
        'class="panel evolution-panel"'
    )


def test_games_endpoint_returns_catalog_and_analysis_status(tmp_path: Path) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
        catalog_store=FakeCatalog(),
    )

    with TestClient(app) as client:
        response = client.get("/api/v1/games")

    assert response.status_code == 200
    games = response.json()["data"]
    assert games[0]["game_id"] == "rainbow-six"
    assert len(games[0]["updates"]) == 5
    assert games[0]["trend_status"] == "pending"


def test_local_annotation_mode_omits_csp_but_keeps_other_security_headers(
    tmp_path: Path,
) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
        allow_browser_annotations=True,
    )

    with TestClient(app) as client:
        page = client.get("/")

    assert page.status_code == 200
    assert "content-security-policy" not in page.headers
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["referrer-policy"] == "no-referrer"


def test_dashboard_requires_access_code_when_configured(tmp_path: Path) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
        access_token="team-secret",
    )

    with TestClient(app) as client:
        denied = client.get("/api/v1/status")
        allowed = client.get(
            "/api/v1/status",
            headers={"X-SiegeScope-Token": "team-secret"},
        )

    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "unauthorized"
    assert allowed.status_code == 200


def test_scan_endpoint_starts_background_job_and_auto_status_can_poll(tmp_path: Path) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/scans",
            json={
                "source_set_id": "rainbow-six-y11s22",
                "profile_id": "cf-reference",
                "max_calls": 12,
            },
        )
        assert response.status_code == 202

        for _ in range(50):
            payload = client.get("/api/v1/status").json()["data"]
            if payload["job"]["status"] == "completed":
                break
            time.sleep(0.01)

    assert payload["job"]["status"] == "completed"
    assert payload["job"]["stage"] == "completed"


def test_controller_allows_only_one_expensive_scan_at_a_time() -> None:
    release = threading.Event()

    class BlockingService:
        def run(self, **kwargs):
            release.wait(timeout=2)
            return SimpleNamespace(summary=summary())

    controller = ScanController(BlockingService())

    first = controller.start("rainbow-six", "cf-reference", 12)
    second = controller.start("rainbow-six", "cf-reference", 12)
    release.set()

    assert first is True
    assert second is False


def test_controller_runs_different_competitors_concurrently() -> None:
    release = threading.Event()
    entered: set[str] = set()
    entered_lock = threading.Lock()

    class BlockingService:
        def run(self, **kwargs):
            with entered_lock:
                entered.add(kwargs["source_set_id"])
            release.wait(timeout=2)
            return SimpleNamespace(summary=summary())

    controller = ScanController(BlockingService())

    assert controller.start("rainbow-six-recent-5", "cf-reference", update_limit=3)
    assert controller.start("pubg-recent-5", "cf-reference", update_limit=4)

    for _ in range(50):
        with entered_lock:
            if len(entered) == 2:
                break
        time.sleep(0.01)

    assert entered == {"rainbow-six-recent-5", "pubg-recent-5"}
    assert controller.snapshot("rainbow-six-recent-5")["status"] == "running"
    assert controller.snapshot("rainbow-six-recent-5")["update_limit"] == 3
    assert controller.snapshot("pubg-recent-5")["status"] == "running"
    assert controller.snapshot("pubg-recent-5")["update_limit"] == 4
    release.set()


def test_controller_reports_model_validation_failure_stage_and_reason() -> None:
    class InvalidModelService:
        def run(self, **kwargs):
            kwargs["on_progress"](
                ProgressUpdate(
                    stage="extractor",
                    message_zh="Extractor · 3/5 正在抽取 Update 41.2",
                    source_total=5,
                    source_completed=2,
                    current_source_id="pubg_20260512_412",
                    current_source_title="Update 41.2",
                    attempt=3,
                    max_attempts=3,
                    model_calls_used=4,
                )
            )
            raise ModelOutputError(
                "模型输出连续 3 次未通过结构校验："
                "official intents must cite an official_intent source"
            )

    controller = ScanController(InvalidModelService())
    assert controller.start("counter-strike-recent-5", "cf-reference", 12) is True

    for _ in range(50):
        snapshot = controller.snapshot()
        if snapshot["status"] == "failed":
            break
        time.sleep(0.01)

    assert snapshot["failed_stage"] == "extractor"
    assert snapshot["error_code"] == "model_output_invalid"
    assert "结构校验" in snapshot["error_detail_zh"]
    assert "Extractor" in snapshot["message_zh"]
    assert "3/5" in snapshot["message_zh"]
    assert "4 次" in snapshot["message_zh"]
    assert snapshot["source_total"] == 5
    assert snapshot["source_completed"] == 2
    assert snapshot["current_source_title"] == "Update 41.2"
    assert snapshot["model_calls_used"] == 4
    assert snapshot["max_calls"] == 12


def test_controller_does_not_expose_unknown_exception_details() -> None:
    class SecretFailureService:
        def run(self, **kwargs):
            raise RuntimeError("upstream secret-token-123")

    controller = ScanController(SecretFailureService())
    assert controller.start("counter-strike-recent-5", "cf-reference", 12) is True

    for _ in range(50):
        snapshot = controller.snapshot()
        if snapshot["status"] == "failed":
            break
        time.sleep(0.01)

    assert snapshot["error_code"] == "unexpected_error"
    assert "secret-token-123" not in snapshot["error_detail_zh"]
    assert "secret-token-123" not in snapshot["message_zh"]


def test_scan_endpoint_validates_budget(tmp_path: Path) -> None:
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=FakeService(),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/scans",
            json={
                "source_set_id": "rainbow-six-y11s22",
                "profile_id": "cf-reference",
                "max_calls": 99,
            },
        )

    assert response.status_code == 422


def test_recent_five_scan_defaults_to_no_total_call_limit(
    tmp_path: Path,
) -> None:
    class RecordingService:
        def __init__(self) -> None:
            self.kwargs = None

        def run(self, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(summary=summary())

    service = RecordingService()
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=service,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/scans",
            json={
                "source_set_id": "pubg-recent-5",
                "profile_id": "cf-reference",
            },
        )
        assert response.status_code == 202

        for _ in range(50):
            payload = client.get("/api/v1/status").json()["data"]
            if payload["job"]["status"] == "completed":
                break
            time.sleep(0.01)

    assert payload["job"]["max_calls"] is None
    assert service.kwargs["max_calls"] is None


def test_scan_accepts_requested_update_count_and_returns_per_game_jobs(
    tmp_path: Path,
) -> None:
    class RecordingService:
        def __init__(self) -> None:
            self.kwargs = None

        def run(self, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(summary=summary())

    service = RecordingService()
    app = create_app(
        project_root=tmp_path,
        repository=FakeRepository(),
        scan_service=service,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/scans",
            json={
                "source_set_id": "pubg-recent-5",
                "profile_id": "cf-reference",
                "update_limit": 3,
            },
        )
        assert response.status_code == 202

        for _ in range(50):
            payload = client.get("/api/v1/status").json()["data"]
            if payload["jobs"]["pubg-recent-5"]["status"] == "completed":
                break
            time.sleep(0.01)

    assert payload["jobs"]["pubg-recent-5"]["update_limit"] == 3
    assert service.kwargs["update_limit"] == 3
