# SiegeScope Agent

一个可以真实运行、适合在游戏 Agent 策划面试中展示的射击游戏竞品更新系统。

## 面试与架构材料

- [Agent 架构说明](handbook/agent-architecture.md)
- [Harness Engineering 说明](handbook/harness-engineering.md)

当前目录覆盖 Rainbow Six Siege、PUBG、Ready or Not、Counter-Strike 2、
Apex Legends、VALORANT 与 Delta Force。系统从白名单官方来源读取最近 N 次更新，
再依次调用三个由 `deepseek-v4-flash` 驱动的专业 Agent，生成带证据的中文策划简报。

## 最快使用方式：打开网页看板

第一次使用：

1. 双击 `setup.cmd`，等待环境安装完成。
2. 确保 Windows 用户环境变量中已经有 `DEEPSEEK_API_KEY`。
3. 双击 `run_web.cmd`。
4. 浏览器会自动打开 `http://127.0.0.1:8765`。
5. 看历史结果不消耗模型额度；需要抓取新版本时，再点击“生成 AI 简报”。

以后只需双击 `run_web.cmd`。网页每 3 秒刷新一次**本机任务状态和已有文件**，这个轮询不调用
DeepSeek；只有你确认“启动新扫描”时才会抓取官网并产生模型调用。

本机地址还兼容 Codex 内置浏览器的 Annotation（注释）模式：打开注释模式后，可以直接点击
页面元素留下反馈，再让 Codex 按反馈修改。

网页包含：

- 最近一次审核状态、原子事实、官方意图、策划判断和模型调用次数
- Source Scout → Extractor → Trend Analyst → Evidence Reviewer → Quality Gate 的实时阶段
- 一眼看懂、全部事实、官方意图、Agent 判断、趋势和审核轨迹六个独立标签页
- 官方来源链接、项目画像版本和历史运行切换
- 已接入 / 待接入的竞品范围，避免把规划能力误当成已实现能力

如需验证项目，双击 `run_tests.cmd`。

命令行演示仍然保留：双击 `run_demo.cmd`，完成后在 `reports` 与 `runs` 文件夹查看结果。

## 给同事看：局域网模式

双击 `run_web_lan.cmd`。启动窗口会显示：

- 同一局域网可访问的网址，例如 `http://192.168.x.x:8765`
- 本次临时生成的 12 位团队访问码

把网址和访问码发给同事即可。关闭启动窗口后服务停止；下次启动会生成新的访问码。

注意：

- 仅用于可信任的公司/家庭局域网，不要直接暴露到公网。
- Windows 防火墙第一次可能询问是否允许访问；只勾选受信任的专用网络。
- 同事可以浏览已有报告，也可以点击扫描；扫描按钮有费用确认，服务端同时只允许一个任务。
- LAN 模式继续启用严格的网页内容安全策略，因此不保证兼容 Codex 的页面注释层；需要注释时
  请使用本机 `http://127.0.0.1:8765`。
- 如需真正的公网团队系统，应再增加 HTTPS、正式账号权限和云端 Secret 管理，而不是复用此 LAN
  模式。

## 在 Codex / IDE 中通过 MCP 调用

项目现在也是一个标准的本地 STDIO MCP Server。它与网页、CLI 共用同一个 Agent 核心、画像和
运行历史，不会产生三套不一致的逻辑。

已暴露工具：

| MCP 工具 | 作用 | 是否调用模型 |
|---|---|---|
| `list_recent_runs` | 列出最近运行摘要 | 否 |
| `get_competitor_update` | 读取事实、意图、分析、审核与轨迹 | 否 |
| `get_run_report` | 读取可展示的 Markdown 简报 | 否 |
| `get_project_profile` | 读取当前长期项目画像 | 否 |
| `run_competitor_scan` | 重新抓取官网并运行三 Agent | 是，正常至少 3 次，上限可配 |

### Codex

