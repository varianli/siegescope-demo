# SiegeScope Agent 架构说明

## 一句话定位

SiegeScope 不是一个“把网页丢给大模型总结”的聊天机器人，而是一条面向射击游戏竞品更新的、证据可追溯的 Multi-Agent 情报流水线：

> 从官方更新源发现版本，逐版本抽取原子事实，跨版本判断更新趋势，再由独立 Reviewer 审核证据与边界，最终输出网页简报、Markdown 报告、运行轨迹和 MCP 数据接口。

## 系统结构

```mermaid
flowchart TD
    A["官方来源目录<br/>白名单与最近 N 次更新"] --> B["Source Scout<br/>本地确定性程序"]
    B --> C["清洗后的 SourceBundle<br/>正文、来源 ID、日期、URL"]
    C --> D["Extractor Agent<br/>事实与官方意图"]
    D --> E["Trend Analyst Agent<br/>趋势与项目适配"]
    E --> F["Evidence Reviewer Agent<br/>证据和边界审核"]
    F -->|"PASS"| G["Quality Gate<br/>保存结构化结果"]
    F -->|"Extractor 问题"| D
    F -->|"Analyst 问题"| E
    D --> H["Facts<br/>before / after / evidence / update_key"]
    E --> I["Analysis<br/>引用 Fact ID"]
    G --> J["JSON Run + Markdown Report"]
    J --> K["Web Dashboard"]
    J --> L["MCP Server"]
    J --> M["GitHub Pages Demo"]
    N["版本化项目画像<br/>Long-term Memory"] --> E
```

## 五个执行节点

### 01 Source Scout：来源侦察

性质：本地确定性程序，不调用模型。

职责：

- 只允许配置过的官方域名和更新路径；
- 读取各竞品最近 N 次更新；
- 处理 Steam News API、HTML 页面等不同来源形态；
- 抽取正文、标题、发布日期和来源 ID；
- 对来源去重并形成 `SourceBundle`；
- 网络失败最多尝试 3 次。

为什么不用模型：

- 域名校验、URL 过滤、日期排序和去重都是确定性任务；
- 用代码完成更便宜、更快，也更不容易被网页内容误导；
- 网页正文被当作不可信数据，不能向 Agent 发出指令。

### 02 Extractor Agent：事实抽取

模型：DeepSeek，通过 OpenAI Agents SDK 兼容接口调用。

职责：

- 按版本、按分段读取官方正文；
- 把长更新拆成原子事实；
- 区分 `patch_fact` 与 `official_intent`；
- 输出 `before`、`after`、`entity`、`field`、证据定位；
- 为每条事实写入 `update_key`，保证事实准确归属于具体版本；
- 普通 Bug 默认进入 appendix，战术、规则、武器行为等主要变化进入主简报。

关键约束：

- 官方没有写旧值时，`before` 必须为 `null`；
- 不允许从 `after` 反推旧状态；
- 一条 Fact 只能描述一个对象的一个字段变化；
- 所有事实必须附官方 `source_id` 与页面定位信息。

### 03 Trend Analyst Agent：趋势与项目适配

输入：

- Extractor 已抽取的事实；
- 版本化的项目画像；
- Reviewer 上一轮反馈；
- 官方来源元数据。

职责：

- 比较多次更新，而不是只总结单篇 Patch Notes；
- 提炼竞技平衡、电竞化、上手体验、稳定性、长线运营等趋势；
- 判断对参照项目的适用性：`transferable`、`conditional` 或 `not_transferable`；
- 每条结论必须引用真实存在的 Fact ID；
- 明确区分事实、官方意图和 Agent 推断。

当前项目画像是可替换的 CF 经典爆破模式虚拟画像。画像采用版本化存储，更新后不会覆盖旧版本。

### 04 Evidence Reviewer Agent：独立审核

职责：

- 检查事实是否有官方证据；
- 检查 `before/after` 是否存在臆造；
- 检查官方意图是否被误写成玩家结果；
- 检查分析和趋势是否引用了存在的 Fact ID；
- 检查单条 Fact 是否仍然合并了多个变化；
- 检查单次更新是否被夸大成长期趋势。

Reviewer 不负责润色，也不直接改结果。它只输出：

- `pass`：通过；
- `revise + target=extractor`：退回事实抽取；
- `revise + target=analyst`：退回趋势分析。

