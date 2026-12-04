"use strict";

const byId = (id) => document.getElementById(id);
const content = byId("view-content");
const controls = byId("view-controls");
const enumViews = {
  user: ["用户端", "我的电池", "查看电池状态、风险提醒及服务进度。"],
  analysis: ["智能分析端", "风险研判", "结合遥测窗口和知识条目，核对告警依据。"],
  service: ["售后服务端", "售后核查", "指派核查站点，登记现场证据和处理结果。"],
  quality: ["企业质量端", "批次风险", "按同型号、固件和工况比较批次异常率。"],
  engineering: ["研发制造端", "研发改进", "把质量线索转成改进记录，在相同场景下比较检出表现。"],
};
const labels = {
  normal: "无活动预警", yellow: "风险预警", red: "高风险预警", unknown: "数据不足",
  pending: "待指派", assigned: "待核查", reviewed: "已核查", closed: "已关闭",
  confirmed: "核查确认", not_found: "未复现", data_issue: "数据问题",
  charge: "充电", charging: "充电", idle: "静置", discharge: "放电", driving: "骑行",
  running: "运行中", paused: "已暂停", complete: "回放完成", waiting: "待回放",
  valid: "数据有效", insufficient: "数据不足", active: "持续", resolved: "已解除",
  assign: "指派站点", review: "登记核查", close: "关闭工单", create: "建立工单", request: "发起核查",
  signal: "批次线索", suspected: "待调查", open: "待调查", observed: "已观测",
};
const app = {
  route: { view: "user" }, batteryId: null, data: null, dataError: false,
  extras: {}, refreshGeneration: 0, detailGeneration: 0, replayBusy: false,
  poll: 0, toast: 0, draw: 0, rendered: "", explanationCache: new Map(),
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
    view: Object.hasOwn(enumViews, page) ? page : "user",
    battery: parameters.get("battery"),
    event: parameters.get("event"),
    ticket: parameters.get("ticket"),
    signal: parameters.get("signal"),
    improvement: parameters.get("improvement"),
  };
}

