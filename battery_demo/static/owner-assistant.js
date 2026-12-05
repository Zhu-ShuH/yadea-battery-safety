"use strict";

function createOwnerAssistant({ headers, onExpired, onAction, onMaterial, onNavigateRide }) {
  const el = name => document.getElementById("assistant-" + name);
  const dialog = el("dialog");
  const lightbox = el("lightbox");
  const demoGuide = document.documentElement.dataset.demoGuide === "1";
  const messages = { queued: "图片已接收，正在排队识别…", processing: "正在识别图片…" };
  const dangerWords = /冒烟|[冒吐喷飘出].{0,3}[白黑浓青灰]烟|烟雾|起火|明火|着火|自燃|火花|鼓包|膨胀变形|焦糊|烧焦|焦味|糊味|异味|烫手|漏液|爆炸|剧烈异响|明显异常发热/;
  const urgentNotice = "请先远离车辆，切勿接触或自行处理电池。存在即时危险时请联系当地应急救援，并通知授权专业人员。无需靠近车辆补拍。";
  const defaultEmergencySteps = [
    { step: "1", title: "立即远离并停止使用", detail: "立刻停止充电或骑行，远离车辆，切勿用手触碰、移动或自行拆解电池。" },
    { step: "2", title: "保障现场与人员安全", detail: "疏散周边人员和易燃物品；如出现明火、浓烟或剧烈异响，请立即拨打 119 当地应急救援。" },
    { step: "3", title: "切勿靠近补拍", detail: "安全优先，无需靠近车辆拍照或收集数据，脱离危险后再联系授权网点处理。" },
  ];

  const turns = [];
  const stagedFiles = [];       // Files selected/pasted, waiting to send with optional text
  const attachedPhotos = [];    // Uploaded photos associated with current conversation [{id, name, previewUrl, confirmedVersion, result}]
  const objectUrls = new Set(); // Track created blob URLs for clean revocation
  let battery = null, currentPack = null, currentTickets = [], followup = null;
  let asking = null, uploadingCount = 0, sampleTask = null, historyTask = null;
  let lastInfo = null, visionConfigured = null;
  let recognition = null, listening = false;
  let pendingClear = null;

  function commitPendingClear() {
    if (!pendingClear) return;
    const item = pendingClear;
    pendingClear = null;
    window.clearTimeout(item.timer);
    void api("batteries/" + encodeURIComponent(item.targetBattery) + "/chat-history", { method: "DELETE" }).catch(() => {});
  }

  if (el("more")) el("more").hidden = !demoGuide;

  function element(tag, value, cls) {
    const item = document.createElement(tag);
    if (value != null) item.textContent = value;
    if (cls) item.className = cls;
    return item;
  }
  function button(label, fn, primary = false) {
    const item = element("button", label, primary ? "button button-primary" : "button button-secondary");
    item.type = "button";
    item.onclick = fn;
    return item;
  }
  function makeObjectUrl(blob) {
    const url = URL.createObjectURL(blob);
    objectUrls.add(url);
    return url;
  }
  function revokeAllUrls() {
    for (const url of objectUrls) URL.revokeObjectURL(url);
    objectUrls.clear();
  }
  function packPath() { return "batteries/" + encodeURIComponent(battery); }
  function scrollToLatest() {
    const scroll = el("scroll");
    if (dialog.open) scroll.scrollTop = scroll.scrollHeight;
  }
  function vehicleTitle(pack) {
    if (!pack) return "";
    return pack.nickname ? pack.nickname + "（" + pack.battery_id + "）" : "车辆 " + pack.battery_id;
  }

  function reset(logout = false) {
    commitPendingClear();
    if (dialog.open) dialog.close();
    if (lightbox?.open) lightbox.close();
    stopListening();
    asking?.controller.abort();
    sampleTask?.abort();
    historyTask?.abort();
    asking = sampleTask = historyTask = lastInfo = null;
    uploadingCount = 0;
    turns.length = 0;
    stagedFiles.length = 0;
    attachedPhotos.length = 0;
    revokeAllUrls();
    el("answer").replaceChildren();
    el("top").replaceChildren();
    el("top").hidden = true;
    el("staged").replaceChildren();
    el("staged").hidden = true;
    el("welcome").hidden = false;
    if (el("more")) el("more").open = false;
    el("file").value = "";
    el("input").value = "";
    battery = currentPack = followup = null;
    currentTickets = [];
    visionConfigured = null;
    updateComposer();
    if (logout) {
      try {
        Object.keys(sessionStorage).filter(k => k.startsWith("battery.pending-image.")).forEach(k => sessionStorage.removeItem(k));
      } catch {}
    }
  }

  async function api(path, opts, task, blob = false) {
    const response = await fetch("/api/owner/" + path, {
      ...opts,
      headers: { ...headers(), ...opts.headers },
      signal: task?.signal,
      credentials: "same-origin",
      cache: "no-store",
      mode: "same-origin",
      redirect: "error",
    });
    if (!response.ok) {
      if (response.status === 401 && !task?.signal?.aborted) onExpired();
      let detail;
      try { detail = (await response.json()).detail; } catch {}
      const error = new Error(typeof detail === "string" ? detail : "请求未完成（" + response.status + "）。");
      error.status = response.status;
      throw error;
    }
    return blob ? response.blob() : response.json();
  }
  function json(value) {
    return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) };
  }

  function updateComposer() {
    const value = el("input").value.trim();
    const sendBtn = el("send");
    if (asking) {
      sendBtn.disabled = false;
      sendBtn.textContent = "停止";
      sendBtn.classList.add("is-stop");
      sendBtn.setAttribute("aria-label", "停止生成");
      return;
    }
    sendBtn.classList.remove("is-stop");
    sendBtn.removeAttribute("aria-label");
    sendBtn.textContent = "发送";
    const hasContent = Boolean(value || stagedFiles.length);
    sendBtn.disabled = !hasContent || (uploadingCount > 0 && !dangerWords.test(value) && !stagedFiles.length);
  }

  function renderStagedBar() {
    const bar = el("staged");
    bar.replaceChildren();
    for (let i = 0; i < stagedFiles.length; i++) {
      const item = stagedFiles[i];
      const pill = element("div", null, "assistant-staged-item is-pending");
      const thumb = element("img");
      thumb.src = item.previewUrl;
      thumb.alt = item.file.name;
      const text = element("span", "待发送 · " + item.file.name);
      const rm = element("button", "×", "assistant-staged-remove");
      rm.type = "button";
      rm.setAttribute("aria-label", "移除待发送图片");
      rm.onclick = () => {
        stagedFiles.splice(i, 1);
        renderStagedBar();
        updateComposer();
      };
      pill.append(thumb, text, rm);
      bar.append(pill);
    }
    for (let i = 0; i < attachedPhotos.length; i++) {
      const item = attachedPhotos[i];
      const pill = element("div", null, "assistant-staged-item");
      if (item.previewUrl) {
        const thumb = element("img");
        thumb.src = item.previewUrl;
        thumb.alt = item.name;
        pill.append(thumb);
      }
      const tag = item.confirmedVersion ? "已核对 · " : "关联图 · ";
      pill.append(element("span", tag + item.name));
      const rm = element("button", "×", "assistant-staged-remove");
      rm.type = "button";
      rm.setAttribute("aria-label", "解除图片关联");
      rm.title = "解除此图关联，后续提问不再引用它";
      rm.onclick = () => {
        attachedPhotos.splice(i, 1);
        renderStagedBar();
      };
      pill.append(rm);
      bar.append(pill);
    }
    bar.hidden = !bar.childElementCount;
  }

  function quickPromptsFor(pack, tickets) {
    if (!pack) return ["今天电池状态正常吗？", "平时怎么充电更安全？", "电池还能用多久？"];
    if (pack.severity === "red") {
      return ["现在该怎么安全处理？", "为什么触发了高风险提醒？", "我的工单到哪一步了？", "附近哪家网点可以检修？"];
    }
    if (pack.severity === "yellow") {
      return ["为什么有风险提醒？", "现在还能继续充电吗？", "我的电池还能用多久？", "附近有哪些授权网点？"];
    }
    const list = ["今天电池状态正常吗？"];
    if (pack.charge_outlook?.status === "review_suggested") list.push("未来两分钟充电提示是什么意思？");
    else list.push("电池还能用多久？");
    list.push("去 15 公里外能跑个来回吗？");
    if (pack.unread_feedback_count > 0) list.push("售后回复我什么了？");
    else if (tickets?.length) list.push("我的工单到哪一步了？");
    else list.push("平时怎么充电更安全护电池？");
    return list.slice(0, 4);
  }

  function renderQuickPrompts() {
    const box = el("quick");
    box.replaceChildren();
    for (const text of quickPromptsFor(currentPack, currentTickets)) {
      const chip = element("button", text, "assistant-chip");
      chip.type = "button";
      chip.onclick = () => ask(text);
      box.append(chip);
    }
  }

  function bubble(role, text = "") {
    const box = element("div", null, "assistant-message");
    box.dataset.role = role;
    box.setAttribute("aria-label", role === "user" ? "我" : "电池小助理");
    if (text) box.append(element("p", text));
    el("welcome").hidden = true;
    el("answer").append(box);
    scrollToLatest();
    return box;
  }

  function openLightbox(src, title, fields = [], width = 0, height = 0) {
    if (!lightbox) return;
    el("lightbox-title").textContent = title || "查看原图";
    const body = el("lightbox-body");
    body.replaceChildren();
    const wrap = element("div", null, "assistant-picture");
    const img = element("img");
    img.src = src;
    img.alt = title || "原图";
    wrap.append(img);
    if (width && height) {
      for (const f of fields || []) {
        if (!Array.isArray(f.box)) continue;
        const [x, y, right, bottom] = f.box;
        const region = element("span", null, "ocr-box");
        region.title = (f.label || "") + " " + (f.value ?? "");
        Object.assign(region.style, {
          left: x * 100 / width + "%",
          top: y * 100 / height + "%",
          width: (right - x) * 100 / width + "%",
          height: (bottom - y) * 100 / height + "%",
        });
        wrap.append(region);
      }
    }
    body.append(wrap);
    lightbox.showModal();
  }

  function renderEmergencyCard(steps) {
    const list = Array.isArray(steps) && steps.length ? steps : defaultEmergencySteps;
    const card = element("div", null, "assistant-emergency-card");
    card.append(element("h4", "紧急安全处置步骤"));
    const ol = element("ol", null, "assistant-emergency-steps");
    for (const s of list) {
      const li = element("li");
      const badge = element("span", s.step, "assistant-step-badge");
      const text = element("div");
      text.append(element("strong", s.title), element("span", s.detail));
      li.append(badge, text);
      ol.append(li);
    }
    card.append(ol);
    return card;
  }

  function triggerAction(act, info) {
    if (!battery) return;
    const id = battery;
    if (act.type === "ride") {
      dialog.close();
      onNavigateRide?.(id);
      return;
    }
    if (act.type === "ticket") {
      dialog.close();
      onAction(id, { action: "ticket", ticket_id: act.ticket_id || info?.ticket_id });
      return;
    }
    if (act.type === "request") {
      dialog.close();
      onAction(id, { action: "request", event_id: act.event_id || info?.event_id });
      return;
    }
    // Feedback action: carry prefilled draft and any confirmed photos in this chat.
    const confirmedList = attachedPhotos
      .filter(p => p.confirmedVersion)
      .map(p => ({ id: p.id, version: p.confirmedVersion }));
    const draft = info?.feedback_draft || {};
    dialog.close();
    if (followup && confirmedList.length) {
      onMaterial(id, followup, confirmedList, draft.description || "车主补充情况与确认图片");
      return;
    }
    onAction(id, {
      action: "feedback",
      draft,
      attachments: confirmedList,
    });
  }

  function renderCard(card, info) {
    if (!card || !card.type) return null;
    if (card.type === "ticket") {
      const box = element("div", null, "assistant-card");
      const head = element("div", null, "assistant-card-head");
      head.append(element("span", "工单 " + card.id, "assistant-card-title"),
        element("span", card.status_label || "办理中", "assistant-badge " + (card.status === "closed" ? "ok" : "warn")));
      box.append(head);
      if (Array.isArray(card.stages)) {
        const stepper = element("div", null, "assistant-stepper");
        for (const st of card.stages) {
          stepper.append(element("div", st.label, "assistant-stepper-item" + (st.done ? " done" : "")));
        }
        box.append(stepper);
      }
      const kv = element("div", null, "assistant-kv-list");
      const rows = [["承接网点", card.site_label || "待调度指派"], ["下一步", card.next_step || ""]];
      if (card.public_outcome) rows.push(["核查结论", card.public_outcome]);
      if (card.public_summary) rows.push(["对外说明", card.public_summary]);
      for (const [k, v] of rows) {
        if (!v) continue;
        const row = element("div", null, "assistant-kv-row");
        row.append(element("span", k), element("strong", v));
        kv.append(row);
      }
      box.append(kv);
      return box;
    }
    if (card.type === "sites" && Array.isArray(card.items)) {
      const box = element("div", null, "assistant-card");
      const head = element("div", null, "assistant-card-head");
      head.append(element("span", "授权服务网点（模拟目录）", "assistant-card-title"));
      box.append(head);
      for (const site of card.items) {
        const row = element("div", null, "assistant-site-item");
        const top = element("div", null, "assistant-site-top");
        const tone = site.busy_level === "low" ? "ok" : site.busy_level === "high" ? "danger" : "warn";
        top.append(element("strong", site.label), element("span", site.busy_label || "可受理", "assistant-badge " + tone));
        const meta = element("div", [site.address, "营业 " + site.hours, site.phone].filter(Boolean).join(" · "), "assistant-site-meta");
        row.append(top, meta);
        box.append(row);
      }
      return box;
    }
    if (card.type === "range") {
      const tone = card.verdict === "reachable" ? "ok" : card.verdict === "tight" ? "warn" : "danger";
      const box = element("div", null, "assistant-card" + (tone === "danger" ? " is-danger" : tone === "warn" ? " is-warn" : ""));
      const head = element("div", null, "assistant-card-head");
      head.append(element("span", "目的地续航估算", "assistant-card-title"),
        element("span", card.verdict_label || "参考估算", "assistant-badge " + tone));
      box.append(head);
      const kv = element("div", null, "assistant-kv-list");
      for (const [k, v] of [
        [card.round_trip ? "目标往返距离" : "目标距离", card.target_km + " 公里"],
        ["预计剩余续航", card.low_km + "–" + card.high_km + " 公里"],
      ]) {
        const row = element("div", null, "assistant-kv-row");
        row.append(element("span", k), element("strong", v));
        kv.append(row);
      }
      box.append(kv);
      if (card.basis) box.append(element("small", card.basis));
      return box;
    }
    if (card.type === "compatibility") {
      const isBad = card.status === "mismatch_warning";
      const box = element("div", null, "assistant-card" + (isBad ? " is-danger" : " is-warn"));
      const head = element("div", null, "assistant-card-head");
      head.append(element("span", card.title || "铭牌参数对照", "assistant-card-title"),
        element("span", isBad ? "请勿混用" : "请复核原装", "assistant-badge " + (isBad ? "danger" : "warn")));
      box.append(head);
      const kv = element("div", null, "assistant-kv-list");
      for (const item of card.rows || []) {
        const row = element("div", null, "assistant-kv-row");
        row.append(element("span", item.label), element("strong", item.value));
        kv.append(row);
      }
      box.append(kv);
      if (card.note) box.append(element("small", card.note));
      return box;
    }
    if (card.type === "knowledge") {
      const box = element("div", null, "assistant-card");
      const head = element("div", null, "assistant-card-head");
      head.append(element("span", card.title || "用车安全指引", "assistant-card-title"),
        element("span", "安全知识", "assistant-badge ok"));
      box.append(head);
      if (card.source) box.append(element("small", "参考出处：" + card.source));
      return box;
    }
    return null;
  }

  function renderReplyBody(container, info, question = "") {
    container.replaceChildren();
    container.dataset.status = "sent";
    const reportedDanger = dangerWords.test(question);
    const pinnedRed = !reportedDanger && info.warning?.startsWith("本车已有规则红警") && !el("top").hidden;
    const warning = pinnedRed ? "" : (info.warning || (reportedDanger ? urgentNotice : ""));
    if (warning) {
      container.append(element("p", warning, "assistant-warning"));
      if (info.emergency_steps?.length || reportedDanger) {
        container.append(renderEmergencyCard(info.emergency_steps));
      }
    }
    if (info.answer && info.answer !== warning) {
      container.append(element("p", info.answer));
    }
    for (const card of info.cards || []) {
      const rendered = renderCard(card, info);
      if (rendered) container.append(rendered);
    }
    if (Array.isArray(info.actions) && info.actions.length) {
      const actRow = element("div", null, "assistant-inline-actions");
      for (const act of info.actions) {
        actRow.append(button(act.label, () => triggerAction(act, info), Boolean(act.primary)));
      }
      container.append(actRow);
    }
    if (Array.isArray(info.followups) && info.followups.length) {
      const fRow = element("div", null, "assistant-followups");
      for (const q of info.followups) {
        const chip = element("button", q, "assistant-chip");
        chip.type = "button";
        chip.onclick = () => ask(q);
        fRow.append(chip);
      }
      container.append(fRow);
    }
    const sourceText = friendlySource(info);
    if (info.basis || sourceText || info.as_of) {
      const det = element("details", null, "assistant-basis");
      det.append(element("summary", sourceText + (info.basis ? " · 查看依据" : "")));
      if (info.basis) det.append(element("p", info.basis));
      const metaLine = [info.source, info.as_of && ("数据时间 " + new Date(info.as_of).toLocaleString("zh-CN"))].filter(Boolean).join(" · ");
      if (metaLine) det.append(element("p", metaLine));
      container.append(det);
    }
  }

  function friendlySource(info) {
    const source = info.source || "";
    if (info.reason === "safety") return "安全应急指引";
    if (source.includes("知识") || source.includes("指南") || source.includes("故障码") || source.includes("GB ")) return "安全与养护知识库";
    if (source.includes("参数核对")) return "铭牌参数核对";
    if (source.includes("图片") || source.includes("千问视觉")) return "图片读数 · 待核对";
    if (source.includes("网点目录")) return "授权服务网点目录";
    if (source.includes("售后") || source.includes("工单") || source.includes("反馈")) return "公开售后记录";
    if (info.mode === "qwen" || info.mode === "local_model") return "依据本车记录与安全知识";
    if (source.includes("骑行") || source.includes("能耗")) return "骑行与续航估算";
    if (source.includes("容量")) return "健康度与寿命估算";
    return "本车状态记录";
  }

  function failedTurn(turn, detail) {
    turn.reply.dataset.status = "failed";
    turn.reply.replaceChildren(element("p", detail), button("重试这条消息", () => {
      if (!asking && turn.battery === battery) void sendTurn(turn);
    }));
  }

  async function sendTurnStream(turn, controller) {
    const response = await fetch("/api/owner/" + packPath() + "/assistant/stream", {
      method: "POST",
      headers: { ...headers(), "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(turn.body),
      signal: controller.signal,
      credentials: "same-origin",
      cache: "no-store",
      mode: "same-origin",
      redirect: "error",
    });
    if (!response.ok) {
      if (response.status === 401 && !controller.signal.aborted) onExpired();
      let detail;
      try { detail = (await response.json()).detail; } catch {}
      const error = new Error(typeof detail === "string" ? detail : "请求未完成（" + response.status + "）。");
      error.status = response.status;
      throw error;
    }
    if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
      return await response.json();
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let streamed = "";
    let finalInfo = null;
    let statusNode = null;
    let textNode = null;

    function ensureTextNode() {
      if (!textNode) {
        if (statusNode) { statusNode.remove(); statusNode = null; }
        textNode = element("p", "");
        turn.reply.append(textNode);
      }
      return textNode;
    }

    function handleEvent(eventName, payload) {
      if (eventName === "status") {
        if (!textNode) {
          if (!statusNode) {
            statusNode = element("p", payload.phase || "正在回复…", "assistant-status-line");
            turn.reply.append(statusNode);
          } else {
            statusNode.textContent = payload.phase || "正在回复…";
          }
          scrollToLatest();
        }
      } else if (eventName === "warning" && payload.warning) {
        const reportedDanger = dangerWords.test(turn.body.question);
        const pinnedRed = !reportedDanger && payload.warning.startsWith("本车已有规则红警") && !el("top").hidden;
        if (!pinnedRed && !turn.reply.querySelector(".assistant-warning")) {
          turn.reply.prepend(element("p", payload.warning, "assistant-warning"));
          scrollToLatest();
        }
      } else if (eventName === "delta" && payload.text) {
        streamed += payload.text;
        ensureTextNode().textContent = streamed;
        scrollToLatest();
      } else if (eventName === "done") {
        finalInfo = payload;
      } else if (eventName === "error") {
        const err = new Error(payload.detail || "服务处理中断。");
        err.status = payload.status || 500;
        throw err;
      }
    }

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";
      for (const block of blocks) {
        if (!block.trim()) continue;
        let eventName = "message";
        const dataLines = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (dataLines.length) {
          handleEvent(eventName, JSON.parse(dataLines.join("\n")));
        }
      }
    }
    return finalInfo;
  }

  async function sendTurn(turn) {
    const controller = new AbortController();
    const task = asking = { controller, turn, userStopped: false };
    turn.reply.replaceChildren();
    turn.reply.dataset.status = "pending";
    if (dangerWords.test(turn.body.question)) {
      turn.reply.append(element("p", urgentNotice, "assistant-warning"), renderEmergencyCard(defaultEmergencySteps));
    }
    updateComposer();
    const timeout = setTimeout(() => controller.abort(), 90000);
    try {
      let info = await sendTurnStream(turn, controller);
      if (!info) {
        info = await api(packPath() + "/assistant", json(turn.body), controller);
      }
      if (task !== asking || turn.battery !== battery) return;
      if (info.battery_id !== battery || !info.answer) throw new Error("车辆或答复回执不完整。");
      renderReplyBody(turn.reply, info, turn.body.question);
      turn.completed = [
        { role: "user", content: turn.body.question },
        { role: "assistant", content: info.answer.slice(0, 1600) },
      ];
      lastInfo = info;
    } catch (error) {
      if (task !== asking) return;
      if (task.userStopped) {
        turn.reply.dataset.status = "stopped";
        const existing = turn.reply.textContent.trim();
        if (!existing) turn.reply.replaceChildren(element("p", "已停止生成。"));
        else turn.reply.append(element("small", "已手动停止生成"));
      } else {
        failedTurn(turn, controller.signal.aborted ? "等待答复超时，请重试。" : "暂时没有收到答复。" + error.message);
        if (dangerWords.test(turn.body.question)) {
          turn.reply.prepend(element("p", urgentNotice, "assistant-warning"), renderEmergencyCard(defaultEmergencySteps));
        }
      }
    } finally {
      clearTimeout(timeout);
      if (task === asking) {
        asking = null;
        updateComposer();
        scrollToLatest();
      }
    }
  }

  async function ask(question, { fromSubmit = false } = {}) {
    commitPendingClear();
    question = (question || "").trim();
    const pendingUploads = fromSubmit ? stagedFiles.splice(0, stagedFiles.length) : [];
    renderStagedBar();
    if (!question && !pendingUploads.length) return;
    if (!battery) return;
    if (asking && !dangerWords.test(question)) return;
    if (asking) {
      asking.controller.abort();
      failedTurn(asking.turn, "已优先处理刚发来的紧急消息。");
      asking = null;
    }
    el("input").value = "";
    updateComposer();

    // If user attached files (with or without text), upload them first and show thumbnails in the user bubble.
    if (pendingUploads.length) {
      const userBox = bubble("user", "");
      const thumbGrid = element("div", null, "assistant-thumb-grid");
      for (const item of pendingUploads) {
        const btn = element("button", null, "assistant-thumb-btn");
        btn.type = "button";
        btn.title = "点击放大查看原图";
        const img = element("img");
        img.src = item.previewUrl;
        img.alt = item.file.name;
        btn.append(img);
        btn.onclick = () => openLightbox(item.previewUrl, item.file.name);
        thumbGrid.append(btn);
      }
      userBox.append(thumbGrid);
      if (question) userBox.append(element("p", question));
      scrollToLatest();

      for (const item of pendingUploads) {
        await uploadAndRenderPhotoCard(item.file, item.previewUrl, { saveRecord: !question });
      }
      if (!question) return;
      // Now ask the accompanying question with the newly uploaded photo(s) attached.
      const body = {
        question,
        history: turns.filter(t => t.completed).slice(-4).flatMap(t => t.completed),
        attachment_ids: attachedPhotos.slice(-4).map(p => p.id),
        persist: true,
      };
      const turn = { battery, body, reply: bubble("assistant", "") };
      turns.push(turn);
      void sendTurn(turn);
      return;
    }

    const body = {
      question,
      history: turns.filter(t => t.completed).slice(-4).flatMap(t => t.completed),
      persist: true,
    };
    if (attachedPhotos.length) {
      body.attachment_ids = attachedPhotos.slice(-4).map(p => p.id);
      body.attachment_id = attachedPhotos[attachedPhotos.length - 1].id;
    }
    bubble("user", question);
    const turn = { battery, body, reply: bubble("assistant", "") };
    turns.push(turn);
    void sendTurn(turn);
  }

  /* —— 图片客户端温和预处理 + 融合单卡识别 —— */
  async function preprocessImage(file) {
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    if (ext === "heic" || ext === "heif" || /heic|heif/i.test(file.type || "")) {
      throw new Error("暂不支持苹果 HEIC 原图直传，建议先截图或在相机设置选“兼容性最佳”后再发。");
    }
    const allowed = new Set(["image/jpeg", "image/png", "image/webp"]);
    const byExt = { jpg: "image/jpeg", jpeg: "image/jpeg", jfif: "image/jpeg", png: "image/png", webp: "image/webp" };
    const mime = allowed.has(file.type) ? file.type : byExt[ext];
    if (!mime) {
      throw new Error("仅支持 JPEG、PNG 或 WebP 图片。");
    }
    if (file.size <= 5 * 1024 * 1024) {
      return { file, mime };
    }
    // Gently downscale very large phone camera images (> 5 MiB) to fit reliably under 10 MiB / 24 MP.
    try {
      const bitmap = await createImageBitmap(file);
      const scale = Math.min(1, 2000 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close?.();
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.88));
      if (blob && blob.size <= 10 * 1024 * 1024) {
        const renamed = file.name.replace(/\.[^.]+$/, "") + ".jpg";
        return { file: new File([blob], renamed, { type: "image/jpeg" }), mime: "image/jpeg" };
      }
    } catch {}
    if (file.size > 10 * 1024 * 1024) {
      throw new Error("这张图片超过 10 MiB，建议截图或裁剪后再发送。");
    }
    return { file, mime };
  }

  function positional(field) { return (field.base_key || field.key || "").startsWith("display_reading_"); }
  function fieldUnit(field) { return field.semantic === "gear" ? "挡" : field.unit || ""; }
  function visibleText(result) {
    return Array.isArray(result.text_preview) ? result.text_preview.filter(s => typeof s === "string" && s.trim()).slice(0, 6) : [];
  }
  function formatReadings(result, compact = false) {
    return (result.fields || []).map(f => {
      const atPosition = positional(f);
      const suffix = fieldUnit(f);
      const unit = suffix ? (suffix === "%" ? "%" : " " + suffix) : (atPosition ? "（单位待核对）" : "");
      const label = compact && atPosition ? f.label.replace(/（待核对）$/, "") : f.label;
      const value = f.value == null ? "" : String(f.value).trim();
      if (f.semantic === "gear" && /[挡档]$/.test(value)) return label + " " + value;
      return label + " " + (value === "" ? "待核对" : value + unit);
    });
  }

  function registerAttachedPhoto(id, name, previewUrl, result) {
    const existing = attachedPhotos.find(p => p.id === id);
    if (existing) {
      existing.result = result;
      existing.confirmedVersion = result.confirmed_version || existing.confirmedVersion;
      if (previewUrl) existing.previewUrl = previewUrl;
    } else {
      attachedPhotos.push({ id, name, previewUrl, result, confirmedVersion: result.confirmed_version || null });
      while (attachedPhotos.length > 4) attachedPhotos.shift();
    }
    renderStagedBar();
  }

  async function uploadAndRenderPhotoCard(file, previewUrl, { saveRecord = false } = {}) {
    const targetBattery = battery;
    const cardBubble = bubble("assistant", "");
    const card = element("div", null, "assistant-photo-card");
    const head = element("div", null, "assistant-photo-head");
    const titleEl = element("strong", "图片解析");
    const badgeEl = element("span", "上传中", "assistant-badge neutral");
    head.append(titleEl, badgeEl);
    const statusEl = element("p", "正在上传图片…");
    const readingsEl = element("div", null, "assistant-photo-readings");
    readingsEl.hidden = true;
    const tipEl = element("p", "", "assistant-photo-tip");
    const recoveryEl = element("div", null, "assistant-photo-recovery");
    const inspectEl = element("details", null, "assistant-photo-inspect");
    inspectEl.hidden = true;
    card.append(head, statusEl, readingsEl, tipEl, recoveryEl, inspectEl);
    cardBubble.append(card);
    scrollToLatest();

    uploadingCount++;
    updateComposer();
    const key = crypto.randomUUID();
    const task = new AbortController();
    let confirmation = null;

    function renderInspect(result) {
      inspectEl.replaceChildren();
      const hasFields = Boolean(result.fields?.length);
      inspectEl.append(element("summary", hasFields ? "核对/修改读数，或附入售后反馈" : "查看原图或附入售后反馈"));

      const imageWrap = element("div");
      const pic = element("div", null, "assistant-picture");
      const img = element("img");
      img.src = previewUrl;
      img.alt = file.name;
      img.onclick = () => openLightbox(previewUrl, file.name, result.fields, result.width, result.height);
      img.style.cursor = "zoom-in";
      pic.append(img);
      for (const f of result.fields || []) {
        if (!Array.isArray(f.box) || !result.width || !result.height) continue;
        const [x, y, right, bottom] = f.box;
        const region = element("span", null, "ocr-box");
        region.dataset.key = f.key;
        region.title = f.label + " " + f.value;
        Object.assign(region.style, {
          left: x * 100 / result.width + "%",
          top: y * 100 / result.height + "%",
          width: (right - x) * 100 / result.width + "%",
          height: (bottom - y) * 100 / result.height + "%",
        });
        pic.append(region);
      }
      imageWrap.append(pic);
      inspectEl.append(imageWrap);

      const fieldsBox = element("div", null, "assistant-fields");
      for (const f of result.fields || []) {
        const row = element("label", f.label);
        const inp = element("input");
        inp.value = f.value ?? "";
        inp.maxLength = 100;
        inp.dataset.key = f.key;
        row.append(inp, element("small", fieldUnit(f)));
        inp.onfocus = () => {
          for (const box of pic.querySelectorAll(".ocr-box")) box.classList.toggle("active", box.dataset.key === f.key);
        };
        fieldsBox.append(row);
      }
      if (result.lines?.length) {
        const orig = element("details", null, "assistant-basis");
        orig.append(element("summary", "查看识别原文"), element("p", "识别原文可能有误，请对照原图核对。"));
        for (const line of result.lines) orig.append(element("p", line.text));
        fieldsBox.append(orig);
      }
      inspectEl.append(fieldsBox);

      const actionsBox = element("div", null, "assistant-photo-actions");
      const confirmBtn = button(followup ? "确认并补充到原反馈" : "确认图片，转售后反馈", async () => {
        confirmBtn.disabled = true;
        const values = Object.fromEntries([...fieldsBox.querySelectorAll("input")].map(i => [i.dataset.key, i.value.trim()]));
        const sig = JSON.stringify(values);
        if (confirmation?.sig !== sig) confirmation = { sig, key: crypto.randomUUID() };
        try {
          const confirmed = await api("attachments/" + encodeURIComponent(result.id) + "/confirm",
            json({ request_id: confirmation.key, fields: values }), task);
          confirmBtn.disabled = false;
          registerAttachedPhoto(confirmed.id, file.name, previewUrl, confirmed);
          paintResult(confirmed);
          if (!dialog.open || battery !== targetBattery) return;
          const allConfirmed = attachedPhotos
            .filter(p => p.confirmedVersion)
            .map(p => ({ id: p.id, version: p.confirmedVersion }));
          const desc = formatReadings(confirmed).join("，") || "车主上传现场图片供网点核查";
          dialog.close();
          onMaterial(targetBattery, followup, allConfirmed.length ? allConfirmed : [{ id: confirmed.id, version: confirmed.confirmed_version }], desc);
        } catch (err) {
          confirmBtn.disabled = false;
          statusEl.textContent = err.message + " 可重试确认。";
        }
      }, true);
      actionsBox.append(confirmBtn);
      inspectEl.append(actionsBox);
      inspectEl.hidden = false;
    }

    function paintResult(result, visionPending = false) {
      const vals = formatReadings(result, true);
      const fragments = result.status === "failed" ? [] : visibleText(result);
      recoveryEl.replaceChildren();
      tipEl.textContent = "";

      if (vals.length) {
        const isDash = result.photo_kind === "dashboard" || result.fields.some(f => positional(f) || ["soc", "display_percent", "fault_code"].includes(f.key));
        titleEl.textContent = isDash ? "仪表读数识别" : "铭牌参数识别";
        badgeEl.textContent = result.confirmed_version ? "已核对" : (visionPending ? "补全中…" : "待核对");
        badgeEl.className = "assistant-badge " + (result.confirmed_version ? "ok" : "warn");
        statusEl.textContent = result.confirmed_version
          ? "这张图已核对确认，可以继续针对图上内容追问或转交售后。"
          : "已读出以下信息，请对照原图核对，也可以直接向我追问。";
        readingsEl.textContent = vals.join("\n");
        readingsEl.hidden = false;
      } else if (result.status === "failed") {
        titleEl.textContent = "图片已接收";
        badgeEl.textContent = "人工核查";
        badgeEl.className = "assistant-badge warn";
        statusEl.textContent = "未能自动识字，但原图已保留，可直接附入售后反馈交由网点查看。";
        readingsEl.hidden = true;
        if (result.retryable) {
          let retryKey;
          const retry = button("重新识别", async () => {
            retry.disabled = true;
            retryKey ||= crypto.randomUUID();
            try {
              await api("attachments/" + encodeURIComponent(result.id) + "/retry", json({ request_id: retryKey }), task);
              badgeEl.textContent = "识别中…";
              statusEl.textContent = "正在重新识别…";
              let polled = await api("attachments/" + encodeURIComponent(result.id), {}, task);
              while (["queued", "processing"].includes(polled.status)) {
                await new Promise(r => setTimeout(r, 650));
                polled = await api("attachments/" + encodeURIComponent(result.id), {}, task);
              }
              paintResult(polled);
              renderInspect(polled);
            } catch (e) { retry.disabled = false; statusEl.textContent = e.message; }
          });
          recoveryEl.append(retry);
        }
        recoveryEl.append(button("重新选图", () => el("file").click()));
      } else if (fragments.length) {
        titleEl.textContent = "已识别文字片段";
        badgeEl.textContent = "待核对";
        badgeEl.className = "assistant-badge warn";
        statusEl.textContent = "读到了图上的部分文字或数字，你可以继续问我，或展开附入反馈。";
        readingsEl.textContent = fragments.join(" · ");
        readingsEl.hidden = false;
        tipEl.textContent = "这些片段的含义和单位需要对照原图确认。";
      } else if (result.photo_kind === "appearance") {
        // Appearance / damage photo branch — friendly UX instead of blaming blur!
        titleEl.textContent = "现场 / 外观照片";
        badgeEl.textContent = "已接收";
        badgeEl.className = "assistant-badge ok";
        statusEl.textContent = "已接收这张外观/现场照片。如反映电池鼓包、接口焦黑、外壳破损或指示灯异常，可直接附入售后反馈供网点查看。";
        readingsEl.hidden = true;
        const quickSend = button("直接附入售后反馈", () => {
          inspectEl.open = true;
          inspectEl.querySelector("button.button-primary")?.click();
        }, true);
        recoveryEl.append(quickSend, button("改传铭牌/仪表照", () => el("file").click()));
      } else {
        titleEl.textContent = "图片已接收";
        badgeEl.textContent = "未读出参数";
        badgeEl.className = "assistant-badge neutral";
        statusEl.textContent = "未识别出清晰的铭牌参数或仪表数值。如果这是电池外观或故障现场照，可直接附入售后反馈。";
        readingsEl.hidden = true;
        const hazard = !el("top").hidden || turns.some(t => dangerWords.test(t.body.question));
        tipEl.textContent = hazard
          ? "当前存在安全提醒，请使用已有照片，切勿靠近车辆重拍。"
          : "如需识别铭牌或仪表数字，可在安全停稳后正对文字区域清晰拍摄或裁剪重传。";
        recoveryEl.append(button("重新选图", () => el("file").click()));
      }
      scrollToLatest();
    }

    try {
      const prepared = await preprocessImage(file);
      let result = await api(packPath() + "/attachments?request_id=" + encodeURIComponent(key),
        { method: "POST", headers: { "Content-Type": prepared.mime }, body: prepared.file }, task);
      while (["processing", "queued"].includes(result.status)) {
        badgeEl.textContent = "识别中…";
        statusEl.textContent = messages[result.status] || "正在识别图片…";
        await new Promise(resolve => setTimeout(resolve, 600));
        if (battery !== targetBattery) return;
        result = await api("attachments/" + encodeURIComponent(result.id), {}, task);
      }
      if (battery !== targetBattery) return;
      registerAttachedPhoto(result.id, file.name, previewUrl, result);

      // Silently check whether cloud vision is configured and merge results into THIS SAME card.
      if (visionConfigured === null) {
        try { visionConfigured = Boolean((await api("vision-status", {}, task)).configured); }
        catch { visionConfigured = false; }
      }
      paintResult(result, visionConfigured);
      renderInspect(result);

      if (visionConfigured) {
        try {
          const visionData = await api("attachments/" + encodeURIComponent(result.id) + "/vision", { method: "POST" }, task);
          if (battery !== targetBattery) return;
          if (visionData.attachment) {
            result = visionData.attachment;
          }
          registerAttachedPhoto(result.id, file.name, previewUrl, result);
          paintResult(result, false);
          renderInspect(result);
        } catch {
          // Silently fall back to local OCR result without exposing backend model config errors to the owner.
          if (battery === targetBattery) paintResult(result, false);
        }
      }

      // Persist photo-only uploads so refreshing the page still shows the uploaded photo & summary.
      if (saveRecord && battery === targetBattery) {
        const vals = formatReadings(result, true);
        const fragments = visibleText(result);
        const summaryText = vals.length
          ? "图片读数（待核对）：" + vals.join("；")
          : fragments.length
            ? "识别到文字片段：" + fragments.join(" · ")
            : result.photo_kind === "appearance"
              ? "已接收现场/外观照片，可直接附入售后反馈供网点查看。"
              : "图片已接收，可点击上方缩略图查看原图或附入售后反馈。";
        void api(packPath() + "/chat-history", json({
          entries: [
            { role: "user", content: "上传图片 · " + file.name, meta: { attachment_ids: [result.id], photo_only: true } },
            { role: "assistant", content: summaryText, meta: { source: "本机图片解析 · 待车主核对", photo_id: result.id } },
          ],
        }), task).catch(() => {});
      }

      // If two or more photos are attached (e.g. battery + charger label), offer a one-click compatibility check chip.
      if (attachedPhotos.length >= 2) {
        const compareRow = element("div", null, "assistant-followups");
        const chip = element("button", "帮我对照这两张铭牌电压配不配", "assistant-chip");
        chip.type = "button";
        chip.onclick = () => ask("帮我对照一下刚发的两张铭牌，电压配不配？");
        compareRow.append(chip);
        card.append(compareRow);
        scrollToLatest();
      }
    } catch (error) {
      if (battery !== targetBattery) return;
      badgeEl.textContent = "未完成";
      badgeEl.className = "assistant-badge danger";
      statusEl.textContent = error.message || "图片上传未完成。";
      recoveryEl.replaceChildren(button("重新选图", () => el("file").click()));
    } finally {
      uploadingCount = Math.max(0, uploadingCount - 1);
      updateComposer();
    }
  }

  function stageFiles(fileList) {
    for (const file of Array.from(fileList || [])) {
      if (!file) continue;
      if (stagedFiles.length >= 4) {
        window.ui?.showToast?.("一次最多同时发送 4 张图片。", "info");
        break;
      }
      const ext = (file.name.split(".").pop() || "").toLowerCase();
      if (ext === "heic" || ext === "heif" || /heic|heif/i.test(file.type || "")) {
        window.ui?.showToast?.("暂不支持苹果 HEIC 原图，建议先截图再上传。", "error");
        continue;
      }
      stagedFiles.push({ file, previewUrl: makeObjectUrl(file) });
    }
    renderStagedBar();
    updateComposer();
    el("input").focus({ preventScroll: true });
  }

  function hydrateHistoryThumbs(container, aids, task, targetBattery) {
    if (!Array.isArray(aids) || !aids.length) return;
    const grid = element("div", null, "assistant-thumb-grid");
    container.prepend(grid);
    for (const aid of aids.slice(0, 4)) {
      const btn = element("button", null, "assistant-thumb-btn");
      btn.type = "button";
      btn.title = "点击放大查看原图";
      const img = element("img");
      img.alt = "历史上传图片";
      btn.append(img);
      grid.append(btn);
      void api("attachments/" + encodeURIComponent(aid) + "/image", {}, task, true)
        .then(blob => {
          if (task.signal.aborted || battery !== targetBattery) return;
          const url = makeObjectUrl(blob);
          img.src = url;
          btn.onclick = () => openLightbox(url, "历史上传原图");
          scrollToLatest();
        })
        .catch(() => {
          btn.remove();
          if (!grid.childElementCount) grid.remove();
        });
    }
  }

  /* —— 会话持久化加载与清空 —— */
  async function loadHistory(targetBattery) {
    historyTask?.abort();
    const task = historyTask = new AbortController();
    try {
      const data = await api("batteries/" + encodeURIComponent(targetBattery) + "/chat-history", {}, task);
      if (task !== historyTask || battery !== targetBattery) return;
      const list = Array.isArray(data.messages) ? data.messages : [];
      if (!list.length) {
        el("welcome").hidden = false;
        renderQuickPrompts();
        return;
      }
      el("answer").replaceChildren();
      turns.length = 0;
      let pendingUser = null;
      for (const msg of list) {
        if (msg.role === "user") {
          const aids = Array.isArray(msg.meta?.attachment_ids) ? msg.meta.attachment_ids : [];
          const photoOnly = Boolean(msg.meta?.photo_only && aids.length);
          const uBox = bubble("user", photoOnly ? "" : msg.content);
          if (aids.length) hydrateHistoryThumbs(uBox, aids, task, targetBattery);
          pendingUser = photoOnly ? null : msg.content;
        } else if (msg.role === "assistant") {
          const box = bubble("assistant", "");
          const info = { ...(msg.meta || {}), answer: msg.content, battery_id: targetBattery };
          renderReplyBody(box, info, pendingUser || "");
          if (pendingUser) {
            turns.push({
              battery: targetBattery,
              body: { question: pendingUser },
              reply: box,
              completed: [{ role: "user", content: pendingUser }, { role: "assistant", content: msg.content }],
            });
            pendingUser = null;
          }
          lastInfo = info;
        }
      }
      scrollToLatest();
    } catch {
      if (battery === targetBattery) {
        el("welcome").hidden = false;
        renderQuickPrompts();
      }
    }
  }

  /* —— 语音输入（浏览器原生 SpeechRecognition，不支持则自动隐藏） —— */
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SpeechRec && el("voice")) {
    el("voice").hidden = false;
    el("voice").onclick = () => {
      if (listening) { stopListening(); return; }
      try {
        recognition = new SpeechRec();
        recognition.lang = "zh-CN";
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;
        listening = true;
        el("voice").classList.add("is-listening");
        el("voice").title = "正在聆听，点击停止";
        const base = el("input").value.trim();
        recognition.onresult = event => {
          const transcript = Array.from(event.results).map(r => r[0]?.transcript || "").join("");
          el("input").value = (base ? base + " " : "") + transcript;
          updateComposer();
        };
        recognition.onerror = () => stopListening();
        recognition.onend = () => stopListening();
        recognition.start();
      } catch {
        stopListening();
      }
    };
  }
  function stopListening() {
    listening = false;
    if (el("voice")) {
      el("voice").classList.remove("is-listening");
      el("voice").title = "语音输入";
    }
    try { recognition?.stop(); } catch {}
    recognition = null;
  }

  function renderHeaderAndAlert(pack) {
    if (!pack) return;
    const t = pack.telemetry || {};
    const statusBits = [vehicleTitle(pack)];
    if (pack.data_status === "valid" && t.soc != null) statusBits.push("电量 " + Math.round(t.soc) + "%");
    if (pack.data_status === "valid" && t.temperature != null) statusBits.push(t.temperature.toFixed(1) + "°C");
    if (followup) statusBits.push("补充到 " + followup);
    el("vehicle").textContent = statusBits.join(" · ");

    const top = el("top");
    if (pack.severity === "red") {
      top.replaceChildren();
      top.append(element("span", "本车已有高风险预警：请先停止充电并远离车辆，切勿自行拆解或靠近补拍。", "assistant-top-text"));
      const acts = element("div", null, "assistant-top-actions");
      if (pack.ticket_id) {
        const b = element("button", "查看工单进度", "is-primary");
        b.type = "button";
        b.onclick = () => triggerAction({ type: "ticket", ticket_id: pack.ticket_id }, lastInfo);
        acts.append(b);
      } else if (pack.event_id) {
        const b = element("button", "立即申请核查", "is-primary");
        b.type = "button";
        b.onclick = () => triggerAction({ type: "request", event_id: pack.event_id }, lastInfo);
        acts.append(b);
      }
      const stepBtn = element("button", "应急步骤");
      stepBtn.type = "button";
      stepBtn.onclick = () => ask("现在该怎么安全处理？");
      acts.append(stepBtn);
      top.append(acts);
      top.hidden = false;
    } else {
      top.replaceChildren();
      top.hidden = true;
    }
  }

  function sync(pack, tickets = []) {
    currentTickets = tickets || [];
    if (battery && pack?.battery_id !== battery) { reset(); return; }
    if (!pack) return;
    currentPack = pack;
    if (!dialog.open) return;
    renderHeaderAndAlert(pack);
    if (!el("welcome").hidden) renderQuickPrompts();
  }

  function open(pack, feedbackId = null, tickets = []) {
    if (!pack) return;
    const switched = battery !== pack.battery_id;
    if (switched) reset();
    battery = pack.battery_id;
    currentPack = pack;
    currentTickets = tickets || [];
    followup = feedbackId;
    renderHeaderAndAlert(pack);
    renderQuickPrompts();
    dialog.showModal();
    if (switched || !el("answer").childElementCount) {
      void loadHistory(battery);
    } else {
      scrollToLatest();
    }
    el("input").focus({ preventScroll: true });
  }

  /* —— 事件绑定 —— */
  el("question").onsubmit = event => {
    event.preventDefault();
    if (asking) {
      asking.userStopped = true;
      asking.controller.abort();
      return;
    }
    void ask(el("input").value, { fromSubmit: true });
  };
  el("input").addEventListener("input", updateComposer);
  el("input").addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.isComposing || event.keyCode === 229)) event.preventDefault();
  });
  el("add-photo").onclick = () => el("file").click();
  el("file").onchange = event => {
    stageFiles(event.target.files);
    event.target.value = "";
  };
  dialog.addEventListener("paste", event => {
    const files = Array.from(event.clipboardData?.items || [])
      .filter(item => item.kind === "file" && item.type.startsWith("image/"))
      .map(item => item.getAsFile())
      .filter(Boolean);
    if (files.length) {
      event.preventDefault();
      stageFiles(files);
    }
  });
  el("clear").onclick = () => {
    if (!battery) return;
    const hasHistory = el("answer").childElementCount > 0 || stagedFiles.length > 0 || attachedPhotos.length > 0;
    if (!hasHistory) {
      window.ui?.showToast?.("当前已是新对话", "info");
      return;
    }
    commitPendingClear();
    asking?.controller.abort();
    asking = null;
    const snapshot = {
      targetBattery: battery,
      nodes: [...el("answer").childNodes],
      turns: turns.slice(),
      staged: stagedFiles.slice(),
      attached: attachedPhotos.slice(),
      lastInfo,
      welcomeHidden: el("welcome").hidden,
    };
    turns.length = 0;
    stagedFiles.length = 0;
    attachedPhotos.length = 0;
    lastInfo = null;
    el("answer").replaceChildren();
    el("welcome").hidden = false;
    renderQuickPrompts();
    renderStagedBar();
    updateComposer();

    const timerId = window.setTimeout(commitPendingClear, 5000);
    pendingClear = { targetBattery: snapshot.targetBattery, timer: timerId };

    window.ui?.showToast?.("已开启新对话", "info", {
      actionLabel: "撤销",
      duration: 5200,
      onAction() {
        if (!pendingClear || pendingClear.timer !== timerId) return;
        window.clearTimeout(timerId);
        pendingClear = null;
        if (battery !== snapshot.targetBattery) return;
        turns.splice(0, turns.length, ...snapshot.turns);
        stagedFiles.splice(0, stagedFiles.length, ...snapshot.staged);
        attachedPhotos.splice(0, attachedPhotos.length, ...snapshot.attached);
        lastInfo = snapshot.lastInfo;
        el("answer").replaceChildren(...snapshot.nodes);
        el("welcome").hidden = snapshot.welcomeHidden;
        renderStagedBar();
        updateComposer();
        scrollToLatest();
        window.ui?.showToast?.("已恢复刚才的对话", "success");
      },
    });
  };
  el("close").onclick = () => { stopListening(); dialog.close(); };

  /* —— 移动端 1:1 跟随下拉关闭 + 动量预测 + Apple 橡皮筋回弹 —— */
  (function bindSheetGesture() {
    const grabber = el("grabber");
    const head = dialog.querySelector(".assistant-head");
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    let dragging = false, pointerId = null, startY = 0, lastY = 0, lastTime = 0, vy = 0, currentDy = 0;

    function resetSheetStyle() {
      dialog.style.removeProperty("transform");
      dialog.style.removeProperty("transition");
    }

    function onStart(e) {
      if (window.innerWidth >= 600 || !dialog.open || e.button > 0) return;
      if (e.target.closest?.("button, a, input")) return;
      dragging = true;
      pointerId = e.pointerId;
      startY = lastY = e.clientY;
      lastTime = performance.now();
      vy = 0;
      currentDy = 0;
      dialog.style.transition = "none";
      e.currentTarget.setPointerCapture?.(pointerId);
    }

    function onMove(e) {
      if (!dragging || e.pointerId !== pointerId) return;
      const now = performance.now();
      const dt = Math.max(1, now - lastTime);
      const dy = e.clientY - startY;
      vy = (e.clientY - lastY) / dt;
      lastY = e.clientY;
      lastTime = now;
      currentDy = dy;
      const dim = dialog.offsetHeight || 520;
      let offset = dy;
      if (dy < 0) {
        // Apple rubberband resistance when pulling past top detent.
        const overshoot = Math.abs(dy);
        offset = -(1 - 1 / ((overshoot * 0.55) / dim + 1)) * dim * 0.2;
      }
      dialog.style.transform = `translate3d(0, ${offset.toFixed(1)}px, 0)`;
    }

    function onEnd(e) {
      if (!dragging || e.pointerId !== pointerId) return;
      dragging = false;
      e.currentTarget.releasePointerCapture?.(pointerId);
      const dim = dialog.offsetHeight || 520;
      const projected = currentDy + (vy * 1000) * 0.14;
      const shouldDismiss = currentDy > Math.max(105, dim * 0.28)
        || (currentDy > 34 && projected > dim * 0.42)
        || (currentDy > 22 && vy > 0.72);
      if (shouldDismiss) {
        if (reduceMotion?.matches) {
          resetSheetStyle();
          stopListening();
          dialog.close();
          return;
        }
        dialog.style.transition = "transform 0.2s var(--ease-drawer)";
        dialog.style.transform = "translate3d(0, 100%, 0)";
        window.setTimeout(() => {
          resetSheetStyle();
          stopListening();
          if (dialog.open) dialog.close();
        }, 205);
      } else {
        dialog.style.transition = "transform 0.28s var(--ease-out)";
        dialog.style.transform = "translate3d(0, 0, 0)";
        window.setTimeout(resetSheetStyle, 290);
      }
    }

    for (const handle of [grabber, head].filter(Boolean)) {
      handle.addEventListener("pointerdown", onStart);
      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onEnd);
      handle.addEventListener("pointercancel", onEnd);
    }

    dialog.addEventListener("click", (e) => {
      if (e.target === dialog) { stopListening(); dialog.close(); }
    });
  })();
  if (el("lightbox-close")) el("lightbox-close").onclick = () => lightbox.close();
  if (lightbox) {
    lightbox.addEventListener("click", event => {
      if (event.target === lightbox) lightbox.close();
    });
  }

  for (const sample of el("samples").querySelectorAll("[data-sample]")) {
    sample.onclick = async () => {
      const vehicle = battery;
      sampleTask?.abort();
      const task = sampleTask = new AbortController();
      if (el("more")) el("more").open = false;
      try {
        const res = await fetch("/static/ocr-samples/" + sample.dataset.sample + ".png", { signal: task.signal });
        if (!res.ok) throw new Error("样图暂不可用。");
        const blob = await res.blob();
        if (task === sampleTask && vehicle === battery && dialog.open) {
          const f = new File([blob], "仿真-" + sample.textContent + ".png", { type: "image/png" });
          stageFiles([f]);
          void ask("", { fromSubmit: true });
        }
      } catch (error) {
        if (task === sampleTask && vehicle === battery && dialog.open) bubble("assistant", error.message);
      }
    };
  }

  dialog.addEventListener("close", () => {
    stopListening();
    if (el("more")) el("more").open = false;
  });

  return {
    open,
    reset,
    sync,
    submitted(id) {
      if (id === battery) {
        attachedPhotos.length = 0;
        renderStagedBar();
      }
      try { sessionStorage.removeItem("battery.pending-image." + id); } catch {}
    },
  };
}
