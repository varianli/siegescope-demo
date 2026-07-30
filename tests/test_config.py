import pytest

from siegescope.config import AppConfig, ConfigError


def test_config_requires_deepseek_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    with pytest.raises(ConfigError, match="DEEPSEEK_API_KEY"):
        AppConfig.from_environment()


def test_config_repr_hides_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-sensitive")

    config = AppConfig.from_environment()

    assert "sk-sensitive" not in repr(config)
    assert config.model == "deepseek-v4-flash"
    assert config.max_revision_rounds == 3
