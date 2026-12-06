"use strict";

const staffFilters = { text: "", state: "", category: "" };
const queueFilters = { text: "", status: "", severity: "", site: "" };
let prevKpiSnapshot = null;

function isFeedbackDesk() {
  return app.route.view === "service" && app.route.desk === "feedback" && app.session?.can_control_replay;
}

function isImportDesk() {
  return app.route.desk === "import" && app.session?.can_import_data;
}

function resetStaffBoard() {
  for (const id of ["asset-list", "telemetry-column", "assessment-summary", "staff-ticker"]) byId(id).replaceChildren();
  for (const id of ["asset-column", "telemetry-column", "assessment-summary", "desk-feedback", "desk-import", "desk-internal", "replay-switcher"]) {
    const node = byId(id);
    if (node) node.hidden = true;
  }
  byId("asset-search").value = byId("asset-level").value = "";
  staffFilters.text = staffFilters.state = staffFilters.category = "";
  queueFilters.text = queueFilters.status = queueFilters.severity = queueFilters.site = "";
  prevKpiSnapshot = null;
  importWorkbench?.reset?.();
  delete byId("telemetry-column").dataset.html;
  delete byId("assessment-summary").dataset.html;
  delete byId("staff-board").dataset.layout;
}

function packPriority(pack) {
  if (pack.severity === "red") return 0;
  if (pack.prediction_flagged) return 1;
  if (pack.severity === "yellow") return 2;
  if (pack.data_status === "insufficient") return 3;
  if (pack.data_status === "valid") return 4;
  return 5;
}

function syncReplaySwitcher() {
  const sel = byId("replay-switcher");
  if (!sel) return;
  const list = getList(app.data?.replays);
  if (list.length < 2) { sel.hidden = true; return; }
  sel.hidden = false;
  const currentId = app.data?.replay?.id || "";
  const opts = list.map(r => {
    const tag = r.source_kind === "imported" ? "[导入]" : "[仿真]";
    return { value: r.id, text: `${tag} ${r.scenario_label} · ${r.id}` };
  });
  setOptions(sel, opts, currentId);
}

// Stable fictional sales records for the built-in simulation packs only.
function simulatedSale(id, replay) {
  if (replay?.source_kind !== "simulation" || !/^[AB](0[1-9]|1[0-9]|20)$/.test(id)) return null;
  const index = Number(id.slice(1)) - 1 + (id[0] === "B" ? 20 : 0);
  const number = String(index + 1).padStart(3, "0");
  const stores = ["城北体验店", "城东体验店", "城南体验店", "城西体验店"];
  return {
    customer: "模拟客户 " + number,
    order: "XS-26-" + number,
    store: stores[index % stores.length],
    date: "2026-05-" + String(1 + Math.floor(index / 2)).padStart(2, "0")
  };
}

function salesFleet() {
  return getList(app.data?.replays).find(r => r.source_kind === "simulation" && r.scenario === "fleet");
}

function assetInventory() {
  const q = byId("asset-search").value.trim().toLowerCase(), level = byId("asset-level").value;
  const packs = getList(app.data?.packs).slice().sort((a, b) => {
    const d = packPriority(a) - packPriority(b);
    return d !== 0 ? d : String(a.battery_id).localeCompare(String(b.battery_id));
  });
  const replay = app.data?.replay;
  byId("fleet-sales").hidden = replay?.scenario === "fleet" || (!salesFleet() && !app.session?.can_control_replay);
  const matches = packs.filter(p => [p.battery_id, p.batch, p.model,
    ...Object.values(simulatedSale(p.battery_id, replay) || {})].join(" ").toLowerCase().includes(q)
    && (!level
      || (level === "flagged" && p.prediction_flagged === true)
      || (level === "unknown" && p.data_status !== "valid")
      || (level !== "flagged" && effectiveSeverity(p) === level)));
  byId("asset-count").textContent = matches.length + " / " + packs.length;
  byId("asset-list").innerHTML = matches.map(p => {
    const sale = simulatedSale(p.battery_id, replay);
    const flagPill = p.prediction_flagged ? '<span class="asset-flag-pill">预测达阈</span>' : "";
    const metrics = isNumber(p.latest_temp_max) || isNumber(p.latest_spread)
      ? ` · ${fixed(p.latest_temp_max, 1)}°C / ${fixed(p.latest_spread, 0)}mV` : "";
    return `<a href="${routeHref("analysis", { battery: p.battery_id, replay: app.route.replay })}" aria-current="${p.battery_id === app.batteryId ? "true" : "false"}"><b>${shown(p.battery_id)}</b><span>${flagPill} ${status(effectiveSeverity(p))}</span><small>${sale ? sale.customer + " · " + sale.store + "<br>" : ""}批次 ${shown(p.batch)} · ${shown(p.model)}${metrics}</small></a>`;
  }).join("") || '<p class="empty-inline">没有匹配的电池。</p>';
}

