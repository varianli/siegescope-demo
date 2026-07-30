import json
from pathlib import Path

import pytest

import siegescope.cli as cli
from siegescope.memory import ProjectProfileStore
from siegescope.models import ProjectProfile


class FakeConsole:
    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self.calls: list[dict[str, str]] = []

    def reconfigure(self, **kwargs: str) -> None:
        self.calls.append(kwargs)


def test_configure_utf8_console_reconfigures_legacy_windows_streams() -> None:
    legacy = FakeConsole("gbk")
    utf8 = FakeConsole("utf-8")

    cli._configure_utf8_console(legacy, utf8)

    assert legacy.calls == [{"encoding": "utf-8", "errors": "replace"}]
    assert utf8.calls == []


def profile(version: str = "0.1") -> ProjectProfile:
    return ProjectProfile(
        project_id="cf-reference",
        version=version,
        name="CF虚拟画像",
        summary_zh="参考",
        core_rules=["爆破"],
        design_priorities=["枪法"],
        constraints=["虚拟"],
    )


def seed_store(path: Path) -> None:
    ProjectProfileStore(path, owner_id=cli.OWNER_ID).publish(
        profile(),
        actor_id=cli.OWNER_ID,
    )


def test_profile_show_publish_and_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    store_path = tmp_path / "profiles.json"
    seed_store(store_path)
    monkeypatch.setattr(cli, "PROFILE_STORE_PATH", store_path)

    assert cli.main(["profile", "show"]) == 0
    assert '"version": "0.1"' in capsys.readouterr().out

    draft = tmp_path / "draft.json"
    draft.write_text(
        json.dumps(profile("0.2").model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )
    assert cli.main(["profile", "publish", str(draft)]) == 0
    assert "v0.2" in capsys.readouterr().out

    assert cli.main(["profile", "rollback", "0.1"]) == 0
    assert "v0.1" in capsys.readouterr().out


def test_main_returns_safe_error_for_missing_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setattr(cli, "PROFILE_STORE_PATH", tmp_path / "missing.json")

    assert cli.main(["analyze"]) == 1
    error = capsys.readouterr().err
    assert "运行停止" in error
    assert "sk-test" not in error


def test_fetch_source_set_uses_configured_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "sources.json"
    config_path.write_text(
        json.dumps(
            {
                "source_sets": {
                    "demo": {
                        "case_id": "r6-demo",
                        "sources": [
                            {
                                "source_id": "patch",
                                "role": "patch_fact",
                                "url": "https://www.ubisoft.com/en-gb/game/rainbow-six/siege/news-updates/demo",
                            },
                            {
                                "source_id": "older_patch",
                                "role": "patch_fact",
                                "url": "https://www.ubisoft.com/en-gb/game/rainbow-six/siege/news-updates/older",
                            }
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "SOURCE_SETS_PATH", config_path)

    fetched: list[str] = []

    class FakeFetcher:
        def fetch(self, **kwargs):
            from datetime import UTC, datetime

            from siegescope.models import SourceDocument

            fetched.append(kwargs["source_id"])
            return SourceDocument(
                title="Patch",
                retrieved_at=datetime.now(UTC),
                content="A sufficiently long official patch note body.",
                **kwargs,
            )

    monkeypatch.setattr(cli, "OfficialSourceFetcher", FakeFetcher)

    result = cli._fetch_source_set("demo", update_limit=1)

    assert result.case_id == "r6-demo"
    assert result.documents[0].source_id == "patch"
    assert fetched == ["patch"]


def test_missing_source_set_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "sources.json"
    path.write_text('{"source_sets": {}}', encoding="utf-8")
    monkeypatch.setattr(cli, "SOURCE_SETS_PATH", path)

    with pytest.raises(cli.FetchError, match="未找到来源组"):
        cli._fetch_source_set("missing")
