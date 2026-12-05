"use strict";

const byId = (id) => document.getElementById(id);
const content = byId("view-content");
const predictionPanel = createAnalysisPrediction(content);
const controls = byId("view-controls");
const enumViews = {
  user: ["用户端", "我的电池", "查看电池状态、风险提醒及服务进度。"],
  analysis: ["智能分析端", "风险研判", "结合遥测窗口、三模型影子预测和知识条目，核对告警并交接售后。"],
  service: ["售后服务端", "售后核查", "按优先级指派/改派核查站点，处理车主反馈与分析线索并登记结果。"],
  quality: ["企业质量端", "批次风险", "按同型号、固件和工况比较批次异常率与售后结论分布，跟踪研发改进闭环。"],
  engineering: ["研发制造端", "研发改进", "管理改进单、运行自定义参数沙盒与扩展压力复验，查看模型盲测看板。"],
  admin: ["平台运维", "运维与配置中心", "配置雅迪云模型接入、查看运行健康状态并核实外部数据导入。"],
};
const labels = {
  normal: "无活动预警", yellow: "风险预警", red: "高风险预警", unknown: "数据不足",
  pending: "待指派", assigned: "待核查", reviewed: "已核查", closed: "已关闭",
  confirmed: "核查确认", not_found: "未复现", data_issue: "数据问题",
  charge: "充电", charging: "充电", idle: "静置", discharge: "放电", driving: "骑行",
  running: "运行中", paused: "已暂停", complete: "回放完成", waiting: "待回放",
  valid: "数据有效", insufficient: "数据不足", active: "持续", resolved: "已解除",
  assign: "指派站点", reassign: "改派站点", review: "登记核查", close: "关闭工单",
  create: "建立工单", reopen: "红警重开", request: "发起核查",
  risk_upgrade: "告警升红", recheck: "升红后重新核查", link_feedback: "收录反馈",
  received: "已收到", deferred: "暂缓", not_reproduced: "现场未复现", insufficient_data: "数据不足，结论待定",
  signal: "批次线索", suspected: "待调查", open: "待处理", verified: "已复验", archived: "已归档",
  observed: "已观测", acknowledged: "调度已接收", dismissed: "已忽略",
  rule: "规则告警", owner: "车主申请", analyst: "分析岗提报", feedback: "车主反馈转单",
  simulation: "本地仿真", imported: "外部导入",
};
const app = {
  route: { view: "user" }, batteryId: null, data: null, dataError: false,
  extras: {}, refreshGeneration: 0, detailGeneration: 0, replayBusy: false,
  poll: 0, toast: 0, draw: 0, rendered: "", explanationCache: new Map(),
  session: null, staffToken: "", staffLocked: false, staffGeneration: 0, serviceTicketId: null,
  ticketRequests: new Map(),
};
const API = "/api/battery";
const getList = (items) => Array.isArray(items) ? items : [];
const isNumber = (value) => typeof value === "number" && Number.isFinite(value);
const hasValue = (value) => value !== null && value !== undefined && value !== "";
const idText = (value) => hasValue(value) ? String(value) : "";
const equalId = (left, right) => idText(left) === idText(right);
const escapeText = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const shown = (value, fallback = "—") => hasValue(value) ? escapeText(value) : fallback;
const label = (value, fallback = "—") => labels[value] || shown(value, fallback);
const fixed = (value, places = 0) => isNumber(value) ? value.toFixed(places) : "—";
const percent = (value, places = 0) => isNumber(value) ? `${(value * 100).toFixed(places)}%` : "—";
const apiPath = (value) => encodeURIComponent(idText(value));
const clock = (value) => {
  const seconds = Math.max(0, Math.floor(Number(value) || 0));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
};
const idBadge = (value) => `<span class="badge-id">${shown(value)}</span>`;

function routeHref(view, parameters = {}) {
  const url = new URLSearchParams();
  for (const [key, value] of Object.entries(parameters)) {
    if (hasValue(value)) url.set(key, String(value));
  }
  return `#${view}${url.size ? `?${url}` : ""}`;
}

function parseRoute() {
  const hash = location.hash.slice(1);
  const split = hash.indexOf("?");
  const page = split < 0 ? hash : hash.slice(0, split);
  const parameters = new URLSearchParams(split < 0 ? "" : hash.slice(split + 1));
  return {
    view: Object.hasOwn(enumViews, page) ? page : /^\/console\/?$/.test(location.pathname) ? "service" : "user",
    desk: parameters.get("desk"), feedback: parameters.get("feedback"),
    replay: parameters.get("replay"),
    battery: parameters.get("battery"),
    event: parameters.get("event"),
    ticket: parameters.get("ticket"),
    signal: parameters.get("signal"),
    improvement: parameters.get("improvement"),
  };
}

function mayView(view) {
  return app.session?.views.includes(view) === true;
}

function applyRoute() {
  const route = parseRoute();
  if (app.session && !mayView(route.view)) {
    history.replaceState(null, "", routeHref(app.session.views[0]));
    app.route = parseRoute();
  } else {
    app.route = route;
  }
}

function dateValue(value) {
  if (!hasValue(value)) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return shown(value);
  return escapeText(date.toLocaleTimeString("zh-CN", {
    hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "Asia/Shanghai",
  }));
}

// 完整日期时间（Asia/Shanghai），用于时间戳的本地化显示，避免直接暴露 ISO 原文。
function dateText(value) {
  if (!hasValue(value)) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return shown(value);
  return escapeText(date.toLocaleString("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit",
    hour12: false, hour: "2-digit", minute: "2-digit", timeZone: "Asia/Shanghai",
  }));
}

function status(value, text = labels[value] || "未知") {
  const tone = ({
    normal: "normal", yellow: "yellow", red: "red",
    closed: "normal", reviewed: "normal", pending: "yellow", assigned: "unknown",
    valid: "normal", complete: "normal", running: "normal",
  })[value] || "unknown";
  return `<span class="status tone-${tone}">${escapeText(text)}</span>`;
}

function effectiveSeverity(pack) {
  if (!pack) return "unknown";
  if (["red", "yellow"].includes(pack.severity)) return pack.severity;
  return pack.data_status === "valid" ? "normal" : "unknown";
}

function safeSource(href) {
  if (typeof href !== "string" || !href) return null;
  try {
    const url = new URL(href, location.origin);
    if (url.protocol === "https:" || url.origin === location.origin && url.protocol === "http:") return url.href;
  } catch {
    return null;
  }
  return null;
}

function fieldValue(value) {
  if (!hasValue(value)) return "—";
  if (typeof value !== "object") return escapeText(value);
  if (Array.isArray(value)) return value.map(fieldValue).join(" · ");
  const best = value.text ?? value.description ?? value.summary ?? value.title ?? value.detail;
  if (hasValue(best)) return fieldValue(best);
  return Object.entries(value).filter(([, part]) => hasValue(part))
    .map(([key, part]) => `${escapeText(key)} ${fieldValue(part)}`).join(" · ");
}

function errorMessage(body) {
  return typeof body?.error === "string" ? body.error : typeof body?.detail === "string" ? body.detail : body?.message || body?.error?.message || "";
}

async function request(path, { method = "GET", body, timeout = 15000 } = {}) {
  const generation = app.staffGeneration;
  const headers = {};
  if (app.staffToken) headers.Authorization = `Bearer ${app.staffToken}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(API + path, {
    method, headers, signal: AbortSignal.timeout(timeout), cache: "no-store",
    credentials: "same-origin", redirect: "error", body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json().catch(() => null);
  if (generation !== app.staffGeneration) throw new Error("员工会话已更换。");
  if (response.status === 401 || response.status === 403 && path === "/session") {
    lockStaff(app.staffToken ? "员工凭据未通过验证，请重新输入。" : "");
    throw new Error("需要员工访问权限。");
  }
  if (!response.ok || result === null) {
    const error = new Error(errorMessage(result) || `请求未完成（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return result;
}

function lockStaff(message = "") {
  if (document.documentElement.dataset.accountArea) { location.reload(); return; }
  if (app.data && app.staffToken) {
    history.replaceState(null, "", routeHref(app.route.view));
    app.route = parseRoute();
  }
  app.staffGeneration++;
  app.refreshGeneration++;
  app.detailGeneration++;
  clearTimeout(app.poll);
  clearTimeout(app.toast);
  window.ui?.clearToasts?.();
  app.staffToken = "";
  app.session = null;
  app.staffLocked = true;
  resetStaffBoard();
  app.data = null;
  app.batteryId = null;
  app.extras = {};
  app.rendered = "";
  app.serviceTicketId = null;
  app.initialReplay = null;
  app.playedReplay = false;
  app.replayBusy = false;
  app.loadingExplanation = null;
  app.explanationCache.clear();
  app.ticketRequests.clear();
  predictionPanel.close();
  closeServiceEvidence();
  content.replaceChildren();
  controls.replaceChildren();
  connectionError();
  byId("staff-token").value = "";
  byId("staff-feedback").textContent = message;
  byId("staff-feedback").hidden = !message;
  byId("staff-access").hidden = false;
  byId("staff-logout").hidden = true;
  byId("crumb-view").textContent = "员工登录";
  byId("model-setup").hidden = true;
  document.querySelector(".brand").setAttribute("href", "/platform");
  document.body.setAttribute("data-staff-locked", "");
  window.dispatchEvent(new Event("battery:staff-locked"));
  byId("staff-token").focus();
}

function connectionError(message = "") {
  const banner = byId("connection-error");
  banner.firstElementChild.textContent = message;
  banner.hidden = !message;
}

function showToast(message, error = false) {
  if (app.staffLocked) return;
  window.ui?.showToast?.(message, error ? "error" : "info");
}

function setOptions(select, options, value) {
  const html = options.map((option) => `<option value="${escapeText(option.value)}">${escapeText(option.text)}</option>`).join("");
  if (select.dataset.options !== html) {
    select.innerHTML = html;
    select.dataset.options = html;
  }
  if (hasValue(value) && !equalId(select.value, value)) select.value = String(value);
}

function renderReplay() {
  const play = byId("play");
  const step = byId("step");
  const scenario = byId("scenario");
  const speed = byId("speed");
  const reset = byId("reset");
  const replay = app.data?.replay;
  const canControl = app.session?.can_control_replay === true && !app.route.replay && !isImportDesk();
  document.querySelector(".replay").hidden = !replay || Boolean(app.session?.site) || app.route.view === "admin" || isImportDesk();
  document.querySelector(".replay-field").hidden = !canControl;
  document.querySelector(".replay-controls").hidden = !canControl;
  const locked = !canControl || !replay || app.replayBusy || app.dataError;
  step.hidden = app.route.view !== "service";
  step.disabled = locked || replay?.status !== "paused" || replay.completed_windows >= replay.total_windows;
  play.disabled = scenario.disabled = speed.disabled = reset.disabled = locked;
  if (!replay) return;
  setOptions(scenario, getList(app.data.scenarios).map((row) => ({ value: row.id, text: row.label })), replay.scenario);
  if (!equalId(speed.value, replay.speed)) speed.value = String(replay.speed);
  const completed = Number(replay.completed_windows) || 0;
  const total = Number(replay.total_windows) || 0;
  const interval = Number(replay.window_seconds) || 0;
  const display = replay.status === "paused" && completed === 0 ? "waiting" : replay.status;
  const playAction = replay.status === "running" ? "pause" : replay.status === "complete" ? "restart" : completed > 0 ? "resume" : "start";
  play.dataset.action = playAction;
  play.lastElementChild.textContent = {
    pause: "暂停回放", restart: "重新回放",
    resume: completed === 3 && !app.playedReplay && app.initialReplay === idText(replay.id) ? "开始回放" : "继续回放",
    start: "开始回放",
  }[playAction];
  const statusNode = byId("replay-state");
  statusNode.dataset.status = display;
  statusNode.lastElementChild.textContent = labels[display] || "等待回放";
  const progress = byId("progress");
  progress.max = Math.max(1, total);
  progress.value = completed;
  const windowCount = app.route.view === "service" ? `第 ${completed} / ${total} 窗 · ` : "";
  byId("replay-clock").textContent = `${windowCount}${clock(completed * interval)} / ${clock(total * interval)}`;
}

