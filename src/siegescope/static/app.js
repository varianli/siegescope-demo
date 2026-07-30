"use strict";

const staticDemo = window.SIEGESCOPE_STATIC_DEMO === true;
let accessToken = "";
let currentRunId = null;
let currentRun = null;
let games = [];
let selectedGameId = "rainbow-six";
let activeTab = "overview";
let lastJobStatuses = {};
let toastTimer = null;

const byId = (id) => document.getElementById(id);

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

async function api(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  if (staticDemo && method !== "GET") {
    throw new Error("共享 Demo 为只读模式，不能在网页内重新生成");
  }
  const headers = new Headers(options.headers || {});
  if (accessToken) headers.set("X-SiegeScope-Token", accessToken);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const requestPath = staticDemo ? staticDemoPath(path) : path;
  const response = await fetch(requestPath, { ...options, headers, cache: "no-store" });
  const payload = await response.json().catch(() => ({}));
  if (response.status === 401) {
    showAccessDialog();
    throw new Error("需要团队访问码");
  }
  if (!response.ok) {
    throw new Error(payload?.error?.message || `请求失败 (${response.status})`);
  }
  return payload.data;
}

function staticDemoPath(path) {
  const pathname = path.split("?")[0];
  if (pathname === "/api/v1/games") return "./demo-data/games.json";
  if (pathname === "/api/v1/status") return "./demo-data/status.json";
  if (pathname === "/api/v1/runs") return "./demo-data/runs.json";
  if (pathname === "/api/v1/profiles/active") return "./demo-data/profile.json";
  const runMatch = pathname.match(/^\/api\/v1\/runs\/([^/]+)$/);
  if (runMatch) return `./demo-data/runs/${runMatch[1]}.json`;
  throw new Error(`共享 Demo 没有对应数据：${pathname}`);
}

function reportUrl(runId) {
  if (staticDemo) {
    return `./demo-data/reports/${encodeURIComponent(runId)}.md`;
  }
  return `/api/v1/runs/${encodeURIComponent(runId)}/report`;
}

function selectedGame() {
  return games.find((game) => game.game_id === selectedGameId) || games[0] || null;
}

function showAccessDialog() {
  const dialog = byId("access-dialog");
  if (!dialog.open) dialog.showModal();
}

function showToast(message) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.classList.add("show");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("show"), 3200);
}

function formatDate(value, withTime = true) {
  if (!value) return "—";
  const options = withTime
    ? { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }
    : { year: "numeric", month: "2-digit", day: "2-digit" };
  return new Intl.DateTimeFormat("zh-CN", options).format(new Date(value));
}

function formatTime(value = new Date()) {
  return new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(value));
}

function statusLabel(status) {
  if (status === "passed") return "审核通过";
  if (status === "manual_review") return "待人工复核";
  return "—";
}

function jobLabel(status) {
  if (staticDemo && status === "idle") return "共享 Demo 已加载";
  const labels = {
    idle: "本机 Agent 待命",
    running: "Multi-Agent 正在运行",
    completed: "最新扫描已完成",
    failed: "扫描运行失败",
  };
  return labels[status] || "本机 Agent 状态未知";
}

async function loadGames({ selectLatest = false } = {}) {
  try {
    games = await api("/api/v1/games");
    if (!games.some((game) => game.game_id === selectedGameId)) {
      selectedGameId = games[0]?.game_id || "";
    }
    renderGameList();
    renderEvolution();
    const game = selectedGame();
    if (selectLatest && game?.latest_run_id) {
      await loadRun(game.latest_run_id);
    } else if (!currentRun && game && !game.latest_run_id) {
      renderCatalogBrief(game);
    }
  } catch (error) {
    byId("game-list").replaceChildren(node("p", "muted game-loading", error.message));
  }
}

function renderGameList() {
  const container = byId("game-list");
  container.replaceChildren();
  for (const game of games) {
    const button = node("button", "game");
    button.type = "button";
    button.dataset.gameId = game.game_id;
    if (game.game_id === selectedGameId) button.classList.add("active");
    const state = game.runtime_status === "running"
      ? "运行中"
      : game.runtime_status === "failed"
        ? "运行失败"
        : game.trend_status === "available"
          ? "趋势已审"
          : game.brief_status === "available"
            ? "有简报"
            : "已录入";
    const stateClass = game.runtime_status === "running"
      ? "running"
      : game.runtime_status === "failed"
        ? "failed"
        : game.trend_status === "available"
          ? "online"
          : "catalogued";
    button.append(
      node("span", "game-sigil", game.sigil),
      node("span", "", game.name),
      node("span", `game-status ${stateClass}`, state),
    );
    button.addEventListener("click", () => selectGame(game.game_id));
    container.append(button);
  }
}

async function selectGame(gameId) {
  if (gameId === selectedGameId) return;
  selectedGameId = gameId;
  currentRun = null;
  currentRunId = null;
  renderGameList();
  renderEvolution();
  const game = selectedGame();
  if (game?.latest_run_id) {
    await loadRun(game.latest_run_id);
  } else if (game) {
    renderCatalogBrief(game);
  }
  await refreshStatus();
}

