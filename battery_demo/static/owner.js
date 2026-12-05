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
  const accountMode = Boolean(document.documentElement.dataset.accountArea);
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

  let currentVehicle = null;
  let feedbackDraft = null;
  function openFeedback(pack) {
    if (!pack) return;
    const form=el("feedback-form");
    if(feedbackDraft?.battery!==pack.battery_id){
      form.reset();feedbackDraft={battery:pack.battery_id,key:crypto.randomUUID()};
      el("feedback-result").textContent="";
    }
    el("feedback-vehicle").textContent="当前车辆 · "+pack.battery_id;
    el("feedback-dialog").showModal();
  }
  for(const [id,key,items] of [
    ["feedback-types","category",["电池异常","充电异常","数据不上报","对提醒有疑问","售后与网点","其他建议"]],
    ["feedback-urgency","urgency",["一般咨询","希望尽快回复","涉及安全，请尽快处理"]]]){
    items.forEach((item,index)=>{const label=node("label",null,"chip"), radio=node("input");radio.type="radio";radio.name=key;radio.value=item;radio.defaultChecked=index===0;label.append(radio,document.createTextNode(item));el(id).append(label);});
  }
  el("feedback-cancel").onclick=()=>el("feedback-dialog").close();
  el("feedback-fab").onclick=()=>openFeedback(summary?.batteries.find(p=>p.battery_id===currentVehicle));
  el("feedback-form").onsubmit=event=>{
    event.preventDefault();if(writing||!feedbackDraft)return;
    const form=event.currentTarget,data=Object.fromEntries(new FormData(form));
    data.description=data.description.trim();
    if(data.description.length<5){el("feedback-result").textContent="请至少填写 5 个字。";return;}
    const signature=JSON.stringify(data);
    if(feedbackDraft.signature && feedbackDraft.signature!==signature)feedbackDraft.key=crypto.randomUUID();
    feedbackDraft.signature=signature;data.request_id=feedbackDraft.key;
    const b=form.querySelector(".sub");b.disabled=true;window.ui?.busy?.(b,true);busy(true);
    void request("batteries/"+encodeURIComponent(feedbackDraft.battery)+"/feedback","POST",v=>{
      b.disabled=false;window.ui?.busy?.(b,false);el("feedback-dialog").close();feedbackDraft=null;form.reset();
      window.ui?.showToast?.("反馈已提交 · "+v.id,"success");setTimeout(refresh,250);
    },()=>{b.disabled=false;window.ui?.busy?.(b,false);el("feedback-result").textContent="未收到回执，请保留内容并重试。";},data);
  };

  function packCard(pack) {
    const card=node("article",null,"reference-view"), t=pack.telemetry||{};
    const [label,level]=risk(pack);
    const palette={red:["需要尽快处理","var(--danger)","var(--danger-bg)","查看当前告警并申请售后核查。"],yellow:["有一点异常","var(--warn)","var(--warn-bg)","请关注提示，可申请网点核查。"],normal:["当前未见规则异常","var(--ok)","var(--ok-bg)","继续关注电池状态和最新采样。"],unknown:["暂时无法判断","var(--unknown)","var(--unknown-bg)","当前数据不足，请检查数据同步。"]};
    const [headline,color,bg,advice]=palette[level];
    const hero=node("section",null,"hero"),row=node("div",null,"row"),dot=node("i",null,"dot");
    dot.style.background=color;row.append(dot,node("h1",headline));hero.append(row,node("p","我的电动车（"+pack.battery_id+"） · "+label));
    const tip=node("div",null,"advice");tip.style.background=bg;tip.append(node("div",level==="normal" && pack.charge_outlook?.status==="review_suggested" ? "未来两分钟的充电预测已达到复核阈值，建议关注。" : advice,"t"),node("div",pack.data_status==="valid"?"依据当前回放的已提交窗口":"遥测数据不足，保留已有规则提醒","d"));hero.append(tip);card.append(hero);
    const life=pack.aging?.status==="available" ? pack.aging : null;
    const kpis=node("div",null,"kpis");
    for(const [title,value,caption] of [["容量健康度",life?life.soh.toFixed(1)+"%":"—",life?"模拟容量估算":"容量历史或模型不可用"],["预计剩余寿命",life?life.months.toFixed(1)+" 个月":"—",life?"至容量降至 80%":"暂无有效估算"],["本窗最高温度",t.temperature==null?"—":t.temperature.toFixed(1)+"°C","电量 "+(t.soc==null?"—":Math.round(t.soc)+"%")]]){
      const k=node("div",null,"k");k.append(node("div",title,"l"),node("div",value,"v"),node("div",caption,"s"));kpis.append(k);
    }card.append(kpis);
    const basis=node("details");basis.className="aging-details";
    basis.append(node("summary","查看健康度与剩余寿命预测依据"));
    const facts=node("div",null,"c");
    if(life){
      const band=life.days_band;
      facts.append(node("p","数据来源：长期老化仿真，每 30 天一次标准放电容量测量。额定容量 "+life.rated_ah+" Ah。"),
        node("p","按最近平均每天 "+life.cycles_per_day.toFixed(2)+" 个等效满循环、均温 "+life.temperature_c.toFixed(1)+" °C 继续使用。六次测量的容量趋势约每月下降 "+life.fade_per_month.toFixed(2)+" 个百分点。"),
        node("p","模拟校准的 90% 预测区间：健康度 "+life.soh_band.map(x=>x.toFixed(1)).join("–")+"%；剩余寿命 "+band.map(x=>(x/30.4375).toFixed(1)).join("–")+" 个月。"),
        node("p","寿命终点定义为容量首次降至额定容量的 80%。温度、负载或使用频率改变后，实际剩余时间也会改变。"));
      const table=node("table");table.className="aging-measurements";
      const head=table.createTHead().insertRow();for(const title of ["使用天数","测得容量","容量占比"]){head.append(node("th",title));}
      const body=table.createTBody();
      for(const h of life.history){const row=body.insertRow();for(const value of [h.day+" 天",h.discharge_ah.toFixed(3)+" Ah",(100*h.discharge_ah/life.rated_ah).toFixed(1)+"%"])row.insertCell().textContent=value;}
      facts.append(table);
    }else facts.append(node("p","需要六次连续的模拟容量测量和可用模型。"));
    basis.append(facts);card.append(basis);
    const section=node("section"),veh=node("div",null,"veh");section.append(node("h2","我的车辆"),veh);
    summary.batteries.forEach(item=>{const b=node("button",null,item.battery_id===pack.battery_id?"on":"");b.type="button";b.setAttribute("aria-pressed",String(item.battery_id===pack.battery_id));b.append(node("div","我的电动车","n"),node("div",item.battery_id,"i"),node("div",risk(item)[0],"s"));b.onclick=()=>{currentVehicle=item.battery_id;showSummary();};veh.append(b);});card.append(section);
    const actions=node("div",null,"ticket-actions");
    if(pack.ticket_id)actions.append(action("查看本次工单","ticketId",pack.ticket_id));
    else if(pack.event_id&&!uncertain.has(pack.event_id)){const b=action("申请核查","requestEvent",pack.event_id,true);b.dataset.battery=pack.battery_id;actions.append(b);}
    if(actions.childElementCount)card.append(actions);
    const fb=node("section",null,"fbsec"),inner=node("div",null,"fbcard"),main=node("div",null,"fbmain"),copy=node("div");
    copy.append(node("div","遇到问题？直接反馈给我们","fbt"),node("div","电池异常、充电异常、数据不上报，或对提醒有疑问，都可以向本平台售后反馈。","fbd"));
    main.append(node("span","!","fbicon"),copy);const open=node("button","提交问题反馈","btnp");open.onclick=()=>openFeedback(pack);
    inner.append(main,open);fb.append(inner);card.append(fb);
    if(pack.feedback?.length){const history=node("section",null,"fbsec");history.append(node("h2","我的反馈 · "+pack.feedback.length));
      for(const f of pack.feedback){const item=node("div",null,"fbitem"),head=node("div",null,"fh");head.append(node("strong",f.category,"fbcat"),node("span",f.reply?"已回复":"待受理","fbstat "+(f.reply?"st-closed":"st-pending")));item.append(head,node("div",f.id+" · "+localTime(f.created_at),"fbmeta"),node("p",f.description,"fbdesc"));if(f.reply)item.append(node("p","平台回复："+f.reply,"fbreply"));history.append(item);}card.append(history);}
    const details=node("details");details.append(node("summary","平台是怎么判定的"),node("div","规则检查连续窗口的温升与电芯压差。充电预测使用最近三个有效窗口；数据不足时保留未知状态。","c"));card.append(details);
    if(pack.telemetry){
      const tech=node("details");tech.className="vehicle-tech";
      tech.append(node("summary","查看技术细节（"+pack.battery_id+"）"));
      const info=node("div",null,"c");
      info.append(node("p","最近采样："+(t.time?localTime(t.time):"尚无有效数据")));
      for(const w of pack.charge_outlook.windows) info.append(node("p",w.start_seq+"–"+w.end_seq+" 秒 · "+w.valid_count+" 帧 · 温升 "+(w.slope??"—")+" °C/min · 压差 "+(w.spread??"—")+" mV"));
      tech.append(info);card.append(tech,ownerMobility.blocks(pack,rideAction));
    }return card;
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
    const pack = batteries.find(p=>p.battery_id===currentVehicle) || batteries[0];
    currentVehicle=pack?.battery_id;
    el("pack-list").replaceChildren(...(pack?[packCard(pack)]:[]));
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
    el("feedback-fab").hidden = !summary || !!selected || tickets || !currentVehicle;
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
    ownerMobility.clear();
    currentVehicle=null; feedbackDraft=null; el("feedback-form").reset();el("feedback-form").querySelector(".sub").disabled=false;
    if(el("feedback-dialog").open)el("feedback-dialog").close();
    for (const id of ["pack-list", "ticket-list", "retry-list", "timeline", "detail-id", "detail-stage", "detail-battery"]) {
      el(id).replaceChildren();
    }
    el("summary-time").replaceChildren();
    el("summary-time").removeAttribute("datetime");
    el("owner-form").reset();
    el("sign-in").disabled = false;
    window.ui?.busy?.(el("sign-in"), false);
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
    window.ui?.busy?.(el("refresh"), value);
    el("nav-batteries").disabled = value;
    el("nav-tickets").disabled = value;
    el("account").querySelectorAll("[data-request-event], [data-ticket-id]").forEach(button => {
      button.disabled = value;
    });
  }

  // Cancel an obsolete read before switching views, submitting or changing account.
  async function request(path, method, success, failure, payload) {
    stop();
    const task = new AbortController();
    active = task;
    const timeout = setTimeout(() => task.abort(), 10000);
    try {
      const response = await fetch("/api/owner/" + path, {
        method, headers: {...(accountMode ? {} : { Authorization: "Bearer " + token }),
          ...(payload ? {"Content-Type":"application/json"} : {})},
        body: payload ? JSON.stringify(payload) : undefined, credentials: "same-origin",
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
        if (accountMode) { location.reload(); return; }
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
    if ((!token && !accountMode) || writing || active || document.hidden) return;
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

  function rideAction(pack, action, load) {
    if (writing) return;
    busy(true);
    const last = pack.rides[0];
    void request("batteries/" + encodeURIComponent(pack.battery_id) + "/ride", "POST", trip => {
      pack.rides = [trip, ...pack.rides.filter(r => r.id !== trip.id)].slice(0,5);
      message("connection-msg");
      showSummary();
    }, error => message("connection-msg", error.status === 409 ? "行程状态已变化，请刷新后重试。" : "未收到行程回执，请先刷新确认进度。"),
    {action, load, expected_id: last?.id ?? null, version: last?.version ?? 0});
  }

  function submit(eventId, battery) {
    if (writing) return;
    busy(true);
    message("connection-msg", "正在提交核查申请…");
    void request("events/" + encodeURIComponent(eventId) + "/request", "POST", data => {
      validateTicket(data);
      if (data.event_id !== eventId || data.battery_id !== battery) throw new Error("回执与申请不一致");
      window.ui?.showToast?.("核查申请已提交 · "+data.id,"success");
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
    window.ui?.busy?.(el("sign-in"), true);
    message("login-msg");
    void request("overview", "GET", acceptSummary, error => {
      signOut(error.status === 503 ? "车主服务尚未启用，请联系演示负责人。" : "无法登录车主服务，请检查连接后重试。");
      el("owner-key").focus();
    });
  });
  el("sign-out").addEventListener("click", async () => { if (accountMode) { if ((await fetch("/api/logout/owner", {method:"POST"})).ok) location.reload(); return; } signOut(); el("owner-key").focus(); });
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
  if (accountMode) refresh();
  window.addEventListener("pagehide", () => signOut());
})();
