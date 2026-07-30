import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

import siegescope.deepseek_agents as module
from siegescope.config import AppConfig
from siegescope.deepseek_agents import (
    DeepSeekAgentRuntime,
    DeepSeekAnalyst,
    DeepSeekExtractor,
    DeepSeekReviewer,
)
from siegescope.llm_runtime import CallBudget
from siegescope.models import (
    AnalysisItem,
    AnalysisResult,
    Evidence,
    ExtractionResult,
    Fact,
    ProjectProfile,
    QualityGate,
    SourceBundle,
    SourceDocument,
)


def source_bundle() -> SourceBundle:
    return SourceBundle(
        case_id="r6-agent-test",
        documents=[
            SourceDocument(
                source_id="patch",
                role="patch_fact",
                url="https://www.ubisoft.com/en-gb/game/rainbow-six/siege/news-updates/patch",
                title="Patch",
                retrieved_at=datetime.now(UTC),
                content="Wamai cooldown changed from 40 to 20 seconds.",
            ),
            SourceDocument(
                source_id="notes",
                role="official_intent",
                url="https://www.ubisoft.com/en-gb/game/rainbow-six/siege/news-updates/notes",
                title="Notes",
                retrieved_at=datetime.now(UTC),
                content="We want Wamai to be more reactive.",
            ),
        ],
    )


def extraction() -> ExtractionResult:
    return ExtractionResult(
        summary_zh="事实摘要",
        facts=[
            Fact(
                id="F-001",
                category="balance",
                entity="Wamai",
                field="cooldown",
                before=40,
                after=20,
                evidence=[Evidence(source_id="patch", locator="WAMAI")],
            )
        ],
        official_intents=[],
    )


def profile() -> ProjectProfile:
    return ProjectProfile(
        project_id="cf-reference",
        version="0.1",
        name="CF虚拟画像",
        summary_zh="参考",
        core_rules=["爆破"],
        design_priorities=["枪法"],
        constraints=["虚拟"],
    )


def analysis() -> AnalysisResult:
    return AnalysisResult(
        executive_summary_zh="分析摘要",
        items=[
            AnalysisItem(
                id="A-001",
                title_zh="资源频率",
                conclusion_zh="提高持续存在感。",
                fact_ids=["F-001"],
                confidence="high",
            )
        ],
        known_fact_ids={"F-001"},
    )


def test_runtime_builds_three_agents_with_one_shared_budget() -> None:
    budget = CallBudget(max_calls=9)
    runtime = DeepSeekAgentRuntime(
        AppConfig(api_key=SecretStr("sk-test")),
        budget=budget,
    )

    assert runtime.extractor.budget is budget
    assert runtime.analyst.budget is budget
    assert runtime.reviewer.budget is budget
    assert runtime.extractor.agent.name == "Evidence Extractor"
    assert runtime.extractor.agent.model_settings.extra_body["thinking"]["type"] == "disabled"


