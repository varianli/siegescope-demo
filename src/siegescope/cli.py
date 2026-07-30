from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from siegescope.config import ConfigError
from siegescope.fetcher import FetchError, OfficialSourceFetcher
from siegescope.llm_runtime import (
    CallBudgetExceeded,
    ModelConnectionError,
    ModelOutputError,
)
from siegescope.memory import (
    ProfileAuthorizationError,
    ProfileConflictError,
    ProfileNotFoundError,
    ProfileStoreError,
    ProjectProfileStore,
)
from siegescope.models import ProjectProfile, SourceBundle
from siegescope.service import ProgressUpdate, ScanBusyError, ScanService

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
PROFILE_STORE_PATH = DATA_DIR / "project_profiles.json"
SOURCE_SETS_PATH = DATA_DIR / "source_sets.json"
OWNER_ID = "local-user"


def _configure_utf8_console(*streams: Any) -> None:
    """Keep redirected Windows consoles from crashing on model output."""
    targets = streams or (sys.stdout, sys.stderr)
    for stream in targets:
        encoding = str(getattr(stream, "encoding", "") or "")
        normalized = encoding.lower().replace("-", "").replace("_", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if normalized == "utf8" or not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="siegescope",
        description="射击游戏竞品更新 Multi-Agent 工作流",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="抓取并分析一个官方更新源组")
    analyze.add_argument("--source-set", default="rainbow-six-y11s22")
    analyze.add_argument("--profile", default="cf-reference")
    analyze.add_argument(
        "--updates",
        type=int,
        default=5,
        help="分析最近几次已录入更新（1-20）",
    )
    analyze.add_argument(
        "--max-calls",
        type=int,
        default=None,
        help="可选的整次运行调用上限；默认不限制",
    )

    profile = subparsers.add_parser("profile", help="管理版本化项目画像")
    profile_subparsers = profile.add_subparsers(dest="profile_command", required=True)
    show = profile_subparsers.add_parser("show", help="显示活跃画像")
    show.add_argument("--project", default="cf-reference")
    publish = profile_subparsers.add_parser("publish", help="发布一份画像 JSON")
    publish.add_argument("file", type=Path)
    rollback = profile_subparsers.add_parser("rollback", help="回滚活跃画像版本")
    rollback.add_argument("version")
    rollback.add_argument("--project", default="cf-reference")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_console()
    args = build_parser().parse_args(argv)
    try:
        if args.command == "profile":
            return _handle_profile(args)
        if args.command == "analyze":
            return _handle_analyze(args)
    except (
        CallBudgetExceeded,
        ConfigError,
        FetchError,
        ModelConnectionError,
        ModelOutputError,
        ProfileAuthorizationError,
        ProfileConflictError,
        ProfileNotFoundError,
        ProfileStoreError,
        ScanBusyError,
        ValidationError,
    ) as exc:
        print(f"运行停止：{exc}", file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError) as exc:
        print(f"本地文件读取失败：{type(exc).__name__}", file=sys.stderr)
        return 1
    return 1


def _handle_analyze(args: argparse.Namespace) -> int:
    if args.max_calls is not None and not 3 <= args.max_calls <= 30:
        raise ConfigError("--max-calls 必须在 3 到 30 之间")
    service = ScanService(
        PROJECT_ROOT,
        source_loader=_fetch_source_set,
    )
    service.profile_store_path = PROFILE_STORE_PATH
    service.source_sets_path = SOURCE_SETS_PATH

    def print_progress(update: ProgressUpdate) -> None:
        print(f"[{update.stage}] {update.message_zh}")

    artifact = service.run(
        source_set_id=args.source_set,
        profile_id=args.profile,
        max_calls=args.max_calls,
        update_limit=args.updates,
        on_progress=print_progress,
    )
    summary = artifact.summary
    print(f"完成：{summary.status}；模型调用 {summary.model_calls} 次")
    print(f"报告：{artifact.report_path}")
    print(f"轨迹：{artifact.run_path}")
    return 0


def _handle_profile(args: argparse.Namespace) -> int:
    store = ProjectProfileStore(PROFILE_STORE_PATH, owner_id=OWNER_ID)
    if args.profile_command == "show":
        profile = store.get_active(args.project)
        print(json.dumps(profile.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return 0
    if args.profile_command == "publish":
        payload = json.loads(args.file.read_text(encoding="utf-8"))
        profile = ProjectProfile.model_validate(payload)
        store.publish(profile, actor_id=OWNER_ID)
        print(f"已发布 {profile.project_id} v{profile.version}，并设为活跃版本")
        return 0
    if args.profile_command == "rollback":
        store.rollback(args.project, args.version, actor_id=OWNER_ID)
        print(f"已将 {args.project} 的活跃版本回滚到 v{args.version}")
        return 0
    return 1


def _fetch_source_set(
    source_set_id: str,
    *,
    update_limit: int = 5,
) -> SourceBundle:
    payload = _load_json(SOURCE_SETS_PATH)
    source_set = payload.get("source_sets", {}).get(source_set_id)
    if not source_set:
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


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} 顶层必须是 JSON 对象")
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