### 05 Quality Gate：质量门禁

性质：本地确定性编排器。

职责：

- 根据 Reviewer 的 `target` 定向返工；
- Extractor 返工后，Analyst 必须基于新事实重新运行；
- 自动返工最多 3 轮；
- 3 轮后仍不通过则标记 `manual_review`；
- 保存每个阶段的时间、动作、轮次和摘要；
- 对轨迹中的模型密钥进行脱敏。

## Agent Loop 如何运行

```text
首次执行
  Extractor → Analyst → Reviewer
                         │
                         ├─ PASS → 保存报告
                         │
                         ├─ Extractor 有问题
                         │    → Extractor 修订
                         │    → Analyst 重新分析
                         │    → Reviewer 复核
                         │
                         └─ Analyst 有问题
                              → Analyst 修订
                              → Reviewer 复核

最多自动返工 3 轮 → 仍失败则转人工复核
```

这里的“循环”不是重复发送同一个 Prompt。每次返工都会携带 Reviewer 给出的结构化问题、目标 Agent 和相关 Fact/Analysis ID。

## 数据与长期记忆

| 数据层 | 内容 | 持久化方式 |
|---|---|---|
| 来源目录 | 竞品、官方地址、最近版本 | `data/competitor_catalog.json` |
| 来源配置 | 白名单、抓取方式、Source Set | `data/source_sets.json` |
| 项目画像 | 参照项目目标、限制、版本 | `data/project_profiles.json` |
| 运行结果 | 事实、分析、审核、轨迹 | `runs/*.json` |
| 人类报告 | 可阅读简报 | `reports/*.md` |
| 失败证据 | 模型错误与失败阶段 | `runs/failures/*.jsonl` |

“长期记忆”不是让模型自己记住聊天，而是把稳定信息保存成可版本控制、可读取、可回滚的数据，再在每次运行时显式注入。

## 对外交付方式

| 入口 | 适合谁 | 能否重新生成 |
|---|---|---|
| Web Dashboard | 策划、产品、面试演示 | 完整服务可以 |
| CLI | 开发和批处理 | 可以 |
| MCP Server | Codex、Cursor 等 IDE | 可以 |
| GitHub Pages | 同事和面试官快速查看 | 只读 |
| JSON / Markdown | 二次加工与审计 | 不直接生成 |

## 这为什么算 Multi-Agent

它不是因为页面上画了五个框才叫 Multi-Agent，而是因为：

1. Extractor、Analyst、Reviewer 有不同目标、Prompt、温度和输出模型；
2. Reviewer 与作者角色分离，减少自我审核偏差；
3. Agent 之间通过结构化结果和审核问题通信；
4. 本地 Orchestrator 决定执行顺序、返工目标和退出条件；
5. 每一步都有可追溯的输入、输出与运行轨迹。

Source Scout 和 Quality Gate 虽然显示在 Agent Loop 中，但它们刻意使用确定性代码实现。这样比强行让所有步骤都调用 LLM 更可靠。

## 当前运行实例

已验证的 Ready or Not 最近 5 次更新运行：

- 5 个版本全部完成；
- 共得到 611 条原子事实；
- 每条事实通过 `update_key` 定位到具体版本；
- 完整流程使用 25 次模型调用；
- Reviewer 审核通过；
- v1.4.2 可单独展开 14 条问题修复。

## 面试时的 90 秒讲法

> 我做的是一个射击游戏竞品更新 Agent。它不会直接把 Patch Notes 丢给模型做一段摘要，而是先由本地 Source Scout 从白名单官方来源读取最近 N 次更新，再让 Extractor 按版本和分段抽取原子事实，每条事实都保留 before、after、来源和页面定位。Trend Analyst 会跨多个版本判断竞品是在强化竞技平衡、电竞化还是稳定性，并结合一个版本化项目画像判断哪些设计可以迁移。最后由独立 Evidence Reviewer 检查证据、事实和推断有没有混淆，发现问题就定向退回对应 Agent，最多自动返工 3 轮。结果会同时输出到网页、Markdown、JSON 和 MCP。我的重点不是只把模型接进来，而是用 Harness Engineering 把来源、结构、状态、重试、审核和评测都约束起来，让 Agent 的结果可复核、可恢复、也能控制成本。

