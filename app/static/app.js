async function fetchJson(url, options = {}) {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  const text = await res.text();
  if (!res.ok) {
    let message = text || `HTTP ${res.status}`;
    try {
      const j = JSON.parse(text);
      message = j.error || j.detail || message;
    } catch {}
    throw new Error(message);
  }
  try {
    return JSON.parse(text);
  } catch {
    throw new Error("返回不是 JSON");
  }
}

let state = null;
let lastAction = "";
let uiScene = "town";
let feedbackItems = [];
let isDataModalOpen = false;
let isNetModalOpen = false;
let isDiaryModalOpen = false;
let isDiaryGenerating = false;
let selectedDiaryDay = null;
let relationViewFrom = "";
let relationViewTo = "";
let impactView = localStorage.getItem("impactView") || "ring";
let lastVecByNpcId = {};
let lastImpactByNpcId = {};
let impactHistory = [];

const SCENE_META = {
  town: {
    title: "小镇",
    image: "/img/town.png",
    subtitle: "点击底图上的文字按钮切换场景",
  },
  church: {
    title: "教堂",
    image: "/img/church.png",
    subtitle: "可继续切换到忏悔室场景",
  },
  home: {
    title: "家",
    image: "/img/home.png",
    subtitle: "可在家中休息、上网或进行自由行动",
  },
  apartment: {
    title: "公寓",
    image: "/img/apartment.png",
    subtitle: "适合观察、阅读与执行隐蔽行动",
  },
  factory: {
    title: "工厂",
    image: "/img/fac.png",
    subtitle: "高风险区域，适合调查与推进事件",
  },
  room: {
    title: "忏悔室",
    image: "/img/room.png",
    subtitle: "来访者会在这里倾诉，你可在底部输入回应",
  },
};

const TOWN_HOTSPOTS = [
  { scene: "church", label: "教堂", className: "spotChurch" },
  { scene: "home", label: "家", className: "spotHome" },
  { scene: "apartment", label: "公寓", className: "spotApartment" },
  { scene: "factory", label: "工厂", className: "spotFactory" },
];

async function setLocation(location) {
  await fetchJson("/api/location", { method: "POST", body: JSON.stringify({ location }) });
  await loadState();
}

function syncUiScene() {
  const loc = state?.world?.location;
  if (loc === "town") {
    uiScene = "town";
    return;
  }
  if (loc === "church") {
    if (!["church", "room"].includes(uiScene)) {
      uiScene = "church";
    }
    return;
  }
  if (loc === "factory_father" || loc === "factory_rival") {
    uiScene = "factory";
    return;
  }
  if (loc === "home" || loc === "apartment") {
    uiScene = loc;
    return;
  }
  uiScene = "town";
}

function setBodyScene(sceneKey) {
  const current = SCENE_META[sceneKey] || SCENE_META.town;
  document.body.style.backgroundImage = `linear-gradient(rgba(6, 10, 18, 0.28), rgba(6, 10, 18, 0.72)), url('${current.image}')`;
}

