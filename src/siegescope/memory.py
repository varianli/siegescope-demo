from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from siegescope.models import ProjectProfile


class ProfileStoreError(RuntimeError):
    """Base error for project profile persistence."""


class ProfileAuthorizationError(ProfileStoreError):
    """Raised when an agent or non-owner attempts to mutate profile memory."""


class ProfileNotFoundError(ProfileStoreError):
    """Raised when a project or active version is unavailable."""


class ProfileConflictError(ProfileStoreError):
    """Raised when a profile version already exists."""


class ProjectProfileStore:
    """Owner-controlled, versioned project profile memory stored on disk."""

    def __init__(self, path: Path, owner_id: str) -> None:
        self.path = path
        self.owner_id = owner_id

    def publish(self, profile: ProjectProfile, actor_id: str) -> None:
        self._require_owner(actor_id)
        data = self._load()
        project = data["projects"].setdefault(
            profile.project_id, {"active_version": None, "versions": []}
        )
        if any(item["version"] == profile.version for item in project["versions"]):
            raise ProfileConflictError(f"项目 {profile.project_id} 的版本 {profile.version} 已存在")
        project["versions"].append(profile.model_dump(mode="json"))
        project["active_version"] = profile.version
        self._save(data)

    def rollback(self, project_id: str, version: str, actor_id: str) -> None:
        self._require_owner(actor_id)
        data = self._load()
        project = data["projects"].get(project_id)
        if not project or not any(item["version"] == version for item in project["versions"]):
            raise ProfileNotFoundError(f"未找到项目 {project_id} 的版本 {version}")
        project["active_version"] = version
        self._save(data)

    def get_active(self, project_id: str) -> ProjectProfile:
        data = self._load()
        project = data["projects"].get(project_id)
        if not project or not project.get("active_version"):
            raise ProfileNotFoundError(f"项目 {project_id} 没有已发布的活跃画像")
        active_version = project["active_version"]
        for item in project["versions"]:
            if item["version"] == active_version:
                return ProjectProfile.model_validate(item)
        raise ProfileNotFoundError(f"项目 {project_id} 的活跃画像数据不完整")

    def list_versions(self, project_id: str) -> list[ProjectProfile]:
        data = self._load()
        project = data["projects"].get(project_id)
        if not project:
            return []
        return [ProjectProfile.model_validate(item) for item in project["versions"]]

    def _require_owner(self, actor_id: str) -> None:
        if actor_id != self.owner_id:
            raise ProfileAuthorizationError("只有画像所有者可以发布或回滚长期记忆")

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "projects": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProfileStoreError("项目画像文件无法读取或格式损坏") from exc
        if raw.get("schema_version") != 1 or not isinstance(raw.get("projects"), dict):
            raise ProfileStoreError("项目画像文件版本不受支持")
        return raw

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        try:
            temporary.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(self.path)
        except OSError as exc:
            raise ProfileStoreError("项目画像文件保存失败") from exc
        except ValidationError as exc:
            raise ProfileStoreError("项目画像数据校验失败") from exc