function renderChrome() {
  const role = enumViews[app.route.view];
  const site = app.session?.site;
  byId("crumb-view").textContent = role[0];
  byId("view-title").textContent = role[1];
  byId("view-description").textContent = site ? "办理已指派至本网点的工单，查看来源告警与核查记录。" : role[2];
  byId("model-setup").hidden = !app.session?.can_configure_model;
  document.querySelector(".nav-block").hidden = !app.session || app.session.views.length < 2;
  document.querySelector(".brand").href = "/platform";
  for (const link of document.querySelectorAll("[data-view]")) {
    link.hidden = !mayView(link.dataset.view);
    if (link.dataset.view === app.route.view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  renderReplay();
  renderControls();
  staffBoardChrome();
}

function renderControls() {
  const view = app.route.view;
  if (!app.data || !["user", "analysis"].includes(view)) {
    controls.innerHTML = "";
    return;
  }
  if (!byId("pack-picker")) controls.innerHTML = '<label class="field-inline"><span>电池</span><select id="pack-picker" aria-label="切换电池"></select></label>';
  setOptions(byId("pack-picker"), getList(app.data.packs).map((pack) => ({
    value: pack.battery_id,
    text: `${idText(pack.battery_id)}${["yellow", "red"].includes(pack.severity) ? ` · ${labels[pack.severity]}` : ""}`,
  })), app.data.selected?.battery_id ?? app.batteryId);
}

function empty(title, message, action = "") {
  return `<div class="empty-state"><span class="empty-mark" aria-hidden="true"></span><h2>${escapeText(title)}</h2>
    ${message ? `<p>${escapeText(message)}</p>` : ""}${action}</div>`;
}

function panelTitle(title, description, accessory = "") {
  return `<div class="panel-head"><div><h2>${escapeText(title)}</h2>${description ? `<p>${escapeText(description)}</p>` : ""}</div>${accessory}</div>`;
}

function detailRows(rows) {
  return `<dl class="details-list">${rows.map(([key, html]) => `<div><dt>${escapeText(key)}</dt><dd>${html}</dd></div>`).join("")}</dl>`;
}

function listBlock(title, values, fallback) {
  const entries = Array.isArray(values) ? values : hasValue(values) ? [values] : [];
  return `<section class="subblock"><h3>${escapeText(title)}</h3>${entries.length ?
    `<ul class="reason-list">${entries.map((value) => `<li>${fieldValue(value)}</li>`).join("")}</ul>` :
    `<p class="empty-inline">${escapeText(fallback)}</p>`}</section>`;
}

function table(headers, rows, name) {
  return `<div class="scroll-table" role="region" aria-label="${escapeText(name)}" tabindex="0">
    <table><thead><tr>${headers.map((label) => `<th scope="col">${escapeText(label)}</th>`).join("")}</tr></thead><tbody>
    ${rows.map(({ cells, selected }) => `<tr${selected ? ' class="row-selected"' : ""}>${cells.map((html) => `<td>${html}</td>`).join("")}</tr>`).join("")}
    </tbody></table></div>`;
}

function selectedEventId() {
  const pack = app.data?.selected;
  return app.route.event ?? pack?.current_event_id ?? getList(pack?.alerts)[0]?.event_id ?? null;
}

function userPanel(pack) {
  const latest = pack?.latest?.valid === true ? pack.latest : null;
  const severity = effectiveSeverity(pack);
  const flag = ({
    unknown: { title: pack?.data_status === "waiting" ? "等待遥测" : "遥测数据不足", symbol: "·",
      copy: "需要完整的采样窗口才能确认当前状态。可继续回放，查看后续数据。" },
    normal: { title: "当前无活动预警", symbol: "✓", copy: "本次仿真最新有效窗口未触发预警规则。" },
    yellow: { title: "发现风险预警", symbol: "!", copy: "遥测指标已满足预警规则。可查看触发依据并发起售后核查。" },
    red: { title: "发现高风险预警", symbol: "!", copy: "遥测指标已满足高风险规则。请优先发起核查，后续由售后人员登记检查结果。" },
  })[severity];
  const current = pack?.current_event_id;
  const ticket = pack?.ticket_id;
  const requestButton = hasValue(current) && ["yellow", "red"].includes(severity) ?
    `<button class="button button-primary" data-command="request-ticket" data-event="${escapeText(current)}" type="button">发起售后核查</button>` : "";
  const ticketButton = hasValue(ticket) ?
    `<a class="button button-primary" href="${routeHref("service", { ticket })}">查看核查进度</a>` : requestButton;
  const detailButton = hasValue(current) ? `<a class="button button-secondary" href="${routeHref("analysis", { replay: app.data.replay.id, battery: pack.battery_id, event: current })}">查看预警依据</a>` : "";
  const measured = latest ? label(latest.mode, "工况未知") : "—";
  const alertRows = getList(pack?.alerts).slice(0, 8);
  const statusText = pack?.data_status === "waiting" ? "等待采样" : undefined;
  return `<div class="user-grid">
    <section class="panel">
      ${panelTitle("电池状态", "", status(severity, statusText))}
      <div class="device-summary">
        <strong>${shown(pack?.battery_id)}</strong>
        <div class="kv"><span>型号 ${shown(pack?.model)}</span><span>批次 ${shown(pack?.batch)}</span><span>固件 ${shown(pack?.firmware)}</span></div>
      </div>
      <dl class="metric-band">
        <div class="metric"><dt>最高温度</dt><dd>${fixed(latest?.temp_max, 1)}<small>°C</small></dd></div>
        <div class="metric"><dt>电芯压差</dt><dd>${fixed(latest?.spread, 0)}<small>mV</small></dd></div>
        <div class="metric"><dt>剩余电量</dt><dd>${fixed(latest?.soc, 0)}<small>%</small></dd></div>
      </dl>
      <div class="chart-top"><h3>遥测趋势</h3><div class="chart-legend"><span><i></i>最高温度 °C</span><span><i class="legend-spread"></i>电芯压差 mV</span></div></div>
      <div class="chart-frame">
        <canvas class="trend-chart" id="trend" role="img" aria-label="当前电池的最高温度与电芯压差，按已提交仿真时间排列">遥测趋势</canvas>
        ${getList(pack?.windows).some((entry) => entry.valid === true) ? "" : '<div class="chart-placeholder"><span>等待有效遥测窗口</span></div>'}
      </div>
    </section>
    <div class="stack-grid">
      <section class="panel risk-panel">
        <div class="risk-band tone-${severity}"><span class="risk-symbol" aria-hidden="true">${flag.symbol}</span><h2>${flag.title}</h2></div>
        <p class="risk-copy">${severity === "red" && pack?.ticket_status === "closed" ? "售后核查已结案，当前遥测仍显示高风险。" : flag.copy}</p>
        ${detailRows([["当前工况", measured], ["数据状态", label(pack?.data_status, "等待采样")],
      ["最近采样（仿真）", dateValue(getList(pack?.samples).at(-1)?.ts)],
      ...(hasValue(ticket) ? [["核查状态", label(pack?.ticket_status, "已受理")]] : [])])}
        ${ticketButton}${detailButton}
      </section>
      <section class="panel">
        ${panelTitle("风险通知")}
        ${alertRows.length ? `<ul class="alerts-list">${alertRows.map((row) => `<li>${status(row.severity)}
          <a class="text-link" href="${routeHref("analysis", { battery: pack?.battery_id, event: row.event_id })}">查看</a>
          <time datetime="${escapeText(row.ts)}">${dateValue(row.ts)}</time></li>`).join("")}</ul>` :
          '<p class="empty-inline">该电池暂无风险通知。</p>'}
      </section>
    </div></div>`;
}

function saveChart() {
  const canvas = byId("trend");
  if (!canvas) return;
  const windows = getList(app.data?.selected?.windows).slice().sort((a, b) => a.window_index - b.window_index);
  drawChart(canvas, windows, app.data?.replay);
}

function bounds(values, baseline, increment) {
  if (!values.length) return baseline;
  const low = Math.floor(Math.min(...values) / increment) * increment;
  const high = Math.ceil(Math.max(...values) / increment) * increment;
  return [Math.min(low, high - increment), high > low ? high : high + increment];
}

// 画布颜色取自 tokens.css，随深浅色主题变化。
function themeColor(name, fallback) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function drawChart(canvas, windows, replay) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(ratio, ratio);
  const palette = {
    grid: themeColor("--chart-grid", "#deebe3"),
    axis: themeColor("--chart-axis", "#537066"),
    temp: themeColor("--chart-series-1", "#227c67"),
    spread: themeColor("--chart-series-2", "#3f8f5f"),
    fill: themeColor("--chart-series-fill", "rgba(38, 124, 103, .10)"),
  };
  const graph = { left: 35, top: 23, right: width - 36, bottom: height - 29 };
  const interval = Number(replay?.window_seconds) || 1;
  const firstWindow = windows[0]?.window_index ?? 0;
  const lastWindow = windows.at(-1)?.window_index ?? 2;
  const first = firstWindow * interval;
  const last = Math.max(lastWindow + 1, firstWindow + 2) * interval;
  const valid = windows.filter((row) => row.valid === true);
  const tempAxis = bounds(valid.map((row) => row.temp_max).filter(isNumber), [20, 40], 5);
  const spreadAxis = bounds(valid.map((row) => row.spread).filter(isNumber), [0, 40], 10);
  const x = (seconds) => graph.left + (seconds - first) / (last - first) * (graph.right - graph.left);
  const y = (value, [low, high]) => graph.bottom - (value - low) / (high - low) * (graph.bottom - graph.top);
  ctx.font = "10px Consolas, monospace";
  ctx.textBaseline = "middle";
  for (let line = 0; line < 5; line++) {
    const fraction = line / 4;
    const cy = graph.bottom - fraction * (graph.bottom - graph.top);
    ctx.strokeStyle = palette.grid;
    ctx.beginPath(); ctx.moveTo(graph.left, cy); ctx.lineTo(graph.right, cy); ctx.stroke();
    ctx.fillStyle = palette.temp;
    ctx.textAlign = "right";
    ctx.fillText(String(Math.round(tempAxis[0] + fraction * (tempAxis[1] - tempAxis[0]))), graph.left - 6, cy);
    ctx.fillStyle = palette.spread;
    ctx.textAlign = "left";
    ctx.fillText(String(Math.round(spreadAxis[0] + fraction * (spreadAxis[1] - spreadAxis[0]))), graph.right + 6, cy);
  }
  ctx.fillStyle = palette.axis;
  ctx.textAlign = "center";
  const xTicks = width < 330 ? 3 : 5;
  for (let line = 0; line < xTicks; line++) {
    const sec = first + (last - first) * line / (xTicks - 1);
    ctx.fillText(clock(sec), x(sec), graph.bottom + 15);
  }

  const traces = [
    { key: "temp_max", axis: tempAxis, ink: palette.temp, area: palette.fill },
    { key: "spread", axis: spreadAxis, ink: palette.spread },
  ];
  for (const trace of traces) {
    const segments = [];
    let segment = [];
    let previous = null;
    for (const row of windows) {
      if (row.valid !== true || !isNumber(row[trace.key]) || previous !== null && row.window_index !== previous + 1) {
        if (segment.length) segments.push(segment);
        segment = [];
      }
      if (row.valid === true && isNumber(row[trace.key])) {
        segment.push([x((row.window_index + 1) * interval), y(row[trace.key], trace.axis)]);
      }
      previous = row.window_index;
    }
    if (segment.length) segments.push(segment);
    for (const points of segments) {
      const traceSmooth = () => {
        ctx.moveTo(points[0][0], points[0][1]);
        for (let idx = 1; idx < points.length; idx++) {
          const prev = points[idx - 1], curr = points[idx];
          const midX = (prev[0] + curr[0]) / 2, midY = (prev[1] + curr[1]) / 2;
          ctx.quadraticCurveTo(prev[0], prev[1], midX, midY);
        }
        const tail = points.at(-1);
        ctx.lineTo(tail[0], tail[1]);
      };
      if (trace.area && points.length > 1) {
        ctx.beginPath();
        ctx.moveTo(points[0][0], graph.bottom);
        ctx.lineTo(points[0][0], points[0][1]);
        for (let idx = 1; idx < points.length; idx++) {
          const prev = points[idx - 1], curr = points[idx];
          ctx.quadraticCurveTo(prev[0], prev[1], (prev[0] + curr[0]) / 2, (prev[1] + curr[1]) / 2);
        }
        const tail = points.at(-1);
        ctx.lineTo(tail[0], tail[1]);
        ctx.lineTo(tail[0], graph.bottom);
        ctx.closePath();
        const grad = ctx.createLinearGradient(0, graph.top, 0, graph.bottom);
        grad.addColorStop(0, trace.area);
        grad.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = grad;
        ctx.fill();
      }
      ctx.save();
      ctx.beginPath();
      traceSmooth();
      ctx.strokeStyle = trace.ink;
      ctx.lineWidth = 2.4;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.shadowColor = trace.ink;
      ctx.shadowBlur = 7;
      ctx.stroke();
      ctx.restore();
      const dots = points.length <= 8 ? points : [points.at(-1)];
      for (const [px, py] of dots) {
        ctx.beginPath(); ctx.arc(px, py, 2.8, 0, Math.PI * 2);
        ctx.fillStyle = trace.ink; ctx.fill();
      }
      const tail = points.at(-1);
      if (tail) {
        ctx.save();
        ctx.beginPath(); ctx.arc(tail[0], tail[1], 7, 0, Math.PI * 2);
        ctx.fillStyle = trace.area || palette.fill;
        ctx.fill();
        ctx.beginPath(); ctx.arc(tail[0], tail[1], 3.4, 0, Math.PI * 2);
        ctx.fillStyle = trace.ink;
        ctx.fill();
        ctx.restore();
      }
    }
  }
}

function analysisPanel(pack, details, eventId = selectedEventId()) {
  const alerts = getList(pack?.alerts);
  const selector = alerts.length > 1 ? `<label class="field-inline"><span>告警记录</span><select id="event-picker" aria-label="选择告警记录">
    ${alerts.map((row, index) => `<option value="${escapeText(row.event_id)}"${equalId(row.event_id, eventId) ? " selected" : ""}>${escapeText(labels[row.severity] || "风险告警")} · ${row.ts ? dateValue(row.ts) : `#${index + 1}`}</option>`).join("")}
    </select></label>` : "";
  if (!hasValue(eventId)) {
    return empty("暂无待研判告警", "选择已有预警的电池，或等待后续遥测窗口。",
      mayView("user") ? '<a class="button button-secondary" href="#user">查看电池状态</a>' : "");
  }
  if (!details?.event) {
    return details?.error ? `${selector}${empty("研判信息暂不可用", details.error, '<button class="button button-secondary" type="button" data-command="retry-view">重新读取</button>')}` :
      `${selector}${empty("正在读取告警依据", "")}`;
  }
  const event = details.event;
  const explain = details.explain;
  const citations = getList(explain?.citations);
  const caseRoute = routeHref("service", { ticket: event.ticket_id });
  const timeline = getList(event.timeline);
  const evidence = getList(event.windows);
  const model = explain?.mode === "cloud";
  const insightBadge = !explain ? "" : status(model ? "normal" : "unknown", model ? "模型辅助解释" : "本地证据解释");
  const canRequest = app.route.view === "analysis" && (mayView("service") || app.session?.role === "analysis");
  const handoffControl = !canRequest ? "" : hasValue(event.ticket_id)
    ? `<div class="form-actions">${mayView("service") ? `<a class="button button-secondary" href="${caseRoute}">查看关联工单</a>` : `<span class="board-pill">已关联工单 ${shown(event.ticket_id)}</span>`}</div>`
    : event.status === "active"
      ? `<form class="form-stack subblock" data-form="analyst-request" data-event="${escapeText(event.id)}">
          <label class="form-field"><span>分析交接备注（选填）</span><input name="note" maxlength="400" placeholder="说明关键异常窗口或建议重点排查点"></label>
          <div class="form-actions"><button type="submit" class="button button-primary">提报售后核查</button></div>
          <p class="form-message" role="status" hidden></p>
        </form>` : "";
  return `${selector}<div class="split-grid analysis-grid">
    <div class="stack-grid">
      <section class="panel">
        ${panelTitle("风险事件", "", status(event.severity))}
        ${detailRows([["电池", shown(event.battery_id)], ["批次 / 固件", `${shown(event.batch)} / ${shown(event.firmware)}`],
    ["工况", label(event.mode)], ["事件状态", label(event.status)], ["触发依据", (() => {
      const trigger = event.trigger;
      return trigger ? `升温 ${fixed(trigger.slope, 1)} °C/min · 压差 ${fixed(trigger.spread, 1)} mV` : fieldValue(event.cause);
    })()], ["事件编号", idBadge(event.id)]])}
        ${handoffControl}
      </section>
      <section class="panel">
        ${panelTitle("告警时间线")}
        ${timeline.length ? `<ol class="timeline">${timeline.map((row) => `<li>${status(row.severity)}
          <time datetime="${escapeText(row.ts)}">${dateValue(row.ts)} · 窗口 ${shown(row.window_index)}</time></li>`).join("")}</ol>` :
          '<p class="empty-inline">暂无事件状态变化。</p>'}
      </section>
    </div>
    <section class="panel">
      ${panelTitle("风险解释", "", insightBadge)}
      ${explain ? `${explain.reason !== "offline" && !model && hasValue(explain.message) ? `<p class="empty-inline explanation-note">${shown(explain.message)}</p>` : ""}
        ${listBlock("已观测事实", explain.facts, "暂无结构化事实。")}
        ${listBlock("待核查假设", explain.hypotheses, "当前证据不足以提出假设。")}
        ${listBlock("建议核查", explain.checks, "请结合售后核查记录。")}
        <section class="subblock"><h3>知识库来源</h3>
          ${citations.length ? `<div class="citations">${citations.map((entry) => {
            const href = safeSource(entry.url);
            return `<div class="citation">${href ? `<a class="text-link" href="${escapeText(href)}" target="_blank" rel="noopener noreferrer">${shown(entry.title, "知识条目")}</a>` : `<strong>${shown(entry.title, "知识条目")}</strong>`}
              ${hasValue(entry.summary) ? `<p>${shown(entry.summary)}</p>` : ""}</div>`;
          }).join("")}</div>` : '<p class="empty-inline">暂无匹配条目。</p>'}
        </section>` : `<p class="empty-inline">${shown(details.explainError, "正在检索相关知识。")}</p>`}
    </section>
  </div>
  <section class="panel">
    ${panelTitle("遥测证据", "按已提交窗口显示观测值与仿真阈值。")}
    ${evidence.length ? table(["窗口", "有效样本", "最高温度 °C", "升温速率 °C/min", "压差 mV", "规则版本"], evidence.map((row) => ({ cells: [
      shown(row.window_index), shown(row.valid_count), fixed(row.temp_max, 1),
      `${fixed(row.slope, 1)} / ${fixed(row.slope_limit, 1)}`, `${fixed(row.spread, 1)} / ${fixed(row.spread_limit, 1)}`, shown(row.rule_version),
    ] })), "研判遥测证据") : '<p class="empty-inline">暂无可展示的窗口证据。</p>'}
  </section>`;
}

function ticketRoute(ticket) {
  return routeHref("service", { ticket: ticket.id });
}

const DEFAULT_CHECKLIST = [
  "核对充电器规格与供电接口温度是否异常",
  "复测电池包外观（鼓包/变形/异味/受潮）与接头紧固",
  "核对 BMS 单体压差与温升历史曲线及探头读数",
  "完成安全静置观察并向车主告知后续使用建议",
];

function slaBadge(ticket) {
  if (ticket.status === "closed") return "";
  const created = Date.parse(ticket.created_at);
  if (!Number.isFinite(created)) return "";
  const mins = Math.max(0, Math.floor((Date.now() - created) / 60000));
  const urgent = ticket.owner_urgency === "涉及安全，请尽快处理";
  const red = ticket.rule_severity === "red";
  const badge = ticket.status === "pending" && red ? "规则红警待派" : urgent ? "车主紧急反馈" : "已候";
  return `<span class="sla-tag${red || urgent ? " is-urgent" : ""}">${badge} ${mins}分</span>`;
}

function ticketForm(ticket, sites) {
  const data = `data-form="ticket" data-ticket="${escapeText(ticket.id)}" data-revision="${ticket.risk_revision}"`;
  if (ticket.status === "pending" && !app.session?.site) {
    if (!sites.length) return '<p class="empty-inline">暂无配置办理账号的服务站，暂时无法指派。</p>';
    return `<form class="form-stack subblock" ${data} data-action="assign">
      <label class="form-field"><span>核查站点（含当前在办单量）</span><select name="site" required><option value="">选择站点</option>
        ${sites.map((site) => `<option value="${escapeText(site.id)}">${shown(site.label)} · 在办 ${shown(site.active_count ?? 0)} 单</option>`).join("")}</select></label>
      <div class="form-actions"><button class="button button-primary" type="submit">指派工单</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  if (ticket.status === "assigned") {
    const otherSites = !app.session?.site ? sites.filter(s => !equalId(s.id, ticket.site)) : [];
    const reassignBlock = otherSites.length ? `<form class="form-stack subblock" ${data} data-action="reassign">
      <label class="form-field"><span>受控改派站点（调度专用，写入审计轨迹）</span><select name="site" required><option value="">选择改派站点</option>
        ${otherSites.map((site) => `<option value="${escapeText(site.id)}">${shown(site.label)} · 在办 ${shown(site.active_count ?? 0)} 单</option>`).join("")}</select></label>
      <div class="form-actions"><button class="button button-secondary" type="submit">确认改派</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>` : "";
    const checksHtml = `<div class="form-field"><span>现场核查清单（勾选已核实项）</span><div class="checklist-box">${DEFAULT_CHECKLIST.map(item => `<label class="check-inline"><input type="checkbox" name="checklist" value="${escapeText(item)}"><span>${escapeText(item)}</span></label>`).join("")}</div></div>`;
    return `${reassignBlock}<form class="form-stack subblock" ${data} data-action="review">
      <label class="form-field"><span>核查结论</span><select name="outcome" required><option value="">选择结论</option>
        <option value="confirmed">核查确认</option><option value="not_found">未复现</option><option value="data_issue">数据问题</option></select></label>
      ${checksHtml}
      <label class="form-field"><span>内部检查证据（仅后台可见，严禁向车主透传）</span><textarea name="evidence" required maxlength="2000" placeholder="记录工况、复测读数或故障码"></textarea></label>
      <label class="form-field"><span>内部处理措施</span><textarea name="measure" required maxlength="2000" placeholder="填写已执行措施及复测安排"></textarea></label>
      <label class="form-field"><span>对车主公开处理说明（选填，经核查后车主可见）</span><textarea name="public_summary" maxlength="500" placeholder="例如：已完成现场检测与接口复紧，建议近期避免高温暴晒充电"></textarea></label>
      <div class="form-actions"><button class="button button-primary" type="submit">登记核查结果</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  if (ticket.status === "reviewed") {
    return `<form class="form-stack subblock" ${data} data-action="close">
      <p class="empty-inline">确认现场证据、对外说明和处理措施后结案。</p>
      <div class="form-actions"><button class="button button-primary" type="submit">结案归档</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  return "";
}

function serviceQueue(tickets, selectedId, sites = []) {
  const refreshButton = '<button type="button" class="button button-secondary" data-command="refresh-tickets">刷新队列</button>';
  const scope = app.session?.site ? "本网点" : "全部回放";
  const q = queueFilters.text.trim().toLowerCase();
  const filtered = tickets.filter(t =>
    (!q || [t.id, t.battery_id, t.batch, t.analysis_note].join(" ").toLowerCase().includes(q))
    && (!queueFilters.status || t.status === queueFilters.status)
    && (!queueFilters.severity || (queueFilters.severity === "urgent" ? t.owner_urgency === "涉及安全，请尽快处理" :
      (t.rule_severity || "none") === queueFilters.severity))
    && (!queueFilters.site || (queueFilters.site === "unassigned" ? !t.site : t.site === queueFilters.site))
  ).sort((a, b) => ticketPriority(a) - ticketPriority(b));
  const filtersHtml = `<div class="queue-filters">
    <input id="queue-search" aria-label="搜索工单" placeholder="搜单号 / 电池" value="${escapeText(queueFilters.text)}">
    <select id="queue-status" aria-label="工单状态">${[["", "全部状态"], ["pending", "待指派"], ["assigned", "待核查"], ["reviewed", "已核查"], ["closed", "已关闭"]].map(([v, t]) => `<option value="${v}" ${queueFilters.status === v ? "selected" : ""}>${t}</option>`).join("")}</select>
    <select id="queue-severity" aria-label="提醒来源">${[["", "全部提醒"], ["red", "规则红警"], ["yellow", "规则黄警"], ["urgent", "车主紧急反馈"], ["none", "无规则告警"]].map(([v, t]) => `<option value="${v}" ${queueFilters.severity === v ? "selected" : ""}>${t}</option>`).join("")}</select>
    ${!app.session?.site ? `<select id="queue-site" aria-label="站点筛选"><option value="">全部站点</option><option value="unassigned" ${queueFilters.site === "unassigned" ? "selected" : ""}>未指派</option>${sites.map(s => `<option value="${escapeText(s.id)}" ${queueFilters.site === s.id ? "selected" : ""}>${shown(s.label)} (${s.active_count ?? 0})</option>`).join("")}</select>` : ""}
  </div>`;
  return panelTitle("核查队列", `${scope} · ${tickets.filter(t => t.status !== "closed").length} 单处理中，显示 ${filtered.length} / ${tickets.length} 单。`, refreshButton) +
    filtersHtml +
    (filtered.length ? table(["电池 / 工单", "来源 / 风险", "状态 / 时效", "办理"], filtered.map(ticket => ({
      selected: equalId(ticket.id, selectedId),
      cells: [`<strong class="mono">${shown(ticket.battery_id)}</strong><span class="ticket-reference mono">${shown(ticket.id)}</span>`,
        `${ticket.rule_severity ? status(ticket.rule_severity) : "无规则告警"}<br><small>${label(ticket.source)} · ${shown(ticket.owner_urgency, "无车主自报")} · ${label(ticket.data_status)}</small>`,
        `${status(ticket.status)} ${slaBadge(ticket)}`,
        `<a class="button button-secondary" aria-label="查看工单 ${escapeText(ticket.id)}" href="${ticketRoute(ticket)}">查看</a>`],
    })), "售后核查队列") : '<p class="empty-inline">没有符合筛选条件的工单。</p>');
}

function ticketPriority(ticket) {
  if (ticket.status === "closed") return 4;
  if (ticket.review_required || ticket.rule_severity === "red") return 0;
  if (ticket.owner_urgency === "涉及安全，请尽快处理") return 1;
  if (ticket.rule_severity === "yellow") return 2;
  return 3;
}

function feedbackPanel(items) {
  if (!items?.length) return "";
  return '<section class="panel"><h2>车主问题反馈</h2>' + items.map(f => {
    const snap = JSON.parse(f.snapshot);
    const msgs = getList(f.messages);
    const thread = msgs.length
      ? `<div class="msg-thread">${msgs.map(m => `<div class="msg-bubble ${m.sender === "staff" ? "from-staff" : ""}"><strong>${m.sender === "staff" ? "售后回复" : "车主补充"}</strong> · <small>${dateText(m.ts)}</small><div>${shown(m.body)}</div></div>`).join("")}</div>`
      : (f.reply ? `<p>已回复：${shown(f.reply)}</p>` : "");
    const resolved = f.status === "resolved";
    return `<article class="subblock"><h3>${shown(f.battery_id)} · ${shown(f.category)}</h3>
      <p>${shown(f.id)} · ${shown(f.urgency)} · ${dateText(f.created_at)}</p><p>${shown(f.description)}</p>
      <p>联系方式：${shown(f.contact || "未留")} · 提交时风险：${label(snap.severity)}</p>
      ${getList(f.attachments).map(a => `<p>已确认图片 ${shown(a.id)} · 版本 ${a.version} ·
        ${getList(a.fields).map(v => shown(v.label) + " " + shown(v.value) + " " + shown(v.unit, "")).join(" · ")}
        <button class="button button-secondary" type="button" data-command="feedback-image" data-fid="${escapeText(f.id)}"
        data-attachment="${escapeText(a.id)}">查看图片</button></p>`).join("")}
      ${thread}
      ${resolved ? '<p class="empty-inline">该反馈已标记为解决。</p>' : `<form data-form="feedback-reply" data-id="${escapeText(f.id)}"><label>${msgs.length ? "追加回复车主" : "回复车主"}<textarea name="reply" required maxlength="1500"></textarea></label><button class="button button-primary" type="submit">保存回复</button><p class="form-message" hidden></p></form>`}</article>`;
  }).join("") + "</section>";
}

function leadsPanel(leads) {
  const list = getList(leads);
  if (!list.length || app.session?.site) return "";
  return `<section class="panel">
    ${panelTitle("分析岗预测复核线索（影子模式 · 内部参考）", "由分析岗针对未来 120 秒达阈值的电池推送，不代表规则红警或车主通知。")}
    ${table(["线索 / 电池", "窗口与模型读数", "分析意见", "状态与处置"], list.map(item => {
      const m0 = item.model_summary?.models?.[0];
      const read = m0 ? `${shown(m0.model_id)} ${percent(m0.score, 2)}` : "—";
      const related = getList(app.extras.service?.tickets).filter(t => t.battery_id === item.battery_id && t.replay_id === item.replay_id);
      const act = `<details><summary>${label(item.disposition || item.status)} · 登记处置</summary>
        <p>${shown(item.operator, "尚未接手")} ${shown(item.ack_note, "")}</p>
        <form data-form="lead-update" data-id="${escapeText(item.id)}">
        <label>处置结果<select name="disposition">${["received","deferred","not_reproduced","insufficient_data","confirmed"].map(v =>
          `<option value="${v}" ${v === item.disposition ? "selected" : ""}>${label(v)}</option>`).join("")}</select></label>
        <label>交班说明（勿含个人信息）<textarea name="ack_note" maxlength="1000">${shown(item.ack_note, "")}</textarea></label>
        <label>关联本车工单<select name="ticket_id"><option value="">选择已有工单</option>${related.map(t =>
          `<option value="${escapeText(t.id)}" ${t.id === item.ticket_id ? "selected" : ""}>${shown(t.id)}</option>`).join("")}</select></label>
        <button type="submit" class="button button-secondary">保存处置</button><p class="form-message" hidden></p></form></details>`;
      return { cells: [
        `${idBadge(item.id)}<br><strong>${shown(item.battery_id)}</strong>`,
        `第 ${item.window_index + 1} 窗<br><small>${read}</small>`,
        shown(item.note),
        act,
      ] };
    }), "分析预测复核线索")}
  </section>`;
}

function handoffPanel(data) {
  const tickets = getList(data?.tickets), leads = getList(data?.leads);
  const list = tickets.map(t => [shown(t.id), shown(t.battery_id),
    `规则提报 · ${t.window_index == null ? "历史窗口未登记" : "第 " + (t.window_index + 1) + " 窗"} · ${shown(t.analysis_note, "无备注")}`,
    `${label(t.status)} · 修订 ${t.risk_revision} · ${t.review_required ? "升红待复核" : label(t.outcome, "待现场结论")}`]);
  for (const lead of leads) {
    const receipt = lead.ticket_receipt;
    const flagged = getList(lead.model_summary?.models).filter(m => m.flagged).map(m => shown(m.model_id)).join("、");
    list.push([shown(lead.id), shown(lead.battery_id), `影子线索 · 第 ${lead.window_index + 1} 窗 · ${flagged} · ${shown(lead.note)}`,
      `${label(lead.disposition || lead.status)} · ${shown(lead.operator, "待接手")} · ${shown(lead.ack_note, "尚无处置说明")}
       ${receipt ? shown(receipt.id) + " · " + label(receipt.outcome, label(receipt.status)) : ""}`]);
  }
  return `<section class="panel">${panelTitle("我的提报与交班", "历次规则提报与影子复核记录。")}
    ${list.length ? table(["编号", "车辆", "提报时依据", "办理回执"], list.map(cells => ({cells})), "分析交班") : '<p class="empty-inline">暂无提报。</p>'}</section>`;
}

function caseMaterials(ticket) {
  const list = getList(ticket.feedback_materials);
  if (!list.length) return "";
  return `<section class="subblock"><h3>车主提交的材料</h3>${list.map(f =>
    `<article><h4>${shown(f.id)} · ${shown(f.category)}</h4><p>${shown(f.description)}</p>
    ${getList(f.messages).map(m => `<p>${m.sender === "owner" ? "车主补充" : "售后回复"} · ${dateText(m.ts)} · ${shown(m.body)}</p>`).join("")}
    ${getList(f.attachments).map(a => `<p>${shown(a.id)} · 已确认版本 ${a.version}
       <button class="button button-secondary" type="button" data-command="case-image" data-ticket="${escapeText(ticket.id)}" data-attachment="${escapeText(a.id)}">查看确认图片</button>
       ${getList(a.fields).map(v => shown(v.label || v.name || v.key) + " " + shown(v.value) + " " + shown(v.unit, "")).join(" · ")}</p>`).join("")}</article>`).join("")}</section>`;
}

function servicePanel(details) {
  if (!details) return empty("正在读取售后工单", "");
  const tickets = getList(details.tickets);
  const sites = getList(details.sites);
  const leadsHtml = leadsPanel(details.leads);
  if (!tickets.length) {
    return empty("暂无售后工单", app.session?.site ? "调度中心指派至本网点的工单将显示在这里。" : "车主提交核查申请、分析岗提报、反馈转单或红警建立工单后，将自动显示在这里。",
      '<button type="button" class="button button-secondary" data-command="refresh-tickets">刷新队列</button>') + leadsHtml;
  }
  const requested = app.route.ticket ?? app.serviceTicketId;
  const selected = tickets.find(ticket => equalId(ticket.id, requested)) ?? (app.route.ticket ? null : tickets[0]);
  const queue = `<section class="panel" data-service-queue>${serviceQueue(tickets, selected?.id, sites)}</section>`;
  if (!selected) return `<div class="split-grid">${queue}${empty("找不到选定的工单", "请从核查队列选择工单。")}</div>${leadsHtml}`;
  app.serviceTicketId = selected.id;
  const site = sites.find((row) => equalId(row.id, selected.site));
  const history = getList(selected.history);
  const sourceEvidence = selected.event_id
    ? (mayView("analysis")
      ? `<a class="text-link" href="${routeHref("analysis", { replay: selected.replay_id, battery: selected.battery_id, event: selected.event_id })}">查看研判</a>`
      : `<button type="button" class="button button-secondary" data-command="ticket-evidence" data-event="${escapeText(selected.event_id)}">查看告警依据</button>`)
    : `来自车主反馈 ${shown(selected.feedback_id)}（无遥测规则告警）`;
  return `<div class="split-grid">
    ${queue}
    <section class="panel">
      ${panelTitle("核查工单", idText(selected.id), status(selected.status))}
      ${detailRows([
        ["电池 / 批次", `${shown(selected.battery_id)} / ${shown(selected.batch)}`],
        ["工单来源", label(selected.source)],
        ["车主自报 / 当前遥测", `${shown(selected.owner_urgency, "无自报")} · ${label(selected.data_status)}`],
        ["规则修订", selected.rule_severity ? `${label(selected.rule_severity)} · 修订 ${selected.risk_revision} · 第 ${selected.trigger_window + 1} 窗${selected.review_required ? " · 需重新核查" : ""}` : "无规则告警"],
        ...(hasValue(selected.analysis_note) ? [["来源备注", shown(selected.analysis_note)]] : []),
        ["来源回放", shown(selected.replay_id)],
        ["站点", shown(site?.label ?? selected.site)],
        ["核查结论", label(selected.outcome)],
        ...(getList(selected.checklist).length ? [["已勾选核查项", getList(selected.checklist).map(shown).join("；")]] : []),
        ...(hasValue(selected.evidence) ? [["内部检查证据", shown(selected.evidence)]] : []),
        ...(hasValue(selected.measure) ? [["内部处理措施", shown(selected.measure)]] : []),
        ...(hasValue(selected.public_summary) ? [["对车主公开说明", shown(selected.public_summary)]] : []),
        ["来源依据", sourceEvidence],
      ])}
      ${caseMaterials(selected)}
      ${getList(selected.review_history).length ? `<details><summary>历次核查记录</summary>${selected.review_history.map(r =>
        `<p>${r.revision == null ? "历史修订未登记" : "修订 " + r.revision} · ${r.trigger_window == null ? "无规则窗口" : "第 " + (r.trigger_window + 1) + " 窗"} · ${label(r.outcome)} · ${shown(r.evidence)} · ${shown(r.measure)}</p>`).join("")}</details>` : ""}
      ${ticketForm(selected, sites)}
    </section>
  </div>
  ${leadsHtml}
  <section class="panel">
    ${panelTitle("处置轨迹")}
    ${history.length ? `<ol class="timeline">${history.map((row) => `<li><strong>${label(row.action, "状态更新")}</strong>
      ${hasValue(row.detail) ? `<div>${fieldValue(row.detail)}</div>` : ""}
      <time datetime="${escapeText(row.ts)}">${dateValue(row.ts)}</time></li>`).join("")}</ol>` :
      '<p class="empty-inline">暂无已记录的处置动作。</p>'}
  </section>`;
}

const evidenceDialog = byId("ticket-evidence");
const evidenceBody = evidenceDialog.querySelector("[data-evidence-body]");
let evidenceVisit = 0;
let caseImageUrl = "";

function closeServiceEvidence() {
  evidenceVisit++;
  if (evidenceDialog.open) evidenceDialog.close();
  evidenceBody.replaceChildren();
}

async function openServiceEvidence(eventId) {
  if (app.route.view !== "service" || !mayView("service") || evidenceDialog.open) return;
  const visit = ++evidenceVisit;
  byId("ticket-evidence-title").textContent = "告警依据";
  evidenceBody.textContent = "正在读取告警依据…";
  evidenceDialog.showModal();
  byId("ticket-evidence-title").focus();
  try {
    const path = `/events/${apiPath(eventId)}`;
    const event = await request(path);
    if (visit !== evidenceVisit || !evidenceDialog.open) return;
    evidenceBody.innerHTML = analysisPanel(null, { event }, eventId);
    let details;
    try {
      details = { event, explain: await request(path + "/explain", { timeout: 18000 }) };
    } catch (error) {
      details = { event, explainError: error.message };
    }
    if (visit === evidenceVisit && evidenceDialog.open) evidenceBody.innerHTML = analysisPanel(null, details, eventId);
  } catch (error) {
    if (visit === evidenceVisit && evidenceDialog.open) evidenceBody.textContent = error.message;
  }
}

async function openCaseImage(kind, recordId, attachmentId) {
  if (app.route.view !== "service" || evidenceDialog.open) return;
  const visit = ++evidenceVisit;
  byId("ticket-evidence-title").textContent = "车主已确认的图片";
  evidenceBody.textContent = "正在核对材料权限…";
  evidenceDialog.showModal();
  try {
    const headers = app.staffToken ? { Authorization: `Bearer ${app.staffToken}` } : {};
    const resp = await fetch(`${API}/${kind}/${apiPath(recordId)}/attachments/${apiPath(attachmentId)}/image`,
      {headers, credentials: "same-origin", redirect: "error", mode: "same-origin", cache: "no-store"});
    if (!resp.ok) throw new Error("当前账号无法读取这份工单材料。");
    const blob = await resp.blob();
    if (visit !== evidenceVisit || !evidenceDialog.open) return;
    const img = document.createElement("img");
    caseImageUrl = URL.createObjectURL(blob);
    img.src = caseImageUrl; img.alt = "车主确认并附入本工单的图片"; img.style.maxWidth = "100%";
    evidenceBody.replaceChildren(img);
  } catch (error) {
    if (visit === evidenceVisit && evidenceDialog.open) evidenceBody.textContent = error.message;
  }
}

evidenceDialog.querySelector("[data-evidence-close]").addEventListener("click", closeServiceEvidence);
evidenceDialog.addEventListener("close", () => {
  if (!evidenceDialog.open) {
    evidenceVisit++;
    evidenceBody.replaceChildren();
    if (caseImageUrl) URL.revokeObjectURL(caseImageUrl);
    caseImageUrl = "";
  }
});

function countStrip(items) {
  return `<div class="status-strip">${items.map(([title, value]) =>
    `<div${Number(value) === 0 ? ' class="is-zero"' : ''}><strong class="eyed-number">${shown(value)}</strong><small>${escapeText(title)}</small></div>`).join("")}</div>`;
}

function blindTestSection(dashboard) {
  if (!dashboard?.baseline) return "";
  const buildRows = (trackLabel, bucket) => Object.values(bucket || {}).map(m => ({
    cells: [
      trackLabel,
      idBadge(m.model_id),
      fixed(m.threshold, 4),
      `${shown(m.true_positive)} / ${shown(m.false_positive)} / ${shown(m.false_negative)} / ${shown(m.true_negative)}`,
      m.precision == null ? "—" : percent(m.precision, 1),
      m.recall == null ? "—" : percent(m.recall, 1),
      m.f1 == null ? "—" : fixed(m.f1, 3),
    ],
  }));
  const extRows = [
    ...buildRows("冻结基线", dashboard.baseline.models),
    ...buildRows("跨工况候选", dashboard.candidate?.extended_holdout?.models),
  ];
  const hard = dashboard.candidate?.hard_perturbed_holdout;
  const hardRows = hard ? [
    ...buildRows("冻结基线", hard.baseline),
    ...buildRows("跨工况候选", hard.models),
  ] : [];
  const prosp = dashboard.candidate?.prospective_8_roots;
  const prospRows = prosp ? [
    ...buildRows("冻结基线", prosp.baseline),
    ...buildRows("跨工况候选", prosp.models),
  ] : [];
  return `<section class="panel">
    ${panelTitle("P1 预测模型留出池盲测看板（只读）", dashboard.holdout_policy || "42 次独立扩展留出运行，300 可评窗（72 正 / 228 负）。")}
    <div class="subblock"><h3>一、42 次独立扩展留出盲测（种子 80000001–80000042 · ${shown(dashboard.baseline.evaluable_windows)} 窗）</h3>
      ${table(["轨道", "模型版本", "阈值", "TP / FP / FN / TN", "精确率", "召回率", "F1"], extRows, "扩展留出池盲测对照")}</div>
    ${hardRows.length ? `<div class="subblock"><h3>二、12 次强扰动未见留出对照（种子 80000043–80000054 · 含 0.6× 弱故障、4× 噪声与 41°C 高温正常 · ${shown(hard.windows)} 窗）</h3>
      ${table(["轨道", "模型版本", "阈值", "TP / FP / FN / TN", "精确率", "召回率", "F1"], hardRows, "强扰动未见留出盲测对照")}</div>` : ""}
    ${prospRows.length ? `<div class="subblock"><h3>三、原 8 根前瞻验证回归（${shown(prosp.windows)} 窗 · 确认新候选未在原仿真分布退化）</h3>
      ${table(["轨道", "模型版本", "阈值", "TP / FP / FN / TN", "精确率", "召回率", "F1"], prospRows, "原前瞻集回归对照")}</div>` : ""}
  </section>`;
}

function qualityPanel(quality, improvementsData) {
  if (!quality) return empty("正在读取批次数据", "");
  const batches = getList(quality.batches);
  const signals = getList(quality.signals);
  const records = getList(improvementsData?.improvements);
  const observations = batches.reduce((sum, row) => sum + (row.observed ?? 0), 0);
  const affected = batches.reduce((sum, row) => sum + (row.affected ?? 0), 0);
  const range = getList(quality.observed_window_range);
  const scope = [quality.model, quality.firmware, labels[quality.mode] || quality.mode].filter(hasValue).join(" · ");
  const affectedBatches = batches.filter((row) => getList(row.affected_packs).length);
  const signal = signals.find(row => equalId(row.id, app.route.signal));
  return `${countStrip([["已登记批次", batches.length], ["纳入统计电池", observations], ["同类高风险电池", affected], ["批次线索", signals.length]])}
  <section class="panel">
    ${panelTitle("批次对照与脱敏核查结论分布", scope ? `${scope}${range.length === 2 && range[1] > range[0] ? ` · 观测至第 ${range[1]} 个窗口` : ""}` : "")}
    ${batches.length ? table(["批次", "登记 / 纳入", "受影响 / 异常率", "确认 / 未复现 / 数据 / 待查", "红警均值（温升 / 压差）"], batches.map((row) => {
      const oc = row.outcomes || {};
      const ds = row.deidentified_summary || {};
      return { cells: [
        idBadge(row.batch),
        `${shown(row.total)} / ${shown(row.observed)}`,
        `${shown(row.affected)} · <span class="data-tight mono">${percent(row.rate)}${isNumber(row.rate) ? `<span class="bar-track" aria-hidden="true"><span style="width:${Math.min(100, Math.max(0, row.rate * 100))}%"></span></span>` : ""}</span>`,
        `${shown(oc.confirmed ?? row.confirmed)} / ${shown(oc.not_found ?? 0)} / ${shown(oc.data_issue ?? 0)} / ${shown(oc.pending ?? 0)}`,
        ds.red_event_count ? `${fixed(ds.mean_trigger_slope, 2)} °C/min · ${fixed(ds.mean_trigger_spread, 1)} mV` : "—",
      ] };
    }), "同工况批次异常率") : '<p class="empty-inline">等到电池产生有效遥测窗口后，可查看批次对照。</p>'}
    ${affectedBatches.map((row) => `<div class="subblock"><h3>批次 ${shown(row.batch)} 受影响电池（脱敏标识）</h3><div class="pack-links">
      ${getList(row.affected_packs).map((id) => mayView("analysis") ?
        `<a class="pack-chip" href="${routeHref("analysis", { battery: id })}">${shown(id)}</a>` : `<span class="pack-chip">${shown(id)}</span>`).join("")}</div></div>`).join("")}
  </section>
  <section class="panel">
    ${panelTitle("批次质量线索", "按有效充电窗口纳入电池。两批次各至少 10 包，异常批次至少 3 包出现同类高风险，异常率差值至少 10 个百分点。")}
    ${signals.length ? table(["异常批次", "对照批次", "异常率差值", "关联", "已登记改进单", "反馈"], signals.map((row) => ({ cells: [
      idBadge(row.batch), shown(row.baseline_batch),
      isNumber(row.difference) ? `${(row.difference * 100).toFixed(1)} 个百分点` : "—",
      `${getList(row.event_ids).length} 条告警 · ${getList(row.ticket_ids).length} 张工单`,
      getList(row.improvement_ids).map(id => mayView("engineering") ?
        `<a class="text-link" href="${routeHref("engineering", { improvement: id })}">${shown(id)}</a>` : shown(id)).join("、") || "—",
      `<a class="button button-secondary" href="${routeHref("quality", { signal: row.id })}">登记研发反馈</a>`,
    ] })), "批次质量线索") : '<p class="empty-inline">当前窗口范围暂无符合聚集条件的同类高风险。</p>'}
  </section>${signal ?
    `<section class="panel">${panelTitle("登记研发反馈", `批次 ${signal.batch} · ${signal.id}`)}${engineeringForm(null, signal, signals)}</section>` : ""}
  <section class="panel">
    ${panelTitle("研发改进单闭环跟踪（只读）", "实时跟踪研发岗复验状态、仿真对照次数与最终复验结论。")}
    ${records.length ? table(["改进单 / 批次", "负责人 / 状态", "复验摘要", "研发复验结论", "报告"], records.map(r => ({
      cells: [
        `${idBadge(r.id)}<br><small>批次 ${shown(r.batch)}</small>`,
        `${shown(r.owner)}<br>${status(r.status || "open", label(r.status || "open"))}`,
        `标准对照 ${getList(r.comparison).length} 行 · 沙盒 ${getList(r.sandbox_runs).length} 次`,
        shown(r.result, "待研发填写复验结论"),
        `<button type="button" class="button button-secondary" data-command="download-report" data-id="${escapeText(r.id)}" data-format="markdown">导出报告</button>`,
      ],
    })), "研发改进单跟踪") : '<p class="empty-inline">暂未登记研发改进单。</p>'}
  </section>`;
}

function engineeringForm(record, signal, available) {
  const target = record ? "edit" : "create";
  const id = record?.id ?? "";
  return `<form class="form-stack" data-form="improvement" data-action="${target}" data-id="${escapeText(id)}">
    ${record ? "" : `<label class="form-field"><span>质量线索</span><select name="signal_id" required><option value="">选择批次线索</option>
      ${available.map((item) => `<option value="${escapeText(item.id)}"${equalId(item.id, signal?.id) ? " selected" : ""}>批次 ${shown(item.batch)} · 对照 ${shown(item.baseline_batch)}</option>`).join("")}
    </select></label>`}
    <label class="form-field"><span>待核查假设</span><textarea name="hypothesis" required maxlength="1500" placeholder="填写基于现有证据的可验证假设">${escapeText(record?.hypothesis)}</textarea></label>
    <label class="form-field"><span>负责人</span><input name="owner" required maxlength="100" autocomplete="off" value="${escapeText(record?.owner)}"></label>
    <label class="form-field"><span>改进措施</span><textarea name="action" required maxlength="1500" placeholder="填写计划调整项及验证方法">${escapeText(record?.action)}</textarea></label>
    ${record ? `<label class="form-field"><span>改进单状态</span><select name="status">${[["open", "待处理"], ["verified", "已复验"], ["reviewed", "已评审"], ["archived", "已归档"]].map(([v, t]) => `<option value="${v}" ${(record.status || "open") === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>` : ""}
    ${record || mayView("engineering") ? `<label class="form-field"><span>复验结论</span><textarea name="result" maxlength="2000" placeholder="有复验结论时填写">${escapeText(record?.result)}</textarea></label>` : ""}
    <div class="form-actions"><button class="button button-primary" type="submit">${record ? "更新改进记录" : "建立改进记录"}</button>
      ${record ? `<button class="button button-secondary" type="button" data-command="compare" data-id="${escapeText(record.id)}">运行标准仿真复验</button>
      <button class="button button-secondary" type="button" data-command="download-report" data-id="${escapeText(record.id)}" data-format="markdown">导出评审报告 (MD)</button>
      <button class="button button-secondary" type="button" data-command="download-report" data-id="${escapeText(record.id)}" data-format="json">导出 JSON</button>` : ""}</div>
    <p class="form-message" role="status" hidden></p>
  </form>`;
}

function sandboxPanel(record, rules) {
  if (!record) return "";
  const v2 = rules?.profiles?.["battery-rules-v2-candidate"] || {};
  const runs = getList(record.sandbox_runs);
  const latest = runs.at(-1);
  return `<section class="panel">
    ${panelTitle("自定义规则阈值沙盒与扩展压力对照", "仅离线仿真评估，绝不覆盖线上生产规则配置；扩展压力测试仅使用调参池种子，不触碰留出盲测池。")}
    <form class="form-stack" data-form="sandbox" data-id="${escapeText(record.id)}">
      <div class="sandbox-grid">
        <label class="form-field"><span>候选温升边距 (°C/min)</span><input type="number" name="temperature_margin" step="0.05" min="0" max="5" value="${escapeText(latest?.candidate?.temperature_margin_c_per_min ?? v2.temperature_margin_c_per_min ?? 0.83)}" required></label>
        <label class="form-field"><span>候选压差边距 (mV)</span><input type="number" name="spread_margin" step="0.5" min="0" max="100" value="${escapeText(latest?.candidate?.spread_margin_mv ?? v2.spread_margin_mv ?? 11.0)}" required></label>
        <label class="form-field"><span>黄警连续有效窗</span><input type="number" name="yellow_windows" min="1" max="6" value="${escapeText(latest?.candidate?.yellow_windows ?? 2)}" required></label>
        <label class="form-field"><span>红警连续有效窗</span><input type="number" name="red_windows" min="1" max="6" value="${escapeText(latest?.candidate?.red_windows ?? 3)}" required></label>
      </div>
      <div class="form-field"><span>扩展压力场景（2 号调参池）</span><div class="check-grid">
        ${[["hot_normal", "高温正常（误报压测）"], ["probe_frozen", "探头冻结"], ["missing_cell_voltage", "缺单体电压"], ["disorder_duplicates", "乱序重复"], ["reinstall_id", "换装换ID"]].map(([val, lbl], idx) => `<label class="check-inline"><input type="checkbox" name="extended_families" value="${val}" ${idx < 3 ? "checked" : ""}><span>${lbl}</span></label>`).join("")}
      </div></div>
      <div class="form-actions"><button type="submit" class="button button-primary">运行沙盒多场景对照</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>
    ${latest ? `<div class="subblock"><h3>最近一次沙盒结果（温升限值 ${fixed(latest.candidate.slope_limit_c_per_min, 3)} °C/min · 压差限值 ${fixed(latest.candidate.spread_limit_mv, 1)} mV）</h3>
      ${table(["场景", "规则", "种子", "预期", "检出", "漏报", "误报", "延迟(s)", "提前量(s)"], getList(latest.rows).map(r => ({
        cells: [shown(r.scenario_label), idBadge(r.rule_label), shown(r.seed), shown(r.expected), shown(r.detected), shown(r.missed), shown(r.false_alarms),
          isNumber(r.mean_delay_seconds) ? fixed(r.mean_delay_seconds, 1) : "—",
          isNumber(r.mean_lead_seconds) ? fixed(r.mean_lead_seconds, 1) : "—"],
      })), "沙盒多场景复验结果")}</div>` : ""}
  </section>`;
}

function engineeringPanel(details, quality, rules, blindTest) {
  if (!details || !quality) return empty("正在读取研发反馈", "");
  const records = getList(details.improvements);
  const signals = getList(quality.signals);
  const signal = signals.find((row) => equalId(row.id, app.route.signal));
  const selected = records.find((row) => equalId(row.id, app.route.improvement)) ??
    records.find((row) => equalId(row.signal_id, signal?.id)) ??
    (signal ? null : records[0]);
  const available = mayView("quality") ? signals.filter((it) => !records.some((row) => equalId(row.signal_id, it.id))) : [];
  const comparison = getList(selected?.comparison);
  const ruleRows = rules?.profiles ? Object.entries(rules.profiles).map(([ver, p]) => ({
    cells: [idBadge(ver), fixed(p.temperature_margin_c_per_min, 2), fixed(p.slope_limit_c_per_min, 3) + " °C/min",
      fixed(p.spread_margin_mv, 1), fixed(p.spread_limit_mv, 1) + " mV", `${p.yellow_windows} / ${p.red_windows} 窗`],
  })) : [];
  const rulesCard = ruleRows.length ? `<section class="panel">${panelTitle("当前校准规则参数基线", `校准种子 ${shown(rules.calibration_seed)} · P${Math.round(rules.baseline_quantile * 100)} 分位 + 边距`)}${table(["规则版本", "温升边距", "温升限值", "压差边距", "压差限值", "黄/红连窗"], ruleRows, "规则参数基线")}</section>` : "";
  if (!records.length && !available.length) {
    return rulesCard + empty("暂无待处理质量线索", "质量岗登记研发反馈后，可在这里更新改进措施、运行沙盒与仿真复验。",
      mayView("quality") ? '<a class="button button-secondary" href="#quality">查看批次风险</a>' : "") + blindTestSection(blindTest);
  }
  const links = selected && getList(selected.event_ids).length > 0 ? `<section class="subblock"><h3>关联证据</h3><ul class="compact-list">
    ${getList(selected.event_ids).map((id) => `<li>${mayView("analysis") ? `<a class="text-link" href="${routeHref("analysis", { event: id })}">告警 ${shown(id)}</a>` : `告警 ${shown(id)}`}</li>`).join("")}
    ${getList(selected.ticket_ids).map((id) => `<li>${mayView("service") ? `<a class="text-link" href="${routeHref("service", { ticket: id })}">工单 ${shown(id)}</a>` : `工单 ${shown(id)}`}</li>`).join("")}
    </ul></section>` : "";
  return `${rulesCard}<div class="split-grid">
    <section class="panel">
      ${panelTitle("改进记录", "", available.length && selected ? `<a class="button button-secondary" href="${routeHref("engineering", { signal: available[0].id })}">新建记录</a>` : "")}
      ${records.length ? table(["关联批次", "负责人 / 状态", "记录"], records.map((row) => ({ selected: equalId(row.id, selected?.id),
        cells: [idBadge(row.batch), `${shown(row.owner)}<br>${status(row.status || "open", label(row.status || "open"))}`, `<a class="button button-secondary" href="${routeHref("engineering", { improvement: row.id })}">查看</a>`] })), "研发改进记录") :
        '<p class="empty-inline">还未建立研发改进记录。</p>'}
      ${links}
    </section>
    <section class="panel">
      ${panelTitle(selected ? "更新改进记录" : "登记改进记录", selected ? `关联批次 ${idText(selected.batch)} · ${selected.id}` : "")}
      ${selected || mayView("quality") ? engineeringForm(selected, signal ?? available[0], available) : '<p class="empty-inline">请选择质量岗已登记的改进记录。</p>'}
    </section>
  </div>
  <section class="panel">
    ${panelTitle("标准仿真复验对照", "对照结果按相同种子与留出派生种子计算，时间指标采用仿真时间。")}
    ${comparison.length ? table(["规则版本", "种子", "真值事件", "检出", "漏报", "误报", "平均检测延迟", "平均预警提前量"], comparison.map((row) => ({ cells: [
      idBadge(row.rule_version), shown(row.seed), shown(row.expected), shown(row.detected), shown(row.missed), shown(row.false_alarms),
      isNumber(row.mean_delay_seconds) ? `${fixed(row.mean_delay_seconds, 1)} 秒` : "—",
      isNumber(row.mean_lead_seconds) ? `${fixed(row.mean_lead_seconds, 1)} 秒` : "—",
    ] })), "仿真规则复验对照") : '<p class="empty-inline">建立记录后，运行标准仿真复验生成对照结果。</p>'}
  </section>
  ${sandboxPanel(selected, rules)}
  ${blindTestSection(blindTest)}`;
}

function adminPanel(ops) {
  if (!ops) return empty("正在读取平台运行状态", "");
  const c = ops.counts || {};
  const m = ops.model || {};
  return `<div class="stack-grid">
    ${countStrip([["仿真回放", c.replays], ["导入回放", c.imported_replays], ["活动告警", c.active_events], ["待结工单", c.open_tickets], ["待受理反馈", c.pending_feedback], ["影子线索", c.open_leads]])}
    <section class="panel">
      ${panelTitle("雅迪云模型接入管理", "令牌仅驻留进程内存，重启后自动清空；超时或校验失败自动回退本地知识库。", status(m.configured ? "normal" : "unknown", m.configured ? "已配置云模型" : "本地知识库模式"))}
      ${detailRows([
        ["接口协议", shown(m.protocol)],
        ["已保存接口地址", shown(m.endpoint, "未配置")],
        ["模型代码", shown(m.model, "—")],
        ["内存令牌状态", m.has_token ? "已载入（内存态）" : "未载入"],
        ["配置来源", shown(m.source, "—")],
      ])}
      <div class="form-actions">
        <button type="button" class="button button-primary" data-command="open-model-setup">打开云模型配置与连通测试</button>
        <a class="button button-secondary" href="${routeHref("admin", { desk: "import" })}">前往外部数据导入对账台</a>
      </div>
    </section>
    <section class="panel">
      ${panelTitle("安全与运行边界自检", "本账号专责平台配置与数据核实，不越权修改工单、告警或研发结论。")}
      ${detailRows([
        ["认证模式", shown(ops.auth_mode)],
        ["登记账号数", shown(ops.account_count)],
        ["答辩脚本提示条", ops.demo_guide ? "已显式开启（不绕过鉴权）" : "关闭（默认生产隔离）"],
        ["健康检查探针", '<a class="text-link" href="/api/health" target="_blank" rel="noopener">/api/health</a>'],
      ])}
    </section>
  </div>`;
}

function renderContent(force = false) {
  if (app.staffLocked) return;
  if (!force && content.querySelector("form[data-dirty], form[data-submitting]")) {
    const queue = content.querySelector("[data-service-queue]");
    if (app.route.view === "service" && queue && app.extras.service) {
      const html = serviceQueue(getList(app.extras.service.tickets), app.route.ticket ?? app.serviceTicketId, getList(app.extras.service.sites));
      if (queue.dataset.rendered !== html) {
        queue.innerHTML = html;
        queue.dataset.rendered = html;
      }
    }
    return;
  }
  if (!app.data) {
    if (app.dataError) content.innerHTML = empty("服务暂不可用", "请重试连接仿真服务。");
    return;
  }
  const view = app.route.view;
  if (app.extras.view !== view && view !== "user") {
    app.extras = { view };
  }
  const extra = app.extras;
  const renderer = isImportDesk()
    ? () => importWorkbench.render(extra.imports?.imports)
    : ({
      user: () => userPanel(app.data.selected),
      analysis: () => analysisPanel(app.data.selected, extra.analysis) + handoffPanel(app.data.handoffs),
      service: () => isFeedbackDesk() ? staffFeedbackDesk(extra.service?.feedback) : servicePanel(extra.service),
      quality: () => researchQuality(extra.quality) + qualityPanel(extra.quality, extra.improvements),
      engineering: () => researchEngineering(extra.engineering, extra.quality, extra.blindTest) +
        engineeringPanel(extra.engineering, extra.quality, extra.rules, extra.blindTest),
      admin: () => adminPanel(extra.admin),
    })[view];
  const html = extra.error ?
    empty("工作区暂不可用", extra.error, '<button class="button button-secondary" type="button" data-command="retry-view">重新读取</button>')
    : renderer();
  if (html !== app.rendered) {
    content.innerHTML = html;
    app.rendered = html;
  }
  if (isFeedbackDesk()) filterStaffFeedback();
  cancelAnimationFrame(app.draw);
  app.draw = requestAnimationFrame(saveChart);
}

function refreshTimer() {
  clearTimeout(app.poll);
  if (app.staffLocked || app.replayBusy || !app.data) return;
  const delay = app.data.replay?.status === "running" ? 850 : 3000;
  app.poll = setTimeout(() => { void refresh(); }, delay);
}

async function readWorkspaceState(generation) {
  const { view, replay, event } = app.route;
  let replayId = view === "analysis" ? replay : null;
  let battery = ["user", "analysis"].includes(view) ? app.route.battery ?? app.batteryId : null;
  // Older links sometimes contain only an event ID. Resolve the original
  // replay before choosing a battery or loading its prediction.
  if (view === "analysis" && event && (!replayId || !app.route.battery)) {
    const record = await request(`/events/${apiPath(event)}`);
    if (generation !== app.refreshGeneration) return;
    replayId = record.replay_id;
    battery = record.battery_id;
    history.replaceState(null, "", routeHref(view, { replay: replayId, battery, event }));
    app.route = parseRoute();
  }
  const params = new URLSearchParams();
  if (replayId) params.set("replay_id", replayId);
  if (battery) params.set("battery_id", battery);
  try {
    return await request(params.size ? `/state?${params}` : "/state");
  } catch (error) {
    if (!battery || error.status !== 404 || generation !== app.refreshGeneration) throw error;
    // Retain an explicit historical replay. The server selects its first
    // available battery if the bookmarked battery does not belong to it.
    params.delete("battery_id");
    const state = await request(params.size ? `/state?${params}` : "/state");
    if (generation !== app.refreshGeneration) return;
    const selected = state.selected.battery_id;
    history.replaceState(null, "", routeHref(view, { replay: replayId, battery: selected }));
    app.route = parseRoute();
    showToast(`当前回放没有电池 ${battery}，已切换至 ${selected}。`);
    return state;
  }
}

async function refresh({ force = false, details = true, authenticating = false } = {}) {
  if (app.staffLocked && !authenticating) return;
  const generation = ++app.refreshGeneration;
  clearTimeout(app.poll);
  try {
    if (!app.session) {
      const session = await request("/session");
      if (generation !== app.refreshGeneration) return;
      if (!Array.isArray(session.views) || !session.views.length || !session.views.every(view => Object.hasOwn(enumViews, view))) {
        throw new Error("服务未返回有效的员工工作区。");
      }
      app.session = session;
      applyRoute();
      app.batteryId = app.route.battery;
    }
    if (authenticating || document.documentElement.dataset.accountArea) {
      app.staffLocked = false;
      document.body.removeAttribute("data-staff-locked");
      byId("staff-access").hidden = true;
      byId("staff-logout").hidden = false;
      byId("workspace").focus();
    }
    const state = await readWorkspaceState(generation);
    if (generation !== app.refreshGeneration) return;
    if (!app.data) app.initialReplay = idText(state.replay?.id);
    if (app.data && !equalId(app.data.replay?.id, state.replay?.id)) {
      app.explanationCache.clear();
      app.extras = {};
      app.detailGeneration++;
      app.loadingExplanation = null;
    }
    app.data = state;
    app.dataError = false;
    app.batteryId = state.selected?.battery_id ?? null;
    connectionError();
    predictionPanel.sync(app.route.view, state);
    renderChrome();
    renderContent(force);
    if (details) {
      // Analysis may wait on a model explanation. Other views finish reading
      // their queue before arming the next poll, even on slow connections.
      if (app.route.view === "analysis") void refreshDetails(force);
      else await refreshDetails(force);
    }
  } catch (error) {
    if (generation !== app.refreshGeneration) return;
    if (authenticating && !app.session) {
      lockStaff(error.message || "暂时无法连接服务，请检查网络后重试。");
      return;
    }
    if (error.status === 404) {
      app.data = null;
      app.extras = {};
      app.detailGeneration++;
      app.loadingExplanation = null;
      app.rendered = "";
    }
    app.dataError = true;
    predictionPanel.sync(app.route.view, null, true);
    connectionError(`无法读取仿真状态。${error.message}`);
    renderChrome();
    renderContent(force);
  } finally {
    if (generation === app.refreshGeneration) refreshTimer();
  }
}

async function refreshDetails(force = false) {
  const view = app.route.view;
  if (app.staffLocked || view === "user" || !app.data) return;
  const replayId = app.data.replay?.id;
  if (view === "analysis" && !isImportDesk()) {
    const eventId = selectedEventId();
    if (!hasValue(eventId)) {
      app.extras = { view };
      renderContent(force);
      return;
    }
    const state = app.data.selected;
    const alert = getList(state?.alerts).find((row) => equalId(row.event_id, eventId));
    const revision = [replayId, eventId, alert?.severity, equalId(state?.current_event_id, eventId) ? state.ticket_id : ""].join("|");
    const cached = app.explanationCache.get(revision);
    if (cached && !force) {
      app.extras = { view, analysis: cached };
      renderContent();
      return;
    }
    if (app.loadingExplanation === revision && !force) return;
    app.loadingExplanation = revision;
    const generation = ++app.detailGeneration;
    app.extras = { view };
    try {
      const event = await request(`/events/${apiPath(eventId)}`);
      if (generation !== app.detailGeneration || app.route.view !== view) return;
      app.extras = { view, analysis: { event } };
      renderContent(force);
      let analysis = { event };
      try {
        const explain = await request(`/events/${apiPath(eventId)}/explain`, { timeout: 18000 });
        analysis = { event, explain };
      } catch (error) {
        analysis = { event, explainError: error.message };
      }
      if (generation !== app.detailGeneration || app.route.view !== view) return;
      app.explanationCache.set(revision, analysis);
      if (app.explanationCache.size > 30) app.explanationCache.delete(app.explanationCache.keys().next().value);
      app.extras = { view, analysis };
      renderContent(force);
    } catch (error) {
      if (generation !== app.detailGeneration || app.route.view !== view) return;
      app.extras = { view, analysis: { error: error.message } };
      renderContent(force);
    } finally {
      if (app.loadingExplanation === revision) app.loadingExplanation = null;
    }
    return;
  }

  const generation = ++app.detailGeneration;
  try {
    let values;
    if (isImportDesk()) {
      values = { imports: await request("/imports") };
    } else if (view === "service") {
      const service = await request("/tickets?scope=all");
      if (app.session.can_control_replay) service.feedback = await request("/feedback");
      values = { service };
    } else if (view === "quality") {
      const scope = app.route.replay ? `?replay_id=${apiPath(app.route.replay)}` : "";
      const [quality, improvements] = await Promise.all([request("/quality" + scope), request("/improvements" + scope)]);
      values = { quality, improvements };
    } else if (view === "admin") {
      values = { admin: await request("/ops/status") };
    } else {
      const scope = app.route.replay ? `?replay_id=${apiPath(app.route.replay)}` : "";
      const [engineering, quality, rules, blindTest] = await Promise.all([
        request("/improvements" + scope), request("/quality" + scope),
        request("/engineering/rules"), request("/engineering/blind-test"),
      ]);
      values = { engineering, quality, rules, blindTest };
    }
    if (generation === app.detailGeneration && app.route.view === view) {
      app.extras = { view, ...values };
      renderContent(force);
    }
  } catch (error) {
    if (generation !== app.detailGeneration || app.route.view !== view) return;
    app.extras = { view, error: error.message };
    renderContent(force);
  }
}

async function replayMutation(operation) {
  if (!app.session?.can_control_replay || app.replayBusy || !app.data?.replay) return;
  const generation = app.staffGeneration;
  app.replayBusy = true;
  predictionPanel.sync(app.route.view);
  app.refreshGeneration++;
  clearTimeout(app.poll);
  renderReplay();
  try {
    await operation();
    await refresh();
  } catch (error) {
    if (generation !== app.staffGeneration) return;
    showToast(error.message, true);
    await refresh();
  } finally {
    if (generation === app.staffGeneration) {
      app.replayBusy = false;
      renderReplay();
      refreshTimer();
    }
  }
}

function replayControl(action, speed) {
  const id = app.data?.replay?.id;
  return request(`/replays/${apiPath(id)}/control`, { method: "POST", body: { action, current_only: true, ...(speed ? { speed } : {}) } });
}

function newReplay(scenario, start = false) {
  return replayMutation(async () => {
    const response = await request("/replays", { method: "POST", body: { scenario, expected_current_id: app.data.replay.id } });
    app.playedReplay = start;
    app.detailGeneration++;
    app.extras = {};
    app.explanationCache.clear();
    app.batteryId = null;
    history.replaceState(null, "", routeHref(app.route.view));
    app.route = parseRoute();
    const replay = response.replay ?? response;
    if (start && hasValue(replay.id)) {
      await request(`/replays/${apiPath(replay.id)}/control`, { method: "POST", body: { action: "start", current_only: true } });
    }
  });
}

function navigate() {
  const previous = app.route.view;
  const previousReplay = app.route.replay;
  closeServiceEvidence();
  applyRoute();
  if (app.staffLocked) return;
  if (!app.session) { void refresh(); return; }
  if (previousReplay && !app.route.replay) app.batteryId = null;
  predictionPanel.sync(app.route.view);
  if (hasValue(app.route.battery)) app.batteryId = app.route.battery;
  app.detailGeneration++;
  app.extras = {};
  app.loadingExplanation = null;
  app.rendered = "";
  renderChrome();
  renderContent(true);
  if (previous !== app.route.view) {
    window.scrollTo(0, 0);
    // 视图切换后把焦点移到标题，读屏软件才能播报「已进入 X 视图」。
    byId("view-title")?.focus();
  }
  void refresh({ force: true });
}

function setSearch(selection) {
  const replay = app.route.replay ?? (selection.event ? app.data?.replay?.id : null);
  const target = routeHref(app.route.view, { replay, ...selection });
  if (location.hash === target) void refresh({ force: true });
  else location.hash = target;
}

async function requestTicket(button) {
  button.disabled = true;
  window.ui?.busy?.(button, true);
  try {
    const result = await request(`/events/${apiPath(button.dataset.event)}/request`, { method: "POST", body: {} });
    const ticket = result.ticket?.id ?? result.id ?? result.ticket_id;
    app.explanationCache.clear();
    await refresh({ force: true });
    showToast(hasValue(ticket) ? `核查工单已登记（${ticket}）` : "核查工单已登记");
  } catch (error) {
    showToast(error.message, true);
    void refresh();
  } finally {
    if (button.isConnected) button.disabled = false;
    window.ui?.busy?.(button, false);
  }
}

function requestId(form, values) {
  const key = `${form.dataset.ticket}/${form.dataset.action}`;
  const payload = JSON.stringify(values);
  if (app.ticketRequests.get(key)?.payload !== payload) {
    const id = crypto.randomUUID?.() ?? `web-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    app.ticketRequests.set(key, { payload, id });
  }
  return app.ticketRequests.get(key).id;
}

async function submitTicket(form, values) {
  const id = form.dataset.ticket;
  const body = { action: form.dataset.action, ...values };
  if (["review", "close"].includes(body.action)) body.expected_revision = Number(form.dataset.revision);
  if (form.dataset.action === "review") {
    body.checklist = [...form.querySelectorAll('input[name="checklist"]:checked')].map(el => el.value);
    if (!body.public_summary) delete body.public_summary;
  }
  body.request_id = requestId(form, body);
  await request(`/tickets/${apiPath(id)}/action`, { method: "POST", body });
  app.ticketRequests.delete(`${id}/${body.action}`);
  if (app.route.view !== "service" || !equalId(app.route.ticket ?? app.serviceTicketId, id)) return;
  history.replaceState(null, "", routeHref("service", { ticket: id }));
  app.route = parseRoute();
  showToast(labels[body.action] + "已保存");
  await refresh({ force: true });
}

async function submitImprovement(form, values) {
  const edit = form.dataset.action === "edit";
  const destination = edit ? `/improvements/${apiPath(form.dataset.id)}` : "/improvements";
  const result = await request(destination, { method: edit ? "PATCH" : "POST", body: values });
  const id = result.improvement?.id ?? result.id ?? form.dataset.id;
  showToast(edit ? "改进记录已更新" : "改进记录已建立");
  const href = mayView("engineering") ? routeHref("engineering", { improvement: id }) : routeHref("quality");
  if (location.hash !== href) location.hash = href;
  else await refresh({ force: true });
}

async function compare(button) {
  const form = button.closest("form");
  button.disabled = true;
  if (form?.dataset.dirty) {
    showToast("请先保存改进记录，再运行仿真复验。", true);
    button.disabled = false;
    return;
  }
  window.ui?.busy?.(button, true);
  const fields = [...form.elements].filter(field => !field.disabled);
  fields.forEach(field => { field.disabled = true; });
  try {
    const id = button.dataset.id;
    const updated = await request(`/improvements/${apiPath(id)}/compare`, { method: "POST", body: {}, timeout: 30000 });
    const records = app.extras.engineering?.improvements;
    const record = records?.find(item => equalId(item.id, id));
    if (record) {
      record.comparison = updated.comparison;
      renderContent();
    }
    showToast("仿真复验结果已更新");
  } catch (error) {
    showToast(error.message, true);
  } finally {
    fields.forEach(field => { field.disabled = false; });
    if (button.isConnected) {
      button.disabled = false;
    }
    window.ui?.busy?.(button, false);
  }
}

async function downloadReport(id, format) {
  try {
    const headers = app.staffToken ? { Authorization: `Bearer ${app.staffToken}` } : {};
    const res = await fetch(`${API}/improvements/${apiPath(id)}/report?format=${encodeURIComponent(format)}`, {
      headers, credentials: "same-origin", cache: "no-store",
    });
    if (!res.ok) throw new Error(`导出报告失败（${res.status}）`);
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${id}-复验报告.${format === "json" ? "json" : "md"}`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    showToast("复验评审报告已导出");
  } catch (err) {
    showToast(err.message, true);
  }
}

content.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-command]");
  if (!button || button.disabled) return;
  const cmd = button.dataset.command;
  if (cmd === "request-ticket") void requestTicket(button);
  if (cmd === "compare") void compare(button);
  if (cmd === "retry-view") void refreshDetails(true);
  if (cmd === "refresh-tickets") void refresh();
  if (cmd === "reload-ticket") void refresh({ force: true });
  if (cmd === "ticket-evidence") void openServiceEvidence(button.dataset.event);
  if (cmd === "case-image") void openCaseImage("tickets", button.dataset.ticket, button.dataset.attachment);
  if (cmd === "feedback-image") void openCaseImage("feedback", button.dataset.fid, button.dataset.attachment);
  if (cmd === "open-model-setup") byId("model-setup")?.click();
  if (cmd === "download-report") void downloadReport(button.dataset.id, button.dataset.format || "markdown");
  if (cmd === "escalate-feedback") {
    button.disabled = true; window.ui?.busy?.(button, true);
    try {
      const target = byId("feedback-target-ticket")?.value;
      const ticket = await request(`/feedback/${apiPath(button.dataset.fid)}/escalate`, { method: "POST", body: target ? {ticket_id: target} : {} });
      showToast(`已将反馈转为核查工单 ${ticket.id}`);
      await refresh({ force: true });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      if (button.isConnected) button.disabled = false;
      window.ui?.busy?.(button, false);
    }
  }
});

content.addEventListener("input", (event) => {
  const form = event.target.closest("form[data-form]");
  if (form) form.dataset.dirty = "true";
});

content.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-form]");
  if (!form) return;
  event.preventDefault();
  if (form.dataset.submitting) return;
  form.dataset.submitting = "true";
  const buttons = [...form.querySelectorAll("button")];
  const submitter = event.submitter || buttons.find((button) => button.type === "submit") || buttons[0];
  const focused = document.activeElement;
  const message = form.querySelector(".form-message");
  const values = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  buttons.forEach((button) => { button.disabled = true; });
  window.ui?.busy?.(submitter, true);
  message.hidden = true;
  try {
    for (const [key, value] of Object.entries(values)) {
      if (!value && form.elements.namedItem(key)?.required) throw new Error("请填写所有必填项。");
    }
    if (form.dataset.form.startsWith("research-")) await submitResearch(form, values);
    else if (form.dataset.form === "ticket") await submitTicket(form, values);
    else if (form.dataset.form === "analyst-request") {
      const result = await request(`/events/${apiPath(form.dataset.event)}/request`, { method: "POST", body: { note: values.note || "" } });
      app.explanationCache.clear();
      showToast(`已提报售后核查工单 ${result.id}`);
      await refresh({ force: true });
    } else if (form.dataset.form === "sandbox") {
      const extFams = [...form.querySelectorAll('input[name="extended_families"]:checked')].map(el => el.value);
      const body = {
        temperature_margin: Number(values.temperature_margin),
        spread_margin: Number(values.spread_margin),
        yellow_windows: Number(values.yellow_windows),
        red_windows: Number(values.red_windows),
        extended_families: extFams,
      };
      await request(`/improvements/${apiPath(form.dataset.id)}/sandbox`, { method: "POST", body, timeout: 30000 });
      showToast("沙盒多场景对照已完成");
      await refresh({ force: true });
    } else if (form.dataset.form === "lead-update") {
      await request(`/leads/${apiPath(form.dataset.id)}`, {method: "PATCH", body: {
        status: values.disposition === "deferred" ? "dismissed" : "acknowledged", disposition: values.disposition,
        ack_note: values.ack_note, ticket_id: values.ticket_id || null}});
      showToast("已保存处置回执");
      await refresh({force: true});
    } else if (form.dataset.form === "feedback-reply") {
      await request(`/feedback/${apiPath(form.dataset.id)}/reply`, { method: "POST", body: values });
      showToast("已保存车主反馈回复");
      await refresh({ force: true });
    } else await submitImprovement(form, values);
    delete form.dataset.dirty;
  } catch (error) {
    message.textContent = error.message;
    message.hidden = false;
    if (error.status === 409 && form.dataset.form === "ticket") {
      const reload = document.createElement("button");
      reload.type = "button";
      reload.className = "button button-secondary";
      reload.dataset.command = "reload-ticket";
      reload.textContent = "读取最新工单";
      message.append(" ", reload);
    }
  } finally {
    delete form.dataset.submitting;
    buttons.forEach((button) => { button.disabled = false; });
    window.ui?.busy?.(submitter, false);
    // 提交期间按钮被禁用会让焦点掉到 body，这里恢复到原控件。
    if (focused && focused.isConnected && focused !== document.activeElement) focused.focus();
  }
});

