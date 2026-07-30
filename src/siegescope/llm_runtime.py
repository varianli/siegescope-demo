from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError


class ModelOutputError(RuntimeError):
    """Raised when the model repeatedly returns invalid structured output."""


class ModelOutputTruncatedError(ModelOutputError):
    """Raised when an overlong JSON response ends before closing."""


class ModelConnectionError(RuntimeError):
    """Raised when recoverable model transport failures exhaust retries."""


class CallBudgetExceeded(RuntimeError):
    """Raised before a model call would exceed the configured run budget."""


@dataclass
class CallBudget:
    max_calls: int | None = None
    used_calls: int = 0

    def consume(self) -> None:
        if self.max_calls is not None and self.used_calls >= self.max_calls:
            raise CallBudgetExceeded(
                f"本次运行已达到 {self.max_calls} 次模型调用上限，已停止以控制费用"
            )
        self.used_calls += 1


def run_validated_json[OutputT: BaseModel](
    *,
    invoke: Callable[[str], str],
    initial_prompt: str,
    output_model: type[OutputT],
    max_attempts: int,
    budget: CallBudget,
    prepare_payload: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    semantic_validator: Callable[[OutputT], None] | None = None,
    on_attempt: Callable[[int, int, int], None] | None = None,
    on_validation_error: Callable[[int, str, str], None] | None = None,
) -> OutputT:
    prompt = initial_prompt
    last_error = "unknown validation error"
    for attempt in range(1, max_attempts + 1):
        budget.consume()
        if on_attempt is not None:
            on_attempt(attempt, max_attempts, budget.used_calls)
        try:
            raw_output = invoke(prompt)
        except (
            APIConnectionError,
            APITimeoutError,
            InternalServerError,
            RateLimitError,
        ) as exc:
            if attempt >= max_attempts:
                raise ModelConnectionError(
                    f"模型连接连续 {max_attempts} 次失败，请稍后重试"
                ) from exc
            continue
        try:
            payload = _parse_json_object(raw_output)
            if prepare_payload is not None:
                payload = prepare_payload(payload)
            result = output_model.model_validate(payload)
            if semantic_validator is not None:
                semantic_validator(result)
            return result
        except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
            last_error = _safe_error_summary(exc)
            if on_validation_error is not None:
                on_validation_error(attempt, raw_output, last_error)
            if _looks_like_truncated_json(raw_output, exc):
                raise ModelOutputTruncatedError(
                    "模型 JSON 在输出上限处截断，需要缩小当前输入分段"
                ) from exc
            if attempt < max_attempts:
                prompt = (
                    f"{initial_prompt}\n\n"
                    "上一次输出未通过结构校验。请只返回修正后的 JSON 对象，"
                    f"不要解释。校验问题：{last_error}"
                )
    raise ModelOutputError(f"模型输出连续 {max_attempts} 次未通过结构校验：{last_error}")


def _looks_like_truncated_json(raw_output: str, error: Exception) -> bool:
    if not isinstance(error, json.JSONDecodeError):
        return False
    cleaned = raw_output.strip()
    if len(raw_output) < 20_000 or not cleaned.startswith(("{", "```")):
        return False
    if not cleaned.endswith(("}", "]", "```")):
        return True
    return error.pos >= len(cleaned) - 1_000


def _parse_json_object(raw_output: str) -> dict[str, Any]:
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise ValueError("empty model output")
    cleaned = raw_output.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL | re.I)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        payload = _loads_with_local_repair(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            raise
        payload = _loads_with_local_repair(cleaned[start : end + 1])
    if not isinstance(payload, dict):
        raise TypeError("top-level JSON value must be an object")
    return payload


def _loads_with_local_repair(value: str) -> Any:
    """Repair only common delimiter mistakes, then let schema validation decide."""

    candidate = value
    last_error: json.JSONDecodeError | None = None
    for _ in range(8):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            repaired = _repair_json_delimiter(candidate, exc)
            if repaired is None or repaired == candidate:
                raise
            candidate = repaired
    if last_error is not None:
        raise last_error
    return json.loads(candidate)


def _repair_json_delimiter(
    value: str,
    error: json.JSONDecodeError,
) -> str | None:
    if error.msg == "Expecting ',' delimiter" and 0 < error.pos < len(value):
        return f"{value[: error.pos]},{value[error.pos :]}"
    if error.msg == "Expecting property name enclosed in double quotes":
        cursor = error.pos - 1
        while cursor >= 0 and value[cursor].isspace():
            cursor -= 1
        if cursor >= 0 and value[cursor] == ",":
            return f"{value[:cursor]}{value[cursor + 1 :]}"
    return None


def _safe_error_summary(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = [
            f"{'.'.join(str(item) for item in error['loc'])}: {error['type']}"
            for error in exc.errors()[:6]
        ]
        return "; ".join(parts)
    return str(exc).replace("\n", " ")[:500]
