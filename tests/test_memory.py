from pathlib import Path

import pytest

from siegescope.memory import (
    ProfileAuthorizationError,
    ProfileNotFoundError,
    ProjectProfileStore,
)
from siegescope.models import ProjectProfile


def make_profile(version: str, summary: str) -> ProjectProfile:
    return ProjectProfile(
        project_id="cf-reference",
        version=version,
        name="CF经典爆破模式（虚拟画像）",
        summary_zh=summary,
        core_rules=["5v5爆破", "回合制攻防"],
        design_priorities=["枪法反馈", "节奏清晰"],
        constraints=["仅作面试原型参照，不代表真实内部项目"],
    )


def test_profile_persists_across_store_restart(tmp_path: Path) -> None:
    path = tmp_path / "profiles.json"
    store = ProjectProfileStore(path=path, owner_id="owner")
    store.publish(make_profile("0.1", "第一版"), actor_id="owner")

    reopened = ProjectProfileStore(path=path, owner_id="owner")

    assert reopened.get_active("cf-reference").summary_zh == "第一版"


def test_only_owner_can_publish(tmp_path: Path) -> None:
    store = ProjectProfileStore(path=tmp_path / "profiles.json", owner_id="owner")

    with pytest.raises(ProfileAuthorizationError):
        store.publish(make_profile("0.1", "未授权"), actor_id="reviewer-agent")


def test_rollback_changes_active_pointer_but_preserves_history(tmp_path: Path) -> None:
    store = ProjectProfileStore(path=tmp_path / "profiles.json", owner_id="owner")
    store.publish(make_profile("0.1", "第一版"), actor_id="owner")
    store.publish(make_profile("0.2", "第二版"), actor_id="owner")

    store.rollback("cf-reference", version="0.1", actor_id="owner")

    assert store.get_active("cf-reference").version == "0.1"
    assert [item.version for item in store.list_versions("cf-reference")] == ["0.1", "0.2"]


def test_missing_active_profile_stops_analysis(tmp_path: Path) -> None:
    store = ProjectProfileStore(path=tmp_path / "profiles.json", owner_id="owner")

    with pytest.raises(ProfileNotFoundError):
        store.get_active("cf-reference")