如果把 `siegescope-agent` 文件夹作为项目打开，项目内的 `.codex/config.toml` 已经登记
`siegescope` MCP。完成 `setup.cmd` 后，重启 Codex/IDE 扩展，然后在 MCP 列表中确认
SiegeScope 已连接。

也可以在 Codex 的 **Settings → MCP servers → Add server** 中手动添加 STDIO Server：

- Command：`powershell.exe`
- Args：`-NoProfile -ExecutionPolicy Bypass -File <项目绝对路径>\run_mcp.ps1`
- Tool timeout：建议 900 秒，因为真实扫描可能需要几分钟

Codex 桌面端、CLI 和 IDE 扩展在同一台 Codex host 上共享 MCP 配置；项目级配置只在信任该
项目后生效。配置格式参考
[Codex MCP 官方文档](https://learn.chatgpt.com/docs/extend/mcp.md)。

### Cursor / 其他支持 MCP 的 IDE

把 `ide-config/mcp-config.example.json` 中的 `siegescope` 配置复制到 IDE 的 MCP 设置中。
若项目移动过，先把其中的绝对路径改成新位置。Codex TOML 示例也保存在
`ide-config/codex-config.example.toml`。

连接后可以直接对 IDE Agent 说：

> 先调用 `list_recent_runs`，再读取最新 SiegeScope 竞品更新，按事实、官方意图、Agent
> 推断三层给我摘要。不要启动新扫描。

需要新数据时：

> 调用 `run_competitor_scan` 扫描彩六最近 3 次更新；完成后告诉我事实数、审核状态和
> 报告位置。

`run_competitor_scan` 被标记为非只读、非幂等且会访问外部官网；Codex 配置会对这种写工具
提示确认。每个竞品有独立的跨进程扫描锁：不同竞品可以并行，同一竞品不会因网页与 MCP
同时点击而重复烧额度。

## 它为什么是 Multi-Agent

```mermaid
flowchart LR
    S["Ubisoft 官方 Patch Notes<br/>+ Designer's Notes"] --> E["Extractor Agent<br/>只提取事实与官方意图"]
    M["版本化项目画像<br/>CF 虚拟画像 v0.1"] --> A
    E --> A["Design Analyst Agent<br/>做迁移与适配分析"]
    A --> R["Evidence Reviewer Agent<br/>独立核验证据链"]
    R -->|"通过"| O["中文策划简报<br/>+ JSON 执行轨迹"]
    R -->|"Extractor 问题"| E
    R -->|"Analyst 问题"| A
```

它不是让多个 Agent 自由聊天。管理器由确定性程序实现：

- Reviewer 指出事实或证据问题时，Extractor 返工，Analyst 随后重算。
- Reviewer 只指出推断问题时，仅 Analyst 返工。
- Reviewer 每轮主动提出可执行问题，并只退回对应 Agent；自动返工最多三轮，仍不通过就标为“待人工复核”。
- 整次运行默认不设固定模型调用总数；单个版本的结构化输出异常最多重试三次，避免在同一失败上无限消耗。
- DeepSeek V4 默认会深度思考；本项目对结构化抽取显式关闭该模式，减少等待和输出费用。
- 模型返回的 JSON 必须通过本地结构校验；坏 JSON 可有限重试。
- 首个历史样本还配置了人工金标回归门（至少 30 条原子事实和关键实体覆盖），用来拦截漏项；
  未知的新版本不会机械套用固定数量。

## 三层输出边界

报告强制分开：

1. 已核验更新事实：before / after、官方来源、小节定位。
2. 官方设计意图：只来自 Designer's Notes，不能冒充玩家实际结果。
3. Agent 分析：必须引用存在的事实 ID，并注明置信度和迁移条件。

Bug Fix 默认进入附录，只有明显影响战术、武器行为或比赛规则时才进入主简报。

## 长期记忆怎么实现

这里的长期记忆不是聊天记录，而是
[`data/project_profiles.json`](data/project_profiles.json) 中的版本化项目画像。

- 程序每次启动都读取 `active_version`，不会依赖模型“记得”上一次聊天。
- 旧版本保留，可以回滚。
- Agent 只能读取画像和提出分析，不能发布或修改画像。
- 当前 v0.1 是可替换的 CF 经典爆破模式虚拟画像，不代表真实内部资料。

查看当前画像：

```powershell
.\.venv\Scripts\python.exe -m siegescope.cli profile show
```

修改画像：

1. 复制 `data/profile_draft.example.json` 并编辑内容。
2. 把 `version` 改成未使用的新版本，例如 `0.2`。
3. 发布：

```powershell
.\.venv\Scripts\python.exe -m siegescope.cli profile publish .\data\my_profile.json
```

回滚：

```powershell
.\.venv\Scripts\python.exe -m siegescope.cli profile rollback 0.1
```

## 如何继续增加游戏

来源组保存在 [`data/source_sets.json`](data/source_sets.json)。当前已经登记七个竞品的
官方来源，并为 Ubisoft 更新页、Steam News API 等来源设置 Host、Path 与参数白名单，
不会随意抓论坛内容。

后续添加新游戏时，应继续为每个官网实现独立的来源适配器和白名单，再在来源组中登记：

- `patch_fact`：版本更新、数值或规则变化
- `official_intent`：开发者说明、设计师笔记

这样可扩展来源，又不会让 Agent 自己决定访问未知网站。

## 输出在哪里

- `reports/`：可直接阅读和展示的中文策划简报
- `runs/`：可追溯的 JSON 结果和 Agent 执行轨迹
- `data/project_profiles.json`：长期项目画像及版本历史
- `data/source_sets.json`：竞品官方来源配置
- 网页 API：`/api/v1/status`、`/api/v1/runs`、`/api/v1/scans`

项目不保存 API Key，也不会把 Key 写入报告或轨迹。官方网页文本按“不可信输入”处理；Agent
没有浏览器或任意工具权限，只能分析程序传入的正文。

## 面试时可以这样介绍

> 我做了一个射击游戏竞品更新 Multi-Agent。它把官方 Patch Notes 和 Designer's Notes
> 分开处理：Extractor 负责事实与证据，Analyst 结合版本化项目画像做迁移分析，Reviewer
> 独立检查事实、官方意图和推断是否混淆。审核不通过会定向返工，最多三轮；单个版本的
> 格式异常也最多重试三次。它输出中文策划简报和完整执行轨迹，所以不只是聊天效果，而是可执行、可校验、
> 可扩展的 Agent 工作流。

## GitHub Pages 共享 Demo

生成一个不依赖本机服务、也不包含 DeepSeek 密钥的只读网页：

```powershell
.\.venv\Scripts\python.exe -m siegescope.demo_export --project-root . --output docs
```

`docs/` 会包含竞品目录、已审核简报、版本详情和 Markdown 报告。把仓库推送到
GitHub 的 `main` 分支后，`.github/workflows/pages.yml` 会自动发布 GitHub
Pages。共享 Demo 只能查看已经生成并审核的结果；实时抓取和生成仍需运行
SiegeScope Agent 服务，避免把模型密钥暴露在浏览器中。

## 当前版本边界

- 当前目录覆盖彩六、PUBG、Ready or Not、Counter-Strike 2、Apex Legends、
  VALORANT 与 Delta Force；共享 Demo 目前展示最近 5 次，完整服务可输入分析 1–50 次，
  实际可用数量取决于官方来源可获取的更新数。
- 已提供本机 / 局域网网页看板、STDIO MCP 和 GitHub Pages 只读 Demo；
  实时生成仍需 Agent 服务，定时扫描尚未接入云端。
- 网页“自动刷新”只轮询已有状态；它不是自动触发新的官网扫描。
- DeepSeek Flash 负责低成本分析；高风险结论仍保留人工复核。
- 官方页面结构变化时，来源适配器可能需要更新。
