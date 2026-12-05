(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const dialog = el("owner-assistant");
  const log = el("assistant-log");
  let credential = "", battery = "", topic = null, generation = 0, active = null, photoAvailable = false;

  function note(text) {
    el("assistant-error").textContent = text;
    el("assistant-error").hidden = !text;
  }

  function message(text, user = false) {
    const item = document.createElement("div");
    item.className = "assistant-message" + (user ? " assistant-user" : "");
    item.textContent = text;
    log.append(item);
    while (log.children.length > 40) log.firstElementChild.remove();
    log.scrollTop = log.scrollHeight;
    return item;
  }

  function reset() {
    generation++;
    active?.abort();
    active = null;
    credential = battery = "";
    topic = null;
    photoAvailable = false;
    log.replaceChildren();
    el("assistant-form").reset();
    el("assistant-photo").value = "";
    el("assistant-consent").checked = false;
    el("assistant-context").textContent = "";
    dialog.close();
  }

  async function request(path, body) {
    active?.abort();
    const controller = new AbortController();
    active = controller;
    const visit = generation;
    el("assistant-send").disabled = true;
    el("assistant-read-photo").disabled = true;
    const timer = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch("/api/owner/assistant" + path, {
        method: body ? "POST" : "GET", credentials: "omit", redirect: "error", cache: "no-store",
        headers: { Authorization: "Bearer " + credential, "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined, signal: controller.signal,
      });
      if (response.status === 401 || response.status === 403) {
        reset();
        throw new Error("登录已失效，请重新登录。");
      }
      if (!response.ok) {
        const error = await response.json();
        throw new Error(typeof error.detail === "string" ? error.detail : "请求未完成，请检查输入后重试。");
      }
      const data = await response.json();
      if (visit !== generation || active !== controller) return null;
      return data;
    } finally {
      clearTimeout(timer);
      if (active === controller) {
        active = null;
        el("assistant-send").disabled = false;
        el("assistant-read-photo").disabled = !photoAvailable;
      }
    }
  }

  async function ask(question) {
    if (active || !credential) return;
    note("");
    message(question, true);
    el("assistant-question").value = "";
    try {
      const result = await request("", { battery_id: battery, question, previous_topic: topic });
      if (!result) return;
      topic = result.topic;
      const item = message(result.answer);
      const context = result.context;
      el("assistant-context").textContent = `${battery} · 模拟回放 · 已观察至 ${context.observed_end_seq ?? "待采样"} 秒 · ${context.replay_status === "complete" ? "回放完成" : context.replay_status === "running" ? "回放中" : "回放暂停"}`;
      if (result.ticket_id) message("本次记录关联工单 " + result.ticket_id + "。可关闭小助手，在电池卡片查看办理进度。");
      else if (result.event_id) message("本次提醒可申请核查。请关闭小助手，在电池卡片确认提交。");
      for (const source of result.sources) {
        const link = document.createElement("a");
        link.textContent = source.title;
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        item.append(link);
      }
    } catch (error) { if (dialog.open) note(error.name === "AbortError" ? "响应超时，请重试。" : error.message); }
  }

  window.ownerAssistant = {
    reset,
    async open(id, token) {
      reset();
      battery = id;
      credential = token;
      note("");
      el("assistant-context").textContent = id;
      el("assistant-photo").disabled = true;
      dialog.showModal();
      message("可以询问电池状态、充电发热、寿命评估、工单进度，也可以上传仪表照片。请说明现场观察到的现象。");
      try {
        const caps = await request("/capabilities");
        if (!caps) return;
        photoAvailable = caps.photo_available;
        el("assistant-photo").disabled = !photoAvailable;
        el("assistant-read-photo").disabled = !photoAvailable;
        el("assistant-photo-notice").textContent = photoAvailable ? caps.photo_notice : "照片识别服务尚未配置，可先手动填写读数和故障码。";
      } catch (error) { if (dialog.open) note(error.message); }
      el("assistant-question").focus();
    },
  };
  el("assistant-close").addEventListener("click", reset);
  dialog.addEventListener("cancel", reset);
  el("assistant-form").addEventListener("submit", event => {
    event.preventDefault();
    const question = el("assistant-question").value.trim();
    if (question) void ask(question);
  });
  for (const text of ["我的电池现在安全吗", "充电发烫怎么办", "电池还能用多久", "数据不更新", "附近哪里能修"]) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button button-secondary";
    button.textContent = text;
    button.addEventListener("click", () => void ask(text));
    el("assistant-questions").append(button);
  }
  el("assistant-read-photo").addEventListener("click", async () => {
    if (active || !photoAvailable) return;
    const file = el("assistant-photo").files[0];
    if (!file || file.size > 4 * 1024 * 1024) return note("请选择 4 MB 以内的照片。");
    if (!el("assistant-consent").checked) return note("请先阅读照片发送说明并确认授权。");
    const visit = generation;
    try {
      const encoded = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.onerror = () => reject(new Error("照片读取失败。"));
        reader.readAsDataURL(file);
      });
      if (visit !== generation || active) return;
      note("正在识别照片…");
      const result = await request("/photo", { battery_id: battery, image_base64: encoded, consent: true });
      if (!result) return;
      const labels = {soc: "电量", voltage: "电压", temperature: "温度", fault_code: "故障码"};
      const readings = result.readings.map(row => `${labels[row.kind]} ${row.value} ${row.unit === "code" ? "" : row.unit}`).join("\n");
      message([readings, result.message].filter(Boolean).join("\n"));
      el("assistant-photo").value = "";
      el("assistant-consent").checked = false;
      note("");
    } catch (error) { if (dialog.open) note(error.name === "AbortError" ? "识别超时，请重试。" : error.message); }
  });

  const assembly = el("battery-assembly");
  for (let index = 0; index < 13; index++) {
    const cell = document.createElement("div");
    cell.className = "battery-cell";
    for (const face of ["front", "back", "left", "right", "top", "bottom"]) {
      const side = document.createElement("span");
      side.className = "battery-face battery-" + face;
      side.textContent = face === "front" ? String(index + 1) : "";
      cell.append(side);
    }
    assembly.append(cell);
  }
  function drawStructure() {
    const spacing = 30 + Number(el("battery-explode").value);
    assembly.style.transform = `rotateX(-28deg) rotateY(${el("battery-rotation").value}deg)`;
    [...assembly.children].forEach((cell, index) => {
      cell.style.transform = `translate3d(${(index % 5 - 2) * spacing + 65}px, 16px, ${(Math.floor(index / 5) - 1) * spacing}px)`;
    });
  }
  el("battery-rotation").addEventListener("input", drawStructure);
  el("battery-explode").addEventListener("input", drawStructure);
  drawStructure();
})();
