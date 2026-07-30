from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,180}$")


class InvalidRunIdError(ValueError):
    """Raised when a run ID could escape the runs directory."""


class RunNotFoundError(LookupError):
    """Raised when a requested run or report does not exist."""


class RunSummary(BaseModel):
    run_id: str
    generated_at: datetime
    case_id: str
    status: Literal["passed", "manual_review"]
    model: str
    model_calls: int = Field(ge=0)
    facts: int = Field(ge=0)
    main_facts: int = Field(ge=0)
    official_intents: int = Field(ge=0)
    analyses: int = Field(ge=0)
    revisions: int = Field(ge=0)
    profile_id: str
    profile_version: str
    report_available: bool
    source_set_id: str | None = None
    game_id: str | None = None
    trend_available: bool = False


class RunRepository:
    """Read-only access to persisted reports and structured run traces."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.runs_dir = self.project_root / "runs"
        self.reports_dir = self.project_root / "reports"

    def list_summaries(self, limit: int = 10) -> list[RunSummary]:
        if not 1 <= limit <= 50:
            raise ValueError("limit 必须在 1 到 50 之间")
        if not self.runs_dir.exists():
            return []
        summaries: list[RunSummary] = []
        for path in self.runs_dir.glob("*.json"):
            try:
                payload = self._read_payload(path)
                summaries.append(self._summarize(path.stem, payload))
            except (OSError, ValueError, TypeError, KeyError):
                continue
        summaries.sort(key=lambda item: item.generated_at, reverse=True)
        return summaries[:limit]

    def latest_summary(self) -> RunSummary | None:
        summaries = self.list_summaries(limit=1)
        return summaries[0] if summaries else None

    def get_summary(self, run_id: str) -> RunSummary:
        payload = self.get(run_id)
        return self._summarize(run_id, payload)

    def get(self, run_id: str) -> dict[str, Any]:
        safe_run_id = self._validate_run_id(run_id)
        path = self.runs_dir / f"{safe_run_id}.json"
        if not path.is_file():
            raise RunNotFoundError(f"未找到运行记录：{safe_run_id}")
        return self._read_payload(path)

    def get_report(self, run_id: str) -> str:
        safe_run_id = self._validate_run_id(run_id)
        path = self.reports_dir / f"{safe_run_id}.md"
        if not path.is_file():
            raise RunNotFoundError(f"未找到报告：{safe_run_id}")
        return path.read_text(encoding="utf-8")

    @staticmethod
    def _validate_run_id(run_id: str) -> str:
        if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
            raise InvalidRunIdError("运行 ID 格式无效")
        return run_id

    @staticmethod
    def _read_payload(path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"运行记录损坏：{path.name}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"运行记录损坏：{path.name}")
        return payload

    def _summarize(self, run_id: str, payload: dict[str, Any]) -> RunSummary:
        try:
            workflow = _mapping(payload["workflow"])
            extraction = _mapping(workflow["extraction"])
            analysis = _mapping(workflow["analysis"])
            profile = _mapping(payload["project_profile"])
            facts = _list(extraction.get("facts", []))
            intents = _list(extraction.get("official_intents", []))
            analyses = _list(analysis.get("items", []))
            main_facts = sum(
                1
                for fact in facts
                if isinstance(fact, dict) and fact.get("display_group", "main") == "main"
            )
            return RunSummary(
                run_id=run_id,
                generated_at=payload["generated_at"],
                case_id=str(workflow["case_id"]),
                status=workflow["status"],
                model=str(payload["model"]),
                model_calls=int(payload["model_calls"]),
                facts=len(facts),
                main_facts=main_facts,
                official_intents=len(intents),
                analyses=len(analyses),
                revisions=int(workflow.get("revision_rounds", 0)),
                profile_id=str(profile["project_id"]),
                profile_version=str(profile["version"]),
                report_available=(self.reports_dir / f"{run_id}.md").is_file(),
                source_set_id=payload.get("source_set_id"),
                game_id=payload.get("game_id"),
                trend_available=bool(
                    analysis.get("trend_summary_zh") or analysis.get("trend_signals")
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"运行记录损坏：{run_id}.json") from exc


def _mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("expected object")
    return value


def _list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("expected list")
    return value