def test_extractor_analyst_and_reviewer_validate_sdk_outputs(monkeypatch) -> None:
    outputs = iter(
        [
            json.dumps(
                {
                    "summary_zh": "事实摘要",
                    "facts": [
                        {
                            "id": "F-001",
                            "category": "balance",
                            "entity": "Wamai",
                            "field": "cooldown",
                            "before": 40,
                            "after": 20,
                            "evidence": [{"source_id": "patch", "locator": "WAMAI"}],
                            "display_group": "main",
                        }
                    ],
                    "official_intents": [],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "executive_summary_zh": "分析摘要",
                    "items": [
                        {
                            "id": "A-001",
                            "title_zh": "资源频率",
                            "conclusion_zh": "提高持续存在感。",
                            "fact_ids": ["F-001"],
                            "confidence": "high",
                            "transferability": "conditional",
                            "rationale_zh": "需验证技能系统差异。",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {"status": "pass", "summary_zh": "证据链通过", "issues": []},
                ensure_ascii=False,
            ),
        ]
    )

    prompts: list[str] = []

    def fake_run_sync(agent, prompt, max_turns):
        assert max_turns == 1
        assert "JSON" in prompt
        prompts.append(prompt)
        return SimpleNamespace(final_output=next(outputs))

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    budget = CallBudget(max_calls=3)
    agent_placeholder = SimpleNamespace(name="fake")
    extractor_agent = DeepSeekExtractor(
        agent=agent_placeholder,
        max_attempts=1,
        budget=budget,
    )
    analyst_agent = DeepSeekAnalyst(
        agent=agent_placeholder,
        max_attempts=1,
        budget=budget,
    )
    reviewer_agent = DeepSeekReviewer(
        agent=agent_placeholder,
        max_attempts=1,
        budget=budget,
    )

    extracted = extractor_agent.run(source_bundle(), ())
    analyzed = analyst_agent.run(extracted, profile(), (), source_bundle())
    reviewed = reviewer_agent.run(source_bundle(), extracted, analyzed)

    assert extracted.facts[0].id == "F-001"
    assert analyzed.items[0].fact_ids == ["F-001"]
    assert reviewed.status.value == "pass"
    assert budget.used_calls == 3
    assert "完整抽取本分段" in prompts[0]
    assert "最多 40 条" not in prompts[0]


def test_reviewer_does_not_invent_missing_intent_or_style_blockers(monkeypatch) -> None:
    captured_prompt = ""

    def fake_run_sync(agent, prompt, max_turns):
        nonlocal captured_prompt
        captured_prompt = prompt
        return SimpleNamespace(
            final_output=json.dumps(
                {"status": "pass", "summary_zh": "证据链通过", "issues": []},
                ensure_ascii=False,
            )
        )

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    patch_only = source_bundle().model_copy(
        update={
            "documents": [
                document
                for document in source_bundle().documents
                if document.role == "patch_fact"
            ]
        }
    )
    reviewer = DeepSeekReviewer(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    reviewer.run(patch_only, extraction(), analysis())

    assert "没有 role=official_intent" in captured_prompt
    assert "分类命名或语言风格问题不能判为 blocking" in captured_prompt


def test_extractor_maps_recent_updates_individually_and_merges_ids(monkeypatch) -> None:
    documents = [
        source_bundle().documents[0].model_copy(
            update={
                "source_id": f"patch_{index}",
                "title": f"Update {index}",
                "content": f"Version {index} changed value to {index}.",
            }
        )
        for index in range(1, 4)
    ]
    recent_bundle = source_bundle().model_copy(update={"documents": documents})
    outputs = iter(
        [
            json.dumps(
                {
                    "summary_zh": f"版本 {index} 摘要",
                    "facts": [
                        {
                            "id": "F-001",
                            "category": "balance",
                            "entity": f"Version {index}",
                            "field": "value",
                            "before": None,
                            "after": index,
                            "evidence": [
                                {
                                    "source_id": f"patch_{index}",
                                    "locator": f"Update {index}",
                                }
                            ],
                        }
                    ],
                    "official_intents": [],
                },
                ensure_ascii=False,
            )
            for index in range(1, 4)
        ]
    )
    prompts: list[str] = []

    def fake_run_sync(agent, prompt, max_turns):
        prompts.append(prompt)
        return SimpleNamespace(final_output=next(outputs))

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    budget = CallBudget(max_calls=6)
    progress: list[dict] = []
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=2,
        budget=budget,
    )
    agent.set_progress_callback(progress.append)

    result = agent.run(recent_bundle, ())

    assert [fact.id for fact in result.facts] == ["F-001", "F-002", "F-003"]
    assert [fact.evidence[0].source_id for fact in result.facts] == [
        "patch_1",
        "patch_2",
        "patch_3",
    ]
    assert len(prompts) == 3
    assert "Version 2 changed" not in prompts[0]
    assert "完整抽取本分段" in prompts[0]
    assert "最多 40 条" not in prompts[0]
    assert budget.used_calls == 3
    assert progress[-1]["source_completed"] == 3
    assert progress[-1]["model_calls_used"] == 3


def test_extraction_units_respect_requested_recent_update_count() -> None:
    documents = [
        source_bundle().documents[0].model_copy(
            update={
                "source_id": f"patch_{index}",
                "title": f"Update {index}",
                "content": f"Version {index} changed.",
            }
        )
        for index in range(1, 6)
    ]
    recent_bundle = source_bundle().model_copy(
        update={"documents": documents, "update_limit": 3}
    )

    units = module._extraction_units(recent_bundle)

    assert len(units) == 3
    assert [unit[0].source_id for unit in units] == [
        "patch_1",
        "patch_2",
        "patch_3",
    ]


def test_merge_keeps_all_facts_from_large_multi_update_fact_sets() -> None:
    results = []
    for update_index in range(1, 6):
        results.append(
            ExtractionResult(
                summary_zh=f"版本 {update_index}",
                facts=[
                    Fact(
                        id=f"F-{fact_index:03d}",
                        category="balance",
                        entity=f"Update {update_index}",
                        field=f"change_{fact_index}",
                        after=fact_index,
                        evidence=[
                            Evidence(
                                source_id=f"patch_{update_index}",
                                locator=f"Change {fact_index}",
                            )
                        ],
                    )
                    for fact_index in range(1, 31)
                ],
            )
        )

    merged = module._merge_extractions(results)

    assert len(merged.facts) == 150
    assert {
        source_id: sum(
            fact.evidence[0].source_id == source_id for fact in merged.facts
        )
        for source_id in {f"patch_{index}" for index in range(1, 6)}
    } == {f"patch_{index}": 30 for index in range(1, 6)}


def test_long_update_is_split_without_dropping_source_text() -> None:
    content = "".join(f"Section {index}: {'x' * 900}\n" for index in range(30))
    document = source_bundle().documents[0].model_copy(
        update={"title": "Very long patch", "content": content}
    )

    chunks = module._chunk_extraction_documents([document], max_chars=5_000)

    assert len(chunks) > 1
    assert "".join(chunk[0].content for chunk in chunks) == content
    assert all(chunk[0].source_id == document.source_id for chunk in chunks)


def test_extractor_bisects_only_the_chunk_that_hits_model_output_limit(
    monkeypatch,
) -> None:
    content = (
        f"LEFT_MARKER\n{'a' * 1_300}\n"
        f"RIGHT_MARKER\n{'b' * 1_300}"
    )
    long_bundle = source_bundle().model_copy(
        update={
            "documents": [
                source_bundle().documents[0].model_copy(
                    update={"content": content}
                )
            ]
        }
    )
    prompts: list[str] = []

    def valid_fact(entity: str, locator: str) -> str:
        return json.dumps(
            {
                "summary_zh": f"{entity} 摘要",
                "facts": [
                    {
                        "id": "F-001",
                        "category": "bug_fix",
                        "entity": entity,
                        "field": "status",
                        "before": None,
                        "after": "fixed",
                        "evidence": [
                            {"source_id": "patch", "locator": locator}
                        ],
                        "display_group": "appendix",
                    }
                ],
                "official_intents": [],
            },
            ensure_ascii=False,
        )

    def fake_run_sync(agent, prompt, max_turns):
        prompts.append(prompt)
        if "LEFT_MARKER" in prompt and "RIGHT_MARKER" in prompt:
            return SimpleNamespace(
                final_output='{"summary_zh":"x","facts":[' + (" " * 27_000)
            )
        if "LEFT_MARKER" in prompt:
            return SimpleNamespace(final_output=valid_fact("Left", "LEFT"))
        return SimpleNamespace(final_output=valid_fact("Right", "RIGHT"))

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    budget = CallBudget(max_calls=None)
    progress: list[dict] = []
    extractor = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=3,
        budget=budget,
    )
    extractor.set_progress_callback(progress.append)

    result = extractor.run(long_bundle, ())

    assert [fact.entity for fact in result.facts] == ["Left", "Right"]
    assert len(prompts) == 3
    assert budget.used_calls == 3
    assert any("分段 1/2" in item["current_source_title"] for item in progress)


def test_extractor_splits_aggregated_official_feed_into_update_units(
    monkeypatch,
) -> None:
    aggregated = source_bundle().documents[0].model_copy(
        update={
            "source_id": "feed",
            "title": "Recent updates",
            "content": (
                "## 2026-07-01 · Update A\nChanged A.\n\n"
                "## 2026-06-01 · Update B\nChanged B.\n\n"
                "## 2026-05-01 · Update C\nChanged C."
            ),
        }
    )
    feed_bundle = source_bundle().model_copy(update={"documents": [aggregated]})
    outputs = iter(
        [
            json.dumps(
                {
                    "summary_zh": f"摘要 {index}",
                    "facts": [
                        {
                            "id": "F-001",
                            "category": "patch",
                            "entity": f"Update {index}",
                            "field": "change",
                            "before": None,
                            "after": "changed",
                            "evidence": [
                                {"source_id": "feed", "locator": f"Update {index}"}
                            ],
                        }
                    ],
                    "official_intents": [],
                },
                ensure_ascii=False,
            )
            for index in ("A", "B", "C")
        ]
    )
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(final_output=next(outputs)),
    )
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=3),
    )

    result = agent.run(feed_bundle, ())

    assert len(result.facts) == 3
    assert {fact.evidence[0].source_id for fact in result.facts} == {"feed"}
    assert [fact.update_key for fact in result.facts] == [
        "2026-07-01",
        "2026-06-01",
        "2026-05-01",
    ]