function renderEvolution() {
  const game = selectedGame();
  const timeline = byId("version-timeline");
  timeline.replaceChildren();
  if (!game) {
    byId("selected-game-name").textContent = "竞品";
    byId("evolution-subtitle").textContent = "暂无来源目录";
    return;
  }

  byId("selected-game-name").textContent = game.name;
  byId("evolution-subtitle").textContent =
    `截至 ${game.catalog_as_of} · 已录入 ${game.catalogued_updates}/5 条官方更新` +
    ` · ${game.fetchable_updates}/5 可独立定位`;
  const officialLink = byId("official-index-link");
  officialLink.href = game.official_index_url;
  officialLink.classList.remove("disabled");
  const badge = byId("catalog-state");
  badge.textContent = game.trend_status === "available"
    ? "AI 趋势已审核"
    : "官方来源已录入";
  badge.className = `state-badge ${
    game.trend_status === "available" ? "verified" : "catalogued"
  }`;

  const hasReleaseHierarchy = game.updates.some(
    (update) => update.release_hierarchy,
  );
  if (hasReleaseHierarchy) {
    byId("evolution-subtitle").textContent +=
      " · 一条主线：Y 大版本 → S 赛季 → Patch 小版本";
  }
  timeline.classList.toggle("hierarchical", hasReleaseHierarchy);
  let previousMajor = null;
  let previousSeason = null;

  game.updates.forEach((update, index) => {
    const hierarchy = update.release_hierarchy;
    if (hierarchy?.major && hierarchy.major !== previousMajor) {
      timeline.append(
        renderReleaseMarker(
          "major",
          hierarchy.major,
          "年度大版本",
          "一整年的玩法与内容框架",
        ),
      );
      previousMajor = hierarchy.major;
      previousSeason = null;
    }
    if (hierarchy?.season && hierarchy.season !== previousSeason) {
      timeline.append(
        renderReleaseMarker(
          "season",
          hierarchy.season,
          "赛季版本",
          `${hierarchy.major} · Season ${hierarchy.season.slice(1)}`,
        ),
      );
      previousSeason = hierarchy.season;
    }

    const item = node("article", "version-step");
    if (hierarchy) item.classList.add(`release-${hierarchy.level}`);
    const toggle = node("button", "version-toggle");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "false");
    const detailsId = `version-details-${game.game_id}-${index}`;
    toggle.setAttribute("aria-controls", detailsId);
    const meta = node("div", "version-meta");
    meta.append(
      node("time", "", formatDate(update.published_at, false)),
      node(
        "span",
        `version-kind${hierarchy ? ` release-${hierarchy.level}` : ""}`,
        hierarchy ? releaseLevelLabel(hierarchy.level) : updateKindLabel(update.kind),
      ),
    );
    if (hierarchy) {
      meta.append(node("span", "version-topic", updateKindLabel(update.kind)));
    }
    const copy = node("div", "version-copy");
    copy.append(
      node("strong", "", update.title),
      node("small", "", update.summary_zh),
    );
    const tags = node("div", "version-tags");
    (update.focus_tags || []).slice(0, 3).forEach((tag) => {
      tags.append(node("span", "", tag));
    });
    copy.append(tags);
    const chevron = node("span", "version-chevron", "⌄");
    chevron.setAttribute("aria-hidden", "true");
    toggle.append(
      node(
        "span",
        `version-index${hierarchy ? ` release-${hierarchy.level}` : ""}`,
        versionNodeLabel(hierarchy, index),
      ),
      meta,
      copy,
      chevron,
    );
    const details = renderVersionDetails(game, update, index);
    details.id = detailsId;
    details.hidden = true;
    toggle.addEventListener("click", () => {
      const expanded = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!expanded));
      details.hidden = expanded;
      item.classList.toggle("expanded", !expanded);
    });
    item.append(toggle, details);
    timeline.append(item);
  });

  const themes = [...new Set(game.updates.flatMap((update) => update.focus_tags))];
  const themeList = byId("source-theme-list");
  themeList.replaceChildren();
  themes.slice(0, 8).forEach((theme) => themeList.append(node("span", "tag", theme)));

  const analysis = currentRun?.workflow?.analysis;
  const runMatches = currentRunId && game.latest_run_id === currentRunId;
  renderTrendInsight(runMatches ? analysis : null, game);
  byId("dialog-game-name").textContent = game.name;
  byId("scan-button").textContent = staticDemo
    ? `查看 ${game.sigil} 已审核简报`
    : `生成 ${game.sigil} AI 简报`;
  const updateLimit = byId("update-limit");
  const previousLimit = Number(updateLimit.value);
  const selectedLimit =
    Number.isInteger(previousLimit) && previousLimit >= 1
      ? previousLimit
      : 5;
  updateLimit.value = String(selectedLimit);
  byId("update-limit-hint").textContent =
    `本次生成将抓取并分析最近 ${selectedLimit} 次更新；确认后才调用模型`;
  byId("dialog-source-note").textContent =
    `系统将读取 ${game.catalogued_updates} 条官方更新目录（其中 ` +
    `${game.fetchable_updates} 条可独立定位）。每个版本分别抽取，再执行 1 次趋势分析和 ` +
    "Reviewer 证据审核；发现问题会定向退回对应 Agent，自动循环最多 3 轮。" +
    "整次运行不设固定调用总数，同一版本格式异常最多重试 3 次。" +
    "本地语法修复、定时检查与去重不调用模型。";
}

function renderReleaseMarker(level, label, title, description) {
  const marker = node("div", `release-marker ${level}`);
  const copy = node("div", "release-marker-copy");
  copy.append(
    node("strong", "", `${label} · ${title}`),
    node("small", "", description),
  );
  marker.append(
    node("span", "release-marker-node", label),
    copy,
  );
  return marker;
}

function releaseLevelLabel(level) {
  return {
    major: "大版本",
    season: "赛季版本",
    patch: "Patch · 小版本",
  }[level] || "版本更新";
}

function versionNodeLabel(hierarchy, index) {
  if (!hierarchy) return String(index + 1).padStart(2, "0");
  if (hierarchy.patch) return hierarchy.patch;
  if (hierarchy.season) return hierarchy.season;
  return hierarchy.major;
}

