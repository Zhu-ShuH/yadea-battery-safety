"use strict";

(() => {
  const el = id => document.getElementById(id);
  if (!/^https?:$/.test(location.protocol) || location.pathname.replace(/\/$/, "") !== "/owner") return;
  const stylesLoaded = [...document.querySelectorAll('link[rel="stylesheet"]')].every(link => {
    try {
      return link.sheet?.cssRules.length > 0;
    } catch {
      return false;
    }
  });
  if (!stylesLoaded) el("owner-entry-note").textContent = "部分页面样式未加载。可继续查看车辆，或重新加载以恢复布局。";
  const stages = { pending: "待处理", assigned: "已指派", reviewed: "已核查", closed: "已结案" };
  const fbStates = { pending: "待受理", replied: "已回复", resolved: "已解决" };
  const stageName = value => stages[value] ?? "状态待确认";
  const dates = new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false
  });
  const uncertain = new Map();
  const accountMode = Boolean(document.documentElement.dataset.accountArea);
  const accountChannel = accountMode && typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("battery-owner-session") : null;
  let token = "";
  let summary = null;
  let selected = null;
  let section = "batteries";
  let savedScrollY = 0;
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

  function toast(text, tone = "info") {
    window.ui?.showToast?.(text, tone);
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
    if (pack.severity === "normal" && pack.data_status === "valid") return ["未见安全提醒", "normal"];
    return ["风险待确认", "unknown"];
  }

  let currentVehicle = null;
  let chatLinkPending = location.hash === "#chat";
  let feedbackDraft = null;
  const followupDrafts = new Map();
  const assistant = createOwnerAssistant({
    headers: () => accountMode ? {} : { Authorization: "Bearer " + token },
    onExpired: () => accountMode ? location.reload() : signOut("请重新登录。"),
    onAction(battery, info) {
      const pack = summary?.batteries.find(p => p.battery_id === battery);
      if (!pack || battery !== currentVehicle) return;
      if (info.action === "ticket") {
        const ticket = summary.tickets.find(t => t.id === info.ticket_id && t.battery_id === battery);
        if (ticket) { stop(); openTicket(ticket); refresh(); return; }
      }
      if (info.action === "request" && (info.event_id || pack.event_id)) {
        const eid = info.event_id || pack.event_id;
        const target = [...el("account").querySelectorAll("[data-request-event]")].find(b => b.dataset.requestEvent === eid);
        if (target) { target.scrollIntoView({ block: "center" }); target.focus(); return; }
      }
      const draft = info.draft || {};
      const attachments = Array.isArray(info.attachments) && info.attachments.length ? info.attachments : undefined;
      openFeedback(pack, {
        attachments,
        description: draft.description,
        category: draft.category,
        urgency: draft.urgency,
      });
    },
    onMaterial(battery, fid, attachments, description) {
      const pack = summary?.batteries.find(p => p.battery_id === battery);
      if (!pack || battery !== currentVehicle) return;
      const list = Array.isArray(attachments) ? attachments : (attachments ? [attachments] : []);
      if (fid) feedbackAction(fid, "followup", description, list);
      else openFeedback(pack, { attachments: list, description });
    },
    onNavigateRide(battery) {
      if (battery !== currentVehicle) return;
      if (section !== "mobility") showSection("mobility");
      requestAnimationFrame(() => {
        const mob = el("mobility-list")?.querySelector(".owner-mobility");
        if (mob) mob.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
  });
  function syncFeedbackCharHint() {
    const hint = el("feedback-char-hint");
    if (!hint) return;
    const len = el("feedback-form").elements.description.value.trim().length;
    const hasAttach = Boolean(feedbackDraft?.attachments?.length || feedbackDraft?.attachment);
    if (hasAttach) {
      hint.dataset.state = "ok";
      hint.textContent = `已附确认图片，文字说明可选填（${len} / 1500 字）`;
    } else if (len === 0) {
      delete hint.dataset.state;
      hint.textContent = "至少填写 5 个字，或通过小助理附确认图片（0 / 1500 字）";
    } else if (len < 5) {
      hint.dataset.state = "warn";
      hint.textContent = `还差 ${5 - len} 字（至少 5 字 · ${len} / 1500）`;
    } else {
      hint.dataset.state = "ok";
      hint.textContent = `内容完整（${len} / 1500 字）`;
    }
  }
  el("feedback-form").elements.description.addEventListener("input", syncFeedbackCharHint);

  function openFeedback(pack, options = {}) {
    if (!pack) return;
    const form = el("feedback-form");
    const attachList = Array.isArray(options.attachments) ? options.attachments
      : (options.attachment ? [options.attachment] : null);
    const hasPrefill = Boolean(attachList?.length || options.relatedTicket || options.description || options.category || options.urgency);
    if (feedbackDraft?.battery !== pack.battery_id || hasPrefill) {
      form.reset();
      feedbackDraft = { battery: pack.battery_id, key: crypto.randomUUID(), ...options, attachments: attachList || [] };
      form.elements.description.value = options.description || "";
      if (options.category) {
        const cat = form.querySelector('input[name="category"][value="' + CSS.escape(options.category) + '"]');
        if (cat) cat.checked = true;
      }
      if (options.urgency) {
        const urg = form.querySelector('input[name="urgency"][value="' + CSS.escape(options.urgency) + '"]');
        if (urg) urg.checked = true;
      }
      el("feedback-result").textContent = "";
    }
    const label = pack.nickname ? pack.nickname + "（" + pack.battery_id + "）" : pack.battery_id;
    el("feedback-vehicle").textContent = "当前车辆 · " + label;
    const count = feedbackDraft.attachments?.length || 0;
    message("feedback-material", count ? ("已核对的 " + count + " 张图片将随本次反馈提交。") :
      feedbackDraft.relatedTicket ? "同一现象再次出现 · 引用原工单 " + feedbackDraft.relatedTicket : "");
    syncFeedbackCharHint();
    el("feedback-dialog").showModal();
  }
  for (const [id, key, items] of [
    ["feedback-types", "category", ["电池异常", "充电异常", "数据不上报", "对提醒有疑问", "售后与网点", "其他建议"]],
    ["feedback-urgency", "urgency", ["一般咨询", "希望尽快回复", "涉及安全，请尽快处理"]]]) {
    items.forEach((item, index) => {
      const label = node("label", null, "chip"), radio = node("input");
      radio.type = "radio"; radio.name = key; radio.value = item; radio.defaultChecked = index === 0;
      label.append(radio, document.createTextNode(item));
      el(id).append(label);
    });
  }
  el("feedback-cancel").onclick = () => el("feedback-dialog").close();
  el("feedback-fab").onclick = () => {
    const pack = summary?.batteries.find(p => p.battery_id === currentVehicle);
    if (pack) assistant.open(pack, null, summary.tickets);
  };
  let nicknameBattery = null;
  function openNicknameDialog(pack) {
    if (!pack) return;
    nicknameBattery = pack.battery_id;
    el("nickname-vehicle").textContent = "绑定电池编号 · " + pack.battery_id + (pack.model ? " · " + pack.model : "");
    el("nickname-input").value = pack.nickname || "";
    el("nickname-clear").hidden = !pack.nickname;
    el("nickname-dialog").showModal();
    el("nickname-input").focus();
  }
  function saveNickname(value) {
    if (!nicknameBattery || writing) return;
    const bid = nicknameBattery;
    const pack = summary?.batteries.find(p => p.battery_id === bid);
    const cleaned = value.trim().slice(0, 20);
    el("nickname-save").disabled = true;
    busy(true);
    void request("batteries/" + encodeURIComponent(bid) + "/nickname", "PUT", res => {
      el("nickname-save").disabled = false;
      el("nickname-dialog").close();
      if (pack) pack.nickname = res.nickname || "";
      toast(res.nickname ? "已更新车辆昵称：" + res.nickname : "已恢复默认车辆名称", "success");
      showSummary();
    }, () => {
      el("nickname-save").disabled = false;
      toast("修改昵称未完成，请重试。", "error");
    }, { nickname: cleaned });
  }
  el("nickname-cancel").onclick = () => el("nickname-dialog").close();
  el("nickname-clear").onclick = () => saveNickname("");
  el("nickname-form").onsubmit = event => {
    event.preventDefault();
    saveNickname(el("nickname-input").value);
  };
  el("feedback-form").onsubmit = event => {
    event.preventDefault();
    if (writing || !feedbackDraft) return;
    const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
    data.description = data.description.trim();
    if (feedbackDraft.attachments?.length) data.attachments = feedbackDraft.attachments;
    else if (feedbackDraft.attachment) data.attachments = [feedbackDraft.attachment];
    if (feedbackDraft.relatedTicket) data.related_ticket_id = feedbackDraft.relatedTicket;
    if (!data.attachments?.length && data.description.length < 5) { el("feedback-result").textContent = "请至少填写 5 个字。"; return; }
    const signature = JSON.stringify(data);
    if (feedbackDraft.signature && feedbackDraft.signature !== signature) feedbackDraft.key = crypto.randomUUID();
    feedbackDraft.signature = signature; data.request_id = feedbackDraft.key;
    const b = form.querySelector(".sub"); b.disabled = true; window.ui?.busy?.(b, true); busy(true);
    void request("batteries/" + encodeURIComponent(feedbackDraft.battery) + "/feedback", "POST", v => {
      if (data.attachments?.length) assistant.submitted(feedbackDraft.battery);
      b.disabled = false; window.ui?.busy?.(b, false); el("feedback-dialog").close(); feedbackDraft = null; form.reset();
      toast("反馈已提交 · " + v.id, "success");
      setTimeout(refresh, 250);
    }, () => { b.disabled = false; window.ui?.busy?.(b, false); el("feedback-result").textContent = "未收到回执，请保留内容并重试。"; }, data);
  };

  function feedbackAction(fid, act, body = "", attachments = []) {
    if (writing) return;
    const draftKey = fid + "/" + act;
    const signature = JSON.stringify([act, body, attachments]);
    if (followupDrafts.get(draftKey)?.signature !== signature) {
      followupDrafts.set(draftKey, { signature, body, attachments, key: crypto.randomUUID() });
    }
    const write = { action: act, body, request_id: followupDrafts.get(draftKey).key, attachments };
    busy(true);
    void request("feedback/" + encodeURIComponent(fid) + "/action", "POST", () => {
      followupDrafts.delete(draftKey);
      if (attachments.length) assistant.submitted(currentVehicle);
      toast(act === "resolve" ? "已确认问题解决" : act === "followup" ? "已发送补充说明" : "已标为已读", "success");
      setTimeout(refresh, 200);
    }, error => {
      toast(error.detail || "未收到办理回执，请重试原操作。", "error");
      if (summary && act === "followup") showSummary();
    }, write);
  }

  function packCard(pack) {
    const card = node("article", null, "reference-view"), t = pack.telemetry || {};
    const [label, level] = risk(pack);
    const palette = {
      red: ["需要尽快处理", "var(--danger)", "var(--danger-bg)",
        "请立即停止充电、远离电池并切勿自行拆解；如见烟雾、异味或鼓包，请拨打当地应急救援并联系授权网点。"],
      yellow: ["有一点异常", "var(--warn)", "var(--warn-bg)",
        "检测到充电指标偏离，建议结束本次充电并申请授权网点核查。"],
      normal: ["电池状态正常", "var(--ok)", "var(--ok-bg)",
        "当前运行平稳，继续保持良好充电习惯即可。"],
      unknown: ["暂时无法判断", "var(--unknown)", "var(--unknown-bg)",
        "当前采样不足，无法推定安全；请检查采集连接并持续关注。"]
    };
    const [headline, color, bg, advice] = palette[level];
    const hero = node("section", null, "hero"), row = node("div", null, "row"), dot = node("i", null, "dot");
    dot.style.background = color;
    row.append(dot, node("h1", headline));
    const modelTag = [pack.battery_id, pack.model, pack.batch ? "批次 " + pack.batch : ""].filter(Boolean).join(" · ");
    const vehicleLine = node("p", null, "vehicle-subline");
    const displayName = pack.nickname || "我的电动车";
    vehicleLine.append(document.createTextNode(displayName + "（" + modelTag + "） · " + label + " "));
    const renameBtn = node("button", pack.nickname ? "改昵称" : "设昵称", "nickname-btn");
    renameBtn.type = "button";
    renameBtn.onclick = () => openNicknameDialog(pack);
    vehicleLine.append(renameBtn);
    hero.append(row, vehicleLine);
    const tip = node("div", null, "advice");
    tip.style.background = bg;
    tip.append(
      node("div", level === "normal" && pack.charge_outlook?.status === "review_suggested"
        ? "未来 2 分钟充电温升或压差趋势偏高，建议留意充电状态并可按需核查。" : advice, "t"),
      node("div", pack.data_status === "valid" ? "依据最近 30 秒采样数据（本地仿真）" : "遥测数据不足，既有高风险提醒保持可见", "d")
    );
    hero.append(tip);

    // 风险态首屏置顶主动作，避免车主紧急情况下翻找核查入口。
    const heroActions = node("div", null, "hero-actions");
    if (pack.ticket_id) {
      heroActions.append(action("查看本次工单进度", "ticketId", pack.ticket_id, level === "red" || level === "yellow"));
    } else if (pack.event_id && !uncertain.has(pack.event_id)) {
      const b = action("立即申请网点核查", "requestEvent", pack.event_id, true);
      b.dataset.battery = pack.battery_id;
      heroActions.append(b);
    }
    if (heroActions.childElementCount) hero.append(heroActions);
    card.append(hero);

    // 电池小助理入口（随车况与未读售后回复展示动态轻提醒）
    let entryTone = "", entryBadge = "", entrySub = "问车况、算续航、拍铭牌或查养护";
    if (level === "red") {
      entryTone = " is-danger";
      entryBadge = "紧急指引";
      entrySub = "已触发高风险预警，点我查看应急步骤与报修";
    } else if (level === "yellow") {
      entryTone = " is-warn";
      entryBadge = "建议核查";
      entrySub = "充电指标有偏离，点我了解原因与应对措施";
    } else if (pack.unread_feedback_count > 0) {
      entryTone = " is-warn";
      entryBadge = pack.unread_feedback_count + " 条售后回复";
      entrySub = "售后已回复你的问题反馈，点我快速查看";
    } else if (pack.charge_outlook?.status === "review_suggested") {
      entryTone = " is-warn";
      entryBadge = "充电关注";
      entrySub = "未来两分钟充电风险提示，点我了解详情";
    }
    const entry = node("section", null, "assistant-entry" + entryTone);
    const entryTitle = node("div");
    const entryHead = node("div", null, "assistant-entry-title");
    entryHead.append(node("strong", "电池小助理"));
    if (entryBadge) entryHead.append(node("span", entryBadge, "assistant-entry-badge"));
    entryTitle.append(entryHead, node("p", entrySub));
    const consult = node("button", level === "red" ? "立即咨询" : "开始聊天", "button button-primary");
    consult.type = "button"; consult.onclick = () => assistant.open(pack, null, summary.tickets);
    entry.append(entryTitle, consult); card.append(entry);

    const life = pack.aging?.status === "available" ? pack.aging : null;
    const kpis = node("div", null, "kpis");
    for (const [title, value, unit, caption] of [
      ["容量健康度", life ? life.soh.toFixed(1) : "—", life ? "%" : "", life ? "模拟容量估算" : "容量历史或模型不可用"],
      ["预计剩余寿命", life ? life.months.toFixed(1) : "—", life ? "个月" : "", life ? "至容量降至 80%" : "暂无有效估算"],
      ["电池温度", t.temperature == null ? "—" : t.temperature.toFixed(1), t.temperature == null ? "" : "°C", "近 30 秒最高 · 电量 " + (t.soc == null ? "—" : Math.round(t.soc) + "%")]
    ]) {
      const k = node("div", null, "k");
      const vNode = node("div", value, "v");
      if (unit) vNode.append(node("small", unit));
      k.append(node("div", title, "l"), vNode, node("div", caption, "s"));
      kpis.append(k);
    }
    card.append(kpis);

    if (pack.charging_tips?.length) {
      const tipSec = node("section", null, "tips-sec");
      tipSec.append(node("h2", "安全充电与养护建议"));
      const list = node("ul", null, "tips-list");
      for (const item of pack.charging_tips) list.append(node("li", item));
      tipSec.append(list);
      card.append(tipSec);
    }

    const switcher = buildVehicleSwitcher(pack);
    if (switcher) card.append(switcher);
    return card;
  }

  function buildVehicleSwitcher(pack) {
    if (!summary?.batteries || summary.batteries.length <= 1) return null;
    const sec = node("section"), veh = node("div", null, "veh");
    sec.append(node("h2", "切换我的车辆"), veh);
    summary.batteries.forEach(item => {
      const b = node("button", null, item.battery_id === pack.battery_id ? "on" : "");
      b.type = "button";
      b.setAttribute("aria-pressed", String(item.battery_id === pack.battery_id));
      b.append(node("div", item.nickname || item.model || "我的电动车", "n"), node("div", item.battery_id, "i"), node("div", risk(item)[0], "s"));
      b.onclick = () => {
        if (currentVehicle !== item.battery_id) assistant.reset();
        currentVehicle = item.battery_id; showSummary();
      };
      veh.append(b);
    });
    return sec;
  }

  function mobilityCard(pack) {
    const card = node("article", null, "reference-view");
    const life = pack.aging?.status === "available" ? pack.aging : null;
    const head = node("section", null, "tab-vehicle-bar");
    const displayName = pack.nickname || "我的电动车";
    head.append(
      node("strong", displayName + " · " + pack.battery_id),
      node("span", pack.model ? pack.model + " · 续航与健康分析" : "续航模拟与电池健康分析", "hint")
    );
    card.append(head);

    if (pack.telemetry) {
      card.append(ownerMobility.blocks(pack, rideAction));
    }

    const basis = node("details"); basis.className = "aging-details";
    basis.append(node("summary", "查看健康度与剩余寿命预测依据"));
    const facts = node("div", null, "c");
    if (life) {
      const band = life.days_band;
      facts.append(
        node("p", "数据来源：长期老化仿真，每 30 天一次标准放电容量测量。额定容量 " + life.rated_ah + " Ah。"),
        node("p", "按最近平均每天 " + life.cycles_per_day.toFixed(2) + " 个等效满循环、均温 " + life.temperature_c.toFixed(1) + " °C 继续使用。六次测量的容量趋势约每月下降 " + life.fade_per_month.toFixed(2) + " 个百分点。"),
        node("p", "模拟校准的 90% 预测区间：健康度 " + life.soh_band.map(x => x.toFixed(1)).join("–") + "%；剩余寿命 " + band.map(x => (x / 30.4375).toFixed(1)).join("–") + " 个月。"),
        node("p", "寿命终点定义为容量首次降至额定容量的 80%。温度、负载或使用频率改变后，实际剩余时间也会改变。")
      );
      const table = node("table"); table.className = "aging-measurements";
      const thead = table.createTHead().insertRow();
      for (const title of ["使用天数", "测得容量", "容量占比"]) thead.append(node("th", title));
      const body = table.createTBody();
      for (const h of life.history) {
        const r = body.insertRow();
        for (const value of [h.day + " 天", h.discharge_ah.toFixed(3) + " Ah", (100 * h.discharge_ah / life.rated_ah).toFixed(1) + "%"]) {
          r.insertCell().textContent = value;
        }
      }
      facts.append(table);
    } else facts.append(node("p", "需要六次连续的模拟容量测量和可用模型。"));
    basis.append(facts); card.append(basis);

    const details = node("details");
    details.append(node("summary", "平台是怎么判定的"), node("div", "规则检查连续窗口的温升与电芯压差；数据不足时保持未知，不会按正常处理。预测仅作辅助提醒，不覆盖既有安全规则。", "c"));
    card.append(details);
    return card;
  }

  function serviceFeedbackCard(pack) {
    const card = node("article", null, "reference-view");
    const fb = node("section", null, "fbsec"), inner = node("div", null, "fbcard"), main = node("div", null, "fbmain"), copy = node("div");
    copy.append(node("div", "遇到问题？直接反馈给我们", "fbt"), node("div", "电池异常、充电异常、数据不上报，或对提醒有疑问，都可以向本平台售后反馈。", "fbd"));
    main.append(node("span", "!", "fbicon"), copy);
    const open = node("button", "提交问题反馈", "btnp"); open.type = "button"; open.onclick = () => openFeedback(pack);
    inner.append(main, open); fb.append(inner); card.append(fb);

    if (pack.feedback?.length) {
      const history = node("section", null, "fbsec");
      const hTitle = node("h2", "本车问题反馈 · " + pack.feedback.length);
      if (pack.unread_feedback_count > 0) {
        hTitle.append(" ", node("span", pack.unread_feedback_count + " 条新回复", "fb-unread-badge"));
      }
      history.append(hTitle);
      for (const f of pack.feedback) {
        const item = node("div", null, "fbitem"), head = node("div", null, "fh");
        const stKey = f.status || (f.reply ? "replied" : "pending");
        const stCls = stKey === "resolved" ? "st-closed" : stKey === "replied" ? "st-ack" : "st-pending";
        head.append(node("strong", f.category, "fbcat"), node("span", fbStates[stKey] || "处理中", "fbstat " + stCls));
        item.append(head, node("div", f.id + " · " + localTime(f.created_at) + (f.owner_unread ? " · 未读回复" : ""), "fbmeta"), node("p", f.description, "fbdesc"));
        const msgs = Array.isArray(f.messages) && f.messages.length ? f.messages : (f.reply ? [{ sender: "staff", body: f.reply, ts: f.updated_at || f.created_at }] : []);
        for (const m of msgs) {
          const bubble = node("p", (m.sender === "staff" ? "平台回复：" : "我的补充：") + m.body, m.sender === "staff" ? "fbreply" : "fbfollow");
          item.append(bubble);
        }
        const fbBar = node("div", null, "fb-actions");
        if (f.ticket_id) {
          fbBar.append(action("查看已转核查工单 " + f.ticket_id, "ticketId", f.ticket_id));
        }
        if (f.related_ticket_id) fbBar.append(action("查看上次工单 " + f.related_ticket_id, "ticketId", f.related_ticket_id));
        if (f.attachments?.length) {
          const material = node("details");
          material.append(node("summary", "已附 " + f.attachments.length + " 份确认记录"));
          for (const attachment of f.attachments) {
            const text = attachment.fields.map(field => field.label + " " + field.value + (field.unit || "")).join("，");
            material.append(node("p", "版本 " + attachment.version + " · " + (text || "图片待人工核查")));
          }
          item.append(material);
        }
        if (!f.ticket_id && stKey !== "resolved") {
          item.append(node("p", stKey === "replied" ? "下一步 · 请查看售后回复，有新情况可继续补充。" : "下一步 · 等待售后调度受理，可继续补充情况。", "hint"));
        }
        if (f.owner_unread) {
          const readBtn = node("button", "标为已读", "button button-secondary");
          readBtn.type = "button"; readBtn.onclick = () => feedbackAction(f.id, "mark_read");
          fbBar.append(readBtn);
        }
        if (stKey !== "resolved") {
          const resolveBtn = node("button", "确认已解决", "button button-secondary");
          resolveBtn.type = "button"; resolveBtn.onclick = () => feedbackAction(f.id, "resolve");
          fbBar.append(resolveBtn);
        }
        if (fbBar.childElementCount) item.append(fbBar);
        if (stKey !== "resolved") {
          const fForm = node("form", null, "fb-followup-form");
          const inp = node("input"); inp.type = "text"; inp.placeholder = "还有疑问？补充追问…"; inp.maxLength = 500; inp.required = true;
          const send = node("button", "发送追问", "button button-secondary"); send.type = "submit";
          const addPhoto = node("button", "补充图片", "button button-secondary");
          addPhoto.type = "button"; addPhoto.onclick = () => assistant.open(pack, f.id, summary.tickets);
          fForm.append(inp, send, addPhoto);
          const pending = followupDrafts.get(f.id + "/followup");
          if (pending) {
            inp.value = pending.body;
            const retry = node("button", "重试上次补充", "button button-secondary");
            retry.type = "button";
            retry.onclick = () => feedbackAction(f.id, "followup", pending.body, pending.attachments);
            fForm.append(retry);
          }
          fForm.onsubmit = (e) => {
            e.preventDefault();
            const val = inp.value.trim();
            if (val.length >= 2) feedbackAction(f.id, "followup", val);
          };
          item.append(fForm);
        }
        history.append(item);
      }
      card.append(history);
    }
    return card;
  }

  function ticketRow(ticket) {
    const button = action("", "ticketId", ticket.id);
    button.className = "ticket-link";
    const title = node("span", null);
    const sub = [ticket.battery_id, ticket.site_label, localTime(ticket.updated_at)].filter(Boolean).join(" · ");
    title.append(node("strong", ticket.id, "ticket-number"), node("span", sub, "hint"));
    button.append(title, node("span", stageName(ticket.status), "stage"));
    return button;
  }

  // 服务宫格：四个入口全部复用已有真实功能，不做空壳按钮。
  function serviceHub(pack) {
    const host = el("service-hub");
    if (!host) return;
    host.hidden = !pack;
    if (!pack) return;
    const items = [
      ["在线客服", "green", "M21 11.5a8.5 8.5 0 0 1-12.4 7.5L4 20.5l1.3-4.2A8.5 8.5 0 1 1 21 11.5Z", () => assistant.open(pack, null, summary.tickets)],
      ["附近网点", "blue", "M12 21s7-6.2 7-11a7 7 0 1 0-14 0c0 4.8 7 11 7 11Zm0-8a3 3 0 1 1 0-6 3 3 0 0 1 0 6Z", () => {
        showSection("mobility");
        requestAnimationFrame(() => {
          const find = el("ride-demo-find");
          if (find && find.getAttribute("aria-expanded") === "false") find.click();
          el("ride-demo-repair")?.scrollIntoView({ behavior: "smooth", block: "start" });
        });
      }],
      ["提交反馈", "orange", "M4 5h16v11H9l-5 4V5Zm4 4h8m-8 3h5", () => openFeedback(pack)],
      ["全部工单", "violet", "M6 3h12a1 1 0 0 1 1 1v17l-3-1.8-4 1.8-4-1.8L5 21V4a1 1 0 0 1 1-1Zm3 5h6m-6 4h5", () => {
        const all = el("all-tickets");
        if (all && !all.hidden) all.click();
        else el("tickets-section")?.scrollIntoView({ behavior: "smooth", block: "start" });
      }]
    ];
    const grid = node("div", null, "service-grid");
    for (const [label, tone, path, run] of items) {
      const tile = node("button", null, "service-tile");
      tile.type = "button";
      tile.dataset.tone = tone;
      const icon = node("i");
      icon.setAttribute("aria-hidden", "true");
      icon.innerHTML = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="' + path + '"/></svg>';
      tile.append(icon, node("span", label));
      tile.onclick = run;
      grid.append(tile);
    }
    host.replaceChildren(grid);
  }

  // 故障预警弹窗：只呈现规则引擎已判定的风险结论，不新增、不降级、不覆盖任何告警。
  const alertSeen = new Set();
  function alertInfo(pack) {
    if (!pack) return null;
    const [label, level] = risk(pack);
    if (level === "red") return { level, title: "高风险预警", sub: label, advice: "请立即停止充电、远离电池并切勿自行拆解；如见烟雾、异味或鼓包，请拨打当地应急救援并联系授权网点。" };
    if (level === "yellow") return { level, title: "风险提醒", sub: label, advice: "检测到充电指标偏离，建议结束本次充电并申请授权网点核查。" };
    if (pack.charge_outlook?.status === "review_suggested") return { level: "outlook", title: "充电关注提醒", sub: label, advice: "未来 2 分钟充电温升或压差趋势偏高，建议留意充电状态并可按需核查。" };
    return null;
  }
  function openAlert(pack, override) {
    const base = alertInfo(pack), dialog = el("alert-dialog");
    if (!base || !dialog) return;
    const info = override ? { ...base, ...override } : base;
    dialog.dataset.level = info.level;
    el("alert-title").textContent = info.title;
    el("alert-sub").textContent = (pack.nickname || "我的电动车") + " · " + pack.battery_id + " · " + info.sub;
    el("alert-advice").textContent = info.advice;
    el("alert-basis").textContent = pack.data_status === "valid" ? "依据最近 30 秒采样数据（本地仿真）" : "遥测数据不足，既有高风险提醒保持可见";
    const actions = el("alert-actions");
    actions.replaceChildren();
    if (pack.ticket_id) actions.append(action("查看本次工单进度", "ticketId", pack.ticket_id, true));
    else if (pack.event_id && !uncertain.has(pack.event_id)) {
      const request = action("立即申请网点核查", "requestEvent", pack.event_id, true);
      request.dataset.battery = pack.battery_id;
      actions.append(request);
    }
    const hasPrimary = actions.childElementCount > 0;
    actions.append(action("咨询电池小助理", "alertChat", pack.battery_id, !hasPrimary), action("我知道了", "alertClose", "1"));
    actions.onclick = event => {
      const target = event.target.closest("button");
      if (!target) return;
      if (target.dataset.alertChat) { dialog.close(); assistant.open(pack, null, summary.tickets); return; }
      if (target.dataset.alertClose || target.dataset.ticketId || target.dataset.requestEvent) dialog.close();
    };
    if (!dialog.open) dialog.showModal();
  }

  function showSummary() {
    const { batteries, tickets } = summary;
    el("packs-title").textContent = "已绑定电池 · " + batteries.length;
    const allTickets = section === "tickets";
    el("tickets-title").textContent = allTickets ? "全部车辆的工单 · " + tickets.length : "本车最近工单";
    const pack = batteries.find(p => p.battery_id === currentVehicle) || batteries[0];
    currentVehicle = pack?.battery_id;
    el("pack-list").replaceChildren(...(pack ? [packCard(pack)] : []));
    el("mobility-list")?.replaceChildren(...(pack ? [mobilityCard(pack)] : []));
    el("feedback-host")?.replaceChildren(...(pack ? [serviceFeedbackCard(pack)] : []));
    serviceHub(pack);
    const warn = alertInfo(pack);
    if (el("owner-alert")) el("owner-alert").hidden = !warn;
    if (el("alert-dot")) el("alert-dot").hidden = !(warn && (warn.level === "red" || warn.level === "yellow"));
    if (warn && !selected && !document.querySelector("dialog[open]")) {
      const key = [pack.battery_id, warn.level, pack.event_id || "", pack.charge_outlook?.status || ""].join("|");
      if (!alertSeen.has(key)) { alertSeen.add(key); openAlert(pack); }
    }
    assistant.sync(pack, tickets);
    const fabDot = el("assistant-fab-dot");
    if (fabDot) {
      fabDot.hidden = !(pack && (pack.severity === "red" || pack.severity === "yellow" || pack.unread_feedback_count > 0 || pack.charge_outlook?.status === "review_suggested"));
    }
    const navTicketsDot = el("nav-tickets-dot");
    if (navTicketsDot) {
      navTicketsDot.hidden = !batteries.some(b => (b.unread_feedback_count || 0) > 0);
    }
    const vehicleTickets = tickets.filter(t => t.battery_id === currentVehicle);
    const visibleTickets = allTickets ? tickets : vehicleTickets.slice(0, 2);
    el("all-tickets").hidden = allTickets || tickets.length <= visibleTickets.length;
    el("ticket-list").replaceChildren(...visibleTickets.map(ticketRow));
    if (!batteries.length) el("pack-list").append(node("p", "当前账号暂未同步到绑定电池。", "empty"));
    if (!visibleTickets.length) el("ticket-list").append(node("p", "暂无工单。申请核查后可在这里查看进度。", "empty"));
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
    el("detail-battery").textContent = "绑定电池 " + ticket.battery_id + (ticket.source === "feedback" ? " · 来自问题反馈" : "");
    const pub = el("detail-public");
    pub.replaceChildren();
    const pairs = [];
    const next = { pending: "售后调度待指派，可在原反馈中补充情况。", assigned: "承办网点正在核查。", reviewed: "请查看公开说明，等待结案。", closed: "本单已结案，您可在此报告同一现象再次出现。" };
    pairs.push(["下一步", ticket.review_required ? "告警已升级，正在等待新告警窗口的复核。" : next[ticket.status] || "等待办理进度同步。"]);
    if (ticket.site_label) pairs.push(["承接服务站", ticket.site_label]);
    if (ticket.public_outcome) pairs.push(["核查结论", ticket.public_outcome]);
    if (ticket.public_summary) pairs.push(["网点对外说明", ticket.public_summary]);
    if (pairs.length) {
      const dl = node("dl", null, "public-summary-list");
      for (const [k, v] of pairs) {
        const div = node("div", null);
        div.append(node("dt", k), node("dd", v));
        dl.append(div);
      }
      pub.append(dl);
    }
    if (ticket.status === "closed") {
      const again = node("button", "同一现象再次出现", "button button-secondary");
      again.type = "button";
      again.onclick = () => openFeedback(summary.batteries.find(p => p.battery_id === ticket.battery_id), { relatedTicket: ticket.id });
      pub.append(again);
    }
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
    const isBatteries = section === "batteries";
    const isMobility = section === "mobility";
    const isTickets = section === "tickets";
    el("access").hidden = accountMode || !!summary;
    el("account").hidden = !summary;
    el("sign-out").hidden = !summary;
    el("owner-password").hidden = !accountMode || !summary;
    if (el("owner-alert")) el("owner-alert").hidden = !summary || !alertInfo(summary.batteries.find(p => p.battery_id === currentVehicle) || summary.batteries[0]);
    el("owner-nav").hidden = !summary;
    el("detail").hidden = !selected;
    el("overview").hidden = !!selected;
    el("sync-line").hidden = isTickets;
    el("packs-section").hidden = !isBatteries;
    if (el("mobility-section")) el("mobility-section").hidden = !isMobility;
    el("tickets-section").hidden = isMobility;
    if (el("feedback-section")) el("feedback-section").hidden = !isTickets;
    el("feedback-fab").hidden = !summary || !!selected || isBatteries || !currentVehicle;
    el("back").textContent = isTickets ? "返回服务与工单" : isMobility ? "返回出行与健康" : "返回我的车况";
    el("page-title").textContent = selected ? "工单详情" : isTickets ? "服务与工单" : isMobility ? "出行与健康" : "我的车况";
    el("nav-batteries").setAttribute("aria-current", !selected && isBatteries ? "page" : "false");
    el("nav-mobility")?.setAttribute("aria-current", !selected && isMobility ? "page" : "false");
    el("nav-tickets").setAttribute("aria-current", selected || isTickets ? "page" : "false");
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
    assistant.reset(true); followupDrafts.clear();
    ownerMobility.clear();
    currentVehicle = null; feedbackDraft = null;
    el("feedback-form").reset(); el("feedback-form").querySelector(".sub").disabled = false;
    if (el("feedback-dialog").open) el("feedback-dialog").close();
    if (el("nickname-dialog")?.open) el("nickname-dialog").close();
    for (const id of ["pack-list", "mobility-list", "feedback-host", "ticket-list", "retry-list", "timeline", "detail-id", "detail-stage", "detail-battery", "detail-public"]) {
      el(id)?.replaceChildren();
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
    if (el("nav-mobility")) el("nav-mobility").disabled = value;
    el("nav-tickets").disabled = value;
    el("account").querySelectorAll("[data-request-event], [data-ticket-id]").forEach(button => {
      button.disabled = value;
    });
  }

  async function request(path, method, success, failure, payload) {
    stop();
    const task = new AbortController();
    active = task;
    const timeout = setTimeout(() => task.abort(), 10000);
    try {
      const response = await fetch("/api/owner/" + path, {
        method, headers: {
          ...(accountMode ? {} : { Authorization: "Bearer " + token }),
          ...(payload ? { "Content-Type": "application/json" } : {})
        },
        body: payload ? JSON.stringify(payload) : undefined, credentials: "same-origin",
        mode: "same-origin", redirect: "error", cache: "no-store", signal: task.signal
      });
      if (!response.ok) {
        const error = new Error("请求未完成");
        error.status = response.status;
        try { const value = await response.json(); if (typeof value.detail === "string") error.detail = value.detail; } catch {}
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
        typeof ticket.battery_id !== "string" ||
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
    openChatLink();
  }

  function openChatLink() {
    if (!chatLinkPending) return;
    const pack = summary?.batteries.find(item => item.battery_id === currentVehicle);
    if (!pack) return;
    chatLinkPending = false;
    if (!el("assistant-dialog").open) assistant.open(pack, null, summary.tickets);
  }
  window.addEventListener("hashchange", () => {
    chatLinkPending = location.hash === "#chat";
    openChatLink();
  });

  function rememberTicket(ticket) {
    const index = summary.tickets.findIndex(item => item.id === ticket.id);
    if (index < 0) summary.tickets.unshift(ticket);
    else summary.tickets[index] = ticket;
    const pack = summary.batteries.find(item => item.battery_id === ticket.battery_id && item.event_id === ticket.event_id);
    if (pack) pack.ticket_id = ticket.id;
    if (ticket.event_id) uncertain.delete(ticket.event_id);
  }

  function openTicket(ticket) {
    savedScrollY = window.scrollY;
    selected = ticket.id;
    rememberTicket(ticket);
    showTicket(ticket);
    updateView();
    window.scrollTo(0, 0);
    message("connection-msg");
    el("page-title").focus({ preventScroll: true });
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

  function rideAction(pack, actionName, load) {
    if (writing) return;
    busy(true);
    const last = pack.rides[0];
    void request("batteries/" + encodeURIComponent(pack.battery_id) + "/ride", "POST", trip => {
      pack.rides = [trip, ...pack.rides.filter(r => r.id !== trip.id)].slice(0, 5);
      message("connection-msg");
      showSummary();
    }, error => message("connection-msg", error.status === 409 ? "行程状态已变化，请刷新后重试。" : "未收到行程回执，请先刷新确认进度。"),
      { action: actionName, load, expected_id: last?.id ?? null, version: last?.version ?? 0 });
  }

  function submit(eventId, battery) {
    if (writing) return;
    busy(true);
    message("connection-msg", "正在提交核查申请…");
    void request("events/" + encodeURIComponent(eventId) + "/request", "POST", data => {
      validateTicket(data);
      if (data.event_id !== eventId || data.battery_id !== battery) throw new Error("回执与申请不一致");
      toast("核查申请已受理 · " + data.id, "success");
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
  el("sign-out").addEventListener("click", async () => {
    if (accountMode) {
      if ((await fetch("/api/logout/owner", { method: "POST" })).ok) {
        accountChannel?.postMessage("logout");
        assistant.reset(true); location.reload();
      }
      return;
    }
    signOut(); el("owner-key").focus();
  });
  if (accountMode) window.ui?.bindPasswordDialog?.(el("owner-password"), "owner");
  el("refresh").addEventListener("click", refresh);
  el("owner-alert")?.addEventListener("click", () => {
    const pack = summary?.batteries.find(item => item.battery_id === currentVehicle) || summary?.batteries[0];
    openAlert(pack);
  });
  // 下一段工况选到「上坡高负载」且电池已有风险结论时，弹出危险提示（不新增判定，只提示既有结论）。
  window.addEventListener("owner-ride-load", event => {
    const pack = summary?.batteries.find(item => item.battery_id === event.detail.battery);
    const warn = alertInfo(pack);
    if (!pack || !warn || event.detail.load !== "climb") return;
    openAlert(pack, {
      level: warn.level,
      title: "高负载骑行风险提示",
      sub: "下一段：上坡高负载",
      advice: warn.level === "red"
        ? "当前电池处于高风险预警，请勿继续骑行或充电；上坡高负载会显著加剧温升，建议立即停止并联系授权网点。"
        : "当前电池存在风险提示，上坡高负载会加快温升与压差变化，建议结束本次行程并申请网点核查。"
    });
  });
  function showSection(next, restoreScroll = false) {
    if (writing || !summary) return;
    stop();
    selected = null;
    section = next;
    if (navigator.onLine) message("connection-msg");
    else message("connection-msg", "网络已断开，当前显示上次成功同步的记录。");
    showSummary();
    updateView();
    window.scrollTo(0, restoreScroll ? savedScrollY : 0);
    el("page-title").focus({ preventScroll: true });
    refresh();
  }
  el("back").addEventListener("click", () => showSection(section, true));
  el("nav-batteries").addEventListener("click", () => showSection("batteries"));
  el("nav-mobility")?.addEventListener("click", () => showSection("mobility"));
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
  el("owner-entry").hidden = stylesLoaded;
  document.querySelector(".owner-app").hidden = false;
  if (accountMode) {
    el("access").hidden = true;
    refresh();
  }
  if (accountChannel) accountChannel.onmessage = event => {
    if (event.data === "logout") { assistant.reset(true); location.reload(); }
  };
  window.addEventListener("pagehide", () => { if (!accountMode) signOut(); });
  window.addEventListener("pageshow", event => { if (accountMode && event.persisted) location.reload(); });
})();
