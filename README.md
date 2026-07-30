# SiegeScope Agent

一个可持续运行的射击游戏竞品更新情报系统。

当前目录覆盖 Rainbow Six Siege、PUBG、Ready or Not、Counter-Strike 2、
Apex Legends、VALORANT 与 Delta Force。系统从白名单官方来源读取最近 N 次更新，
再依次调用三个由 `deepseek-v4-flash` 驱动的专业 Agent，生成带证据的中文策划简报。

## 系统架构

SiegeScope 不是把整篇 Patch Notes 交给模型做一次摘要，而是把竞品情报拆成一条
**确定性数据管线 + 三个专业 Agent + 质量门禁**组成的工作流。

详细文档：

- [Agent 架构说明](handbook/agent-architecture.md)
- [Harness Engineering 说明](handbook/harness-engineering.md)

```mermaid
flowchart TD
    A["白名单官方来源<br/>Patch Notes / Designer's Notes"] --> B["01 Source Scout<br/>抓取、清洗、去重、版本排序"]
    B --> C["SourceBundle<br/>标题、日期、正文、URL、Source ID"]
    C --> D["02 Extractor Agent<br/>逐版本抽取原子事实与官方意图"]
    D --> E["03 Trend Analyst Agent<br/>跨版本趋势与项目适配分析"]
    P["版本化项目画像<br/>目标、规则、优先级、限制"] --> E
    E --> F["04 Evidence Reviewer Agent<br/>证据、归属与推断边界审核"]
    F -->|"通过"| G["05 Quality Gate<br/>Schema 校验、持久化、发布"]
    F -->|"事实或证据问题"| D
    F -->|"趋势或推断问题"| E
    G --> H["Run JSON + Markdown 报告"]
    H --> I["Web Dashboard"]
    H --> J["STDIO MCP"]
    H --> K["GitHub Pages 静态快照"]
```

### 五个执行节点

| 节点 | 实现方式 | 核心职责 | 为什么这样设计 |
|---|---|---|---|
| Source Scout | 确定性程序，不调用模型 | 校验白名单、抓取官网、正文清洗、版本排序和去重 | URL、安全和排序问题应由代码确定，不交给模型猜 |
| Extractor | LLM Agent | 按版本和语义分段抽取 `before / after / evidence / update_key` | 把长更新拆成可核验的原子事实 |
| Trend Analyst | LLM Agent | 比较多次更新，判断平衡、电竞化、体验与运营趋势 | 趋势结论必须引用已存在的 Fact ID |
| Evidence Reviewer | 独立 LLM Agent | 检查事实归属、证据链和推断越界 | 作者与审核者分离，避免同一 Agent 自证正确 |
| Quality Gate | 确定性编排器 | 校验 Schema、定向返工、保存轨迹和控制退出 | 保证坏 JSON 或未通过审核的结果不会直接发布 |

页面虽然展示五个节点，但真正调用模型的是 Extractor、Trend Analyst 和 Evidence Reviewer。
Source Scout 与 Quality Gate 刻意使用确定性代码，因此“抓取、排序、去重、状态轮询、保存文件”
不会消耗 DeepSeek 调用。

### Agent Loop 如何处理错误

- Reviewer 发现事实、版本归属或证据问题时，只退回 Extractor；事实改变后 Analyst 会重新计算。
- Reviewer 发现趋势或迁移判断问题时，只退回 Trend Analyst，不必重新抓取和抽取。
- 每轮反馈都包含目标 Agent、问题代码和关联 ID，不是把同一 Prompt 原样重跑。
- Agent Loop 最多自动返工 3 轮；仍不通过则进入人工复核，避免无限循环。
- 单个版本的 JSON 或 Schema 异常最多修复 3 次；已完成版本会保留，不从第一个版本重新开始。
- 整次运行不设置固定模型调用总数，避免长 Patch Notes 因全局额度被中途截断。

### 输出为什么可以追溯

报告强制分成三层：

1. **已核验事实**：具体对象、字段、改动前后、版本归属、官方来源和页面定位。
2. **官方设计意图**：仅在官方明确说明时记录，不能替代真实玩家效果。
3. **Agent 分析**：趋势与项目适配判断，必须引用 Fact ID，并标注置信度和适用条件。

每次运行还会保存项目画像版本、模型、阶段状态、审核问题、返工轮次和失败位置。因此网页、
Markdown、JSON 与 MCP 读取的是同一份 Run Artifact，不是四套各自生成的结果。

### 长期记忆与状态

长期记忆来自版本化的 `data/project_profiles.json`，不是模型聊天记录。每次分析都会显式读取
当前 `active_version`；旧画像可回滚，Agent 只能读取并分析，不能自行修改或发布画像。

运行中的状态则保存当前竞品、版本、分段、尝试次数和模型调用数，用于网页实时展示和失败定位。
进程重启后，已经落盘的报告与轨迹仍然存在。

## 使用方式与访问范围

先区分不同入口的网络范围：