function renderTrendInsight(analysis, game) {
  const list = byId("trend-signal-list");
  list.replaceChildren();
  const signals = analysis?.trend_signals || [];
  if (analysis?.trend_summary_zh && signals.length) {
    byId("trend-title").textContent = "趋势已通过证据审核";
    byId("trend-copy").textContent = analysis.trend_summary_zh;
    for (const signal of signals) {
      const card = node("article", "trend-signal");
      card.append(
        node("strong", "", signal.label_zh),
        node("span", `direction ${signal.direction}`, directionLabel(signal.direction)),
        node("p", "", signal.summary_zh),
        node(
          "small",
          "",
          `覆盖 ${signal.update_count} 次更新 · 证据 ${signal.fact_ids.join(" / ")}`,
        ),
      );
      list.append(card);
    }
    return;
  }
  byId("trend-title").textContent = game.brief_status === "available"
    ? "已有单次简报，跨版本趋势待分析"
    : "官方来源已录入，AI 趋势待运行";
  byId("trend-copy").textContent =
    "下方标签仅用于说明来源涉及哪些主题，不代表 AI 已经得出“电竞化”或“重平衡”等结论。" +
    "点击“生成 AI 简报”后，趋势必须由多条事实共同支撑并经过 Reviewer 审核。";
  const pending = node("div", "trend-pending");
  pending.append(
    node("span", "pending-dot"),
    node("span", "", "PENDING · 不消耗模型额度，直到你确认运行"),
  );
  list.append(pending);
}

function directionLabel(direction) {
  return {
    strengthening: "持续加强",
    stable: "持续稳定",
    mixed: "方向混合",
    weakening: "投入减弱",
  }[direction] || direction;
}

function updateKindLabel(kind) {
  return {
    balance: "平衡调整",
    patch: "版本更新",
    season: "赛季内容",
    event: "活动更新",
    hotfix: "问题修复",
    development: "开发简报",
  }[kind] || "官方更新";
}

function renderVersionDetails(game, update, updateIndex) {
  const details = node("div", "version-details");
  const runMatches =
    currentRun && currentRunId && currentRunId === game.latest_run_id;
  const facts = runMatches ? factsForUpdate(game, updateIndex) : [];
  const header = node("div", "version-details-head");
  const heading = node(
    "strong",
    "",
    facts.length ? `${facts.length} 条已核验改动` : "详细改动尚未生成",
  );
  const sourceLink = node("a", "version-source-link", "查看官方原文 ↗");
  sourceLink.href = update.url;
  sourceLink.target = "_blank";
  sourceLink.rel = "noopener noreferrer";
  header.append(heading, sourceLink);
  details.append(header);

  if (!facts.length) {
    details.append(
      node(
        "p",
        "version-details-empty",
        runMatches
          ? "本次报告没有把事实定位到这一版本；可查看官方原文核对。"
          : "生成该竞品的 AI 简报后，这里会按新增、平衡机制和问题修复展示已核验细节。",
      ),
    );
    return details;
  }

  const grouped = {
    added: [],
    balance: [],
    fixes: [],
  };
  facts.forEach((fact) => grouped[classifyVersionFact(fact)].push(fact));
  const groups = node("div", "version-detail-groups");
  [
    ["added", "新增内容"],
    ["balance", "平衡与机制"],
    ["fixes", "问题修复"],
  ].forEach(([key, label]) => {
    groups.append(renderVersionDetailGroup(key, label, grouped[key]));
  });
  details.append(groups);
  return details;
}

function factsForUpdate(game, updateIndex) {
  const facts = currentRun?.workflow?.extraction?.facts || [];
  const metadata = currentRun?.source_metadata || [];
  if (!facts.length) return [];

  const keyedFacts = facts.filter(
    (fact) => fact.update_key === game.updates[updateIndex]?.published_at,
  );
  if (keyedFacts.length || facts.some((fact) => fact.update_key)) {
    return keyedFacts;
  }

  if (metadata.length === game.updates.length) {
    const sourceId = metadata[updateIndex]?.source_id;
    return facts.filter((fact) =>
      (fact.evidence || []).some((evidence) => evidence.source_id === sourceId)
    );
  }

  if (metadata.length === 1 && game.updates.length > 1) {
    const locatorGroups = new Map();
    facts.forEach((fact) => {
      const locator = fact.evidence?.[0]?.locator || "未定位";
      if (!locatorGroups.has(locator)) locatorGroups.set(locator, []);
      locatorGroups.get(locator).push(fact);
    });
    const orderedGroups = [...locatorGroups.entries()].sort(
      ([locatorA], [locatorB]) =>
        locatorDateValue(locatorB) - locatorDateValue(locatorA),
    );
    if (orderedGroups.length === game.updates.length) {
      return orderedGroups[updateIndex]?.[1] || [];
    }
  }

  const isRecentFiveRun = String(currentRun?.workflow?.case_id || "")
    .toLowerCase()
    .includes("recent5");
  return !isRecentFiveRun && updateIndex === 0 ? facts : [];
}

function locatorDateValue(locator) {
  const match = String(locator).match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
  return match ? Date.parse(`${match[0]}T00:00:00Z`) : 0;
}

function classifyVersionFact(fact) {
  const haystack = [
    fact.category,
    fact.entity,
    fact.field,
    fact.before,
    fact.after,
  ].join(" ").toLowerCase();
  if (
    String(fact.category).toLowerCase() === "bug_fix" ||
    /(bug|fix|fixed|crash|issue|error|修复|错误|异常|崩溃|漏洞)/i.test(haystack)
  ) {
    return "fixes";
  }
  if (
    /(add|new|introduc|launch|enable|availab|purchase date|release date|debut|新增|加入|添加|上线|开放|启用|开始|可用|购买日期|发售|上架)/i
      .test(haystack)
  ) {
    return "added";
  }
  return "balance";
}