def test_extractor_retries_only_the_invalid_update_unit(monkeypatch) -> None:
    documents = [
        source_bundle().documents[0].model_copy(
            update={
                "source_id": f"patch_{index}",
                "title": f"Update {index}",
                "content": f"Version {index} changed.",
            }
        )
        for index in range(1, 4)
    ]
    recent_bundle = source_bundle().model_copy(update={"documents": documents})

    def payload(index: int) -> str:
        return json.dumps(
            {
                "summary_zh": f"摘要 {index}",
                "facts": [
                    {
                        "id": "F-001",
                        "category": "patch",
                        "entity": f"Update {index}",
                        "field": "change",
                        "before": None,
                        "after": "changed",
                        "evidence": [
                            {
                                "source_id": f"patch_{index}",
                                "locator": f"Update {index}",
                            }
                        ],
                    }
                ],
                "official_intents": [],
            },
            ensure_ascii=False,
        )

    outputs = iter([payload(1), "{}", payload(2), payload(3)])
    prompts: list[str] = []

    def fake_run_sync(agent, prompt, max_turns):
        prompts.append(prompt)
        return SimpleNamespace(final_output=next(outputs))

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    failures: list[dict] = []
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=2,
        budget=CallBudget(max_calls=6),
    )
    agent.set_failure_recorder(failures.append)

    result = agent.run(recent_bundle, ())

    assert len(result.facts) == 3
    assert sum("Version 1 changed" in prompt for prompt in prompts) == 1
    assert sum("Version 2 changed" in prompt for prompt in prompts) == 2
    assert sum("Version 3 changed" in prompt for prompt in prompts) == 1
    assert failures[0]["source_id"] == "patch_2"