function staffSlope(windows) {
  if (!windows.some(w => w.valid && isNumber(w.slope))) return '<p class="empty-inline">等待有效温升窗口</p>';
  const limit = windows.find(w => isNumber(w.slope_limit))?.slope_limit;
  const values = windows.filter(w => w.valid && isNumber(w.slope)).map(w => w.slope);
  const lo = Math.min(0, ...values), hi = Math.max(1, limit || 0, ...values);
  const x = i => 12 + 276 * i / Math.max(1, windows.length - 1), y = v => 95 - (v - lo) / (hi - lo) * 85;
  let path = "", area = "", keep = false, segStart = null, lastPt = null, dots = "";
  windows.forEach((w, i) => {
    if (!w.valid || !isNumber(w.slope)) {
      if (keep && segStart && lastPt) area += ` L${lastPt[0]} 95 L${segStart[0]} 95 Z`;
      keep = false; segStart = null; return;
    }
    const px = x(i), py = y(w.slope);
    if (!keep) {
      path += ` M${px} ${py}`;
      area += ` M${px} ${py}`;
      segStart = [px, py];
      keep = true;
    } else {
      path += ` L${px} ${py}`;
      area += ` L${px} ${py}`;
    }
    lastPt = [px, py];
    const tipTitle = `第 ${i + 1} 窗 · ${fixed(w.slope, 3)} °C/min`;
    const tipSub = isNumber(limit)
      ? (w.slope >= limit ? `超过阈值 ${fixed(limit, 3)} °C/min` : `低于阈值 ${fixed(limit, 3)} °C/min`)
      : "30 秒滑窗温升斜率";
    dots += `<circle class="data-dot" tabindex="0" cx="${px}" cy="${py}" r="3.2" data-tip-title="${escapeText(tipTitle)}" data-tip-sub="${escapeText(tipSub)}" aria-label="${escapeText(tipTitle)}"></circle>`;
  });
  if (keep && segStart && lastPt) area += ` L${lastPt[0]} 95 L${segStart[0]} 95 Z`;
  const liveMarker = lastPt
    ? `<circle class="live-dot-pulse" cx="${lastPt[0]}" cy="${lastPt[1]}" r="5.5"/><circle class="live-dot" cx="${lastPt[0]}" cy="${lastPt[1]}" r="3.4"/>`
    : "";
  return `<div class="slope-plot-wrap"><svg class="slope-plot" viewBox="0 0 300 105" role="img" aria-label="温升斜率折线，缺窗处中断"><path d="M10 95H290 M10 54H290 M10 12H290" class="gridline"/>${isNumber(limit) ? `<path class="limit" d="M10 ${y(limit)} H290"/>` : ""}${area ? `<path class="area" d="${area}"/>` : ""}<path class="reading" d="${path}"/><path class="reading-flow" d="${path}"/>${dots}${liveMarker}</svg></div><small>第 1–${windows.length} 窗 · 越限值 ${fixed(limit, 3)} °C/min · 悬停数据点可查看详情</small>`;
}

