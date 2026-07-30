from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from siegescope.catalog import (
    CatalogGame,
    CatalogUpdate,
    CompetitorCatalogStore,
    _release_hierarchy,
)
from siegescope.fetcher import OfficialSourceFetcher

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_real_catalog_contains_seven_games_and_five_recent_updates_each() -> None:
    catalog = CompetitorCatalogStore(PROJECT_ROOT / "data" / "competitor_catalog.json").load()

    assert len(catalog.games) == 7
    assert {game.game_id for game in catalog.games} == {
        "rainbow-six",
        "pubg",
        "ready-or-not",
        "counter-strike",
        "apex-legends",
        "valorant",
        "delta-force",
    }
    assert all(len(game.updates) == 5 for game in catalog.games)
    for game in catalog.games:
        published = [update.published_at for update in game.updates]
        assert published == sorted(published, reverse=True)
        assert len({update.update_id for update in game.updates}) == 5
        assert all(update.url.scheme == "https" for update in game.updates)


def test_catalog_rejects_duplicate_update_ids() -> None:
    update = CatalogUpdate(
        update_id="patch-1",
        published_at=date(2026, 7, 1),
        title="Patch 1",
        url="https://example.com/patch-1",
        kind="patch",
        summary_zh="测试更新",
        focus_tags=["平衡"],
    )

    with pytest.raises(ValidationError, match="update IDs"):
        CatalogGame(
            game_id="test-game",
            sigil="TG",
            name="Test Game",
            source_set_id="test-game-recent-5",
            official_index_url="https://example.com/news",
            case_prefixes=["test_"],
            updates=[update, update, update, update, update],
        )


def test_catalog_api_payload_marks_existing_run_without_claiming_ai_trend() -> None:
    catalog = CompetitorCatalogStore(PROJECT_ROOT / "data" / "competitor_catalog.json")

    payload = catalog.as_api_payload(
        [
            {
                "run_id": "r6_demo",
                "case_id": "r6_y11s22_midseason_20260714",
                "source_set_id": None,
                "game_id": None,
            }
        ]
    )
    r6 = next(game for game in payload if game["game_id"] == "rainbow-six")
    pubg = next(game for game in payload if game["game_id"] == "pubg")

    assert r6["brief_status"] == "available"
    assert r6["trend_status"] == "pending"
    assert r6["latest_run_id"] == "r6_demo"
    assert pubg["brief_status"] == "catalogued"
    assert pubg["trend_status"] == "pending"


def test_every_catalog_game_has_a_whitelisted_runnable_source_set() -> None:
    catalog = CompetitorCatalogStore(PROJECT_ROOT / "data" / "competitor_catalog.json").load()
    payload = json.loads((PROJECT_ROOT / "data" / "source_sets.json").read_text(encoding="utf-8"))
    source_sets = payload["source_sets"]
    fetcher = OfficialSourceFetcher()

    for game in catalog.games:
        source_set = source_sets[game.source_set_id]
        assert source_set["game_id"] == game.game_id
        assert source_set["sources"]
        for source in source_set["sources"]:
            fetcher._validate_url(source["url"])


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (
            "Y11S2.2 Mid-Season Patch Notes",
            {
                "major": "Y11",
                "season": "S2",
                "patch": "2.2",
                "level": "patch",
            },
        ),
        (
            "Y11S2 Patch Notes Addendum",
            {
                "major": "Y11",
                "season": "S2",
                "patch": None,
                "level": "season",
            },
        ),
        (
            "Y10 Overview",
            {
                "major": "Y10",
                "season": None,
                "patch": None,
                "level": "major",
            },
        ),
        ("Counter-Strike 2 Update - 07/29/2026", None),
    ],
)
def test_release_hierarchy_parses_rainbow_six_version_levels(
    title: str,
    expected: dict[str, str | None] | None,
) -> None:
    assert _release_hierarchy(title) == expected


def test_catalog_api_payload_includes_release_hierarchy_when_available() -> None:
    payload = CompetitorCatalogStore(
        PROJECT_ROOT / "data" / "competitor_catalog.json"
    ).as_api_payload([])
    r6 = next(game for game in payload if game["game_id"] == "rainbow-six")
    cs = next(game for game in payload if game["game_id"] == "counter-strike")

    assert r6["updates"][0]["release_hierarchy"] == {
        "major": "Y11",
        "season": "S2",
        "patch": "2.2",
        "level": "patch",
    }
    assert r6["updates"][2]["release_hierarchy"]["level"] == "season"
    assert cs["updates"][0]["release_hierarchy"] is None