function renderVersionDetailGroup(key, label, facts) {
  const section = node("section", `version-detail-group ${key}`);
  const header = node("div", "version-detail-group-head");
  header.append(
    node("span", "version-detail-dot"),
    node("strong", "", label),
    node("span", "version-detail-count", facts.length),
  );
  section.append(header);
  const list = node("ul", "version-detail-list");
  if (!facts.length) {
    list.append(node("li", "version-detail-none", "本版本未发现此类已核验改动"));
  } else {
    facts.forEach((fact) => {
      const item = node("li", "version-detail-fact");
      const title = node("div", "version-detail-fact-title");
      title.append(
        node("strong", "", `${fact.entity} · ${fact.field}`),
        node("span", "", fact.id),
      );
      item.append(
        title,
        node("p", "", versionFactValue(fact)),
        node(
          "small",
          "",
          fact.evidence?.[0]?.locator || fact.evidence?.[0]?.source_id || "已核验证据",
        ),
      );
      list.append(item);
    });
  }
  section.append(list);
  return section;
}

function versionFactValue(fact) {
  const after = formatFactScalar(fact.after, "更新后状态未披露");
  if (fact.before === null || fact.before === undefined || fact.before === "") {
    return `更新后：${after}`;
  }
  return `${formatFactScalar(fact.before, "旧值未披露")} → ${after}`;
}

function formatFactScalar(value, fallback) {
  if (value === null || value === undefined || value === "") return fallback;
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value);
}

async function refreshStatus({ forceDetail = false } = {}) {
  try {
    const data = await api("/api/v1/status");
    const game = selectedGame();
    const jobs = data.jobs || {};
    for (const item of games) {
      item.runtime_status = jobs[item.source_set_id]?.status || "idle";
    }
    renderGameList();
    const job = jobs[game?.source_set_id] || {
      status: "idle",
      stage: "idle",
      message_zh: staticDemo ? "正在查看已审核的静态快照" : "等待下一次扫描",
      source_set_id: game?.source_set_id || null,
      source_completed: 0,
      model_calls_used: 0,
    };
    renderStatus(data, job);
    const latestMatchesSelection =
      data.latest && game?.latest_run_id === data.latest.run_id;
    if (latestMatchesSelection) {
      renderKpis(data.latest);
      if (forceDetail || !currentRunId) {
        await loadRun(data.latest.run_id);
      }
    } else if (!game?.latest_run_id) {
      renderEmptyKpis(game);
    }
    const previousStatus = lastJobStatuses[game?.source_set_id] || "idle";
    if (previousStatus === "running" && job.status === "completed") {
      showToast("扫描完成，最新简报和趋势已自动载入");
      await Promise.all([loadRuns(), loadProfile(), loadGames()]);
      if (job.run_id) await loadRun(job.run_id);
    }
    lastJobStatuses = Object.fromEntries(
      Object.entries(jobs).map(([sourceSetId, item]) => [
        sourceSetId,
        item.status,
      ]),
    );
  } catch (error) {
    byId("job-status").textContent = "无法连接本机 Agent";
    byId("job-message").textContent = error.message;
  }
}

function renderStatus(data, job) {
  const symbol = byId("status-symbol");
  symbol.className = "status-symbol";
  if (job.status === "running") symbol.classList.add("running");
  if (job.status === "failed") symbol.classList.add("failed");
  byId("job-status").textContent = jobLabel(job.status);
  byId("job-message").textContent = job.message_zh;
  byId("last-sync").textContent = formatTime(data.server_time);
  byId("scan-button").disabled = job.status === "running";
  renderPipeline(job);
}

function renderKpis(latest) {
  byId("kpi-status").textContent = statusLabel(latest.status);
  byId("kpi-revisions").textContent = `自动修订 ${latest.revisions} 轮`;
  byId("kpi-facts").textContent = latest.facts;
  byId("kpi-main-facts").textContent = `主简报 ${latest.main_facts}`;
  byId("kpi-analysis").textContent = latest.analyses;
  byId("kpi-intents").textContent = `官方意图 ${latest.official_intents}`;
  byId("kpi-calls").textContent = latest.model_calls;
  byId("pipeline-meta").textContent =
    `${formatDate(latest.generated_at)} · ${latest.model}`;
}

function renderRunKpis(data) {
  const workflow = data.workflow || {};
  const facts = workflow.extraction?.facts || [];
  const mainFacts = facts.filter((fact) => fact.display_group !== "appendix");
  const analyses = workflow.analysis?.items || [];
  const intents = workflow.extraction?.official_intents || [];
  renderKpis({
    status: workflow.status,
    revisions: workflow.revision_rounds || 0,
    facts: facts.length,
    main_facts: mainFacts.length,
    analyses: analyses.length,
    official_intents: intents.length,
    model_calls: data.model_calls ?? "—",
    generated_at: data.generated_at,
    model: data.model || "DeepSeek",
  });
}

function renderEmptyKpis(game) {
  byId("kpi-status").textContent = "尚未生成";
  byId("kpi-revisions").textContent = `${game?.name || "该竞品"}暂无审核结果`;
  byId("kpi-facts").textContent = "—";
  byId("kpi-main-facts").textContent = "等待首次分析";
  byId("kpi-analysis").textContent = "—";
  byId("kpi-intents").textContent = "等待首次分析";
  byId("kpi-calls").textContent = "0";
  byId("pipeline-meta").textContent = "尚未运行";
}