function dateValue(value) {
  if (!hasValue(value)) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return shown(value);
  return escapeText(date.toLocaleTimeString("zh-CN", {
    hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "Asia/Shanghai",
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
  const response = await fetch(API + path, {
    method, signal: AbortSignal.timeout(timeout), cache: "no-store",
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  let result;
  try { result = await response.json(); }
  catch { throw new Error(`服务响应无法读取（${response.status}）`); }
  if (!response.ok) throw new Error(errorMessage(result) || `请求未完成（${response.status}）`);
  return result;
}

function connectionError(message = "") {
  const banner = byId("connection-error");
  banner.firstElementChild.textContent = message;
  banner.hidden = !message;
}

function showToast(message, error = false) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.dataset.error = String(error);
  toast.hidden = false;
  clearTimeout(app.toast);
  app.toast = setTimeout(() => { toast.hidden = true; }, 4500);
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
  const scenario = byId("scenario");
  const speed = byId("speed");
  const reset = byId("reset");
  const replay = app.data?.replay;
  const locked = !replay || app.replayBusy || app.dataError;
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
  byId("replay-clock").textContent = `${clock(completed * interval)} / ${clock(total * interval)}`;
}

function renderChrome() {
  const role = enumViews[app.route.view];
  byId("crumb-view").textContent = role[0];
  byId("view-title").textContent = role[1];
  byId("view-description").textContent = role[2];
  for (const link of document.querySelectorAll("[data-view]")) {
    if (link.dataset.view === app.route.view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  renderReplay();
  renderControls();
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
  const detailButton = hasValue(current) ? `<a class="button button-secondary" href="${routeHref("analysis", { battery: pack.battery_id, event: current })}">查看预警依据</a>` : "";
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
    ctx.strokeStyle = "#deebe3";
    ctx.beginPath(); ctx.moveTo(graph.left, cy); ctx.lineTo(graph.right, cy); ctx.stroke();
    ctx.fillStyle = "#367662";
    ctx.textAlign = "right";
    ctx.fillText(String(Math.round(tempAxis[0] + fraction * (tempAxis[1] - tempAxis[0]))), graph.left - 6, cy);
    ctx.fillStyle = "#4965a7";
    ctx.textAlign = "left";
    ctx.fillText(String(Math.round(spreadAxis[0] + fraction * (spreadAxis[1] - spreadAxis[0]))), graph.right + 6, cy);
  }
  ctx.fillStyle = "#537066";
  ctx.textAlign = "center";
  const xTicks = width < 330 ? 3 : 5;
  for (let line = 0; line < xTicks; line++) {
    const sec = first + (last - first) * line / (xTicks - 1);
    ctx.fillText(clock(sec), x(sec), graph.bottom + 15);
  }

  const traces = [
    { key: "temp_max", axis: tempAxis, ink: "#227c67", area: "rgba(38, 124, 103, .10)" },
    { key: "spread", axis: spreadAxis, ink: "#4969b9" },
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
      if (trace.area && points.length > 1) {
        ctx.beginPath(); ctx.moveTo(points[0][0], graph.bottom);
        points.forEach(([px, py]) => ctx.lineTo(px, py));
        ctx.lineTo(points.at(-1)[0], graph.bottom); ctx.closePath();
        ctx.fillStyle = trace.area; ctx.fill();
      }
      ctx.beginPath();
      points.forEach(([px, py], index) => index ? ctx.lineTo(px, py) : ctx.moveTo(px, py));
      ctx.strokeStyle = trace.ink; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.stroke();
      const dots = points.length <= 8 ? points : [points.at(-1)];
      for (const [px, py] of dots) {
        ctx.beginPath(); ctx.arc(px, py, 2.5, 0, Math.PI * 2);
        ctx.fillStyle = trace.ink; ctx.fill();
      }
    }
  }
}

function analysisPanel(pack, details) {
  const eventId = selectedEventId();
  const alerts = getList(pack?.alerts);
  const selector = alerts.length > 1 ? `<label class="field-inline"><span>告警记录</span><select id="event-picker" aria-label="选择告警记录">
    ${alerts.map((row, index) => `<option value="${escapeText(row.event_id)}"${equalId(row.event_id, eventId) ? " selected" : ""}>${escapeText(labels[row.severity] || "风险告警")} · ${row.ts ? dateValue(row.ts) : `#${index + 1}`}</option>`).join("")}
    </select></label>` : "";
  if (!hasValue(eventId)) {
    return empty("暂无待研判告警", "选择已有预警的电池，或继续回放以读取后续遥测窗口。", '<a class="button button-secondary" href="#user">查看电池状态</a>');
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
  return `${selector}<div class="split-grid analysis-grid">
    <div class="stack-grid">
      <section class="panel">
        ${panelTitle("风险事件", "", status(event.severity))}
        ${detailRows([["电池", shown(event.battery_id)], ["批次 / 固件", `${shown(event.batch)} / ${shown(event.firmware)}`],
    ["工况", label(event.mode)], ["事件状态", label(event.status)], ["触发依据", (() => {
      const trigger = event.trigger;
      return trigger ? `升温 ${fixed(trigger.slope, 1)} °C/min · 压差 ${fixed(trigger.spread, 1)} mV` : fieldValue(event.cause);
    })()], ["事件编号", idBadge(event.id)]])}
        <div class="form-actions">${hasValue(event.ticket_id) ?
          `<a class="button button-secondary" href="${caseRoute}">查看关联工单</a>` :
          event.status === "active" ? `<button type="button" class="button button-primary" data-command="request-ticket" data-event="${escapeText(event.id)}">发起售后核查</button>` : ""}</div>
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
  return routeHref("service", { ticket: ticket.id, battery: ticket.battery_id });
}

function ticketForm(ticket, sites) {
  const data = `data-form="ticket" data-ticket="${escapeText(ticket.id)}"`;
  if (ticket.status === "pending") {
    return `<form class="form-stack subblock" ${data} data-action="assign">
      <label class="form-field"><span>核查站点</span><select name="site" required><option value="">选择站点</option>
        ${sites.map((site) => `<option value="${escapeText(site.id)}">${shown(site.label)}</option>`).join("")}</select></label>
      <div class="form-actions"><button class="button button-primary" type="submit">指派工单</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  if (ticket.status === "assigned") {
    return `<form class="form-stack subblock" ${data} data-action="review">
      <label class="form-field"><span>核查结论</span><select name="outcome" required><option value="">选择结论</option>
        <option value="confirmed">核查确认</option><option value="not_found">未复现</option><option value="data_issue">数据问题</option></select></label>
      <label class="form-field"><span>检查证据</span><textarea name="evidence" required maxlength="2000" placeholder="记录工况、复测读数或故障码"></textarea></label>
      <label class="form-field"><span>处理措施</span><textarea name="measure" required maxlength="2000" placeholder="填写已执行措施及复测安排"></textarea></label>
      <div class="form-actions"><button class="button button-primary" type="submit">登记核查结果</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  if (ticket.status === "reviewed") {
    return `<form class="form-stack subblock" ${data} data-action="close">
      <p class="empty-inline">确认现场证据和处理措施后结案。</p>
      <div class="form-actions"><button class="button button-primary" type="submit">结案归档</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }
  return "";
}

function servicePanel(details) {
  if (!details) return empty("正在读取售后工单", "");
  const tickets = getList(details.tickets);
  const sites = getList(details.sites);
  const selected = tickets.find((ticket) => equalId(ticket.id, app.route.ticket)) ?? tickets[0];
  if (!selected) return empty("暂无售后工单", "在用户端或风险研判页发起核查后，可在这里分派并记录结果。", '<a class="button button-secondary" href="#user">查看电池风险</a>');
  const site = sites.find((row) => equalId(row.id, selected.site));
  const history = getList(selected.history);
  return `<div class="split-grid">
    <section class="panel">
      ${panelTitle("核查队列", `${tickets.filter((ticket) => ticket.status !== "closed").length} 单处理中，${tickets.length} 单已登记。`)}
      ${table(["电池", "风险", "状态", "工单"], tickets.map((ticket) => ({
        selected: equalId(ticket.id, selected.id),
        cells: [`<span class="mono">${shown(ticket.battery_id)}</span>`, status(ticket.severity), status(ticket.status),
          `<a class="button button-secondary" href="${ticketRoute(ticket)}">查看</a>`],
      })), "售后核查队列")}
    </section>
    <section class="panel">
      ${panelTitle("核查工单", idText(selected.id), status(selected.status))}
      ${detailRows([["电池 / 批次", `${shown(selected.battery_id)} / ${shown(selected.batch)}`], ["站点", shown(site?.label ?? selected.site)],
    ["核查结论", label(selected.outcome)], ...(hasValue(selected.evidence) ? [["检查证据", shown(selected.evidence)]] : []),
    ...(hasValue(selected.measure) ? [["处理措施", shown(selected.measure)]] : []),
    ["来源告警", `<a class="text-link" href="${routeHref("analysis", { battery: selected.battery_id, event: selected.event_id })}">查看研判</a>`]])}
      ${ticketForm(selected, sites)}
    </section>
  </div>
  <section class="panel">
    ${panelTitle("处置轨迹")}
    ${history.length ? `<ol class="timeline">${history.map((row) => `<li><strong>${label(row.action, "状态更新")}</strong>
      ${hasValue(row.detail) ? `<div>${fieldValue(row.detail)}</div>` : ""}
      <time datetime="${escapeText(row.ts)}">${dateValue(row.ts)}</time></li>`).join("")}</ol>` :
      '<p class="empty-inline">暂无已记录的处置动作。</p>'}
  </section>`;
}

function countStrip(items) {
  return `<div class="status-strip">${items.map(([title, value]) =>
    `<div><strong class="eyed-number">${shown(value)}</strong><small>${escapeText(title)}</small></div>`).join("")}</div>`;
}

function qualityPanel(quality) {
  if (!quality) return empty("正在读取批次数据", "");
  const batches = getList(quality.batches);
  const signals = getList(quality.signals);
  const observations = batches.reduce((sum, row) => sum + (row.observed ?? 0), 0);
  const affected = batches.reduce((sum, row) => sum + (row.affected ?? 0), 0);
  const range = getList(quality.observed_window_range);
  const scope = [quality.model, quality.firmware, labels[quality.mode] || quality.mode].filter(hasValue).join(" · ");
  const affectedBatches = batches.filter((row) => getList(row.affected_packs).length);
  return `${countStrip([["已登记批次", batches.length], ["纳入统计电池", observations], ["同类高风险电池", affected], ["批次线索", signals.length]])}
  <section class="panel">
    ${panelTitle("批次对照", scope ? `${scope}${range.length === 2 && range[1] > range[0] ? ` · 观测至第 ${range[1]} 个窗口` : ""}` : "")}
    ${batches.length ? table(["批次", "登记电池", "纳入统计", "受影响", "异常率", "售后确认"], batches.map((row) => ({ cells: [
      idBadge(row.batch), shown(row.total), shown(row.observed), shown(row.affected),
      `<span class="data-tight mono">${percent(row.rate)}${isNumber(row.rate) ? `<span class="bar-track" aria-hidden="true"><span style="width:${Math.min(100, Math.max(0, row.rate * 100))}%"></span></span>` : ""}</span>`,
      shown(row.confirmed),
    ] })), "同工况批次异常率") : '<p class="empty-inline">等到电池产生有效遥测窗口后，可查看批次对照。</p>'}
    ${affectedBatches.map((row) => `<div class="subblock"><h3>批次 ${shown(row.batch)} 受影响电池</h3><div class="pack-links">
      ${getList(row.affected_packs).map((id) => `<a class="pack-chip" href="${routeHref("analysis", { battery: id })}">${shown(id)}</a>`).join("")}</div></div>`).join("")}
  </section>
  <section class="panel">
    ${panelTitle("批次质量线索", "按有效充电窗口纳入电池。两批次各至少 10 包，异常批次至少 3 包出现同类高风险，异常率差值至少 10 个百分点。")}
    ${signals.length ? table(["异常批次", "对照批次", "异常率差值", "关联", "反馈"], signals.map((row) => ({ cells: [
      idBadge(row.batch), shown(row.baseline_batch),
      isNumber(row.difference) ? `${(row.difference * 100).toFixed(1)} 个百分点` : "—",
      `${getList(row.event_ids).length} 条告警 · ${getList(row.ticket_ids).length} 张工单`,
      `<a class="button button-secondary" href="${routeHref("engineering", { signal: row.id })}">登记研发反馈</a>`,
    ] })), "批次质量线索") : '<p class="empty-inline">当前窗口范围暂无符合聚集条件的同类高风险。</p>'}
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
    <label class="form-field"><span>复验结论</span><textarea name="result" maxlength="2000" placeholder="有复验结论时填写">${escapeText(record?.result)}</textarea></label>
    <div class="form-actions"><button class="button button-primary" type="submit">${record ? "更新改进记录" : "建立改进记录"}</button>
      ${record ? `<button class="button button-secondary" type="button" data-command="compare" data-id="${escapeText(record.id)}">运行仿真复验</button>` : ""}</div>
    <p class="form-message" role="status" hidden></p>
  </form>`;
}

function engineeringPanel(details, quality) {
  if (!details || !quality) return empty("正在读取研发反馈", "");
  const records = getList(details.improvements);
  const signals = getList(quality.signals);
  const signal = signals.find((row) => equalId(row.id, app.route.signal));
  const selected = records.find((row) => equalId(row.id, app.route.improvement)) ??
    records.find((row) => equalId(row.signal_id, signal?.id)) ??
    (signal ? null : records[0]);
  const available = signals.filter((it) => !records.some((row) => equalId(row.signal_id, it.id)));
  const comparison = getList(selected?.comparison);
  if (!records.length && !available.length) {
    return empty("暂无待处理质量线索", "批次聚集线索形成后，可在这里登记假设、改进措施和仿真复验结果。", '<a class="button button-secondary" href="#quality">查看批次风险</a>');
  }
  const links = selected && getList(selected.event_ids).length > 0 ? `<section class="subblock"><h3>关联证据</h3><ul class="compact-list">
    ${getList(selected.event_ids).map((id) => `<li><a class="text-link" href="${routeHref("analysis", { event: id })}">告警 ${shown(id)}</a></li>`).join("")}
    ${getList(selected.ticket_ids).map((id) => `<li><a class="text-link" href="${routeHref("service", { ticket: id })}">工单 ${shown(id)}</a></li>`).join("")}
    </ul></section>` : "";
  return `<div class="split-grid">
    <section class="panel">
      ${panelTitle("改进记录", "", available.length && selected ? `<a class="button button-secondary" href="${routeHref("engineering", { signal: available[0].id })}">新建记录</a>` : "")}
      ${records.length ? table(["关联批次", "负责人", "记录"], records.map((row) => ({ selected: equalId(row.id, selected?.id),
        cells: [idBadge(row.batch), shown(row.owner), `<a class="button button-secondary" href="${routeHref("engineering", { improvement: row.id })}">查看</a>`] })), "研发改进记录") :
        '<p class="empty-inline">还未建立研发改进记录。</p>'}
      ${links}
    </section>
    <section class="panel">
      ${panelTitle(selected ? "更新改进记录" : "登记改进记录", selected ? `关联批次 ${idText(selected.batch)}` : "")}
      ${engineeringForm(selected, signal ?? available[0], available)}
    </section>
  </div>
  <section class="panel">
    ${panelTitle("仿真复验对照", "对照结果按相同种子计算，时间指标采用仿真时间。")}
    ${comparison.length ? table(["规则版本", "种子", "真值事件", "检出", "漏报", "误报", "平均检测延迟", "平均预警提前量"], comparison.map((row) => ({ cells: [
      idBadge(row.rule_version), shown(row.seed), shown(row.expected), shown(row.detected), shown(row.missed), shown(row.false_alarms),
      isNumber(row.mean_delay_seconds) ? `${fixed(row.mean_delay_seconds, 1)} 秒` : "—",
      isNumber(row.mean_lead_seconds) ? `${fixed(row.mean_lead_seconds, 1)} 秒` : "—",
    ] })), "仿真规则复验对照") : '<p class="empty-inline">建立记录后，运行仿真复验生成对照结果。</p>'}
  </section>`;
}

function renderContent(force = false) {
  if (!force && content.querySelector("form[data-dirty]")) return;
  if (!app.data) {
    if (app.dataError) content.innerHTML = empty("服务暂不可用", "请重试连接仿真服务。");
    return;
  }
  const view = app.route.view;
  if (app.extras.view !== view && view !== "user") {
    app.extras = { view };
  }
  const extra = app.extras;
  const renderer = {
    user: () => userPanel(app.data.selected),
    analysis: () => analysisPanel(app.data.selected, extra.analysis),
    service: () => servicePanel(extra.service),
    quality: () => qualityPanel(extra.quality),
    engineering: () => engineeringPanel(extra.engineering, extra.quality),
  }[view];
  const html = extra.error ?
    empty("工作区暂不可用", extra.error, '<button class="button button-secondary" type="button" data-command="retry-view">重新读取</button>')
    : renderer();
  if (html !== app.rendered) {
    content.innerHTML = html;
    app.rendered = html;
  }
  cancelAnimationFrame(app.draw);
  app.draw = requestAnimationFrame(saveChart);
}

function refreshTimer() {
  clearTimeout(app.poll);
  if (app.data?.replay?.status === "running" && !app.replayBusy) {
    app.poll = setTimeout(() => { void refresh(); }, 850);
  }
}

async function refresh({ force = false, details = true } = {}) {
  const generation = ++app.refreshGeneration;
  clearTimeout(app.poll);
  try {
    const battery = app.batteryId;
    const state = await request(hasValue(battery) ? `/state?battery_id=${apiPath(battery)}` : "/state");
    if (generation !== app.refreshGeneration) return;
    if (!app.data) app.initialReplay = idText(state.replay?.id);
    if (app.data && !equalId(app.data.replay?.id, state.replay?.id)) {
      app.explanationCache.clear();
      app.extras = {};
    }
    app.data = state;
    app.dataError = false;
    app.batteryId = state.selected?.battery_id ?? battery;
    connectionError();
    renderChrome();
    renderContent(force);
    if (details) void refreshDetails(force);
  } catch (error) {
    if (generation !== app.refreshGeneration) return;
    app.dataError = true;
    connectionError(`无法读取仿真状态。${error.message}`);
    renderChrome();
    renderContent(force);
  } finally {
    if (generation === app.refreshGeneration) refreshTimer();
  }
}

async function refreshDetails(force = false) {
  const view = app.route.view;
  if (view === "user" || !app.data) return;
  const replayId = app.data.replay?.id;
  if (view === "analysis") {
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
    if (view === "service") values = { service: await request("/tickets") };
    else if (view === "quality") values = { quality: await request("/quality") };
    else {
      const [engineering, quality] = await Promise.all([request("/improvements"), request("/quality")]);
      values = { engineering, quality };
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
  if (app.replayBusy || !app.data?.replay) return;
  app.replayBusy = true;
  app.refreshGeneration++;
  clearTimeout(app.poll);
  renderReplay();
  try {
    await operation();
    await refresh();
  } catch (error) {
    showToast(error.message, true);
    await refresh();
  } finally {
    app.replayBusy = false;
    renderReplay();
    refreshTimer();
  }
}

function replayControl(action, speed) {
  const id = app.data?.replay?.id;
  return request(`/replays/${apiPath(id)}/control`, { method: "POST", body: { action, ...(speed ? { speed } : {}) } });
}

function newReplay(scenario, start = false) {
  return replayMutation(async () => {
    const response = await request("/replays", { method: "POST", body: { scenario } });
    app.playedReplay = start;
    app.detailGeneration++;
    app.extras = {};
    app.explanationCache.clear();
    app.batteryId = null;
    history.replaceState(null, "", routeHref(app.route.view));
    app.route = parseRoute();
    const replay = response.replay ?? response;
    if (start && hasValue(replay.id)) {
      await request(`/replays/${apiPath(replay.id)}/control`, { method: "POST", body: { action: "start" } });
    }
  });
}

function navigate() {
  const previous = app.route.view;
  app.route = parseRoute();
  if (hasValue(app.route.battery)) app.batteryId = app.route.battery;
  app.detailGeneration++;
  app.extras = {};
  app.loadingExplanation = null;
  app.rendered = "";
  renderChrome();
  renderContent(true);
  if (previous !== app.route.view) window.scrollTo(0, 0);
  void refresh({ force: true });
}

function setSearch(selection) {
  const target = routeHref(app.route.view, selection);
  if (location.hash === target) void refresh({ force: true });
  else location.hash = target;
}

async function requestTicket(button) {
  button.disabled = true;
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
  }
}

function requestId(form, values) {
  const body = JSON.stringify(values);
  if (body !== form.dataset.lastPayload || !form.dataset.requestId) {
    form.dataset.lastPayload = body;
    form.dataset.requestId = crypto.randomUUID?.() ?? `web-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
  return form.dataset.requestId;
}

async function submitTicket(form, values) {
  const id = form.dataset.ticket;
  const body = { action: form.dataset.action, ...values };
  body.request_id = requestId(form, body);
  await request(`/tickets/${apiPath(id)}/action`, { method: "POST", body });
  history.replaceState(null, "", routeHref("service", { ticket: id, battery: app.route.battery }));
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
  const href = routeHref("engineering", { improvement: id });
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
  button.textContent = "正在复验…";
  try {
    const id = button.dataset.id;
    await request(`/improvements/${apiPath(id)}/compare`, { method: "POST", body: {}, timeout: 30000 });
    await refresh({ force: true });
    showToast("仿真复验结果已更新");
  } catch (error) {
    showToast(error.message, true);
  } finally {
    if (button.isConnected) {
      button.textContent = "运行仿真复验";
      button.disabled = false;
    }
  }
}

content.addEventListener("click", (event) => {
  const button = event.target.closest("[data-command]");
  if (!button || button.disabled) return;
  if (button.dataset.command === "request-ticket") void requestTicket(button);
  if (button.dataset.command === "compare") void compare(button);
  if (button.dataset.command === "retry-view") void refreshDetails(true);
});

content.addEventListener("input", (event) => {
  const form = event.target.closest("form[data-form]");
  if (form) form.dataset.dirty = "true";
});

content.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-form]");
  if (!form) return;
  event.preventDefault();
  const buttons = [...form.querySelectorAll("button")];
  const message = form.querySelector(".form-message");
  const values = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  buttons.forEach((button) => { button.disabled = true; });
  message.hidden = true;
  try {
    for (const [key, value] of Object.entries(values)) {
      if (!value && form.elements.namedItem(key)?.required) throw new Error("请填写所有必填项。");
    }
    if (form.dataset.form === "ticket") await submitTicket(form, values);
    else await submitImprovement(form, values);
    delete form.dataset.dirty;
  } catch (error) {
    message.textContent = error.message;
    message.hidden = false;
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
});

content.addEventListener("change", (event) => {
  if (event.target.id === "event-picker") setSearch({ battery: app.batteryId, event: event.target.value });
});

controls.addEventListener("change", (event) => {
  if (event.target.id === "pack-picker") setSearch({ battery: event.target.value });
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

byId("scenario").addEventListener("change", (event) => { void newReplay(event.currentTarget.value); });
byId("speed").addEventListener("change", (event) => {
  const speed = Number(event.currentTarget.value);
  void replayMutation(() => replayControl("speed", speed));
});
byId("retry").addEventListener("click", () => { void refresh({ force: true }); });
window.addEventListener("hashchange", navigate);
window.addEventListener("resize", () => {
  cancelAnimationFrame(app.draw);
  app.draw = requestAnimationFrame(saveChart);
});

app.route = parseRoute();
app.batteryId = app.route.battery;
renderChrome();
void refresh();
window.addEventListener("battery:model-changed", () => {
  app.explanationCache.clear();
  void refresh({ force: true });
});