function sohGauge(health, sourceNote) {
  const avail = health?.status === "available" && isNumber(health.soh);
  const pct = avail ? Math.max(0, Math.min(100, Number(health.soh))) : 0;
  const circ = 226.19;
  const offset = (circ * (1 - pct / 100)).toFixed(2);
  return `<div class="soh-gauge-card">
    <div class="soh-ring" aria-label="容量健康度">
      <svg viewBox="0 0 86 86" aria-hidden="true">
        <circle class="ring-track" cx="43" cy="43" r="36"/>
        <circle class="ring-fill" cx="43" cy="43" r="36" stroke-dasharray="${circ}" stroke-dashoffset="${avail ? offset : circ}"/>
      </svg>
      <strong>${avail ? fixed(pct, 1) + "%" : "—"}</strong>
    </div>
    <div class="soh-meta">
      <div class="soh-meta-row"><span>容量健康度 (SOH)</span><b>${avail ? fixed(health.soh, 1) + " %" : "数据不足"}</b></div>
      <div class="soh-meta-row"><span>预计剩余寿命</span><b>${avail ? fixed(health.months, 1) + " 个月" : "数据不足"}</b></div>
      <small>${sourceNote}</small>
    </div>
  </div>`;
}

function cellMatrixHtml(cells) {
  if (!cells.length) return '<p class="empty-inline">本窗无单体电压数据，压差按未知处理。</p>';
  const sorted = cells.slice().sort((a, b) => a - b);
  const mid = sorted[Math.floor(sorted.length / 2)];
  return cells.map((v, i) => {
    const diff = Math.abs(v - mid);
    const cls = diff >= 0.045 ? ' class="cell-danger"' : diff >= 0.025 ? ' class="cell-warn"' : "";
    const cellLabel = `C${String(i + 1).padStart(2, "0")}`;
    const tipTitle = `单体 ${cellLabel} · ${fixed(v, 3)} V`;
    const tipSub = `较中位差 ${fixed(diff * 1000, 1)} mV`;
    return `<div${cls} tabindex="0" data-tip-title="${escapeText(tipTitle)}" data-tip-sub="${escapeText(tipSub)}"><small>${cellLabel}</small><b>${fixed(v, 3)}</b></div>`;
  }).join("");
}

