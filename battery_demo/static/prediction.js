"use strict";

function createAnalysisPrediction(anchor) {
  let panel = null;
  let token = "";
  let target = null;
  let pending = null;
  let stateFailed = false;

  function cancel() {
    pending?.abort();
    pending = null;
  }

  function close() {
    cancel();
    token = "";
    target = null;
    stateFailed = false;
    panel?.remove();
    panel = null;
  }

  function body() {
    return panel.querySelector(".prediction-body");
  }

  function access(message = "") {
    panel.querySelector("[data-prediction-exit]").hidden = true;
    if (!panel.querySelector("form")) {
      body().innerHTML = `<form class="prediction-access" autocomplete="off">
        <label class="form-field"><span>分析岗访问凭据</span>
          <input type="password" autocomplete="off" required aria-describedby="prediction-access-help"></label>
        <button class="button button-primary" type="submit">验证并查看</button></form>
        <p id="prediction-access-help" class="prediction-note">凭据由启动服务的负责人提供，离开智能分析端后自动退出。</p>
        <p class="prediction-message" role="status"></p>`;
    }
    panel.querySelector(".prediction-message").textContent = message;
  }

  function message(text, retry = false) {
    body().innerHTML = `<p class="prediction-message" role="status">${escapeText(text)}</p>` +
      (retry ? '<button type="button" class="button button-secondary prediction-retry" data-prediction-retry>重新读取</button>' : "");
  }

  function result(data) {
    const windows = getList(data.windows);
    const available = data.status === "available";
    if (available && (!isNumber(data.score) || !isNumber(data.threshold) || typeof data.flagged !== "boolean" ||
        windows.length !== 3 || windows.at(-1).end_seq !== data.end_seq_excl)) {
      throw new Error("评分响应缺少必要字段。");
    }
    const meta = `<p class="prediction-note">电池 ${shown(data.battery_id)} · 模型 ${shown(data.model_id)} ·
      评分时点 ${isNumber(data.end_seq_excl) ? `回放第 ${data.end_seq_excl} 秒` : "尚无封口窗口"}</p>`;
    if (data.status === "model_unavailable") {
      message("模型不可用。请服务负责人检查部署的模型参数后重试。", true);
      body().insertAdjacentHTML("beforeend", meta);
      return;
    }
    const afterRed = data.status === "outside_model_scope" && data.reason === "red_alert_observed";
    if (!available && !afterRed && data.status !== "insufficient_data") throw new Error("无法识别评分状态。");
    const reasons = {
      missing_window: "输入范围内有缺失窗口。", invalid_window: "输入范围内有窗口的有效采样不足。",
      non_charging_window: "输入范围内含非充电窗口。", missing_measurement: "窗口缺少必需的遥测指标。",
      invalid_last_sample: "末窗缺少有效的荷电状态或电流采样。",
    };
    const probability = data.score > 0 && data.score < 0.0001 ? "&lt; 0.01%" :
      data.score < 1 && data.score > 0.9999 ? "&gt; 99.99%" : percent(data.score, 2);
    const scopeNote = isNumber(data.first_red_end_seq)
      ? `<p class="prediction-note">本回放第 ${shown(data.first_red_end_seq)} 秒已触发规则红警。模型只估计首次严重事件，此后停止评分。</p>` : "";
    let summary;
    if (available) {
      summary = `<div class="prediction-reading"><div><span>首次严重事件预测概率</span><strong>${probability}</strong></div>
          ${status(data.flagged ? "yellow" : "unknown", data.flagged ? "达到复核阈值" : "低于复核阈值")}</div>
          <p class="prediction-note">校准阈值 ${percent(data.threshold, 4)}。概率达到该值时，供分析岗优先复核。</p>`;
    } else if (afterRed) {
      summary = '<p class="prediction-message" role="status"><strong>已观测到规则红警</strong> · 请查看该次告警的研判依据。</p>';
    } else {
      summary = `<p class="prediction-message" role="status"><strong>数据不足</strong> · ${reasons[data.reason] ?? "需要同一电池连续三个有效充电窗口才能评分。"}</p>`;
    }
    const evidence = windows.length ? table(["窗口索引", "回放区间（秒）", "工况", "有效采样数", "最高温度 °C", "温升 °C/min", "电芯压差 mV"],
      windows.map(row => ({ cells: [
        shown(row.window_index), `[${shown(row.start_seq)}, ${shown(row.end_seq)})`,
        row.present === false ? "缺窗" : row.mode === "mixed" ? "混合" : label(row.mode),
        row.present === false ? "缺窗" : `${shown(row.valid_count)} · ${row.valid ? "有效" : "不足"}`,
        fixed(row.temp_max, 2), fixed(row.slope, 3), fixed(row.spread, 1),
      ] })), "预测输入窗口及有效采样") : "";
    body().innerHTML = summary + scopeNote + meta + evidence;
  }

  async function load() {
    cancel();
    const staffAccess = app.session?.can_predict === true;
    const credential = staffAccess ? app.staffToken : token;
    if (!panel || !credential || parseRoute().view !== "analysis") return;
    panel.querySelector("[data-prediction-exit]").hidden = staffAccess;
    if (!target) {
      message(stateFailed ? "回放状态加载失败，请重试连接。" : "正在读取当前回放和电池…");
      return;
    }
    const snapshot = target;
    const request = new AbortController();
    pending = request;
    const timer = setTimeout(() => request.abort(), 15000);
    const current = () => {
      const route = parseRoute();
      return pending === request && route.view === "analysis" && (!route.battery || route.battery === snapshot.battery);
    };
    message("正在加载当前窗口的预测…");
    try {
      const response = await fetch(`/api/battery/prediction?${snapshot.query}`, {
        headers: { Authorization: `Bearer ${credential}` }, signal: request.signal,
        cache: "no-store", credentials: "omit", redirect: "error",
      });
      if (!current()) return;
      if (response.status === 401 || response.status === 403) {
        if (staffAccess) {
          if (response.status === 401) lockStaff("员工会话已失效，请重新登录。");
          else message("当前岗位没有读取预测的权限。");
          return;
        }
        token = "";
        access("凭据验证未通过，请重新输入分析岗访问凭据。");
        panel.querySelector("input").focus();
        return;
      }
      const data = await response.json();
      if (!current()) return;
      if (!response.ok) {
        const detail = response.status === 503 && typeof data.detail === "string" ? data.detail : `服务返回 ${response.status}。`;
        message(`预测加载失败。${detail}`, true);
        return;
      }
      if (!equalId(data.replay_id, snapshot.replay) || !equalId(data.battery_id, snapshot.battery) ||
          (snapshot.index === null ? data.end_seq_excl > 0 : data.end_seq_excl !== snapshot.end)) {
        throw new Error("评分时点与当前窗口不一致。");
      }
      result(data);
    } catch {
      if (current()) message("预测加载失败，请重新读取当前窗口。", true);
    } finally {
      clearTimeout(timer);
      if (pending === request) pending = null;
    }
  }

  function mount() {
    panel = document.createElement("section");
    panel.className = "panel prediction-panel";
    panel.setAttribute("aria-label", "未来 120 秒模拟严重事件预测");
    panel.innerHTML = panelTitle("未来 120 秒模拟严重事件预测", "分析岗影子评分，规则告警继续独立判级。",
      '<button type="button" class="button button-secondary" data-prediction-exit hidden>退出预测</button>') +
      '<div class="prediction-body"></div>';
    anchor.before(panel);
    panel.addEventListener("submit", event => {
      event.preventDefault();
      if (parseRoute().view !== "analysis") return;
      const input = event.target.querySelector("input");
      token = input.value.trim();
      input.value = "";
      if (token) void load();
      else access("请输入分析岗访问凭据。");
    });
    panel.addEventListener("click", event => {
      if (event.target.closest("[data-prediction-retry]")) void load();
      if (event.target.closest("[data-prediction-exit]")) {
        cancel();
        token = "";
        access();
        panel.querySelector("input").focus();
      }
    });
    if (app.session?.can_predict) message("正在读取当前窗口的预测…");
    else access();
  }

  function sync(view, state = null, failed = false) {
    if (!mayView("analysis") || view !== "analysis" || parseRoute().view !== "analysis") { close(); return; }
    if (!panel) mount();
    const pack = state?.selected;
    const replay = state?.replay?.id;
    const battery = pack?.battery_id;
    const completed = state?.replay?.completed_windows;
    const index = Number.isInteger(completed) && completed > 0 ? completed - 1 : null;
    let next = null;
    if (hasValue(replay) && hasValue(battery) && (!app.route.battery || equalId(app.route.battery, battery))) {
      const params = new URLSearchParams({ replay_id: replay, battery_id: battery });
      if (index !== null) params.set("window_index", index);
      next = { query: params.toString(), replay, battery, index, end: completed * state.replay.window_seconds };
    }
    if (target?.query === next?.query && failed === stateFailed) return;
    target = next;
    stateFailed = failed;
    if (token || app.session.can_predict) void load();
  }

  return { sync, close };
}