function renderPipeline(job) {
  const order = ["scout", "extractor", "analyst", "reviewer", "gate"];
  const stageMap = {
    queued: "scout",
    preparing: "scout",
    extractor: "extractor",
    analyst: "analyst",
    reviewer: "reviewer",
    workflow: "gate",
    completed: "gate",
  };
  const stageLabels = {
    queued: "Source Scout",
    preparing: "Source Scout",
    extractor: "Extractor",
    analyst: "Trend Analyst",
    reviewer: "Evidence Reviewer",
    workflow: "Quality Gate",
    completed: "Quality Gate",
  };
  const game = selectedGame();
  const jobMatchesSelection =
    Boolean(job.source_set_id) && job.source_set_id === game?.source_set_id;
  const selectedRunAvailable =
    Boolean(currentRunId) && currentRunId === game?.latest_run_id;
  const currentJobVisible =
    jobMatchesSelection && (job.status === "running" || job.status === "failed");
  const activeStage = jobMatchesSelection && job.status === "failed"
    ? job.failed_stage
    : jobMatchesSelection
      ? stageMap[job.stage] || ""
      : "";
  const stageIndex = order.indexOf(activeStage);
  if (jobMatchesSelection && job.status === "running") {
    const round = Number(job.round || 0);
    byId("pipeline-meta").textContent = round > 0
      ? `自动返工 ${round}/3 · ${stageLabels[job.stage] || "Agent Loop"}`
      : `初始执行 · ${stageLabels[job.stage] || "Agent Loop"}`;
  }
  document.querySelectorAll(".agent-node").forEach((element) => {
    const index = order.indexOf(element.dataset.stage);
    element.classList.toggle(
      "active",
      jobMatchesSelection && job.status === "running" && index === stageIndex,
    );
    element.classList.toggle(
      "complete",
      (!currentJobVisible && selectedRunAvailable) ||
        (jobMatchesSelection && job.status === "completed") ||
        (jobMatchesSelection &&
          (job.status === "running" || job.status === "failed") &&
          index < stageIndex),
    );
    element.classList.toggle(
      "failed",
      jobMatchesSelection && job.status === "failed" && index === stageIndex,
    );
  });

  const progress = byId("extract-progress");
  const total = Number(job.source_total || 0);
  const completed = Math.min(Number(job.source_completed || 0), total);
  const showProgress = jobMatchesSelection && total > 0;
  progress.hidden = !showProgress;
  if (!showProgress) return;

  const current = Math.min(completed + 1, total);
  const calls = Number(job.model_calls_used || 0);
  const percent = total ? Math.round((completed / total) * 100) : 0;
  const progressTrack = byId("extract-progress-track");
  progressTrack.setAttribute("aria-valuemax", String(total));
  progressTrack.setAttribute("aria-valuenow", String(completed));
  byId("extract-progress-fill").style.width = `${percent}%`;
  byId("extract-call-count").textContent = `模型调用 ${calls}`;

  if (job.status === "failed") {
    byId("extract-progress-label").textContent =
      `停在 ${current}/${total} · ${job.current_source_title || "当前版本"}`;
    byId("extract-progress-detail").textContent =
      `前 ${completed} 个版本已经保留；失败版本独立重试，不会重跑已完成版本。`;
    progress.className = "extract-progress failed";
  } else if (job.status === "completed" || completed === total) {
    byId("extract-progress-label").textContent =
      `逐版本抽取完成 · ${total}/${total}`;
    byId("extract-progress-detail").textContent =
      "各版本已分别校验，并由本地程序合并为统一事实集。";
    progress.className = "extract-progress complete";
  } else {
    byId("extract-progress-label").textContent =
      `正在处理 ${current}/${total} · ${job.current_source_title || "当前版本"}`;
    byId("extract-progress-detail").textContent =
      `第 ${job.attempt || 1}/${job.max_attempts || 3} 次尝试 · ` +
      `已完成 ${completed} 个版本`;
    progress.className = "extract-progress running";
  }
}

async function loadRuns() {
  try {
    const runs = await api("/api/v1/runs?limit=8");
    const container = byId("run-list");
    container.replaceChildren();
    if (!runs.length) {
      container.append(node("p", "muted", "尚无运行记录"));
      return;
    }
    for (const run of runs) {
      const button = node("button", "run-item");
      button.type = "button";
      button.dataset.runId = run.run_id;
      if (run.run_id === currentRunId) button.classList.add("active");
      const row = node("span", "run-row");
      row.append(
        node("strong", "", readableCase(run)),
        node("span", "run-state", statusLabel(run.status)),
      );
      button.append(
        row,
        node("span", "", `${formatDate(run.generated_at)} · ${run.facts} 条事实`),
      );
      button.addEventListener("click", () => loadRun(run.run_id));
      container.append(button);
    }
  } catch (error) {
    byId("run-list").replaceChildren(node("p", "muted", error.message));
  }
}

function readableCase(run) {
  const game = games.find((item) =>
    item.game_id === run.game_id ||
    item.source_set_id === run.source_set_id ||
    item.latest_run_id === run.run_id
  );
  return game ? `${game.name} 更新简报` : run.case_id;
}

async function loadRun(runId) {
  try {
    const data = await api(`/api/v1/runs/${encodeURIComponent(runId)}`);
    currentRunId = runId;
    currentRun = data;
    const related = games.find((game) =>
      game.latest_run_id === runId ||
      game.game_id === data.game_id ||
      game.source_set_id === data.source_set_id
    );
    if (related) selectedGameId = related.game_id;
    renderGameList();
    renderRun(data);
    renderRunKpis(data);
    renderEvolution();
    await loadRuns();
  } catch (error) {
    showToast(error.message);
  }
}