function telemetryBoard(pack) {
  const windows = getList(pack.windows), latest = pack.latest, valid = latest?.valid;
  const sample = valid ? getList(pack.samples).filter(s => s.seq >= latest.start_seq && s.seq < latest.end_seq).at(-1) : null;
  const cells = getList(sample?.cell_voltages), health = pack.capacity_health, counts = app.data.counts;
  const batchMap = new Map();
  for (const p of app.data.packs) {
    const b = batchMap.get(p.batch) || { total: 0, valid: 0, yellow: 0, red: 0 };
    b.total++; if (p.data_status === "valid") b.valid++; if (["yellow", "red"].includes(p.severity)) b[p.severity]++;
    batchMap.set(p.batch, b);
  }
  const sourceNote = app.data.replay.source_kind === "imported"
    ? `外部导入 · ${shown(app.data.replay.source_meta?.origin || app.data.replay.source_meta?.filename)}`
    : "长期老化仿真 · 至容量降至额定值的 80%";

  const kpiEntries = [
    { key: "batteries", label: "回放资产", val: counts.batteries, extra: "" },
    { key: "yellow", label: "当前黄警", val: counts.yellow, extra: Number(counts.yellow) > 0 ? "kpi-alert-yellow" : "" },
    { key: "red", label: "当前红警", val: counts.red, extra: Number(counts.red) > 0 ? "kpi-alert-red" : "" },
    { key: "open_tickets", label: "待结工单", val: counts.open_tickets, extra: "" },
  ];
  const changedKeys = new Set();
  if (prevKpiSnapshot) {
    for (const item of kpiEntries) {
      if (prevKpiSnapshot[item.key] !== item.val) changedKeys.add(item.key);
    }
  }
  prevKpiSnapshot = Object.fromEntries(kpiEntries.map(item => [item.key, item.val]));

  const kpiCards = kpiEntries.map(item => {
    const cls = [Number(item.val) === 0 ? "is-zero" : "", item.extra].filter(Boolean).join(" ");
    return `<div data-kpi-key="${item.key}"${cls ? ` class="${cls}"` : ""}><small>${item.label}</small><b>${shown(item.val)}</b></div>`;
  }).join("");

  const body = `<div class="staff-kpis">${kpiCards}</div>
  <section class="board-card"><h2>实时遥测与判级 <small>${shown(pack.battery_id)}</small></h2>
  <div class="board-body"><h3>温升斜率 · 30 秒窗口</h3>${staffSlope(windows)}
  <h3>单体电压矩阵 <small>${cells.length ? cells.length + " 串 · V" : "无有效采样 / 缺单体电压"}</small></h3>
  <div class="cell-matrix">${cellMatrixHtml(cells)}</div>
  <h3>SOH 健康度与剩余寿命</h3>${sohGauge(health, sourceNote)}</div></section>
  <section class="board-card"><h2>批次风险对照 <small>本回放当前窗</small></h2>${table(["批次", "资产", "有效", "黄警", "红警"], Array.from(batchMap, ([key, b]) => ({ cells: [shown(key), b.total, b.valid, b.yellow, b.red] })), "当前窗口批次风险")}</section>`;

  const mid = byId("telemetry-column");
  if (mid.dataset.html !== body) {
    mid.innerHTML = body;
    mid.dataset.html = body;
    for (const key of changedKeys) {
      const card = mid.querySelector(`[data-kpi-key="${key}"]`);
      if (card) {
        card.classList.add("kpi-tick");
        window.setTimeout(() => card.classList.remove("kpi-tick"), 480);
      }
    }
  }

  const sale = simulatedSale(pack.battery_id, app.data.replay);
  const saleHtml = sale ? `<section class="board-card"><h2>客户销售档案 <small>模拟销售</small></h2><div class="board-body">${detailRows([
    ["客户", sale.customer], ["电池编号", pack.battery_id], ["销售单号", sale.order], ["销售门店", sale.store], ["售出日期", sale.date]
  ])}</div></section>` : "";
  const summaryHtml = `<section class="board-card"><h2>风险评估 <small>${shown(app.data.replay.rule_version)}</small></h2><div class="board-body">${status(effectiveSeverity(pack))} ${shown(pack.battery_id)}
  ${detailRows([["数据质量", label(pack.data_status) + " · " + fixed(latest?.valid_count) + " / 30 帧"], ["最高温 / 电芯压差", fixed(valid ? latest.temp_max : null, 1) + " °C / " + fixed(valid ? latest.spread : null, 1) + " mV"], ["工况 / SOC", label(latest?.mode) + " / " + fixed(sample?.soc, 1) + " %"]])}
  <button class="button button-secondary" id="download-evidence" type="button">导出证据包</button></div></section>${saleHtml}`;
  const summaryBox = byId("assessment-summary");
  if (summaryBox.dataset.html !== summaryHtml) { summaryBox.innerHTML = summaryHtml; summaryBox.dataset.html = summaryHtml; }
}

function staffBoardChrome() {
  const impDesk = isImportDesk();
  const desk = isFeedbackDesk();
  const analysis = !impDesk && app.route.view === "analysis" && !!app.data?.selected;
  const service = app.route.view === "service" && app.session?.can_control_replay;
  const canImport = app.session?.can_import_data === true;
  const isDemo = app.session?.role === "demo";

  byId("staff-board").dataset.layout = analysis ? "monitor" : "workspace";
  for (const id of ["asset-column", "telemetry-column", "assessment-summary"]) byId(id).hidden = !analysis;

  const hasSubDesk = service || canImport || isDemo;
  byId("staff-switch").hidden = !app.session || !hasSubDesk;
  byId("desk-internal").hidden = !(service || canImport);
  byId("desk-feedback").hidden = !service;
  byId("desk-import").hidden = !canImport;
  byId("desk-owner-link").hidden = !isDemo;
  byId("desk-ride-monitor").hidden = !app.session;
  byId("staff-password").hidden = !app.session?.account_mode;

  const pendingCount = getList(app.extras.service?.feedback).filter(f => (f.status || (f.reply ? "replied" : "pending")) === "pending").length;
  byId("desk-feedback").textContent = pendingCount ? "反馈中心 " + pendingCount : "反馈中心";
  byId("desk-feedback").setAttribute("aria-pressed", String(!!desk));
  byId("desk-import").setAttribute("aria-pressed", String(!!impDesk));
  byId("desk-internal").setAttribute("aria-pressed", String(!desk && !impDesk));

  const pill = byId("source-pill");
  const pillText = pill?.querySelector("span:last-child");
  if (app.data?.replay?.source_kind === "imported") {
    if (pillText) pillText.textContent = "外部导入 · 只读回放";
    else pill.textContent = "外部导入 · 只读回放";
    pill.classList.add("is-imported");
  } else {
    if (pillText) pillText.textContent = "本地仿真 · 1 Hz";
    else pill.textContent = "本地仿真 · 1 Hz";
    pill.classList.remove("is-imported");
  }
  document.body.dataset.replayStatus = app.data?.replay?.status || "";

  byId("staff-ticker").textContent = analysis
    ? `当前回放 · ${app.data.counts.red} 红警 / ${app.data.counts.yellow} 黄警`
    : (app.data?.replay?.id || "");
  if (desk) {
    byId("view-title").textContent = "客户反馈中心";
    byId("view-description").textContent = "按车辆、问题类型和处理状态核查车主反馈，支持多轮回复与一键转正式工单。";
  } else if (impDesk) {
    byId("view-title").textContent = "外部数据导入与对账台";
    byId("view-description").textContent = "上传 CSV 或 Excel，先核对列映射、单位与 10 行抽样，再核实入库为独立回放。";
  }
  if (analysis) {
    syncReplaySwitcher();
    assetInventory();
    telemetryBoard(app.data.selected);
  }
}