function pushFeedback(entry) {
  feedbackItems.push({
    id: `${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
    ...entry,
  });
  feedbackItems = feedbackItems.slice(-30);
}

function describeAction(location, text) {
  const nameMap = {
    town: "小镇",
    church: "教堂",
    room: "忏悔室",
    home: "家",
    apartment: "公寓",
    factory: "工厂",
    park: "公园",
  };
  const locName = nameMap[location] || location;
  return `你在${locName}执行了行动：“${text}”`;
}

async function goToScene(sceneKey) {
  if (sceneKey === "town") {
    lastAction = "已返回小镇。";
    uiScene = "town";
    pushFeedback({ type: "scene", title: "场景切换", description: "已返回小镇。", result: "切换成功" });
    await setLocation("town");
    return;
  }
  if (sceneKey === "church") {
    lastAction = "已进入教堂。";
    uiScene = "church";
    pushFeedback({ type: "scene", title: "场景切换", description: "已进入教堂。", result: "切换成功" });
    await setLocation("church");
    return;
  }
  if (sceneKey === "room") {
    if (state?.world?.location !== "church") {
      await setLocation("church");
    }
    lastAction = "已进入忏悔室。";
    uiScene = "room";
    pushFeedback({ type: "scene", title: "场景切换", description: "已进入忏悔室。", result: "对话界面已就绪" });
    render();
    return;
  }
  if (sceneKey === "home") {
    lastAction = "已进入家。";
    uiScene = "home";
    pushFeedback({ type: "scene", title: "场景切换", description: "已进入家。", result: "切换成功" });
    await setLocation("home");
    return;
  }
  if (sceneKey === "apartment") {
    lastAction = "已进入公寓。";
    uiScene = "apartment";
    pushFeedback({ type: "scene", title: "场景切换", description: "已进入公寓。", result: "切换成功" });
    await setLocation("apartment");
    return;
  }
  if (sceneKey === "factory") {
    lastAction = "已进入工厂。";
    uiScene = "factory";
    pushFeedback({ type: "scene", title: "场景切换", description: "已进入工厂。", result: "切换成功" });
    await setLocation("factory_father");
  }
}

function render() {
  if (!state) return;
  syncUiScene();
  setBodyScene(uiScene);

  document.getElementById("day").textContent = state.world.day;
  document.getElementById("maxDays").textContent = state.world.maxDays;
  document.getElementById("ap").textContent = state.world.ap;
  document.getElementById("stress").textContent = state.world.worldStress;
  document.getElementById("duty").textContent = state.world.duty === "player" ? "玩家" : "修女";

  document.getElementById("aiStatus").textContent = `AI: ${state.aiEnabled ? "on" : "mock"}`;
  syncControls();
  renderWorldMap();
  renderFeedback();
  renderDataModal();
  renderNetModal();
  renderDiaryModal();
  if (uiScene === "room") {
    applyImpactAnimations();
  }
}

async function loadState() {
  state = await fetchJson("/api/state");
  render();
}

function escapeHtml(s) {
  return (s || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#039;");
}

async function reset() {
  feedbackItems = [];
  lastAction = "";
  isDataModalOpen = false;
  isNetModalOpen = false;
  isDiaryModalOpen = false;
  isDiaryGenerating = false;
  selectedDiaryDay = null;
  await fetchJson("/api/reset", { method: "POST", body: JSON.stringify({}) });
  await loadState();
}

async function shutdown() {
  if (!confirm("确定要退出并关闭本地服务吗？（端口将被释放）")) return;
  lastAction = "正在关闭服务…";
  try {
    await fetch("/api/shutdown", { method: "POST" });
  } catch {}
  document.body.innerHTML = `<div style="padding:24px;color:#e6eaf2;font-family:system-ui">服务已关闭（端口已释放）。你可以直接关闭此页面。</div>`;
}

document.getElementById("resetBtn").addEventListener("click", reset);
document.getElementById("shutdownBtn").addEventListener("click", shutdown);
document.getElementById("openDiaryBtn").addEventListener("click", openDiaryModal);
document.getElementById("primaryBtn").addEventListener("click", primary);
document.getElementById("endTalkBtn").addEventListener("click", endTalk);
document.getElementById("sleepBtn").addEventListener("click", sleep);
document.getElementById("closeDataBtn").addEventListener("click", closeDataModal);
document.getElementById("closeNetBtn").addEventListener("click", closeNetModal);
document.getElementById("closeDiaryBtn").addEventListener("click", closeDiaryModal);
document.getElementById("copyDiaryBtn").addEventListener("click", copyDiaryText);
document.getElementById("netSearchBtn").addEventListener("click", netSearch);
document.getElementById("dataOverlay").addEventListener("click", (e) => {
  if (e.target.id === "dataOverlay" || e.target.classList.contains("dataBackdrop")) {
    closeDataModal();
  }
});
document.getElementById("netOverlay").addEventListener("click", (e) => {
  if (e.target.id === "netOverlay" || e.target.classList.contains("dataBackdrop")) {
    closeNetModal();
  }
});
document.getElementById("diaryOverlay").addEventListener("click", (e) => {
  if (e.target.id === "diaryOverlay" || e.target.classList.contains("dataBackdrop")) {
    closeDiaryModal();
  }
});
document.getElementById("playerText").addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    primary();
  }
});
document.getElementById("netQuery").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    netSearch();
  }
});

function syncControls() {
  const loc = state?.world?.location || "town";
  const ws = state?.worldState || {};
  const input = document.getElementById("playerText");
  const primaryBtn = document.getElementById("primaryBtn");
  const endTalkBtn = document.getElementById("endTalkBtn");
  const sleepBtn = document.getElementById("sleepBtn");
  const hint = document.getElementById("sceneHint");
  const diaryBtn = document.getElementById("openDiaryBtn");
  const roomChatActive = uiScene === "room" && loc === "church" && state.world.duty === "player" && !!ws.currentVisitorId;

  endTalkBtn.style.display = roomChatActive ? "inline-flex" : "none";
  sleepBtn.style.display = loc === "home" ? "inline-flex" : "none";
  sleepBtn.disabled = isDiaryGenerating;
  sleepBtn.textContent = isDiaryGenerating ? "日记生成中…" : "休息(结束今天)";
  diaryBtn.disabled = isDiaryGenerating;
  primaryBtn.textContent = uiScene === "room" ? "回复" : "执行";
  primaryBtn.disabled =
    isDataModalOpen ||
    isNetModalOpen ||
    isDiaryModalOpen ||
    isDiaryGenerating ||
    uiScene === "town" ||
    uiScene === "church" ||
    (uiScene === "room" ? !roomChatActive : false);
  input.disabled =
    isDataModalOpen ||
    isNetModalOpen ||
    isDiaryModalOpen ||
    isDiaryGenerating ||
    uiScene === "town" ||
    uiScene === "church" ||
    (uiScene === "room" ? !roomChatActive : false);
  input.placeholder = isDataModalOpen
    ? "能力值弹窗开启中，已禁用输入。"
    : isNetModalOpen
      ? "上网搜索开启中，已禁用输入。"
      : isDiaryGenerating
        ? "神父日记生成中，暂时不能输入。"
        : isDiaryModalOpen
          ? "神父日记弹窗开启中，已禁用输入。"
      : input.disabled
      ? uiScene === "room"
        ? "当前忏悔室没有可进行的对话。"
        : "当前场景请点击地图按钮切换；可在家/公寓/工厂输入行动。"
      : uiScene === "room"
        ? "在这里输入你对来访者的回应"
        : "输入行动并按 Ctrl+Enter 或点击执行";

  if (uiScene === "room") {
    hint.textContent = isDataModalOpen ? "数据面板开启中，AI 对话输入已禁用" : "忏悔室对话已恢复，历史聊天显示在场景右侧";
  } else if (isDiaryGenerating) {
    hint.textContent = "休息中：正在整理今天的记录并生成神父日记";
  } else if (isDiaryModalOpen) {
    hint.textContent = "神父日记已打开：可查看历史、复制内容";
  } else if (isNetModalOpen) {
    hint.textContent = "上网搜索开启中：输入关键词检索镇上的公开信息";
  } else if (uiScene === "church") {
    hint.textContent = "教堂场景可继续切换到忏悔室";
  } else if (uiScene === "town") {
    hint.textContent = "点击地图按钮切换场景";
  } else {
    hint.textContent = "输入行动后将在右侧显示行为描述与结果";
  }
}

function renderFeedback() {
  const el = document.getElementById("feedbackStream");
  if (!feedbackItems.length) {
    el.innerHTML = `<div class="feedbackEmpty">等待玩家输入或场景切换。</div>`;
    return;
  }
  el.innerHTML = feedbackItems
    .slice()
    .reverse()
    .map((item) => renderFeedbackCard(item))
    .join("");
}

function renderFeedbackCard(item) {
  if (item.type === "action" && item.status && item.statChanges) {
    const statLines = Object.entries(item.statChanges || {})
      .map(([key, info]) => {
        const label = statLabel(key);
        return `<div class="feedbackStatLine">${escapeHtml(label)} ${formatSigned(info?.delta ?? 0)} → ${info?.final ?? "-"}</div>`;
      })
      .join("");
    const difficultyLine =
      item.difficultyBand && item.difficultyScore
        ? `<div class="feedbackDifficulty">难度 ${escapeHtml(item.difficultyBand)} · ${escapeHtml(String(item.difficultyScore))}</div>`
        : "";
    const difficultyReasons =
      item.difficultyReasons && item.difficultyReasons.length
        ? `<div class="feedbackDifficultyReasons">${escapeHtml(`判定依据：${item.difficultyReasons.join("；")}`)}</div>`
        : "";
    const failureReason =
      item.status === "fail" && item.check
        ? `<div class="feedbackFailureReason">${escapeHtml(
            `掷骰 ${item.check.roll} + 加成 ${item.check.bonus} ${item.check.comparison} 难度 ${item.check.difficulty}，判定失败`
          )}</div>`
        : "";
    const relationSummary = item.relationSummary
      ? `<div class="feedbackRelationSummary">${escapeHtml(item.relationSummary)}</div>`
      : "";
    const relationLines =
      item.relationChanges && item.relationChanges.length
        ? `<div class="feedbackRelations">${item.relationChanges
            .map((change) => {
              const parts = ["trust", "hostility", "dependency", "fear"]
                .map((key) => {
                  const delta = Number(change?.delta?.[key] ?? 0);
                  if (!delta) return "";
                  return `${vectorLabel(key)} ${formatSigned(delta)}`;
                })
                .filter(Boolean)
                .join(" · ");
              const beforeStatus = relationStatus(change.before || {});
              const afterStatus = relationStatus(change.after || {});
              return `<div class="feedbackRelationLine">${escapeHtml(`${change.fromName} -> ${change.toName}｜${parts || "无变化"}｜状态 ${beforeStatus} -> ${afterStatus}`)}</div>`;
            })
            .join("")}</div>`
        : "";
    return `
      <article class="feedbackCard actionCard">
        <div class="feedbackTop">
          <div class="feedbackStatus ${item.status === "success" ? "ok" : "bad"}">${item.status === "success" ? "成功" : "失败"}</div>
          <div class="feedbackAp">AP -${item.apCost ?? 0}</div>
        </div>
        <div class="feedbackType">${escapeHtml(item.title || "行为反馈")}</div>
        ${difficultyLine}
        <div class="feedbackStats">
          ${statLines}
        </div>
        ${failureReason}
        ${difficultyReasons}
        ${relationSummary}
        ${relationLines}
        <div class="feedbackDesc">${escapeHtml(item.description || "")}</div>
      </article>
    `;
  }
  return `
    <article class="feedbackCard">
      <div class="feedbackType">${escapeHtml(item.title || "反馈")}</div>
      <div class="feedbackDesc">${escapeHtml(item.description || "")}</div>
      <div class="feedbackResult">${escapeHtml(item.result || "")}</div>
    </article>
  `;
}

function formatSigned(n) {
  const num = Number(n || 0);
  return num > 0 ? `+${num}` : `${num}`;
}

function statLabel(key) {
  const labels = {
    action: "行动",
    speech: "言语",
  };
  return labels[key] || key;
}

function vectorLabel(key) {
  const labels = {
    trust: "Trust",
    hostility: "Hostility",
    dependency: "Dependency",
    fear: "Fear",
  };
  return labels[key] || key;
}

function relationStatus(vec) {
  const trust = Number(vec?.trust ?? 0);
  const hostility = Number(vec?.hostility ?? 0);
  const dependency = Number(vec?.dependency ?? 0);
  const fear = Number(vec?.fear ?? 0);
  if (hostility >= 70 || (hostility >= 55 && fear >= 40)) return "敌对";
  if (fear >= 65) return "压迫";
  if (trust >= 70 && hostility <= 20) return "亲近";
  if (dependency >= 60) return "依赖";
  if (hostility >= 40 || fear >= 35) return "紧张";
  if (trust >= 45) return "熟悉";
  return "疏离";
}

function relationSummary(vec) {
  if (!vec) return "暂无数据";
  return `状态：${relationStatus(vec)}｜Trust ${vec.trust} / Hostility ${vec.hostility} / Dependency ${vec.dependency} / Fear ${vec.fear}`;
}

function ensureRelationSelection(npcs) {
  const ids = (npcs || []).map((npc) => npc.id);
  if (!ids.length) {
    relationViewFrom = "";
    relationViewTo = "";
    return;
  }
  if (!relationViewFrom || !ids.includes(relationViewFrom)) {
    relationViewFrom = ids[0];
  }
  if (!relationViewTo || !ids.includes(relationViewTo) || relationViewTo === relationViewFrom) {
    relationViewTo = ids.find((id) => id !== relationViewFrom) || ids[0];
  }
}

function npcNameById(id, npcs) {
  const found = (npcs || []).find((npc) => npc.id === id);
  return found?.name || id;
}

function vectorRow(vec) {
  if (!vec) return "<div class='feedbackEmpty'>暂无数据。</div>";
  return `
    <div class="relationVectorRow">Trust <strong>${vec.trust}</strong></div>
    <div class="relationVectorRow">Hostility <strong>${vec.hostility}</strong></div>
    <div class="relationVectorRow">Dependency <strong>${vec.dependency}</strong></div>
    <div class="relationVectorRow">Fear <strong>${vec.fear}</strong></div>
  `;
}

function buildRelationOverview(npcs) {
  const cards = [];
  for (let i = 0; i < npcs.length; i += 1) {
    for (let j = i + 1; j < npcs.length; j += 1) {
      const a = npcs[i];
      const b = npcs[j];
      const forward = state?.impressions?.[a.id]?.[b.id];
      const backward = state?.impressions?.[b.id]?.[a.id];
      if (!forward || !backward) continue;
      cards.push(`
        <button class="relationPairCard" data-from="${a.id}" data-to="${b.id}">
          <div class="relationPairTitle">${escapeHtml(`${a.name} <-> ${b.name}`)}</div>
          <div class="relationPairStatus">${escapeHtml(`${a.name} -> ${b.name}：${relationStatus(forward)}`)}</div>
          <div class="relationPairStatus">${escapeHtml(`${b.name} -> ${a.name}：${relationStatus(backward)}`)}</div>
        </button>
      `);
    }
  }
  return cards.length ? cards.join("") : `<div class="feedbackEmpty">当前没有可展示的 NPC 关系。</div>`;
}

function renderWorldMap() {
  const mapEl = document.getElementById("worldMap");
  const current = SCENE_META[uiScene] || SCENE_META.town;
  const sceneLabel = current.title;
  const sceneButtons = buildSceneButtons();
  const roomLayout = uiScene === "room" ? buildRoomLayout() : "";

  mapEl.innerHTML =
    uiScene === "room"
      ? roomLayout
      : `
        <div class="mapStage mapStageFull" style="background-image:url('${current.image}')">
          <div class="mapScrim"></div>
          <button class="sceneIconBtn dataBtn" data-open="stats" aria-label="查看能力值">
            <img class="sceneIconImg" src="/img/data.png" alt="查看能力值" />
          </button>
          <div class="sceneMeta">
            <div class="sceneTitle">${escapeHtml(sceneLabel)}</div>
            <div class="sceneSubtitle">${escapeHtml(current.subtitle)}</div>
            <div class="sceneNote">${escapeHtml(lastAction || "")}</div>
          </div>
          ${sceneButtons}
        </div>
      `;

  for (const btn of mapEl.querySelectorAll("[data-goto]")) {
    btn.addEventListener("click", async () => {
      const nextLoc = btn.dataset.goto;
      await goToScene(nextLoc);
    });
  }
  for (const btn of mapEl.querySelectorAll("[data-open='stats']")) {
    btn.addEventListener("click", openDataModal);
  }
  for (const btn of mapEl.querySelectorAll("[data-open='net']")) {
    btn.addEventListener("click", openNetModal);
  }
}

function buildSceneButtons() {
  if (uiScene === "town") {
    return TOWN_HOTSPOTS.map(
      (spot) =>
        `<button class="mapTextBtn ${spot.className}" data-goto="${spot.scene}" aria-label="${spot.label}">${spot.label}</button>`
    ).join("");
  }
  if (uiScene === "church") {
    return `
      <button class="mapTextBtn roomEntranceBtn" data-goto="room" aria-label="进入忏悔室">忏悔室</button>
      <button class="mapExitBtn backToTownBtn" data-goto="town" aria-label="返回小镇">
        <img class="exitIcon" src="/img/exit.png" alt="返回小镇" />
      </button>
    `;
  }
  if (uiScene === "room") {
    return "";
  }
  if (uiScene === "home") {
    return `
      <button class="mapTextBtn spotNet" data-open="net" aria-label="上网">上网</button>
      <button class="mapExitBtn backToTownBtn" data-goto="town" aria-label="返回小镇">
        <img class="exitIcon" src="/img/exit.png" alt="返回小镇" />
      </button>
    `;
  }
  return `<button class="mapExitBtn backToTownBtn" data-goto="town" aria-label="返回小镇"><img class="exitIcon" src="/img/exit.png" alt="返回小镇" /></button>`;
}

function buildRoomLayout() {
  const ws = state?.worldState || {};
  const chat = (ws.chatLog || []).length
    ? (ws.chatLog || [])
        .map((m) => {
          const cls = m.role === "player" ? "player" : m.role === "npc" ? "npc" : "system";
          return `<div class="bubble ${cls}">${escapeHtml(m.text)}</div>`;
        })
        .join("")
    : `<div class="chatEmpty">当前还没有历史对话。</div>`;
  const impactPanel = buildImpactPanelHtml();

  return `
    <div class="roomLayout">
      <section class="roomSceneStage" style="background-image:url('/img/room.png')">
        <div class="mapScrim"></div>
        <button class="sceneIconBtn dataBtn" data-open="stats" aria-label="查看能力值">
          <img class="sceneIconImg" src="/img/data.png" alt="查看能力值" />
        </button>
        <button class="mapExitBtn backToChurchBtn" data-goto="church" aria-label="返回教堂">
          <img class="exitIcon" src="/img/exit.png" alt="返回教堂" />
        </button>
        <div class="sceneMeta roomMeta">
          <div class="sceneTitle">忏悔室</div>
          <div class="sceneSubtitle">右侧为历史聊天记录，底部输入区可继续进行 AI 对话。</div>
          <div class="sceneNote">${escapeHtml(lastAction || "")}</div>
        </div>
      </section>
      <aside class="roomChatPane">
        <div class="roomChatHead">历史聊天</div>
        ${impactPanel}
        <div class="chatPanel">
          <div class="chat">${chat}</div>
        </div>
      </aside>
    </div>
  `;
}

function buildImpactPanelHtml() {
  const ws = state?.worldState || {};
  const npcId = ws.currentVisitorId;
  const playerId = state?.cast?.player?.id;
  if (!npcId || !playerId) {
    return `
      <section class="impactPanel">
        <div class="impactHead">
          <div class="impactTitle">影响面板</div>
        </div>
        <div class="impactEmpty">当前没有来访者。</div>
      </section>
    `;
  }

  const npc = (state?.cast?.npc || []).find((n) => n.id === npcId);
  const name = npc?.name || npcId;
  const issue = ws.currentIssue || {};
  const vec = state?.impressions?.[npcId]?.[playerId] || { trust: 0, hostility: 0, dependency: 0, fear: 0 };
  const prev = lastVecByNpcId[npcId] || vec;
  const headMeta = issue?.summary
    ? `${escapeHtml(issue.summary)} · ${escapeHtml(issue.topic || "general")} · ${escapeHtml(issue.status || "active")}`
    : "尚未建立活跃问题";
  const toggleLabel = impactView === "ring" ? "切换条形" : "切换圆环";
  const toggleTo = impactView === "ring" ? "bar" : "ring";

  return `
    <section class="impactPanel" data-npc="${escapeHtml(npcId)}">
      <div class="impactHead">
        <div>
          <div class="impactTitle">${escapeHtml(name)} · 影响</div>
          <div class="impactMeta">${headMeta}</div>
        </div>
        <button class="btn impactToggle" data-impact-view="${toggleTo}">${toggleLabel}</button>
      </div>
      <div class="impactBody ${impactView === "ring" ? "isRing" : "isBar"}">
        ${impactView === "ring" ? buildRingGauges(prev, vec) : buildBarGauges(prev, vec)}
      </div>
    </section>
  `;
}

function buildRingGauges(prev, vec) {
  const items = [
    { key: "trust", label: "Trust", accent: "#6ea8fe" },
    { key: "hostility", label: "Hostility", accent: "#ff6b6b" },
    { key: "dependency", label: "Dependency", accent: "#b197fc" },
    { key: "fear", label: "Fear", accent: "#ffd43b" },
  ];
  return `
    <div class="gaugeGrid">
      ${items
        .map((it) => {
          const p0 = Number(prev[it.key] ?? 0);
          const p1 = Number(vec[it.key] ?? 0);
          return `
            <div class="gauge" data-dim="${it.key}" style="--p:${p0};--accent:${it.accent}">
              <div class="gaugeInner">
                <div class="gaugeValue" data-value="${p1}">${p0}</div>
                <div class="gaugeLabel">${it.label}</div>
              </div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function buildBarGauges(prev, vec) {
  const items = [
    { key: "trust", label: "Trust", accent: "#6ea8fe" },
    { key: "hostility", label: "Hostility", accent: "#ff6b6b" },
    { key: "dependency", label: "Dependency", accent: "#b197fc" },
    { key: "fear", label: "Fear", accent: "#ffd43b" },
  ];
  return `
    <div class="barList">
      ${items
        .map((it) => {
          const p0 = Number(prev[it.key] ?? 0);
          const p1 = Number(vec[it.key] ?? 0);
          return `
            <div class="barRow" data-dim="${it.key}">
              <div class="barLabel">${it.label}</div>
              <div class="barTrack" style="--accent:${it.accent}">
                <div class="barFill" style="width:${p0}%"></div>
              </div>
              <div class="barValue" data-value="${p1}">${p0}</div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

function applyImpactAnimations() {
  const ws = state?.worldState || {};
  const npcId = ws.currentVisitorId;
  const playerId = state?.cast?.player?.id;
  if (!npcId || !playerId) return;

  const vec = state?.impressions?.[npcId]?.[playerId];
  if (!vec) return;

  const panel = document.querySelector(".impactPanel");
  if (!panel) return;

  const toggle = panel.querySelector(".impactToggle");
  if (toggle && !toggle.__bound) {
    toggle.__bound = true;
    toggle.addEventListener("click", () => {
      impactView = toggle.dataset.impactView || "ring";
      localStorage.setItem("impactView", impactView);
      render();
    });
  }

  const prev = lastVecByNpcId[npcId] || vec;
  lastVecByNpcId[npcId] = { ...vec };

  requestAnimationFrame(() => {
    for (const el of document.querySelectorAll(".gauge")) {
      const dim = el.dataset.dim;
      if (!dim) continue;
      const to = Number(vec[dim] ?? 0);
      el.style.setProperty("--p", String(to));
      const value = el.querySelector(".gaugeValue");
      if (value) value.textContent = String(to);
    }
    for (const row of document.querySelectorAll(".barRow")) {
      const dim = row.dataset.dim;
      if (!dim) continue;
      const to = Number(vec[dim] ?? 0);
      const fill = row.querySelector(".barFill");
      if (fill) fill.style.width = `${to}%`;
      const value = row.querySelector(".barValue");
      if (value) value.textContent = String(to);
    }
  });

  const impact = lastImpactByNpcId[npcId];
  if (!impact || Date.now() - impact.at > 2500) return;

  const deltas = impact.delta || {};
  for (const key of ["trust", "hostility", "dependency", "fear"]) {
    const dv = Number(deltas[key] ?? 0);
    if (!dv) continue;
    const target = panel.querySelector(`[data-dim="${key}"]`);
    if (!target) continue;
    const float = document.createElement("div");
    float.className = "deltaFloat";
    float.textContent = dv > 0 ? `+${dv}` : `${dv}`;
    float.dataset.sign = dv > 0 ? "pos" : "neg";
    target.appendChild(float);
    setTimeout(() => float.remove(), 1100);
  }
}

function renderDataModal() {
  const overlay = document.getElementById("dataOverlay");
  const body = document.getElementById("dataModalBody");
  if (!overlay || !body) return;

  if (!isDataModalOpen) {
    overlay.classList.add("hidden");
    return;
  }

  const player = state?.cast?.player || {};
  const npcs = state?.cast?.npc || [];
  const playerId = player.id;
  const stats = player.stats || {};
  ensureRelationSelection(npcs);
  const statCards = Object.entries(stats)
    .map(
      ([key, value]) => `
        <div class="statCard"><span>${escapeHtml(statLabel(key))}</span><strong>${value ?? "-"}</strong></div>
      `
    )
    .join("");
  const rows = npcs
    .map((npc) => {
      const vec = state?.impressions?.[npc.id]?.[playerId];
      if (!vec) return "";
      return `
        <tr>
          <td>${escapeHtml(npc.name)}</td>
          <td>${vec.trust}</td>
          <td>${vec.hostility}</td>
          <td>${vec.dependency}</td>
          <td>${vec.fear}</td>
        </tr>
      `;
    })
    .join("");
  const fromNpc = npcs.find((npc) => npc.id === relationViewFrom) || npcs[0];
  const toNpc = npcs.find((npc) => npc.id === relationViewTo) || npcs[1] || npcs[0];
  const forwardVec = fromNpc && toNpc ? state?.impressions?.[fromNpc.id]?.[toNpc.id] : null;
  const reverseVec = fromNpc && toNpc ? state?.impressions?.[toNpc.id]?.[fromNpc.id] : null;
  const relationHistory = (state?.worldState?.relationHistory || [])
    .filter((item) => {
      if (!fromNpc || !toNpc) return false;
      return (
        (item.fromId === fromNpc.id && item.toId === toNpc.id) ||
        (item.fromId === toNpc.id && item.toId === fromNpc.id)
      );
    })
    .slice()
    .reverse()
    .map((item) => {
      const deltas = ["trust", "hostility", "dependency", "fear"]
        .map((key) => {
          const delta = Number(item?.delta?.[key] ?? 0);
          if (!delta) return "";
          return `${vectorLabel(key)} ${formatSigned(delta)}`;
        })
        .filter(Boolean)
        .join(" · ");
      return `
        <article class="relationHistoryItem">
          <div class="relationHistoryHead">
            <span>Day ${item.day}</span>
            <span>${escapeHtml(item.source || "关系变化")}</span>
          </div>
          <div class="relationHistoryTitle">${escapeHtml(`${item.fromName} -> ${item.toName}`)}</div>
          <div class="relationHistoryText">${escapeHtml(deltas || "无可见变化")}</div>
          <div class="relationHistoryText">${escapeHtml(`状态 ${relationStatus(item.before || {})} -> ${relationStatus(item.after || {})}`)}</div>
          ${item.note ? `<div class="relationHistoryNote">${escapeHtml(item.note)}</div>` : ""}
        </article>
      `;
    })
    .join("");

  body.innerHTML = `
    <section class="dataSection">
      <div class="dataSectionTitle">玩家核心能力</div>
      <div class="statGrid">
        ${statCards}
      </div>
    </section>
    <section class="dataSection">
      <div class="dataSectionTitle">角色对玩家的四维向量</div>
      <div class="vectorTableWrap">
        <table class="vectorTable">
          <thead>
            <tr>
              <th>角色</th>
              <th>Trust</th>
              <th>Hostility</th>
              <th>Dependency</th>
              <th>Fear</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </section>
    <section class="dataSection">
      <div class="dataSectionTitle">NPC 关系总览</div>
      <div class="relationPairGrid">
        ${buildRelationOverview(npcs)}
      </div>
    </section>
    <section class="dataSection">
      <div class="dataSectionTitle">NPC 关系详情</div>
      <div class="relationSelectors">
        <select id="relationFromSelect" class="relationSelect">
          ${npcs
            .map((npc) => `<option value="${npc.id}" ${npc.id === relationViewFrom ? "selected" : ""}>${escapeHtml(npc.name)}</option>`)
            .join("")}
        </select>
        <span class="relationArrow">-></span>
        <select id="relationToSelect" class="relationSelect">
          ${npcs
            .map((npc) => `<option value="${npc.id}" ${npc.id === relationViewTo ? "selected" : ""}>${escapeHtml(npc.name)}</option>`)
            .join("")}
        </select>
      </div>
      <div class="relationDetailGrid">
        <section class="relationDetailCard">
          <div class="relationDetailTitle">${escapeHtml(`${npcNameById(relationViewFrom, npcs)} -> ${npcNameById(relationViewTo, npcs)}`)}</div>
          <div class="relationDetailSummary">${escapeHtml(relationSummary(forwardVec))}</div>
          <div class="relationVectorGrid">${vectorRow(forwardVec)}</div>
        </section>
        <section class="relationDetailCard">
          <div class="relationDetailTitle">${escapeHtml(`${npcNameById(relationViewTo, npcs)} -> ${npcNameById(relationViewFrom, npcs)}`)}</div>
          <div class="relationDetailSummary">${escapeHtml(relationSummary(reverseVec))}</div>
          <div class="relationVectorGrid">${vectorRow(reverseVec)}</div>
        </section>
      </div>
      <div class="relationHistoryList">
        ${relationHistory || `<div class="feedbackEmpty">这两位 NPC 之间还没有记录到历史关系变更。</div>`}
      </div>
    </section>
    <section class="dataSection">
      <div class="dataSectionTitle">最近对话影响记录</div>
      <div class="vectorTableWrap">
        <table class="vectorTable">
          <thead>
            <tr>
              <th>Day</th>
              <th>角色</th>
              <th>结果</th>
              <th>ΔT</th>
              <th>ΔH</th>
              <th>ΔD</th>
              <th>ΔF</th>
            </tr>
          </thead>
          <tbody>
            ${impactHistory.length
              ? impactHistory
                  .slice()
                  .reverse()
                  .slice(0, 12)
                  .map((it) => {
                    const d = it.delta || {};
                    return `
                      <tr>
                        <td>${it.day ?? "-"}</td>
                        <td>${escapeHtml(it.npcName || it.npcId || "-")}</td>
                        <td>${escapeHtml(it.success || "-")}</td>
                        <td>${d.trust ?? 0}</td>
                        <td>${d.hostility ?? 0}</td>
                        <td>${d.dependency ?? 0}</td>
                        <td>${d.fear ?? 0}</td>
                      </tr>
                    `;
                  })
                  .join("")
              : `<tr><td colspan="7">还没有可展示的对话影响记录。</td></tr>`}
          </tbody>
        </table>
      </div>
    </section>
  `;

  overlay.classList.remove("hidden");
  const fromSelect = document.getElementById("relationFromSelect");
  const toSelect = document.getElementById("relationToSelect");
  if (fromSelect) {
    fromSelect.addEventListener("change", (event) => {
      relationViewFrom = event.target.value;
      if (relationViewFrom === relationViewTo) {
        relationViewTo = npcs.find((npc) => npc.id !== relationViewFrom)?.id || relationViewFrom;
      }
      renderDataModal();
    });
  }
  if (toSelect) {
    toSelect.addEventListener("change", (event) => {
      relationViewTo = event.target.value;
      if (relationViewTo === relationViewFrom) {
        relationViewFrom = npcs.find((npc) => npc.id !== relationViewTo)?.id || relationViewTo;
      }
      renderDataModal();
    });
  }
  for (const btn of body.querySelectorAll(".relationPairCard")) {
    btn.addEventListener("click", () => {
      relationViewFrom = btn.dataset.from || relationViewFrom;
      relationViewTo = btn.dataset.to || relationViewTo;
      renderDataModal();
    });
  }
}

function openDataModal() {
  isDataModalOpen = true;
  syncControls();
  renderDataModal();
}

function closeDataModal() {
  isDataModalOpen = false;
  syncControls();
  renderDataModal();
}

function renderNetModal() {
  const overlay = document.getElementById("netOverlay");
  const results = document.getElementById("netResults");
  if (!overlay || !results) return;
  if (!isNetModalOpen) {
    overlay.classList.add("hidden");
    return;
  }

  const items = (state?.worldState?.netFeed || []).slice().reverse();
  if (!items.length) {
    results.innerHTML = `<div class="feedbackEmpty">没有搜索记录。</div>`;
  } else {
    results.innerHTML = items
      .map(
        (it) => `
          <article class="netArticle ${String(it.title || "").includes("广告") ? "ad" : ""}">
            <div class="netTitle">${escapeHtml(it.title || "搜索结果")}</div>
            <div class="netMeta">Day ${it.day} · ${escapeHtml(it.channel || "net")}</div>
            <div class="netText">${escapeHtml(it.body || "")}</div>
            ${String(it.title || "").includes("广告") ? `<div class="netAdBadge">肯德基广告</div>` : ""}
          </article>
        `
      )
      .join("");
  }
  overlay.classList.remove("hidden");
}

function openNetModal() {
  if (uiScene !== "home") return;
  isNetModalOpen = true;
  const input = document.getElementById("netQuery");
  if (input) input.value = "";
  syncControls();
  renderNetModal();
  if (input) input.focus();
}

function closeNetModal() {
  isNetModalOpen = false;
  syncControls();
  renderNetModal();
}

function renderDiaryModal() {
  const overlay = document.getElementById("diaryOverlay");
  const list = document.getElementById("diaryList");
  const status = document.getElementById("diaryStatus");
  const content = document.getElementById("diaryContent");
  const copyBtn = document.getElementById("copyDiaryBtn");
  if (!overlay || !list || !status || !content || !copyBtn) return;

  if (!isDiaryModalOpen) {
    overlay.classList.add("hidden");
    return;
  }

  const diaries = (state?.worldState?.priestDiaries || []).slice().sort((a, b) => Number(b.day || 0) - Number(a.day || 0));
  if (selectedDiaryDay == null && diaries.length) {
    selectedDiaryDay = diaries[0].day;
  }
  const current = diaries.find((item) => Number(item.day) === Number(selectedDiaryDay)) || diaries[0] || null;
  if (current && selectedDiaryDay == null) {
    selectedDiaryDay = current.day;
  }

  list.innerHTML = diaries.length
    ? diaries
        .map(
          (item) => `
            <button class="diaryItem ${Number(item.day) === Number(current?.day) ? "active" : ""}" data-day="${item.day}">
              <div class="diaryItemDay">Day ${item.day}</div>
              <div class="diaryItemTitle">${escapeHtml(item.title || `Day ${item.day} 神父日记`)}</div>
              <div class="diaryItemMeta">${escapeHtml(item.generatedBy === "ai" ? "LLM 整理" : "本地兜底")}</div>
            </button>
          `
        )
        .join("")
    : `<div class="feedbackEmpty">还没有历史日记。</div>`;

  if (isDiaryGenerating) {
    status.textContent = "日记正在生成中，请稍候…";
  } else if (current) {
    status.textContent = `${current.title || `Day ${current.day} 神父日记`}｜${current.generatedBy === "ai" ? "LLM 整理" : "本地兜底"}`;
  } else {
    status.textContent = "尚未生成日记。";
  }

  const tagList = Array.isArray(current?.highlights) ? current.highlights : [];
  content.innerHTML = current
    ? `
      <section class="diaryTagSection">
        <div class="diaryTagHead">
          <div class="diaryTagTitle">今日事件总结</div>
          <div class="diaryTagHint">每个标签对应一个独立事件，长度 5 至 9 个字</div>
        </div>
        <div class="diaryTagForm">
          <input id="diaryTagInput" class="diaryTagInput" maxlength="18" placeholder="输入 5-9 字事件标签" ${isDiaryGenerating ? "disabled" : ""} />
          <button id="addDiaryTagBtn" class="btn primary" ${isDiaryGenerating ? "disabled" : ""}>添加标签</button>
        </div>
        <div class="diaryTagList">
          ${
            tagList.length
              ? tagList
                  .map(
                    (tag) => `
                      <span class="diaryTag">
                        <span class="diaryTagText">${escapeHtml(tag)}</span>
                        <button class="diaryTagRemove" data-tag="${escapeHtml(tag)}" aria-label="删除标签">×</button>
                      </span>
                    `
                  )
                  .join("")
              : `<div class="feedbackEmpty">还没有事件标签，可手动添加。</div>`
          }
        </div>
      </section>
      <article class="diaryArticle">
        <div class="diaryArticleTitle">${escapeHtml(current.title || `Day ${current.day} 神父日记`)}</div>
        <div class="diaryArticleBody">${escapeHtml(current.body || "")}</div>
      </article>
    `
    : `<div class="feedbackEmpty">结束一天后，这里会出现当日生成的神父日记。</div>`;

  copyBtn.disabled = !current;
  overlay.classList.remove("hidden");
  for (const btn of list.querySelectorAll(".diaryItem")) {
    btn.addEventListener("click", () => {
      selectedDiaryDay = Number(btn.dataset.day);
      renderDiaryModal();
    });
  }
  const addBtn = document.getElementById("addDiaryTagBtn");
  const tagInput = document.getElementById("diaryTagInput");
  if (addBtn) {
    addBtn.addEventListener("click", addDiaryTag);
  }
  if (tagInput) {
    tagInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        addDiaryTag();
      }
    });
  }
  for (const btn of content.querySelectorAll(".diaryTagRemove")) {
    btn.addEventListener("click", () => removeDiaryTag(btn.dataset.tag || ""));
  }
}

function openDiaryModal(day = null) {
  if (typeof day === "number") {
    selectedDiaryDay = day;
  } else if (selectedDiaryDay == null) {
    const latest = (state?.worldState?.priestDiaries || []).slice().sort((a, b) => Number(b.day || 0) - Number(a.day || 0))[0];
    selectedDiaryDay = latest?.day ?? null;
  }
  isDiaryModalOpen = true;
  syncControls();
  renderDiaryModal();
}

function closeDiaryModal() {
  isDiaryModalOpen = false;
  syncControls();
  renderDiaryModal();
}

function normalizeDiaryTagInput(text, trim = true) {
  let cleaned = String(text || "").replace(/[\s,，。.!！?？:：;；、'"“”‘’\[\]\(\)（）【】<>《》/\\|]+/g, "");
  if (trim && cleaned.length > 9) {
    cleaned = cleaned.slice(0, 9);
  }
  return cleaned;
}

function getCurrentDiary() {
  const diaries = state?.worldState?.priestDiaries || [];
  return diaries.find((item) => Number(item.day) === Number(selectedDiaryDay)) || null;
}

async function addDiaryTag() {
  const current = getCurrentDiary();
  const input = document.getElementById("diaryTagInput");
  if (!current || !input) return;
  const normalized = normalizeDiaryTagInput(input.value, true);
  if (normalized.length < 5 || normalized.length > 9) {
    pushFeedback({
      type: "error",
      title: "今日事件标签",
      description: input.value || "空标签",
      result: "标签长度需控制在 5 至 9 个字",
    });
    renderFeedback();
    return;
  }
  try {
    await fetchJson("/api/diary/tags", {
      method: "POST",
      body: JSON.stringify({ day: current.day, op: "add", tag: normalized }),
    });
    input.value = "";
    await loadState();
    openDiaryModal(current.day);
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "今日事件标签",
      description: normalized,
      result: `添加失败：${e?.message ?? e}`,
    });
    renderFeedback();
  }
}

async function removeDiaryTag(tag) {
  const current = getCurrentDiary();
  if (!current || !tag) return;
  try {
    await fetchJson("/api/diary/tags", {
      method: "POST",
      body: JSON.stringify({ day: current.day, op: "remove", tag }),
    });
    await loadState();
    openDiaryModal(current.day);
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "今日事件标签",
      description: tag,
      result: `删除失败：${e?.message ?? e}`,
    });
    renderFeedback();
  }
}

async function copyDiaryText() {
  const current = getCurrentDiary();
  if (!current?.body) return;
  try {
    await navigator.clipboard.writeText(current.body);
    pushFeedback({
      type: "system",
      title: "神父日记",
      description: current.title || `Day ${current.day} 神父日记`,
      result: "已复制到剪贴板",
    });
    renderFeedback();
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "神父日记",
      description: current.title || `Day ${current.day} 神父日记`,
      result: `复制失败：${e?.message ?? e}`,
    });
    renderFeedback();
  }
}

async function netSearch() {
  if (!state || !isNetModalOpen) return;
  const input = document.getElementById("netQuery");
  const btn = document.getElementById("netSearchBtn");
  const q = (input?.value || "").trim();
  if (!q) return;
  if (btn) btn.disabled = true;
  try {
    const data = await fetchJson("/api/net/search", { method: "POST", body: JSON.stringify({ query: q }) });
    lastAction = data.ok ? `你搜索了“${q}”。` : data.error || "搜索失败";
    pushFeedback({
      type: "net",
      title: "上网搜索",
      description: `搜索：${q}`,
      result: data.ok ? `已获取结果｜AP ${data.ap ?? state.world.ap}` : `失败：${data.error || "未知错误"}`,
    });
    await loadState();
    renderNetModal();
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "上网搜索",
      description: `搜索：${q}`,
      result: `失败：${e?.message ?? e}`,
    });
    renderFeedback();
  } finally {
    if (btn) btn.disabled = false;
    syncControls();
  }
}

async function primary() {
  if (!state) return;
  const input = document.getElementById("playerText");
  const primaryBtn = document.getElementById("primaryBtn");
  const text = input.value.trim();
  if (!text || primaryBtn.disabled || isDataModalOpen || isNetModalOpen) return;

  const beforeState = state;
  primaryBtn.disabled = true;
  primaryBtn.textContent = "处理中…";

  try {
    const inConfessional = uiScene === "room" && state.world.location === "church" && state.world.duty === "player";
    const data = inConfessional
      ? await fetchJson("/api/confessional/reply", { method: "POST", body: JSON.stringify({ playerText: text }) })
      : await fetchJson("/api/action", { method: "POST", body: JSON.stringify({ playerText: text }) });
    input.value = "";
    lastAction = inConfessional ? "已完成一轮忏悔室回复。" : data.message || data.error || "已执行。";
    if (inConfessional) {
      pushFeedback({
        type: "action",
        title: "忏悔室回应",
        description: describeAction(uiScene, text),
        result: data.ok
          ? `结果：${data.result?.resolution?.success || "已提交"}｜AI 解析已更新`
          : `结果：${data.error || "执行失败"}`,
      });
      const npcId = data?.result?.npcId || beforeState?.worldState?.currentVisitorId;
      const npc = (beforeState?.cast?.npc || []).find((n) => n.id === npcId);
      const delta = data?.result?.effectsApplied?.[0]?.delta || null;
      if (data.ok && npcId && delta) {
        lastImpactByNpcId[npcId] = { delta, at: Date.now() };
        impactHistory.push({
          at: Date.now(),
          day: beforeState?.world?.day,
          npcId,
          npcName: npc?.name || npcId,
          success: data?.result?.resolution?.success || "-",
          roll: data?.result?.resolution?.roll,
          delta,
        });
        impactHistory = impactHistory.slice(-80);
        pushFeedback({
          type: "impact",
          title: "对话影响",
          description: `${npc?.name || npcId}：Trust ${delta.trust >= 0 ? "+" : ""}${delta.trust} / Hostility ${
            delta.hostility >= 0 ? "+" : ""
          }${delta.hostility} / Dependency ${delta.dependency >= 0 ? "+" : ""}${delta.dependency} / Fear ${
            delta.fear >= 0 ? "+" : ""
          }${delta.fear}`,
          result: "影响已应用到印象向量",
        });
      }
    } else if (data.statChanges && data.feedback?.summary) {
      pushFeedback({
        type: "action",
        title: data.actionLabel || "自由行动",
        status: data.outcome || (data.ok ? "success" : "fail"),
        apCost: data.apCost ?? 0,
        difficultyBand: data.difficultyBand || "",
        difficultyScore: data.difficulty ?? null,
        difficultyReasons: data.difficultyReasons || [],
        check: data.check || null,
        statChanges: data.statChanges || {
          action: { delta: 0, final: state?.cast?.player?.stats?.action ?? "-" },
          speech: { delta: 0, final: state?.cast?.player?.stats?.speech ?? "-" },
        },
        relationChanges: data.relationChanges || [],
        relationSummary: data.relationSummary || "",
        description: data.feedback?.summary || `[${data.actionLabel || "行动"}]——你尝试${text}。`,
      });
    } else {
      pushFeedback({
        type: "action",
        title: data.actionLabel || "行为描述",
        description: describeAction(uiScene, text),
        result: data.ok
          ? `结果：${data.message || "执行成功"}｜AP ${data.ap ?? state.world.ap}`
          : `结果：${data.error || "执行失败"}`,
      });
    }
    await loadState();
    if (uiScene === "room") {
      const panel = document.querySelector(".chatPanel");
      if (panel) panel.scrollTop = panel.scrollHeight;
    }
  } catch (e) {
    const message = `失败：${e?.message ?? e}`;
    lastAction = message;
    pushFeedback({
      type: "error",
      title: "行为描述",
      description: describeAction(uiScene, text),
      result: message,
    });
    renderFeedback();
    syncControls();
  } finally {
    primaryBtn.textContent = uiScene === "room" ? "回复" : "执行";
    syncControls();
  }
}

async function endTalk() {
  if (uiScene !== "room" || isDataModalOpen) return;
  try {
    await fetchJson("/api/confessional/end", { method: "POST", body: JSON.stringify({}) });
    lastAction = "已结束当前忏悔室对话。";
    pushFeedback({
      type: "scene",
      title: "对话控制",
      description: "你结束了当前忏悔室对话。",
      result: "下一位来访者将按队列进入，或本次接待结束",
    });
    await loadState();
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "对话控制",
      description: "尝试结束当前忏悔室对话",
      result: `失败：${e?.message ?? e}`,
    });
    renderFeedback();
  }
}

async function sleep() {
  if (isDiaryGenerating) return;
  try {
    isDiaryGenerating = true;
    syncControls();
    pushFeedback({
      type: "settlement",
      title: "神父日记",
      description: `正在整理 Day ${state?.world?.day ?? "?"} 的行动与忏悔记录`,
      result: "日记生成中…",
    });
    renderFeedback();
    const data = await fetchJson("/api/sleep", { method: "POST", body: JSON.stringify({}) });
    lastAction = "进入新的一天。";
    pushFeedback({
      type: "settlement",
      title: "日结算",
      description: `进入第 ${data.result?.day || data.day || "?"} 天`,
      result: `结算完成｜Stress 变化 ${data.result?.resolved?.stressDelta ?? 0}`,
    });
    await loadState();
    if (data?.diary?.day != null) {
      selectedDiaryDay = Number(data.diary.day);
      isDiaryModalOpen = true;
      renderDiaryModal();
      pushFeedback({
        type: "settlement",
        title: "神父日记",
        description: data.diary.title || `Day ${data.diary.day} 神父日记`,
        result: "日记已生成，可在弹窗中查看与复制",
      });
      renderFeedback();
    }
  } catch (e) {
    pushFeedback({
      type: "error",
      title: "日结算",
      description: "尝试结束今天",
      result: `失败：${e?.message ?? e}`,
    });
    renderFeedback();
  } finally {
    isDiaryGenerating = false;
    syncControls();
  }
}

loadState();