function renderRun(data) {
  const workflow = data.workflow || {};
  const extraction = workflow.extraction || {};
  const analysis = workflow.analysis || {};
  const facts = extraction.facts || [];
  const mainFacts = facts.filter((fact) => fact.display_group !== "appendix");
  const intents = extraction.official_intents || [];
  const analyses = analysis.items || [];
  const trends = analysis.trend_signals || [];
  const trace = workflow.trace || [];
  const game = selectedGame();
  const analyzedUpdates = Number(data.update_limit || 0);
  const rangeLabel = analyzedUpdates > 0 ? `最近 ${analyzedUpdates} 次 · ` : "";
  byId("brief-title").textContent = game
    ? `${game.name} · ${rangeLabel}已审核更新简报`
    : `${rangeLabel}已审核更新简报`;
  byId("brief-case").textContent = workflow.case_id || data.run_id;
  byId("brief-summary").textContent =
    analysis.executive_summary_zh || extraction.summary_zh || "暂无执行摘要";
  byId("tab-overview-count").textContent = Math.min(mainFacts.length, 8);
  byId("tab-facts-count").textContent = facts.length;
  byId("tab-intents-count").textContent = intents.length;
  byId("tab-analysis-count").textContent = analyses.length;
  byId("tab-trends-count").textContent = trends.length;
  byId("tab-trace-count").textContent = trace.length;
  const reportLink = byId("report-link");
  reportLink.href = reportUrl(data.run_id);
  reportLink.classList.remove("disabled");
  renderSources(data.source_metadata || []);
  renderPipeline({
    status: "completed",
    stage: "completed",
    source_set_id: data.source_set_id || selectedGame()?.source_set_id,
  });
  renderActiveTab();
}

function renderCatalogBrief(game) {
  currentRun = null;
  currentRunId = null;
  byId("brief-title").textContent = `${game.name} · 最近 5 次更新已录入`;
  byId("brief-case").textContent = `${game.source_set_id} · 尚未运行 AI 分析`;
  byId("brief-summary").textContent =
    "现在可查看上方版本演变和官方来源主题；事实变化、趋势结论与项目适配判断将在你确认运行后生成。";
  ["overview", "facts", "intents", "analysis", "trends", "trace"].forEach((key) => {
    byId(`tab-${key}-count`).textContent = "0";
  });
  const reportLink = byId("report-link");
  reportLink.href = "#";
  reportLink.classList.add("disabled");
  byId("source-list").replaceChildren(
    node("p", "muted", "来源目录已在上方展示；运行后这里会显示本次实际抓取页面。"),
  );
  renderEmptyKpis(game);
  renderPipeline({ status: "idle", stage: "idle", source_set_id: null });
  byId("tab-content").replaceChildren(
    emptyContent(
      "还没有 AI 简报",
      "点击下方按钮即可生成；你可以先选择本次要分析的近期更新数量。",
      `生成 ${game.name} AI 简报`,
    ),
  );
}

function renderActiveTab() {
  if (!currentRun) return;
  const workflow = currentRun.workflow || {};
  const extraction = workflow.extraction || {};
  const analysis = workflow.analysis || {};
  const views = {
    overview: () => renderOverview(
      (extraction.facts || []).filter((fact) => fact.display_group !== "appendix"),
      analysis.items || [],
    ),
    facts: () => renderFacts(extraction.facts || []),
    intents: () => renderIntents(extraction.official_intents || []),
    analysis: () => renderAnalysis(analysis.items || []),
    trends: () => renderTrends(analysis),
    trace: () => renderTrace(workflow.trace || []),
  };
  views[activeTab]();
}

function emptyContent(title, description, actionLabel = "") {
  const wrapper = node("div", "empty-state");
  wrapper.append(node("strong", "", title), node("span", "", description));
  if (actionLabel) {
    const action = node("button", "button primary empty-action", actionLabel);
    action.type = "button";
    action.addEventListener("click", openScanDialog);
    wrapper.append(action);
  }
  return wrapper;
}

function renderOverview(facts, analyses) {
  const container = byId("tab-content");
  container.replaceChildren();
  if (!facts.length) {
    container.append(emptyContent("没有可展示的主要变化", "请查看全部事实或审核轨迹。"));
    return;
  }
  const intro = node("div", "overview-intro");
  intro.append(
    node("span", "panel-kicker", "WHAT ACTUALLY CHANGED"),
    node("h3", "", "本次到底改了什么"),
    node(
      "p",
      "",
      "以下仅重排已核验事实；“官方未披露旧值”不等于此前不存在。",
    ),
  );
  const grid = node("div", "change-grid");
  facts.slice(0, 8).forEach((fact) => grid.append(changeCard(fact)));
  container.append(intro, grid);
  if (analyses.length) {
    const conclusion = node("div", "overview-conclusion");
    conclusion.append(
      node("span", "panel-kicker", "DESIGN TAKEAWAY"),
      node("strong", "", analyses[0].title_zh),
      node("p", "", analyses[0].conclusion_zh),
      node("small", "", `证据：${(analyses[0].fact_ids || []).join(" / ")}`),
    );
    container.append(conclusion);
  }
}

function changeCard(fact) {
  const card = node("article", "change-card");
  const head = node("div", "change-card-head");
  head.append(
    node("span", "change-kind", changeKind(fact)),
    node("span", "fact-id", fact.id),
  );
  const values = node("div", "value-flow");
  values.append(
    node("span", "value-before", displayValue(fact.before)),
    node("span", "value-arrow", "→"),
    node("strong", "value-after", displayValue(fact.after)),
  );
  card.append(
    head,
    node("h3", "", `${humanize(fact.entity)} · ${humanize(fact.field)}`),
    values,
    node("small", "change-evidence", formatEvidence(fact.evidence)),
  );
  return card;
}

function changeKind(fact) {
  if (fact.before === null || fact.before === undefined) return "更新后状态";
  if (typeof fact.before === "number" && typeof fact.after === "number") return "数值调整";
  if (String(fact.category).includes("balance")) return "平衡调整";
  return "规则变化";
}