def test_agent_rejects_non_text_sdk_output(monkeypatch) -> None:
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(final_output={"not": "text"}),
    )
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    try:
        agent.run(source_bundle(), ())
    except module.ModelOutputError as exc:
        assert "没有返回文本" in str(exc)
    else:
        raise AssertionError("expected ModelOutputError")


def test_historical_gate_rejects_incomplete_extraction(monkeypatch) -> None:
    payload = {
        "summary_zh": "不完整事实",
        "facts": [
            {
                "id": "F-001",
                "category": "balance",
                "entity": "Wamai",
                "field": "cooldown",
                "before": 40,
                "after": 20,
                "evidence": [{"source_id": "patch", "locator": "WAMAI"}],
            }
        ],
        "official_intents": [],
    }
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(
            final_output=json.dumps(payload, ensure_ascii=False)
        ),
    )
    gated_bundle = source_bundle().model_copy(
        update={
            "quality_gate": QualityGate(
                min_fact_count=2,
                required_terms=["mouse"],
            )
        }
    )
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    with pytest.raises(module.ModelOutputError, match="quality gate"):
        agent.run(gated_bundle, ())


def test_extractor_deterministically_removes_vague_non_actionable_fact(
    monkeypatch,
) -> None:
    payload = {
        "summary_zh": "包含一条模糊描述",
        "facts": [
            {
                "id": "F-001",
                "category": "mode",
                "entity": "Matchmaking",
                "field": "configuration",
                "before": None,
                "after": "tweaked to better reflect skill level",
                "evidence": [{"source_id": "patch", "locator": "MATCHMAKING"}],
            },
            {
                "id": "F-002",
                "category": "balance",
                "entity": "Wamai",
                "field": "cooldown",
                "before": 40,
                "after": 20,
                "evidence": [{"source_id": "patch", "locator": "WAMAI"}],
            },
        ],
        "official_intents": [
            {
                "id": "I-001",
                "summary_zh": "强化持续存在感。",
                "fact_ids": ["F-002"],
                "evidence": [{"source_id": "notes", "locator": "WAMAI"}],
            }
        ],
    }
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(
            final_output=json.dumps(payload, ensure_ascii=False)
        ),
    )
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    result = agent.run(source_bundle(), ())

    assert [fact.id for fact in result.facts] == ["F-001"]
    assert result.official_intents[0].fact_ids == ["F-001"]