function staffFeedbackDesk(source) {
  const items = getList(source);
  if (!items.length) return '<section class="board-card"><h2>客户反馈队列</h2><p class="empty-inline">暂无车主反馈。</p></section>';
  const selected = items.find(f => f.id === app.route.feedback) || items[0];
  const snapshot = JSON.parse(selected.snapshot);
  const types = [...new Set(items.map(f => f.category))];
  const stOf = f => f.status || (f.reply ? "replied" : "pending");
  const stLabel = s => ({ pending: "待受理", replied: "已回复", resolved: "已解决" }[s] || s);
  const ev = selected.active_event;
  const available = getList(app.extras.service?.tickets).filter(t => t.battery_id === selected.battery_id &&
    t.replay_id === snapshot.replay_id && t.status !== "closed");
  const linkInfo = selected.ticket_id
    ? `<a class="button button-secondary" href="${routeHref("service", { ticket: selected.ticket_id })}">查看关联工单 ${shown(selected.ticket_id)}</a>`
    : `${available.length ? `<label>办理工单<select id="feedback-target-ticket"><option value="">按当前告警转单</option>${available.map(t =>
        `<option value="${escapeText(t.id)}">归入 ${shown(t.id)} · ${label(t.status)}</option>`).join("")}</select></label>` : ""}
        <button type="button" class="button button-primary" data-command="escalate-feedback" data-fid="${escapeText(selected.id)}">转为正式核查工单</button>`;
  return `<div class="feedback-desk"><section class="board-card"><h2>客户反馈队列 <small>${items.length} 条</small></h2>
    <div class="asset-filters"><input id="feedback-search" aria-label="搜索反馈" placeholder="搜索编号、电池或内容" value="${escapeText(staffFilters.text)}">
    <select id="feedback-state" aria-label="反馈状态">${[["", "全部状态"], ["pending", "待受理"], ["replied", "已回复"], ["resolved", "已解决"]].map(([v, t]) => `<option value="${v}" ${staffFilters.state === v ? "selected" : ""}>${t}</option>`).join("")}</select>
    <select id="feedback-type" aria-label="问题类型">${["", ...types].map(t => `<option value="${escapeText(t)}" ${staffFilters.category === t ? "selected" : ""}>${shown(t, "全部类型")}</option>`).join("")}</select></div>
    <div class="feedback-list">${items.map(f => `<a data-fid="${escapeText(f.id)}" href="${routeHref("service", { desk: "feedback", feedback: f.id })}" aria-current="${selected.id === f.id}"><b>${shown(f.battery_id)} · ${shown(f.category)}</b><small>${shown(f.id)} · ${stLabel(stOf(f))}${f.ticket_id ? " · 已转单" : ""}</small></a>`).join("")}<p id="feedback-empty" hidden>没有匹配的反馈。</p></div></section>
    <div class="stack-grid"><div class="staff-kpis"><div><small>全部反馈</small><b>${items.length}</b></div><div><small>待受理</small><b>${items.filter(f => stOf(f) === "pending").length}</b></div><div><small>已回复 / 解决</small><b>${items.filter(f => stOf(f) !== "pending").length}</b></div></div>
    ${feedbackPanel([selected]).replace("车主问题反馈", "反馈详情与多轮处置")}
    <section class="board-card"><h2>风险对照与工单联动 <small>提交时快照</small></h2><div class="board-body">
      ${detailRows([
        ["客户描述", shown(selected.description)],
        ["提交时规则判级", label(snapshot.severity)],
        ["遥测质量", label(snapshot.data_status)],
        ["来源回放", shown(snapshot.replay_id)],
        ["当前活动告警", ev ? `${label(ev.severity)} · ${shown(ev.id)}` + (ev.ticket_id ? `（工单 ${shown(ev.ticket_id)}）` : "") : "当前无活动告警（转单不会伪造规则告警）"],
      ])}
      <div class="form-actions">${linkInfo}</div>
    </div></section></div></div>`;
}