const FIELD_LABELS = {
  "custom game": "自定义比赛",
  "arcade 1v1 bomb": "街机 1v1 炸弹",
  "objective site reveal": "目标点揭示",
  custom_game: "自定义比赛",
  arcade_1v1_bomb: "街机 1v1 炸弹",
  objective_site_reveal: "目标点揭示",
  mouse_keyboard_support: "主机键鼠支持",
  text_chat_availability: "文字聊天范围",
  input_device_option: "输入设备选项",
  map_pool: "地图池",
  operator_selection_mode: "干员选择模式",
  banned_operators: "禁用干员",
  preparation_phase_duration: "准备阶段时长",
  cooldown_seconds: "冷却时间（秒）",
  cooldown: "冷却时间",
  damage: "伤害",
  recoil: "后坐力",
  magazine_capacity: "弹匣容量",
};

const VALUE_LABELS = {
  "allowed in PC crossplay pool, forbidden in other pools":
    "仅 PC 跨平台匹配池允许；其他匹配池禁用",
  "available to all teams with console players via M&K":
    "队伍中出现主机键鼠玩家时，双方都可使用文字聊天",
  "added to match settings": "已加入比赛设置",
  "Coastline, Consulate, Outback added; House removed":
    "新增海岸线、领事馆、荒漠；移除豪宅",
  "Operator Ban": "干员禁用",
  "Operator Attrition": "干员损耗制",
  "Montagne, Blackbeard, Blitz, Clash": "禁用 Montagne、Blackbeard、Blitz、Clash",
  "30 seconds": "30 秒",
  "15 seconds": "15 秒",
  "revealed at beginning of round": "回合开始时揭示目标点",
};

function humanize(value) {
  if (!value) return "未命名字段";
  if (FIELD_LABELS[value]) return FIELD_LABELS[value];
  return String(value)
    .replaceAll("_", " ")
    .replaceAll("/", " · ")
    .replace(/\bconsole\b/gi, "主机")
    .replace(/\bsettings?\b/gi, "设置")
    .replace(/\bavailability\b/gi, "可用范围");
}

function renderFacts(facts) {
  const container = byId("tab-content");
  container.replaceChildren();
  if (!facts.length) {
    container.append(emptyContent("没有事实条目", "请检查本次运行结果。"));
    return;
  }
  const table = node("table", "data-table");
  const thead = node("thead");
  const heading = node("tr");
  ["ID", "对象 / 字段", "改动前", "改动后", "证据"].forEach((text) => {
    heading.append(node("th", "", text));
  });
  thead.append(heading);
  const tbody = node("tbody");
  for (const fact of facts) {
    const row = node("tr");
    row.append(
      node("td", "fact-id", fact.id),
      node("td", "", `${humanize(fact.entity)} / ${humanize(fact.field)}`),
      node("td", "change-before", displayValue(fact.before)),
      node("td", "change-after", displayValue(fact.after)),
      node("td", "evidence", formatEvidence(fact.evidence)),
    );
    tbody.append(row);
  }
  table.append(thead, tbody);
  container.append(table);
}

function renderIntents(items) {
  renderCards(
    items,
    (item) => item.id,
    () => "官方设计意图",
    (item) => item.summary_zh,
    (item) => item.fact_ids || [],
  );
}

function renderAnalysis(items) {
  renderCards(
    items,
    (item) => item.id,
    (item) => item.title_zh,
    (item) => item.conclusion_zh,
    (item) => [
      ...(item.fact_ids || []),
      `置信度：${item.confidence}`,
      `迁移性：${item.transferability}`,
    ],
    true,
  );
}

function renderTrends(analysis) {
  const container = byId("tab-content");
  container.replaceChildren();
  const signals = analysis.trend_signals || [];
  if (!analysis.trend_summary_zh || !signals.length) {
    container.append(
      emptyContent(
        "本次还没有跨版本趋势",
        "当前简报可能只分析了单次更新。请选择竞品并点击“生成 AI 简报”。",
      ),
    );
    return;
  }
  const intro = node("div", "overview-intro");
  intro.append(
    node("span", "panel-kicker", "CROSS-VERSION SIGNALS"),
    node("h3", "", "AI 趋势判断（已审核）"),
    node("p", "", analysis.trend_summary_zh),
  );
  const list = node("div", "card-list");
  for (const signal of signals) {
    const card = node("article", "brief-item");
    const head = node("div", "brief-item-head");
    head.append(
      node("h3", "", signal.label_zh),
      node("span", `direction ${signal.direction}`, directionLabel(signal.direction)),
    );
    card.append(
      head,
      node("p", "", signal.summary_zh),
      node(
        "small",
        "change-evidence",
        `覆盖 ${signal.update_count} 次更新 · 证据 ${signal.fact_ids.join(" / ")}`,
      ),
    );
    list.append(card);
  }
  container.append(intro, list);
}

function renderCards(items, idOf, titleOf, bodyOf, tagsOf, includeRationale = false) {
  const container = byId("tab-content");
  container.replaceChildren();
  if (!items.length) {
    container.append(emptyContent("没有相关条目", "本次来源未形成这一层输出。"));
    return;
  }
  const list = node("div", "card-list");
  for (const item of items) {
    const card = node("article", "brief-item");
    const head = node("div", "brief-item-head");
    head.append(node("h3", "", `${idOf(item)} · ${titleOf(item)}`));
    if (item.confidence) {
      head.append(node("span", `confidence ${item.confidence}`, item.confidence));
    }
    card.append(head, node("p", "", bodyOf(item)));
    if (includeRationale && item.rationale_zh) {
      card.append(node("p", "", `画像适配：${item.rationale_zh}`));
    }
    const tags = node("div", "tag-row");
    for (const value of tagsOf(item)) tags.append(node("span", "tag", value));
    card.append(tags);
    list.append(card);
  }
  container.append(list);
}

