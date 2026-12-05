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
    if (!panel.querySelector("form.prediction-access")) {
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

  function modelComparison(models) {
    const names = {
      "p1-logit-v2": "逻辑回归（基线）", "p1-ols-v1": "普通线性回归", "p1-gradient-v1": "梯度提升树",
    };
    const rows = models.map(model => {
      const probability = model.output_kind === "probability";
      if (!probability && model.output_kind !== "linear_score") throw new Error("未知模型输出。");
      const scopeHint = model.validation_note ? `<small class="prediction-scope-note">${shown(model.validation_note)}</small>` : "";
      const modelName = `<strong>${shown(names[model.model_id])}</strong><small class="prediction-model-id">${shown(model.model_id)}</small>${scopeHint}`;
      const kind = probability ? "事件概率" : "线性风险分";
      if (model.status === "model_unavailable") return { cells: [modelName, kind, "—", "—", status("unknown", "模型不可用")] };
      if (model.status !== "available" || !isNumber(model.score) || !isNumber(model.threshold) ||
          typeof model.flagged !== "boolean") throw new Error("模型评分不完整。");
      const format = value => {
        if (!probability) return fixed(value, 6);
        const display = percent(value, 4);
        if (value > 0 && display === "0.0000%") return "&lt; 0.0001%";
        if (value < 1 && display === "100.0000%") return "&gt; 99.9999%";
        return display;
      };
      return { cells: [modelName, kind, format(model.score), format(model.threshold),
        status(model.flagged ? "yellow" : "unknown", model.flagged ? "达到复核阈值" : "低于复核阈值")] };
    });
    return table(["模型与盲测范围", "输出类型", "本窗预测值", "复核阈值", "复核判断"], rows, "同一窗口的模型预测对照");
  }

  function contributionsBlock(items) {
    if (!Array.isArray(items) || !items.length) return "";
    const rows = items.map(item => ({
      cells: [
        shown(item.label),
        fixed(item.value, 3),
        fixed(item.contribution, 4),
        status(item.direction === "up" ? "yellow" : "normal", item.direction === "up" ? "推高风险" : item.direction === "down" ? "拉低风险" : "中性"),
      ],
    }));
    return '<h3 class="prediction-evidence-title">逻辑回归主要特征贡献（Top 5）</h3>' +
      table(["输入特征", "观测值", "标准权重贡献", "方向"], rows, "逻辑回归特征贡献拆解");
  }

  function leadHandoffBox(data, models) {
    if (data.status !== "available" || !models.some(m => m.flagged)) return "";
    if (!app.session || !["analysis", "demo"].includes(app.session.role)) return "";
    const winIdx = data.windows.at(-1)?.window_index;
    if (!Number.isInteger(winIdx)) return "";
    const existing = getList(app.data?.leads).find(
      l => equalId(l.replay_id, data.replay_id) && equalId(l.battery_id, data.battery_id) && l.window_index === winIdx
    );
    if (existing) {
      return `<div class="lead-box"><p class="prediction-note">已向售后调度提交影子复核线索 ${idBadge(existing.id)} · 状态：${status(existing.status, label(existing.status))}（仅内部参考，未生成车主告警）。</p></div>`;
    }
    return `<form class="lead-form" data-lead-form data-replay="${escapeText(data.replay_id)}" data-battery="${escapeText(data.battery_id)}" data-window="${winIdx}">
      <label class="form-field"><span>分析复核意见（推送给售后调度作为内部优先复核线索，不改变规则告警等级）</span>
        <input type="text" name="note" required minlength="2" maxlength="400" placeholder="例如：第 ${winIdx + 1} 窗温升与压差同步抬头，逻辑回归达阈值，建议调度留意"></label>
      <div class="form-actions"><button type="submit" class="button button-primary">推送预测复核线索给调度</button></div>
      <p class="form-message" role="status" hidden></p>
    </form>`;
  }

  function result(data) {
    const windows = getList(data.windows);
    const meta = `<p class="prediction-note">电池 ${shown(data.battery_id)} ·
      评分时点 ${isNumber(data.end_seq_excl) ? `回放第 ${data.end_seq_excl} 秒` : "尚无封口窗口"}</p>`;
    const reasons = {
      missing_window: "输入范围内有缺失窗口。", invalid_window: "输入范围内有窗口的有效采样不足。",
      non_charging_window: "输入范围内含非充电窗口。", missing_measurement: "窗口缺少必需的遥测指标。",
      invalid_last_sample: "末窗缺少有效的荷电状态或电流采样。",
    };
    const scopeNote = isNumber(data.first_red_end_seq)
      ? `<p class="prediction-note">本回放第 ${shown(data.first_red_end_seq)} 秒已触发规则红警。模型只估计首次严重事件，此后停止评分。</p>` : "";
    let summary = "";
    let contribHtml = "";
    let handoffHtml = "";
    if (data.status === "available" || data.status === "model_unavailable") {
      const models = data.models ?? [{ ...data, output_kind: "probability" }];
      if (!Array.isArray(models) || !models.length || windows.length !== 3 || windows.at(-1).end_seq !== data.end_seq_excl) {
        throw new Error("评分响应缺少模型或输入窗口。");
      }
      summary = modelComparison(models);
      if (models.some(model => model.status === "model_unavailable")) {
        summary += '<button type="button" class="button button-secondary prediction-retry" data-prediction-retry>重新读取模型</button>';
      }
      contribHtml = contributionsBlock(data.contributions);
      handoffHtml = leadHandoffBox(data, models);
    } else if (data.status === "outside_model_scope") {
      summary = '<p class="prediction-message" role="status"><strong>已观测到规则红警</strong> · 请查看该次告警的研判依据。</p>';
    } else if (data.status === "insufficient_data") {
      summary = `<p class="prediction-message" role="status"><strong>数据不足</strong> · ${reasons[data.reason] ?? "需要同一电池连续三个有效充电窗口才能评分。"}</p>`;
    } else {
      throw new Error("无法识别评分状态。");
    }
    const evidence = windows.length ? table(["窗口索引", "回放区间（秒）", "工况", "有效采样数", "最高温度 °C", "温升 °C/min", "电芯压差 mV"],
      windows.map(row => ({ cells: [
        shown(row.window_index), `[${shown(row.start_seq)}, ${shown(row.end_seq)})`,
        row.present === false ? "缺窗" : row.mode === "mixed" ? "混合" : label(row.mode),
        row.present === false ? "缺窗" : `${shown(row.valid_count)} · ${row.valid ? "有效" : "不足"}`,
        fixed(row.temp_max, 2), fixed(row.slope, 3), fixed(row.spread, 1),
      ] })), "预测输入窗口及有效采样") : "";
    body().innerHTML = meta + summary + handoffHtml + contribHtml + scopeNote +
      (evidence ? '<h3 class="prediction-evidence-title">输入窗口</h3>' + evidence : "");
  }

  async function load() {
    cancel();
    const staffAccess = app.session?.can_predict === true;
    const credential = staffAccess ? app.staffToken : token;
    if (!panel || (!credential && !document.documentElement.dataset.accountArea) || parseRoute().view !== "analysis") return;
    panel.querySelector("[data-prediction-exit]").hidden = staffAccess;
    if (!target) {
      message(stateFailed ? "回放状态加载失败，请重试连接。" : "正在读取当前回放和电池…");
      return;
    }
    const snapshot = target;
    const req = new AbortController();
    pending = req;
    const timer = setTimeout(() => req.abort(), 15000);
    const current = () => {
      const route = parseRoute();
      return pending === req && route.view === "analysis" && (!route.battery || route.battery === snapshot.battery);
    };
    message("正在加载当前窗口的预测…");
    try {
      const response = await fetch(`/api/battery/prediction?${snapshot.query}`, {
        headers: credential ? { Authorization: `Bearer ${credential}` } : {}, signal: req.signal,
        cache: "no-store", credentials: "same-origin", redirect: "error",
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
      if (pending === req) pending = null;
    }
  }

  function mount() {
    panel = document.createElement("section");
    panel.className = "panel prediction-panel";
    panel.setAttribute("aria-label", "未来 120 秒模拟严重事件预测");
    panel.innerHTML = panelTitle("未来 120 秒模拟严重事件预测", "分析岗影子评分，规则告警继续独立判级；扩展留出盲测结论见研发看板。",
      '<button type="button" class="button button-secondary" data-prediction-exit hidden>退出预测</button>') +
      '<div class="prediction-body"></div>';
    anchor.before(panel);
    panel.addEventListener("submit", async event => {
      event.preventDefault();
      if (parseRoute().view !== "analysis") return;
      const leadForm = event.target.closest("[data-lead-form]");
      if (leadForm) {
        const note = leadForm.elements.note.value.trim();
        const msg = leadForm.querySelector(".form-message");
        const btn = leadForm.querySelector("button[type=submit]");
        btn.disabled = true; window.ui?.busy?.(btn, true); msg.hidden = true;
        try {
          const created = await request("/leads", {
            method: "POST",
            body: {
              replay_id: leadForm.dataset.replay,
              battery_id: leadForm.dataset.battery,
              window_index: Number(leadForm.dataset.window),
              note,
            },
          });
          showToast(`已向调度推送复核线索 ${created.id}`);
          await refresh({ force: true });
          void load();
        } catch (err) {
          msg.textContent = err.message; msg.hidden = false;
        } finally {
          btn.disabled = false; window.ui?.busy?.(btn, false);
        }
        return;
      }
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
    if (!mayView("analysis") || view !== "analysis" || parseRoute().view !== "analysis" || parseRoute().desk === "import") { close(); return; }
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
