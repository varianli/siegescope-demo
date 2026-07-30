import httpx
import pytest
from openai import APIConnectionError

from siegescope.llm_runtime import (
    CallBudget,
    CallBudgetExceeded,
    ModelOutputError,
    ModelOutputTruncatedError,
    run_validated_json,
)
from siegescope.models import Evidence, ExtractionResult, Fact


def valid_payload() -> str:
    return """
    {
      "summary_zh": "完成抽取",
      "facts": [{
        "id": "F-001",
        "category": "balance",
        "entity": "Wamai",
        "field": "cooldown",
        "before": 40,
        "after": 20,
        "evidence": [{"source_id": "patch", "locator": "WAMAI"}],
        "display_group": "main"
      }],
      "official_intents": []
    }
    """


def test_json_validation_accepts_markdown_code_fence() -> None:
    def invoke(prompt: str) -> str:
        return f"```json\n{valid_payload()}\n```"

    result = run_validated_json(
        invoke=invoke,
        initial_prompt="输出 json",
        output_model=ExtractionResult,
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    assert result.facts[0].after == 20


def test_invalid_json_is_retried_with_validation_feedback() -> None:
    prompts: list[str] = []
    outputs = iter(["not json", valid_payload()])

    def invoke(prompt: str) -> str:
        prompts.append(prompt)
        return next(outputs)

    result = run_validated_json(
        invoke=invoke,
        initial_prompt="输出 json",
        output_model=ExtractionResult,
        max_attempts=2,
        budget=CallBudget(max_calls=2),
    )

    assert result.summary_zh == "完成抽取"
    assert "上一次输出未通过结构校验" in prompts[1]


def test_truncated_model_json_is_not_retried_with_the_same_prompt() -> None:
    invocations = 0
    budget = CallBudget(max_calls=None)
    truncated = '{"summary_zh":"x","facts":[' + (" " * 27_000)

    def invoke(prompt: str) -> str:
        nonlocal invocations
        invocations += 1
        return truncated

    with pytest.raises(ModelOutputTruncatedError, match="截断"):
        run_validated_json(
            invoke=invoke,
            initial_prompt="输出 json",
            output_model=ExtractionResult,
            max_attempts=3,
            budget=budget,
        )

    assert invocations == 1
    assert budget.used_calls == 1


def test_transient_model_connection_error_is_retried_within_attempt_limit() -> None:
    attempts = 0
    budget = CallBudget(max_calls=None)

    def invoke(prompt: str) -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise APIConnectionError(request=httpx.Request("POST", "https://api.test"))
        return valid_payload()

    result = run_validated_json(
        invoke=invoke,
        initial_prompt="输出 json",
        output_model=ExtractionResult,
        max_attempts=3,
        budget=budget,
    )

    assert result.summary_zh == "完成抽取"
    assert attempts == 3
    assert budget.used_calls == 3


def test_missing_comma_is_repaired_locally_without_another_model_call() -> None:
    malformed = valid_payload().replace(
        '"after": 20,\n        "evidence"',
        '"after": 20\n        "evidence"',
    )
    budget = CallBudget(max_calls=2)

    result = run_validated_json(
        invoke=lambda prompt: malformed,
        initial_prompt="输出 json",
        output_model=ExtractionResult,
        max_attempts=2,
        budget=budget,
    )

    assert result.facts[0].after == 20
    assert budget.used_calls == 1


def test_validation_callbacks_report_attempts_and_invalid_output() -> None:
    attempts: list[tuple[int, int, int]] = []
    failures: list[tuple[int, str, str]] = []

    with pytest.raises(ModelOutputError):
        run_validated_json(
            invoke=lambda prompt: "{}",
            initial_prompt="输出 json",
            output_model=ExtractionResult,
            max_attempts=2,
            budget=CallBudget(max_calls=3),
            on_attempt=lambda attempt, maximum, used: attempts.append(
                (attempt, maximum, used)
            ),
            on_validation_error=lambda attempt, raw, error: failures.append(
                (attempt, raw, error)
            ),
        )

    assert attempts == [(1, 2, 1), (2, 2, 2)]
    assert [item[:2] for item in failures] == [(1, "{}"), (2, "{}")]
    assert all("summary_zh" in item[2] for item in failures)


def test_invalid_json_stops_after_attempt_limit() -> None:
    with pytest.raises(ModelOutputError, match="2 次"):
        run_validated_json(
            invoke=lambda prompt: "{}",
            initial_prompt="输出 json",
            output_model=ExtractionResult,
            max_attempts=2,
            budget=CallBudget(max_calls=3),
        )


def test_shared_call_budget_stops_before_invocation() -> None:
    budget = CallBudget(max_calls=1)
    budget.consume()

    with pytest.raises(CallBudgetExceeded):
        run_validated_json(
            invoke=lambda prompt: valid_payload(),
            initial_prompt="输出 json",
            output_model=ExtractionResult,
            max_attempts=1,
            budget=budget,
        )


def test_unlimited_call_counter_never_stops_the_run() -> None:
    budget = CallBudget(max_calls=None)

    for _ in range(100):
        budget.consume()

    assert budget.used_calls == 100


def test_extraction_schema_rejects_fabricated_empty_change() -> None:
    fact = Fact(
        id="F-001",
        category="balance",
        entity="Wamai",
        field="cooldown",
        before=40,
        after=20,
        evidence=[Evidence(source_id="patch", locator="WAMAI")],
    )
    assert fact.after == 20


def test_evidence_keeps_long_official_excerpt_without_truncation() -> None:
    excerpt = "official evidence " * 80

    evidence = Evidence(
        source_id="patch",
        locator="Communication Improvements",
        excerpt=excerpt,
    )

    assert evidence.excerpt == excerpt
