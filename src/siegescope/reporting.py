from __future__ import annotations

from siegescope.models import ProjectProfile, SourceBundle, WorkflowResult


def render_markdown_report(
    result: WorkflowResult,
    source_bundle: SourceBundle,
    profile: ProjectProfile,
) -> str:
    status = "自动审核通过" if result.status == "passed" else "待人工复核"
    lines = [
        f"# SiegeScope 竞品更新简报：{result.case_id}",
        "",
        f"> 状态：**{status}** · 自动修订 {result.revision_rounds} 轮 · "
        f"项目画像：{profile.name} v{profile.version}",
        ">",
        "> 本报告由 AI 辅助生成。事实层以所列官方来源为依据；"
        "分析与迁移判断属于 Agent 推断，发布前仍建议人工确认。",
        "",
        "## 执行摘要",
        "",
        result.analysis.executive_summary_zh,
        "",
        "## 1. 已核验更新事实",
        "",
        "| ID | 类别 | 对象 / 字段 | 改动前 | 改动后 | 证据 |",
        "|---|---|---|---|---|---|",
    ]
    main_facts = [fact for fact in result.extraction.facts if fact.display_group == "main"]
    appendix_facts = [fact for fact in result.extraction.facts if fact.display_group == "appendix"]
    for fact in main_facts:
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(fact.id),
                    _cell(fact.category),
                    _cell(f"{fact.entity} / {fact.field}"),
                    _cell(_value(fact.before)),
                    _cell(_value(fact.after)),
                    _cell(_evidence(fact.evidence)),
                ]
            )
            + " |"
        )
    if not main_facts:
        lines.append("| — | — | — | — | — | 无主简报事实 |")

    lines.extend(["", "## 2. 官方设计意图", ""])
    if result.extraction.official_intents:
        for intent in result.extraction.official_intents:
            lines.extend(
                [
                    f"### {intent.id}",
                    "",
                    intent.summary_zh,
                    "",
                    f"- 关联事实：{', '.join(intent.fact_ids)}",
                    f"- 官方证据：{_evidence(intent.evidence)}",
                    "",
                ]
            )
    else:
        lines.extend(["本次来源未抽取到可核验的官方设计意图。", ""])

    lines.extend(["## 3. Agent 分析与迁移判断", ""])
    for item in result.analysis.items:
        lines.extend(
            [
                f"### {item.id} · {item.title_zh}",
                "",
                item.conclusion_zh,
                "",
                f"- 依据事实：{', '.join(item.fact_ids)}",
                f"- 置信度：{item.confidence}",
                f"- 迁移判断：{item.transferability}",
            ]
        )
        if item.rationale_zh:
            lines.append(f"- 画像适配理由：{item.rationale_zh}")
        lines.append("")

    lines.extend(["## 4. 跨版本趋势", ""])
    if result.analysis.trend_summary_zh and result.analysis.trend_signals:
        lines.extend([result.analysis.trend_summary_zh, ""])
        for signal in result.analysis.trend_signals:
            lines.extend(
                [
                    f"### {signal.label_zh} · {signal.direction}",
                    "",
                    signal.summary_zh,
                    "",
                    f"- 覆盖更新：{signal.update_count} 次",
                    f"- 依据事实：{', '.join(signal.fact_ids)}",
                    "",
                ]
            )
    else:
        lines.extend(["本次来源不足以形成经审核的跨版本趋势。", ""])

    lines.extend(
        [
            "## 5. 证据审核",
            "",
            f"- 结果：{result.review.status.value}",
            f"- 摘要：{result.review.summary_zh}",
        ]
    )
    for issue in result.review.issues:
        lines.append(
            f"- [{issue.severity}] {issue.target}/{issue.code}：{issue.message_zh} "
            f"（{', '.join(issue.related_ids)}）"
        )

    if appendix_facts:
        lines.extend(
            [
                "",
                "## 附录 A：Bug Fix 与次要改动",
                "",
                "| ID | 对象 / 字段 | 改动前 | 改动后 | 证据 |",
                "|---|---|---|---|---|",
            ]
        )
        for fact in appendix_facts:
            lines.append(
                "| "
                + " | ".join(
                    [
                        _cell(fact.id),
                        _cell(f"{fact.entity} / {fact.field}"),
                        _cell(_value(fact.before)),
                        _cell(_value(fact.after)),
                        _cell(_evidence(fact.evidence)),
                    ]
                )
                + " |"
            )

    lines.extend(["", "## 来源", ""])
    for document in source_bundle.documents:
        lines.append(f"- [{document.title}]({document.url})（{document.role}）")

    lines.extend(["", "## 执行轨迹", ""])
    for event in result.trace:
        lines.append(f"- round {event.round} · {event.stage}/{event.action}：{event.summary_zh}")
    lines.append("")
    return "\n".join(lines)


def _evidence(items: list) -> str:
    return "；".join(f"[{item.source_id} · {item.locator}]" for item in items)


def _value(value: object) -> str:
    return "未披露" if value is None else str(value)


def _cell(value: str) -> str:
    return value.replace("|", r"\|").replace("\n", " ")
