"use strict";

(() => {
  const get = id => document.getElementById(id);
  const simulation = rideSimulation;
  const models = [
    ["铅酸", "YD-LA-48-20A"], ["锰酸锂", "YD-MN-60-22A"],
    ["三元锂", "YD-NC-72-25A"], ["磷酸铁锂", "YD-LF-60-26A"],
    ["钠离子", "YD-NA-60-24A"],
  ];
  const sites = [
    "深圳南山网点", "杭州西湖旗舰店", "杭州西湖旗舰店", "苏州工业园换电点",
    "苏州工业园换电点", "西安钟楼仓", "深圳南山网点", "上海浦东换电柜",
    "深圳南山网点", "杭州西湖旗舰店", "上海浦东换电柜", "成都高新配送站",
    "杭州西湖旗舰店", "苏州工业园换电点",
  ];
  const vehicles = sites.map((site, index) => {
    const [chemistry, model] = models[index % models.length];
    return {
      name: `BAT-${1001 + index}`,
      chemistry, model, site,
      packId: "A" + String(index + 1).padStart(2, "0"),
      description: `${chemistry} · ${model} · ${site}`,
      state: simulation.create(index % 6),
      history: [],
    };
  });
  const events = [];
  const eventList = get("monitor-events");
  const table = get("monitor-vehicles");
  const play = get("monitor-play");
  const full = get("monitor-full");
  let playing = true;
  let selected = 4;
  let timer;

  async function refreshFeedbackCount() {
    if (!document.hidden) {
      const badge = get("monitor-feedback-count");
      try {
        const response = await fetch("/api/battery/feedback/pending-count", {cache: "no-store"});
        if (response.ok) {
          const {pending} = await response.json();
          const text = " · 待受理 " + pending;
          if (badge.textContent !== text) badge.textContent = text;
        } else {
          badge.textContent = response.status === 401 || response.status === 403 ? " · 售后入口" : " · 暂未同步";
        }
      } catch {
        badge.textContent = " · 暂未同步";
      }
    }
    setTimeout(refreshFeedbackCount, 5000);
  }
  void refreshFeedbackCount();

  let healthRequest;
  let healthTimer;
  let snapshot;

  function showHealth(cells, health, source) {
    get("monitor-cells").replaceChildren(...cells.map((voltage, i) => {
      const cell = document.createElement("div");
      const value = document.createElement("strong");
      const label = document.createElement("small");
      value.textContent = Number.isFinite(voltage) ? voltage.toFixed(3) : "—";
      label.textContent = String(i + 1).padStart(2, "0");
      cell.append(value, label);
      return cell;
    }));
    get("monitor-cell-count").textContent = cells.length ? cells.length + " 串 · V" : "暂无有效采样";
    const available = health?.status === "available";
    get("monitor-soh").textContent = available && Number.isFinite(health.soh) ? health.soh.toFixed(1) + "%" : "—";
    get("monitor-rul").textContent = available && Number.isFinite(health.months) ? health.months.toFixed(1) + " 个月" : "—";
    get("monitor-health-source").textContent = source;
  }

  async function refreshHealth() {
    clearTimeout(healthTimer);
    healthRequest?.abort();
    const controller = new AbortController();
    healthRequest = controller;
    const {name, packId} = vehicles[selected];
    const prefix = name + " · 仿真映射 " + packId + " · ";
    async function read(path) {
      const response = await fetch(path, {signal: controller.signal, cache: "no-store"});
      if (!response.ok) throw new Error("读取失败");
      return response.json();
    }
    try {
      const session = await fetch("/api/battery/session", {signal: controller.signal, cache: "no-store"});
      const identity = session.ok ? await session.json() : null;
      if (!session.ok && ![401,403].includes(session.status)) throw new Error("会话读取失败");
      if (identity?.views?.includes("analysis")) {
        const runs = await read("/api/battery/replays");
        const fleet = runs.replays.find(r => r.scenario === "fleet" && r.source_kind === "simulation");
        if (fleet) {
          const params = new URLSearchParams({battery_id: packId, replay_id: fleet.id});
          const state = await read("/api/battery/state?" + params);
          const pack = state.selected;
          if (pack?.battery_id !== packId || state.replay.id !== fleet.id) throw new Error("回放不匹配");
          const w = pack.latest;
          const sample = w?.valid && pack.samples.findLast(s => s.seq >= w.start_seq && s.seq < w.end_seq);
          if (!controller.signal.aborted) showHealth(sample?.cell_voltages || [], pack.capacity_health,
            prefix + "后台批次回放 " + fleet.id + " · 已完成 " + state.replay.completed_windows + " 窗");
          return;
        }
      }
      snapshot ??= await read("/static/monitor-health-snapshot.json");
      const record = snapshot[packId];
      if (!controller.signal.aborted) showHealth(record.cells, record.health, prefix + "后台仿真样例快照 · 第 1 窗");
    } catch {
      if (!controller.signal.aborted) showHealth([], null, prefix + "数据暂不可用");
    } finally {
      if (!controller.signal.aborted) healthTimer = setTimeout(refreshHealth, 10000);
    }
  }

  function selectVehicle(index) {
    selected = index;
    showHealth([], null, vehicles[index].name + " · 正在读取仿真数据");
    render();
    void refreshHealth();
  }

  function clock(seconds) {
    return [Math.floor(seconds / 60), seconds % 60].map(part => String(part).padStart(2, "0")).join(":");
  }

  for (const [index, vehicle] of vehicles.entries()) {
    const row = table.insertRow();
    const heading = document.createElement("th");
    heading.scope = "row";
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = vehicle.name;
    button.title = vehicle.description;
    button.addEventListener("click", () => {
      selectVehicle(index);
    });
    heading.append(button);
    row.append(heading);
    vehicle.button = button;
    vehicle.cells = Array.from({ length: 6 }, () => row.insertCell());
  }

  for (const [chemistry] of models) get("fleet-chem").add(new Option(chemistry, chemistry));
  for (const [index, vehicle] of vehicles.entries()) {
    const button = document.createElement("button");
    button.type = "button";
    const title = document.createElement("strong");
    title.textContent = vehicle.name;
    const location = document.createElement("small");
    location.textContent = vehicle.chemistry + " · " + vehicle.site;
    vehicle.readout = document.createElement("span");
    button.append(title, vehicle.readout, location);
    button.onclick = () => selectVehicle(index);
    get("fleet-assets").append(button);
    vehicle.assetButton = button;
  }
  function renderInventory() {
    let visible = 0;
    const query = get("fleet-search").value.trim().toLowerCase();
    for (const [index, v] of vehicles.entries()) {
      const matches = (v.name + " " + v.description).toLowerCase().includes(query)
        && (!get("fleet-chem").value || get("fleet-chem").value === v.chemistry)
        && (!get("fleet-risk").value || get("fleet-risk").value === v.sample.risk);
      v.assetButton.hidden = !matches;
      if (matches) visible++;
      v.assetButton.setAttribute("aria-pressed", index === selected);
      v.readout.textContent = v.sample.temperature.toFixed(1) + " °C";
      v.readout.dataset.risk = v.sample.risk;
    }
    get("fleet-count").textContent = visible + " / " + vehicles.length;
    get("fleet-empty").hidden = visible > 0;
  }
  for (const id of ["fleet-search", "fleet-chem", "fleet-risk"]) get(id).addEventListener("input", renderInventory);

  function advance() {
    for (const vehicle of vehicles) {
      const sample = simulation.read(vehicle.state);
      if (sample.risk !== "normal" && sample.risk !== vehicle.sample?.risk) {
        events.unshift({ name: vehicle.name, risk: sample.risk, second: sample.second });
      }
      vehicle.sample = sample;
      vehicle.history.push(sample.temperature);
      if (vehicle.history.length > 61) vehicle.history.shift();
      vehicle.state = simulation.advance(sample);
    }
    if (events.length > 5) events.length = 5;
  }

  function renderEvents() {
    eventList.replaceChildren(...events.map(event => {
      const item = document.createElement("li");
      item.dataset.risk = event.risk;
      const time = document.createElement("time");
      time.textContent = clock(event.second);
      const message = document.createElement("strong");
      message.textContent = `${event.name} · ${simulation.labels[event.risk]}`;
      item.append(time, message);
      return item;
    }));
    if (!events.length) {
      const item = document.createElement("li");
      item.textContent = "等待首条模拟预警。";
      eventList.append(item);
    }
  }

  function render() {
    const counts = { normal: 0, yellow: 0, red: 0 };
    vehicles.forEach((vehicle, index) => {
      const sample = vehicle.sample;
      counts[sample.risk]++;
      vehicle.button.setAttribute("aria-pressed", index === selected);
      const values = [
        simulation.roads[sample.road].label, sample.temperature.toFixed(1) + " °C",
        sample.soc.toFixed(1) + "%", sample.current.toFixed(1) + " A",
        sample.forecasts[2].temperature.toFixed(1) + " °C", simulation.labels[sample.risk],
      ];
      vehicle.cells.forEach((cell, column) => cell.textContent = values[column]);
      vehicle.cells.at(-1).dataset.risk = sample.risk;
    });
    for (const [risk, count] of Object.entries(counts)) get("monitor-" + risk).textContent = count;
    const vehicle = vehicles[selected];
    renderInventory();
    const sample = vehicle.sample;
    get("fleet-assessment").textContent = vehicle.name + " · " + simulation.labels[sample.risk];
    get("fleet-assessment").dataset.risk = sample.risk;
    const values = vehicle.cells.map(cell => cell.textContent);
    get("fleet-readings").innerHTML = ["当前路况", "电池温度", "剩余电量", "放电电流", "120 秒后温度"].map((label, i) =>
      `<div><dt>${label}</dt><dd>${values[i]}</dd></div>`).join("");
    get("fleet-models").innerHTML = models.map(([, model]) => {
      const group = vehicles.filter(v => v.model === model);
      return `<tr><th>${model}</th><td>${group.length}</td><td>${group.filter(v => v.sample.risk === "yellow").length}</td><td>${group.filter(v => v.sample.risk === "red").length}</td></tr>`;
    }).join("");
    const points = vehicle.history.map((value, index, history) => [
      584 - (history.length - 1 - index) * (544 / 60),
      180 - (value - 25) * 4,
    ]);
    get("monitor-line").setAttribute("points", points.map(point => point.join(",")).join(" "));
    get("monitor-point").setAttribute("cx", points.at(-1)[0]);
    get("monitor-point").setAttribute("cy", points.at(-1)[1]);
    get("monitor-trend-caption").textContent = vehicle.name + " · " + vehicle.description + " · 最近 60 秒";
    get("monitor-trend-value").textContent = vehicle.sample.temperature.toFixed(1) + " °C";
    get("monitor-clock").textContent = `仿真 ${clock(vehicle.sample.second)} · ${playing ? "回放中" : "已暂停"}`;
  }

  function tick() {
    const previousAlert = events[0];
    advance();
    render();
    if (events[0] !== previousAlert) renderEvents();
  }

  function syncTimer() {
    clearInterval(timer);
    if (playing && !document.hidden) timer = setInterval(tick, 1000);
  }

  for (let i = 0; i <= 24; i++) advance();
  get("monitor-total").textContent = vehicles.length;
  render();
  renderEvents();
  void refreshHealth();
  syncTimer();
  play.addEventListener("click", () => {
    playing = !playing;
    play.textContent = playing ? "暂停回放" : "继续回放";
    render();
    syncTimer();
  });
  document.addEventListener("visibilitychange", syncTimer);
  if (document.fullscreenEnabled) {
    const fullMessage = get("monitor-full-message");
    full.hidden = false;
    full.addEventListener("click", async () => {
      fullMessage.hidden = true;
      try {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await document.documentElement.requestFullscreen();
      } catch {
        fullMessage.textContent = "当前浏览器无法切换全屏。";
        fullMessage.hidden = false;
      }
    });
    document.addEventListener("fullscreenchange", () => {
      full.textContent = document.fullscreenElement ? "退出全屏" : "全屏";
    });
  }
})();
