from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

_RAINBOW_SIX_RELEASE_PATTERN = re.compile(
    r"\bY(?P<year>\d+)(?:S(?P<season>\d+)(?:\.(?P<patch>\d+))?)?\b",
    re.IGNORECASE,
)


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CatalogUpdate(CatalogModel):
    update_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9_-]+$")
    published_at: date
    title: str = Field(min_length=1, max_length=240)
    url: HttpUrl
    kind: Literal[
        "patch",
        "balance",
        "season",
        "hotfix",
        "event",
        "development",
    ]
    summary_zh: str = Field(min_length=1, max_length=500)
    focus_tags: list[str] = Field(min_length=1, max_length=8)
    independently_fetchable: bool = True


class CatalogGame(CatalogModel):
    game_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9-]+$")
    sigil: str = Field(min_length=1, max_length=3)
    name: str = Field(min_length=1, max_length=100)
    source_set_id: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"^[a-z0-9-]+$",
    )
    official_index_url: HttpUrl
    case_prefixes: list[str] = Field(min_length=1, max_length=5)
    updates: list[CatalogUpdate] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def require_unique_recent_updates(self) -> CatalogGame:
        update_ids = [item.update_id for item in self.updates]
        if len(update_ids) != len(set(update_ids)):
            raise ValueError("update IDs must be unique")
        published = [item.published_at for item in self.updates]
        if published != sorted(published, reverse=True):
            raise ValueError("updates must be newest first")
        return self


class CompetitorCatalog(CatalogModel):
    schema_version: int = Field(ge=1, le=1)
    as_of: date
    games: list[CatalogGame] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def require_unique_games(self) -> CompetitorCatalog:
        game_ids = [game.game_id for game in self.games]
        if len(game_ids) != len(set(game_ids)):
            raise ValueError("game IDs must be unique")
        return self


class CompetitorCatalogStore:
    """Validated, versionable metadata for official competitor update sources."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def load(self) -> CompetitorCatalog:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        return CompetitorCatalog.model_validate(payload)

    def as_api_payload(self, summaries: list[Any]) -> list[dict[str, Any]]:
        catalog = self.load()
        normalized_runs = [_run_fields(summary) for summary in summaries]
        response: list[dict[str, Any]] = []
        for game in catalog.games:
            matching = [
                run
                for run in normalized_runs
                if run["game_id"] == game.game_id
                or run["source_set_id"] == game.source_set_id
                or any(run["case_id"].startswith(prefix) for prefix in game.case_prefixes)
            ]
            latest = matching[0] if matching else None
            trend_available = bool(latest and latest["trend_available"])
            payload = game.model_dump(mode="json")
            for update_payload, update in zip(
                payload["updates"],
                game.updates,
                strict=True,
            ):
                update_payload["release_hierarchy"] = _release_hierarchy(update.title)
            payload.update(
                {
                    "catalog_as_of": catalog.as_of.isoformat(),
                    "catalogued_updates": len(game.updates),
                    "fetchable_updates": sum(item.independently_fetchable for item in game.updates),
                    "brief_status": "available" if latest else "catalogued",
                    "trend_status": "available" if trend_available else "pending",
                    "latest_run_id": latest["run_id"] if latest else None,
                }
            )
            response.append(payload)
        return response


def _release_hierarchy(title: str) -> dict[str, str | None] | None:
    """Extract Rainbow Six year, season, and patch levels from an update title."""

    match = _RAINBOW_SIX_RELEASE_PATTERN.search(title)
    if not match:
        return None
    year = match.group("year")
    season = match.group("season")
    patch = match.group("patch")
    level = "patch" if patch else "season" if season else "major"
    return {
        "major": f"Y{year}",
        "season": f"S{season}" if season else None,
        "patch": f"{season}.{patch}" if patch else None,
        "level": level,
    }


def _run_fields(summary: Any) -> dict[str, Any]:
    if isinstance(summary, dict):
        data = summary
    elif hasattr(summary, "model_dump"):
        data = summary.model_dump(mode="json")
    else:
        data = vars(summary)
    return {
        "run_id": str(data.get("run_id", "")),
        "case_id": str(data.get("case_id", "")),
        "source_set_id": data.get("source_set_id"),
        "game_id": data.get("game_id"),
        "trend_available": bool(data.get("trend_available", False)),
    }