def test_extractor_drops_intents_without_an_official_intent_source(monkeypatch) -> None:
    patch_only_bundle = source_bundle().model_copy(
        update={
            "documents": [
                source_bundle().documents[0].model_copy(
                    update={"role": "patch_fact"}
                )
            ]
        }
    )
    payload = {
        "summary_zh": "完成补丁事实抽取",
        "facts": [
            {
                "id": "F-001",
                "category": "rules",
                "entity": "C4",
                "field": "damage_preview",
                "before": None,
                "after": "updated",
                "evidence": [{"source_id": "patch", "locator": "GAMEPLAY"}],
            }
        ],
        "official_intents": [
            {
                "id": "I-001",
                "summary_zh": "模型自行猜测的设计意图",
                "fact_ids": ["F-001"],
                "evidence": [{"source_id": "patch", "locator": "GAMEPLAY"}],
            }
        ],
    }
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(
            final_output=json.dumps(payload, ensure_ascii=False)
        ),
    )
    agent = DeepSeekExtractor(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    result = agent.run(patch_only_bundle, ())

    assert result.official_intents == []


def test_analyst_cannot_reference_appendix_bug_facts(monkeypatch) -> None:
    result_with_bug = extraction().model_copy(deep=True)
    result_with_bug.facts.append(
        Fact(
            id="F-099",
            category="bug_fix",
            entity="Voice chat",
            field="microphone",
            before=None,
            after="fixed",
            evidence=[Evidence(source_id="patch", locator="BUG FIXES")],
            display_group="appendix",
        )
    )
    output = {
        "executive_summary_zh": "分析摘要",
        "items": [
            {
                "id": "A-001",
                "title_zh": "资源频率",
                "conclusion_zh": "提高持续存在感。",
                "fact_ids": ["F-001"],
                "confidence": "high",
                "transferability": "conditional",
            }
        ],
    }

    def fake_run_sync(agent, prompt, max_turns):
        assert '"F-099"' not in prompt
        return SimpleNamespace(final_output=json.dumps(output, ensure_ascii=False))

    monkeypatch.setattr(module.Runner, "run_sync", fake_run_sync)
    agent = DeepSeekAnalyst(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )

    analyzed = agent.run(result_with_bug, profile(), (), source_bundle())

    assert analyzed.items[0].fact_ids == ["F-001"]


def test_analyst_normalizes_trend_direction_and_caps_fact_references(
    monkeypatch,
) -> None:
    facts = [
        Fact(
            id=f"F-{index:03d}",
            category="balance",
            entity=f"Entity {index}",
            field="value",
            after=index,
            evidence=[Evidence(source_id="patch", locator=f"Change {index}")],
        )
        for index in range(1, 41)
    ]
    large_extraction = ExtractionResult(
        summary_zh="大量事实",
        facts=facts,
    )
    output = {
        "executive_summary_zh": "分析摘要",
        "items": [
            {
                "id": "A-001",
                "title_zh": "整体方向",
                "conclusion_zh": "竞技规则持续强化。",
                "fact_ids": ["F-001"],
                "confidence": "high",
                "transferability": "conditional",
            }
        ],
        "trend_summary_zh": "持续加强竞技平衡。",
        "trend_signals": [
            {
                "dimension": "competitive_balance",
                "label_zh": "竞技平衡",
                "direction": "increasing",
                "summary_zh": "多个版本连续调整。",
                "fact_ids": [f"F-{index:03d}" for index in range(1, 36)],
                "update_count": 8,
            }
        ],
    }
    monkeypatch.setattr(
        module.Runner,
        "run_sync",
        lambda agent, prompt, max_turns: SimpleNamespace(
            final_output=json.dumps(output, ensure_ascii=False)
        ),
    )
    agent = DeepSeekAnalyst(
        agent=SimpleNamespace(name="fake"),
        max_attempts=1,
        budget=CallBudget(max_calls=1),
    )
    recent_bundle = source_bundle().model_copy(update={"update_limit": 5})

    analyzed = agent.run(large_extraction, profile(), (), recent_bundle)

    assert analyzed.trend_signals[0].direction == "strengthening"
    assert len(analyzed.trend_signals[0].fact_ids) == 30
    assert analyzed.trend_signals[0].update_count == 5