function renderTrace(events) {
  const container = byId("tab-content");
  container.replaceChildren();
  if (!events.length) {
    container.append(emptyContent("没有执行轨迹", "本次记录可能来自旧版本。"));
    return;
  }
  const list = node("div", "trace-list");
  for (const event of events) {
    const item = node("div", "trace-item");
    item.append(
      node("span", "trace-stage", `${event.stage}/${event.action}`),
      node("p", "", event.summary_zh),
      node("span", "trace-time", `R${event.round} · ${formatTime(event.recorded_at)}`),
    );
    list.append(item);
  }
  container.append(list);
}

function renderSources(sources) {
  const container = byId("source-list");
  container.replaceChildren();
  if (!sources.length) {
    container.append(node("p", "muted", "没有来源元数据"));
    return;
  }
  for (const source of sources) {
    const link = node("a", "source-item");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.append(
      node("strong", "", source.title),
      node(
        "span",
        "",
        `${source.role === "official_intent" ? "官方意图" : "更新事实"} · ${source.source_id}`,
      ),
    );
    container.append(link);
  }
}

async function loadProfile() {
  try {
    const profile = await api("/api/v1/profiles/active?project_id=cf-reference");
    byId("profile-name").textContent = profile.name;
    byId("profile-summary").textContent = profile.summary_zh;
    byId("profile-id").textContent = profile.project_id;
    byId("profile-version").textContent = `v${profile.version}`;
  } catch (error) {
    byId("profile-name").textContent = "画像读取失败";
    byId("profile-summary").textContent = error.message;
  }
}

function displayValue(value) {
  if (value === null || value === undefined || value === "") return "官方未披露旧值";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (VALUE_LABELS[value]) return VALUE_LABELS[value];
  return String(value);
}

function formatEvidence(evidence = []) {
  return evidence.map((item) => `${item.source_id} · ${item.locator}`).join("；");
}

async function startScan() {
  const game = selectedGame();
  if (!game) {
    showToast("请先选择一个竞品");
    return;
  }
  const updateLimit = Number(byId("update-limit").value);
  if (!Number.isSafeInteger(updateLimit) || updateLimit < 1) {
    showToast("请输入大于 0 的整数");
    return;
  }
  try {
    await api("/api/v1/scans", {
      method: "POST",
      body: JSON.stringify({
        source_set_id: game.source_set_id,
        profile_id: "cf-reference",
        update_limit: updateLimit,
      }),
    });
    showToast(`${game.name} 最近 ${updateLimit} 次更新的分析已启动`);
    await refreshStatus();
    scrollPipelineIntoView();
  } catch (error) {
    showToast(error.message);
  }
}

function scrollPipelineIntoView() {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  byId("pipeline-panel").scrollIntoView({
    behavior: reduceMotion ? "auto" : "smooth",
    block: "start",
  });
}

function openScanDialog() {
  if (staticDemo) {
    showToast("GitHub Demo 展示已审核结果；实时生成需在 Agent 服务中运行");
    byId("brief").scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  renderEvolution();
  const updateLimit = byId("update-limit");
  byId("update-limit-hint").textContent =
    `本次生成将抓取并分析最近 ${updateLimit.value} 次更新；确认后才调用模型`;
  byId("scan-dialog").showModal();
  updateLimit.focus();
  updateLimit.select();
}

function bindEvents() {
  byId("refresh-button").addEventListener("click", async () => {
    await Promise.all([refreshStatus({ forceDetail: true }), loadGames()]);
    scrollPipelineIntoView();
  });
  byId("scan-button").addEventListener("click", openScanDialog);
  byId("update-limit").addEventListener("input", () => {
    const selected = byId("update-limit").value;
    byId("update-limit-hint").textContent =
      selected
        ? `本次生成将抓取并分析最近 ${selected} 次更新；确认后才调用模型`
        : "请输入要纳入本次简报的更新次数";
  });
  byId("report-link").addEventListener("click", async (event) => {
    if (staticDemo || !accessToken) return;
    event.preventDefault();
    const reportWindow = window.open("", "_blank");
    try {
      const response = await fetch(byId("report-link").href, {
        headers: { "X-SiegeScope-Token": accessToken },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("报告读取失败");
      const blobUrl = URL.createObjectURL(await response.blob());
      if (reportWindow) reportWindow.location.href = blobUrl;
    } catch (error) {
      if (reportWindow) reportWindow.close();
      showToast(error.message);
    }
  });
  byId("confirm-scan").addEventListener("click", (event) => {
    event.preventDefault();
    byId("scan-dialog").close();
    startScan();
  });
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((item) => item.classList.remove("active"));
      tab.classList.add("active");
      activeTab = tab.dataset.tab;
      renderActiveTab();
    });
  });
  byId("access-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    accessToken = byId("access-code").value;
    try {
      await api("/api/v1/status");
      byId("access-error").textContent = "";
      byId("access-dialog").close();
      await initialize();
    } catch (error) {
      byId("access-error").textContent = error.message;
    }
  });
}

async function initialize() {
  if (staticDemo) {
    const refreshMode = byId("refresh-mode");
    refreshMode.title = "点击可重新读取已发布的静态数据";
    refreshMode.lastChild.textContent = "静态快照";
  }
  await loadGames();
  await Promise.all([refreshStatus(), loadRuns(), loadProfile()]);
  const game = selectedGame();
  if (game?.latest_run_id) await loadRun(game.latest_run_id);
}

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await initialize();
  if (!staticDemo) window.setInterval(() => refreshStatus(), 3000);
});