content.addEventListener("change", (event) => {
  if (event.target.id === "event-picker") setSearch({ battery: app.batteryId, event: event.target.value });
});

controls.addEventListener("change", (event) => {
  if (event.target.id === "pack-picker") {
    predictionPanel.sync(app.route.view);
    setSearch({ battery: event.target.value });
  }
});

byId("play").addEventListener("click", (event) => {
  const action = event.currentTarget.dataset.action;
  if (action === "restart") void newReplay(app.data.replay.scenario, true);
  else {
    if (action === "start" || action === "resume") app.playedReplay = true;
    void replayMutation(() => replayControl(action));
  }
});

byId("reset").addEventListener("click", () => {
  if (app.data?.replay) void newReplay(app.data.replay.scenario);
});
byId("step").addEventListener("click", () => { void replayMutation(() => replayControl("step")); });

byId("scenario").addEventListener("change", (event) => { void newReplay(event.currentTarget.value); });
byId("speed").addEventListener("change", (event) => {
  const speed = Number(event.currentTarget.value);
  void replayMutation(() => replayControl("speed", speed));
});
byId("retry").addEventListener("click", () => { void refresh({ force: true }); });
byId("staff-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  if (button.disabled) return;
  const token = byId("staff-token").value.trim();
  if (!token) {
    byId("staff-token").focus();
    return;
  }
  app.staffGeneration++;
  app.staffToken = token;
  byId("staff-token").value = "";
  byId("staff-feedback").textContent = "正在验证…";
  byId("staff-feedback").hidden = false;
  button.disabled = true;
  try { await refresh({ force: true, authenticating: true }); }
  finally { button.disabled = false; }
});
byId("staff-logout").addEventListener("click", async () => {
  if (document.documentElement.dataset.accountArea && !(await fetch("/api/logout/staff", {method:"POST"})).ok) return;
  lockStaff();
});
window.addEventListener("hashchange", navigate);
window.addEventListener("pagehide", () => {
  if (app.staffToken) lockStaff();
  else predictionPanel.close();
});
window.addEventListener("pageshow", event => { if (event.persisted) navigate(); });
window.addEventListener("resize", () => {
  cancelAnimationFrame(app.draw);
  app.draw = requestAnimationFrame(saveChart);
});
// 主题切换后重绘画布：canvas 取色不走 CSS，需主动重绘。
window.addEventListener("dianan:themechange", () => {
  cancelAnimationFrame(app.draw);
  app.draw = requestAnimationFrame(saveChart);
});

bindStaffBoard();
app.route = parseRoute();
void refresh();
window.addEventListener("battery:model-changed", () => {
  app.explanationCache.clear();
  void refresh({ force: true });
});
