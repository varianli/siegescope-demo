from __future__ import annotations

import json
from pathlib import Path

import pytest

from siegescope.repository import (
    InvalidRunIdError,
    RunNotFoundError,
    RunRepository,
)


def write_run(root: Path, run_id: str, *, generated_at: str, status: str = "passed") -> None:
    runs_dir = root / "runs"
    reports_dir = root / "reports"
    runs_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": generated_at,
        "model": "deepseek-v4-flash",
        "model_calls": 3,
        "source_metadata": [
            {
                "source_id": "patch",
                "role": "patch_fact",
                "title": "Official patch",
                "url": "https://www.ubisoft.com/example",
                "retrieved_at": generated_at,
            }
        ],
        "project_profile": {
            "project_id": "cf-reference",
            "version": "0.1",
            "name": "CF虚拟画像",
        },
        "workflow": {
            "case_id": "r6-test",
            "status": status,
            "revision_rounds": 0,
            "extraction": {
                "summary_zh": "更新摘要",
                "facts": [
                    {"id": "F-001", "display_group": "main"},
                    {"id": "F-002", "display_group": "appendix"},
                ],
                "official_intents": [{"id": "I-001"}],
            },
            "analysis": {
                "executive_summary_zh": "分析摘要",
                "items": [{"id": "A-001"}],
            },
            "review": {"status": "pass", "summary_zh": "通过", "issues": []},
            "trace": [{"stage": "reviewer"}],
        },
    }
    (runs_dir / f"{run_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    (reports_dir / f"{run_id}.md").write_text("# Demo", encoding="utf-8")


def test_repository_lists_newest_first_and_summarizes_counts(tmp_path: Path) -> None:
    write_run(
        tmp_path,
        "r6_old_20260101T000000Z",
        generated_at="2026-01-01T00:00:00+00:00",
    )
    write_run(
        tmp_path,
        "r6_new_20260102T000000Z",
        generated_at="2026-01-02T00:00:00+00:00",
    )
    repository = RunRepository(tmp_path)

    summaries = repository.list_summaries(limit=10)

    assert [item.run_id for item in summaries] == [
        "r6_new_20260102T000000Z",
        "r6_old_20260101T000000Z",
    ]
    assert summaries[0].facts == 2
    assert summaries[0].main_facts == 1
    assert summaries[0].official_intents == 1
    assert summaries[0].analyses == 1
    assert summaries[0].report_available is True


def test_repository_ignores_malformed_history_but_rejects_requested_bad_record(
    tmp_path: Path,
) -> None:
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "broken.json").write_text("{", encoding="utf-8")
    write_run(
        tmp_path,
        "valid_run",
        generated_at="2026-01-01T00:00:00+00:00",
    )
    repository = RunRepository(tmp_path)

    assert [item.run_id for item in repository.list_summaries()] == ["valid_run"]

    with pytest.raises(ValueError, match="运行记录损坏"):
        repository.get("broken")


@pytest.mark.parametrize("run_id", ["../secret", "..\\secret", "a/b", "", "x.json"])
def test_repository_rejects_path_traversal(run_id: str, tmp_path: Path) -> None:
    repository = RunRepository(tmp_path)

    with pytest.raises(InvalidRunIdError):
        repository.get(run_id)


def test_repository_returns_report_and_missing_error(tmp_path: Path) -> None:
    write_run(
        tmp_path,
        "valid_run",
        generated_at="2026-01-01T00:00:00+00:00",
    )
    repository = RunRepository(tmp_path)

    assert repository.get_report("valid_run") == "# Demo"
    with pytest.raises(RunNotFoundError):
        repository.get("missing")