| 入口 | 谁能访问 | 能否生成新简报 | 关键限制 |
|---|---|---|---|
| [GitHub Pages](https://varianli.github.io/siegescope-demo/) | 能访问互联网的人 | 不能，只读 | 展示已发布快照，不连接 DeepSeek |
| `http://127.0.0.1:8765` | 仅启动服务的这台电脑 | 可以 | 浏览器、服务和密钥都在本机 |
| `http://192.168.x.x:8765` | 与服务电脑处于同一可信局域网的人 | 可以 | 服务电脑必须保持运行，并通过访问码进入 |
| STDIO MCP | 启动 MCP 进程的同一台电脑上的 Codex / IDE | 可以 | 它不是公网接口，不能被另一台电脑直接调用 |
| 公网完整服务 | 团队成员 | 规划中 | 需要部署后端、HTTPS、账号权限、数据库和云端 Secret 管理 |

`localhost`、`127.0.0.1` 都指向**访问者自己的电脑**。把
`http://127.0.0.1:8765` 发给同事后，同事访问到的是他自己的 8765 端口，不是你的电脑。

### 1. 直接查看公开快照

打开 [SiegeScope GitHub Pages](https://varianli.github.io/siegescope-demo/) 即可查看已经生成并审核
的竞品简报，不需要安装项目，也不依赖你的电脑在线。

这个入口是静态只读页面，所以不能重新抓取官网或调用 DeepSeek。公开网页如果要支持实时生成，
必须把 Agent 服务部署到云端；不能把 API Key 写进浏览器端代码。

### 2. 在本机运行完整服务

第一次使用：

1. 双击 `setup.cmd`，等待环境安装完成。
2. 确保 Windows 用户环境变量中已经有 `DEEPSEEK_API_KEY`。
3. 双击 `run_web.cmd`。
4. 浏览器会自动打开 `http://127.0.0.1:8765`，该地址仅本机可访问。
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

### 3. 给同一局域网的同事使用

双击 `run_web_lan.cmd`。启动窗口会显示：

- 同一局域网可访问的网址，例如 `http://192.168.x.x:8765`
- 本次临时生成的 12 位团队访问码

把局域网地址和访问码发给同事即可。此时同事访问的是你电脑的局域网 IP，而不是
`localhost`。关闭启动窗口、电脑休眠或离开该局域网后，服务都会不可用；下次启动会生成新的访问码。

注意：

- 仅用于可信任的公司/家庭局域网，不要直接暴露到公网。
- Windows 防火墙第一次可能询问是否允许访问；只勾选受信任的专用网络。
- 同事可以浏览已有报告，也可以点击扫描；扫描按钮有费用确认，服务端同时只允许一个任务。
- LAN 模式继续启用严格的网页内容安全策略，因此不保证兼容 Codex 的页面注释层；需要注释时
  请使用本机 `http://127.0.0.1:8765`。
- 如需真正的公网团队系统，应再增加 HTTPS、正式账号权限和云端 Secret 管理，而不是复用此 LAN
  模式。

### 4. 在 Codex / IDE 中通过 MCP 调用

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

#### Codex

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

#### Cursor / 其他支持 MCP 的 IDE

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

同事如果要在自己的 IDE 中调用 STDIO MCP，需要在他自己的电脑上克隆项目、安装环境并配置
自己的模型密钥；或者由团队另行部署远程 MCP / Agent 服务。你的本机 MCP 不会自动共享给其他电脑。

### 5. 命令行与测试

命令行运行：

```powershell
.\run_demo.cmd
```

运行完成后在 `reports/` 和 `runs/` 查看结果。验证项目：

```powershell
.\run_tests.cmd
```

## 项目画像如何维护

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

## GitHub Pages 如何发布

生成一个不依赖本机服务、也不包含 DeepSeek 密钥的只读网页：

```powershell
.\.venv\Scripts\python.exe -m siegescope.demo_export --project-root . --output docs
```

`docs/` 会包含竞品目录、已审核简报、版本详情和 Markdown 报告。把仓库推送到
GitHub 的 `main` 分支后，`.github/workflows/pages.yml` 会自动发布 GitHub
Pages。共享页面只能查看已经生成并审核的结果；实时抓取和生成仍需运行
SiegeScope Agent 服务，避免把模型密钥暴露在浏览器中。

## 当前版本边界

- 当前目录覆盖彩六、PUBG、Ready or Not、Counter-Strike 2、Apex Legends、
  VALORANT 与 Delta Force；共享 Demo 目前展示最近 5 次，完整服务可输入分析 1–50 次，
  实际可用数量取决于官方来源可获取的更新数。
- 已提供本机 / 局域网网页看板、STDIO MCP 和 GitHub Pages 只读页面；
  实时生成仍需 Agent 服务，定时扫描尚未接入云端。
- 网页“自动刷新”只轮询已有状态；它不是自动触发新的官网扫描。
- DeepSeek Flash 负责低成本分析；高风险结论仍保留人工复核。
- 官方页面结构变化时，来源适配器可能需要更新。