function filterStaffFeedback() {
  const items = getList(app.extras.service?.feedback);
  let visible = 0;
  for (const link of document.querySelectorAll("[data-fid]")) {
    const f = items.find(row => row.id === link.dataset.fid);
    const st = f ? (f.status || (f.reply ? "replied" : "pending")) : "";
    link.hidden = !f || ![f.id, f.battery_id, f.description].join(" ").toLowerCase().includes(staffFilters.text.trim().toLowerCase()) || !!(staffFilters.state && staffFilters.state !== st) || !!(staffFilters.category && staffFilters.category !== f.category);
    if (!link.hidden) visible++;
  }
  if (byId("feedback-empty")) byId("feedback-empty").hidden = !!visible;
  const selected = document.querySelector(".feedback-list a[aria-current=true]");
  const details = document.querySelector(".feedback-desk > .stack-grid");
  if (details && selected) details.hidden = selected.hidden;
}

function initGlassTooltip() {
  let tip = byId("board-glass-tooltip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "board-glass-tooltip";
    tip.className = "glass-tooltip";
    tip.setAttribute("role", "tooltip");
    tip.innerHTML = "<strong></strong><span></span>";
    document.body.append(tip);
  }
  const titleEl = tip.querySelector("strong");
  const subEl = tip.querySelector("span");
  let activeEl = null;

  function place(target, pointerEvent) {
    const rect = target.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const cx = pointerEvent ? pointerEvent.clientX : rect.left + rect.width / 2;
    const cy = pointerEvent ? pointerEvent.clientY : rect.top;
    const x = Math.max(10, Math.min(window.innerWidth - tipRect.width - 10, cx - tipRect.width / 2));
    const y = Math.max(10, cy - tipRect.height - 14);
    tip.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
  }

  function show(target, pointerEvent) {
    const t = target?.dataset?.tipTitle;
    if (!t) return;
    activeEl = target;
    titleEl.textContent = t;
    subEl.textContent = target.dataset.tipSub || "";
    subEl.hidden = !subEl.textContent;
    tip.classList.add("is-visible");
    place(target, pointerEvent);
  }

  function hide() {
    activeEl = null;
    tip.classList.remove("is-visible");
  }

  document.addEventListener("pointerover", (e) => {
    const target = e.target.closest?.("[data-tip-title]");
    if (target) show(target, e);
  });
  document.addEventListener("pointermove", (e) => {
    if (activeEl) place(activeEl, e);
  }, { passive: true });
  document.addEventListener("pointerout", (e) => {
    if (activeEl && !activeEl.contains(e.relatedTarget)) hide();
  });
  document.addEventListener("focusin", (e) => {
    const target = e.target.closest?.("[data-tip-title]");
    if (target) show(target, null);
  });
  document.addEventListener("focusout", (e) => {
    if (activeEl && e.target === activeEl) hide();
  });
  window.addEventListener("scroll", hide, { passive: true });
}

