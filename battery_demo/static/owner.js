"use strict";

(() => {
  const el = id => document.getElementById(id);
  const stages = { pending: "待处理", assigned: "已指派", reviewed: "已核查", closed: "已结案" };
  const stageName = value => stages[value] ?? "状态待确认";
  const dates = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false
  });
  const uncertain = new Map();
  let token = "";
  let summary = null;
  let selected = null;
  let section = "batteries";
  let active = null;
  let writing = false;
  let timer;

  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text !== null) result.textContent = text;
    if (className) result.className = className;
    return result;
  }

  function message(id, value = "") {
    const box = el(id);
    if (box.textContent !== value) box.textContent = value;
    box.hidden = !value;
  }

  function action(label, key, value, primary = false) {
    const button = node("button", label, primary ? "button button-primary" : "button button-secondary");
    button.type = "button";
    button.dataset[key] = value;
    return button;
  }

  function localTime(raw) {
    const date = new Date(raw);
    return Number.isFinite(date.getTime()) ? dates.format(date) : "时间待确认";
  }

  function risk(pack) {
    if (pack.severity === "red") return ["高风险提醒", "red"];
    if (pack.severity === "yellow") return ["风险提醒", "yellow"];
    if (pack.severity === "normal" && pack.data_status === "valid") return ["暂无规则提醒", "normal"];
    return ["风险待确认", "unknown"];
  }

  function packCard(pack) {
    const card = node("article", null, "pack");
    const head = node("div", null, "pack-head");
    const [name, level] = risk(pack);
    const identity = node("div", null, "pack-id");
    identity.append(node("span", "电池编号", "pack-label"), node("h3", pack.battery_id));
    head.append(identity, node("span", name, "risk risk-" + level));
    card.append(head);
    if (pack.data_status !== "valid") {
      const reason = pack.data_status === "waiting" ? "正在等待首个窗口" : "当前窗口缺少有效采样";
      card.append(node("p", "遥测数据不足，" + reason, "missing"));
    }
    if (pack.ticket_id) card.append(action("查看本次工单", "ticketId", pack.ticket_id));
    else if (pack.event_id && !uncertain.has(pack.event_id)) {
      const button = action("申请核查", "requestEvent", pack.event_id, true);
      button.dataset.battery = pack.battery_id;
      card.append(button);
    }
    card.append(action("咨询电池小助手", "consultBattery", pack.battery_id));
    return card;
  }

  function ticketRow(ticket) {
    const button = action("", "ticketId", ticket.id);
    button.className = "ticket-link";
    const title = node("span", null);
    title.append(node("strong", ticket.id, "ticket-number"),
      node("span", ticket.battery_id + " · " + localTime(ticket.updated_at), "hint"));
    button.append(title, node("span", stageName(ticket.status), "stage"));
    return button;
  }

  function showSummary() {
    const { batteries, tickets } = summary;
    el("packs-title").textContent = "已绑定电池 · " + batteries.length;
    const allTickets = section === "tickets";
    el("tickets-title").textContent = allTickets ? "全部工单 · " + tickets.length : "最近工单";
    el("all-tickets").hidden = allTickets || tickets.length <= 2;
    el("pack-list").replaceChildren(...batteries.map(packCard));
    const visibleTickets = allTickets ? tickets : tickets.slice(0, 2);
    el("ticket-list").replaceChildren(...visibleTickets.map(ticketRow));
    if (!batteries.length) el("pack-list").append(node("p", "当前账号暂未同步到绑定电池。", "empty"));
    if (!tickets.length) el("ticket-list").append(node("p", "暂无工单。申请核查后可在这里查看进度。", "empty"));
    el("pending-panel").hidden = !uncertain.size;
    el("retry-list").replaceChildren();
    for (const [eventId, battery] of uncertain) {
      const row = node("div", null, "retry-row");
      const button = action("重试申请", "requestEvent", eventId, true);
      button.dataset.battery = battery;
      row.append(node("strong", battery), button);
      el("retry-list").append(row);
    }
  }

  function showTicket(ticket) {
    el("detail-id").textContent = ticket.id;
    el("detail-stage").textContent = stageName(ticket.status);
    el("detail-battery").textContent = "绑定电池 " + ticket.battery_id;
    const rows = ticket.history.map(entry => {
      const item = node("li", null);
      const time = node("time", localTime(entry.ts), "hint");
      time.dateTime = entry.ts;
      item.append(node("strong", stageName(entry.status)), time);
      return item;
    });
    el("timeline").replaceChildren(...rows);
  }

  function updateView() {
    const tickets = section === "tickets";
    el("access").hidden = !!summary;
    el("account").hidden = !summary;
    el("sign-out").hidden = !summary;
    el("owner-nav").hidden = !summary;
    el("detail").hidden = !selected;
    el("overview").hidden = !!selected;
    el("sync-line").hidden = tickets;
    el("packs-section").hidden = tickets;
    el("back").textContent = tickets ? "返回我的工单" : "返回我的电池";
    el("page-title").textContent = selected ? "工单详情" : tickets ? "我的工单" : "我的电池";
    el("nav-batteries").setAttribute("aria-current", !selected && !tickets ? "page" : "false");
    el("nav-tickets").setAttribute("aria-current", selected || tickets ? "page" : "false");
  }

  function stop() {
    clearTimeout(timer);
    active?.abort();
    active = null;
  }

  function signOut(reason = "") {
    stop();
    token = "";
    summary = selected = null;
    section = "batteries";
    writing = false;
    uncertain.clear();
    window.ownerAssistant?.reset();
    for (const id of ["pack-list", "ticket-list", "retry-list", "timeline", "detail-id", "detail-stage", "detail-battery"]) {
      el(id).replaceChildren();
    }
    el("summary-time").replaceChildren();
    el("summary-time").removeAttribute("datetime");
    el("owner-form").reset();
    el("sign-in").disabled = false;
    el("sign-in").textContent = "登录";
    message("login-msg", reason);
    message("connection-msg");
    updateView();
  }

  function schedule() {
    clearTimeout(timer);
    if (summary && !document.hidden && !writing) timer = setTimeout(refresh, 5000);
  }

  function busy(value) {
    writing = value;
    el("refresh").disabled = value;
    el("nav-batteries").disabled = value;
    el("nav-tickets").disabled = value;
    el("account").querySelectorAll("[data-request-event], [data-ticket-id]").forEach(button => {
      button.disabled = value;
    });
  }

  // Cancel an obsolete read before switching views, submitting or changing account.
  async function request(path, method, success, failure) {
    stop();
    const task = new AbortController();
    active = task;
    const timeout = setTimeout(() => task.abort(), 10000);
    try {
      const response = await fetch("/api/owner/" + path, {
        method, headers: { Authorization: "Bearer " + token }, credentials: "omit",
        mode: "same-origin", redirect: "error", cache: "no-store", signal: task.signal
      });
      if (!response.ok) {
        const error = new Error("请求未完成");
        error.status = response.status;
        throw error;
      }
      const data = await response.json();
      if (active === task) success(data);
    } catch (error) {
      if (active !== task) return;
      if (error.status === 401 || error.status === 403) {
        signOut(error.status === 403 ? "该凭据无权访问车主服务。" : "车主凭据无效或已失效，请重新登录。");
        el("owner-key").focus();
      } else failure(error);
    } finally {
      clearTimeout(timeout);
      if (active === task) {
        active = null;
        busy(false);
        schedule();
      }
    }
  }

  function validateTicket(ticket) {
    if (!ticket || typeof ticket.id !== "string" || !ticket.id ||
        typeof ticket.event_id !== "string" || typeof ticket.battery_id !== "string" ||
        !Array.isArray(ticket.history) || !ticket.history.every(entry => entry && typeof entry.status === "string")) {
      throw new Error("工单回执缺失");
    }
  }

  function acceptSummary(data) {
    if (!Array.isArray(data?.batteries) || !Array.isArray(data.tickets)) throw new Error("电池摘要格式异常");
    for (const pack of data.batteries) {
      if (!pack || typeof pack.battery_id !== "string") throw new Error("电池记录格式异常");
    }
    data.tickets.forEach(validateTicket);
    for (const ticket of data.tickets) uncertain.delete(ticket.event_id);
    const first = !summary;
    const changed = first || JSON.stringify(data) !== JSON.stringify(summary);
    summary = data;
    if (changed) showSummary();
    const now = new Date();
    el("summary-time").dateTime = now.toISOString();
    el("summary-time").textContent = localTime(now);
    message("connection-msg");
    updateView();
    if (first) el("page-title").focus();
  }

  function rememberTicket(ticket) {
    const index = summary.tickets.findIndex(item => item.id === ticket.id);
    if (index < 0) summary.tickets.unshift(ticket);
    else summary.tickets[index] = ticket;
    const pack = summary.batteries.find(item => item.battery_id === ticket.battery_id && item.event_id === ticket.event_id);
    if (pack) pack.ticket_id = ticket.id;
    uncertain.delete(ticket.event_id);
  }

  function openTicket(ticket) {
    selected = ticket.id;
    rememberTicket(ticket);
    showTicket(ticket);
    updateView();
    message("connection-msg");
    el("page-title").focus();
  }

  function refresh() {
    if (!token || writing || active || document.hidden) return;
    if (!selected) {
      void request("overview", "GET", acceptSummary, () => {
        message("connection-msg", navigator.onLine ? "同步失败，当前显示上次成功同步的风险摘要。" :
          "网络已断开，当前显示上次成功同步的风险摘要。");
      });
      return;
    }
    const id = selected;
    void request("tickets/" + encodeURIComponent(id), "GET", data => {
      validateTicket(data);
      if (data.id !== id) throw new Error("工单号不一致");
      rememberTicket(data);
      showTicket(data);
      message("connection-msg");
    }, error => {
      if (error.status === 404) {
        selected = null;
        summary.tickets = summary.tickets.filter(ticket => ticket.id !== id);
        summary.batteries.forEach(pack => { if (pack.ticket_id === id) pack.ticket_id = null; });
        showSummary();
        updateView();
        message("connection-msg", "这张工单已无法查看，请刷新工单列表。");
      } else message("connection-msg", navigator.onLine ? "工单同步失败，当前显示上次收到的办理进度。" :
        "网络已断开，当前显示上次收到的办理进度。");
    });
  }

  function submit(eventId, battery) {
    if (writing) return;
    busy(true);
    message("connection-msg", "正在提交核查申请…");
    void request("events/" + encodeURIComponent(eventId) + "/request", "POST", data => {
      validateTicket(data);
      if (data.event_id !== eventId || data.battery_id !== battery) throw new Error("回执与申请不一致");
      openTicket(data);
    }, error => {
      if (error.status === 404 || error.status === 409) {
        uncertain.delete(eventId);
        summary.batteries.forEach(pack => { if (pack.event_id === eventId) pack.event_id = null; });
        message("connection-msg", "该提醒已结束或不可用，请刷新查看当前状态。");
      } else {
        uncertain.set(eventId, battery);
        message("connection-msg", "核查申请未收到回执，当前显示上次成功同步的风险摘要。");
      }
      showSummary();
    });
  }

  el("owner-form").addEventListener("submit", event => {
    event.preventDefault();
    if (active) return;
    const key = el("owner-key").value.trim();
    if (!/^[!-~]+$/.test(key)) { message("login-msg", "请输入完整的车主访问凭据。"); return; }
    token = key;
    el("owner-key").value = "";
    el("sign-in").disabled = true;
    el("sign-in").textContent = "正在登录…";
    message("login-msg");
    void request("overview", "GET", acceptSummary, error => {
      signOut(error.status === 503 ? "车主服务尚未启用，请联系演示负责人。" : "无法登录车主服务，请检查连接后重试。");
      el("owner-key").focus();
    });
  });
  el("sign-out").addEventListener("click", () => { signOut(); el("owner-key").focus(); });
  el("refresh").addEventListener("click", refresh);
  function showSection(next) {
    if (writing || !summary) return;
    stop();
    selected = null;
    section = next;
    if (navigator.onLine) message("connection-msg");
    else message("connection-msg", "网络已断开，当前显示上次成功同步的记录。");
    showSummary();
    updateView();
    window.scrollTo(0, 0);
    el("page-title").focus({ preventScroll: true });
    refresh();
  }
  el("back").addEventListener("click", () => showSection(section));
  el("nav-batteries").addEventListener("click", () => showSection("batteries"));
  el("nav-tickets").addEventListener("click", () => showSection("tickets"));
  el("all-tickets").addEventListener("click", () => showSection("tickets"));
  el("account").addEventListener("click", event => {
    const target = event.target.closest("button");
    if (!target || writing) return;
    if (target.dataset.requestEvent) submit(target.dataset.requestEvent, target.dataset.battery);
    else if (target.dataset.consultBattery) {
      window.ownerAssistant.open(target.dataset.consultBattery, token);
    }
    else if (target.dataset.ticketId) {
      const ticket = summary.tickets.find(row => row.id === target.dataset.ticketId);
      if (ticket) {
        stop();
        openTicket(ticket);
        refresh();
      }
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clearTimeout(timer);
    else if (summary) refresh();
  });
  window.addEventListener("offline", () => {
    if (summary) message("connection-msg", "网络已断开，当前显示上次成功同步的记录。");
  });
  window.addEventListener("online", () => { if (summary) refresh(); });
  window.addEventListener("pagehide", () => signOut());
})();
