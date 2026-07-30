from __future__ import annotations

import os

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ConfigError(RuntimeError):
    """Raised when required application configuration is unavailable."""


class AppConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    api_key: SecretStr
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-v4-flash"
    max_model_attempts: int = Field(default=3, ge=1, le=5)
    max_revision_rounds: int = Field(default=3, ge=0, le=3)

    @classmethod
    def from_environment(cls) -> AppConfig:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise ConfigError(
                "未找到 DEEPSEEK_API_KEY。请先运行 setup_deepseek_key.ps1，"
                "或在当前终端设置该环境变量。"
            )
        return cls(api_key=SecretStr(api_key))