function bindStaffBoard() {
  byId("fleet-sales").addEventListener("click", () => {
    const fleet = salesFleet();
    if (fleet) location.hash = routeHref("analysis", {replay: fleet.id});
    else if (app.session?.can_control_replay) void newReplay("fleet", true);
  });
  byId("asset-search").addEventListener("input", assetInventory);
  byId("asset-level").addEventListener("change", assetInventory);
  byId("replay-switcher")?.addEventListener("change", (e) => {
    const chosen = e.target.value;
    if (chosen) location.hash = routeHref("analysis", { replay: chosen });
  });
  byId("desk-internal").onclick = () => { if (app.session) location.hash = routeHref(app.route.view); };
  byId("desk-feedback").onclick = () => { if (app.session?.can_control_replay) location.hash = routeHref("service", { desk: "feedback" }); };
  byId("desk-import").onclick = () => { if (app.session?.can_import_data) location.hash = routeHref(app.route.view, { desk: "import" }); };
  if (document.documentElement.dataset.accountArea) {
    window.ui?.bindPasswordDialog?.(byId("staff-password"), "staff");
  }
  document.addEventListener("input", e => {
    const k = { "feedback-search": "text", "feedback-state": "state", "feedback-type": "category" }[e.target.id];
    if (k) { staffFilters[k] = e.target.value; filterStaffFeedback(); }
    const qk = { "queue-search": "text", "queue-status": "status", "queue-severity": "severity", "queue-site": "site" }[e.target.id];
    if (qk) { queueFilters[qk] = e.target.value; renderContent(true); }
  });
  document.addEventListener("change", e => {
    const qk = { "queue-status": "status", "queue-severity": "severity", "queue-site": "site" }[e.target.id];
    if (qk) { queueFilters[qk] = e.target.value; renderContent(true); }
  });
  byId("assessment-summary").addEventListener("click", e => {
    if (e.target.id !== "download-evidence" || app.route.view !== "analysis") return;
    const p = app.data.selected;
    const file = new Blob([JSON.stringify({ source: app.data.replay.source_kind === "imported" ? "外部导入" : "本地仿真", replay: app.data.replay, battery: p.battery_id, windows: p.windows, alerts: p.alerts, capacity_health: p.capacity_health }, null, 2)], { type: "application/json" });
    const a = document.createElement("a"); a.href = URL.createObjectURL(file); a.download = p.battery_id + "-" + app.data.replay.id + "-证据.json"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  importWorkbench.bind(byId("view-content"));
  initGlassTooltip();

  // Keyboard shortcuts for fast desk workflows (never hijack form typing or open dialogs).
  document.addEventListener("keydown", (e) => {
    const tag = e.target?.tagName;
    const isTyping = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable;
    const openDialog = document.querySelector("dialog[open]");
    if (e.key === "Escape" && openDialog) {
      openDialog.close();
      return;
    }
    if (isTyping || openDialog || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === " ") {
      const playBtn = byId("play");
      if (playBtn && !playBtn.disabled && !playBtn.closest("[hidden]")) {
        e.preventDefault();
        playBtn.click();
      }
    } else if (e.key === "/") {
      const candidates = [byId("asset-search"), byId("queue-search"), byId("feedback-search")];
      const target = candidates.find(el => el && !el.closest("[hidden]"));
      if (target) {
        e.preventDefault();
        target.focus();
        target.select();
      }
    }
  });

  // Desktop liquid-glass specular highlight tracking (respects reduced-motion and skips touch).
  if (window.matchMedia && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    let activeCard = null;
    document.addEventListener("pointermove", e => {
      if (e.pointerType !== "mouse") return;
      const card = e.target.closest?.(".board-card, .panel, .replay");
      if (activeCard && activeCard !== card) {
        activeCard.style.removeProperty("--mx");
        activeCard.style.removeProperty("--my");
      }
      activeCard = card || null;
      if (!card) return;
      const rect = card.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      card.style.setProperty("--mx", ((e.clientX - rect.left) / rect.width * 100).toFixed(1) + "%");
      card.style.setProperty("--my", ((e.clientY - rect.top) / rect.height * 100).toFixed(1) + "%");
    }, { passive: true });
  }
}
