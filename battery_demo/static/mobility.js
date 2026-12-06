const ownerMobility = (() => {
  const destinations = new Map();
  const loads = new Map();
  const fmt = (n, digits = 1) => Number.isFinite(n) ? n.toFixed(digits) : "—";
  function element(tag, text, className) {
    const e = document.createElement(tag); if (text != null) e.textContent = text;
    if (className) e.className = className;
    return e;
  }
  function outlook(pack) {
    const box = element("section", null, "mob-section");
    box.append(element("h4", "未来 120 秒 · 充电风险"));
    const f = pack.charge_outlook;
    const messages = {
      review_suggested: "未来 2 分钟充电温升或压差趋势偏高，建议留意充电并可按需核查。",
      below_threshold: "未来 2 分钟充电风险暂未见异常。",
      outside_model_scope: "已出现红警，请优先按顶部指引处理并跟进核查进度。",
      insufficient_data: "数据不足，需三个连续有效充电窗。",
      model_unavailable: "预测暂不可用。",
    };
    box.append(element("p", messages[f.status] || "状态待确认。"));
    const detail = element("details");
    detail.append(element("summary", "查看最近充电监测依据（" + pack.battery_id + "）"));
    const t = pack.telemetry || {};
    detail.append(
      element("p", "逻辑回归仅使用最近三个连续有效充电窗估计首次严重事件风险；数据不足时保持未知。"),
      element("p", "最近采样：" + (t.time ? new Date(t.time).toLocaleString("zh-CN") : "尚无有效数据")),
    );
    for (const w of f.windows) {
      detail.append(element("p", w.start_seq + "–" + w.end_seq + " 秒 · " + w.valid_count + " 帧 · 温升 " + fmt(w.slope, 2) + " °C/min · 压差 " + fmt(w.spread) + " mV"));
    }
    box.append(detail);
    return box;
  }
  function trend(points) {
    const box = element("div", null, "ride-trend");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 270 48"); svg.setAttribute("aria-hidden", "true");
    const line = document.createElementNS(svg.namespaceURI, "polyline");
    const max = Math.max(1, ...points.map(p => p.soc));
    line.setAttribute("points", points.map((p, i) => (5 + i * 86) + "," + (44 - 39 * p.soc / max)).join(" "));
    svg.append(line); box.append(element("h4", "按当前能耗推算的剩余电量"), svg);
    box.append(element("small", points.map(p => (p.minute === 0 ? "现在" : p.minute + " 分") + " " + fmt(p.soc, 0) + "%").join("　")));
    return box;
  }
  function ride(pack, run) {
    const id = pack.battery_id, t = pack.rides[0], active = t?.status === "active";
    const box = element("section", null, "mob-section");
    box.append(element("h4", "骑行续航 · 本地仿真"));
    if (pack.severity === "red") {
      box.append(element("p", "安全提醒：当前电池存在高风险预警，真实用车请勿继续骑行或充电，以下仅为离线续航演示。", "ride-safety-warn"));
    }
    const life = pack.aging?.status === "available" ? pack.aging : null;
    const capText = active && t.soh_pct != null
      ? "本次行程按估算健康度 " + fmt(t.soh_pct, 1) + "% 折算可用容量 " + fmt(t.capacity_wh, 1) + " Wh（额定 480 Wh）。"
      : life
        ? "按估算容量健康度 " + fmt(life.soh, 1) + "% 折算可用容量约 " + fmt(480 * life.soh / 100, 1) + " Wh（额定 480 Wh）。"
        : "按额定演示容量 480 Wh 初始化独立放电行程。";
    function button(text, action) {
      const b = element("button", text, "button button-secondary"); b.type = "button";
      b.onclick = () => run(pack, action, loads.get(id) || "city"); return b;
    }
    if (!active) {
      box.append(element("p", capText));
      const start = button("开始模拟骑行", "start"); start.disabled = !(pack.telemetry.soc > 0); box.append(start);
    } else {
      box.append(element("p", capText));
      box.append(element("strong", fmt(t.soc) + "% 剩余电量", "ride-number"));
      box.append(element("p", "已骑 " + fmt(t.km) + " km · " + fmt(t.minutes) + " 分钟"));
      if (t.last) box.append(element("p", fmt(t.last.v, 0) + " V · 放电 " + fmt(t.last.a) + " A · " + fmt(t.last.speed, 0) + " km/h"));
      const f = t.forecast;
      if (f) {
        box.append(element("strong", "预计 " + fmt(f.minutes, 0) + " 分钟 / " + fmt(f.km) + " km", "ride-estimate"));
        box.append(element("p", "近 5 分钟能耗 " + fmt(f.wh_km) + " Wh/km，按观测波动估算 " + fmt(f.low_km) + "–" + fmt(f.high_km) + " km。"));
        const label = element("label", "目的地距离（km）"); const input = element("input"); input.type = "number"; input.min = "0.1"; input.step = "any"; input.inputMode = "decimal"; input.value = destinations.get(id) || ""; label.append(input);
        const note = element("p"); note.setAttribute("aria-live", "polite");
        function check() {
          destinations.set(id, input.value); const km = Number(input.value);
          note.textContent = !(km > 0) ? "输入剩余路程，判断电量是否足够。" : f.low_km == null ? "里程数据不足。" : km <= f.low_km ? "预计可达。" : km <= f.high_km ? "余量较小，可能无法到达。" : "预计续航不足。";
        }
        input.oninput = check; check(); box.append(label, note, trend(f.projection));
      } else box.append(element("p", "等待骑行采样。推进 5 分钟后生成首个预测。"));
      const label = element("label", "下一段工况"); const select = element("select");
      for (const [value, title] of [["city", "城市平路"], ["climb", "上坡高负载"], ["easy", "轻载巡航"]]) select.add(new Option(title, value));
      select.value = loads.get(id) || "city";
      select.onchange = () => {
        loads.set(id, select.value);
        window.dispatchEvent(new CustomEvent("owner-ride-load", { detail: { battery: id, load: select.value } }));
      };
      label.append(select);
      box.append(label, button("推进 5 分钟", "advance"), button("结束行程", "finish"));
    }
    for (const r of pack.rides.filter(r => r.status !== "active")) {
      const d = element("details"); d.append(element("summary", "行程对账 · " + fmt(r.km) + " km / " + fmt(r.minutes) + " 分钟"));
      if (r.comparison) {
        const c = r.comparison;
        d.append(element("p", "第 " + fmt(r.frozen.start_min, 0) + " 分钟冻结预测：还可骑 " + fmt(r.frozen.km) + " km / " + fmt(r.frozen.minutes) + " 分钟。"),
          element("p", "冻结后实际骑行 " + fmt(c.actual_km_after) + " km / " + fmt(c.actual_min_after) + " 分钟。"),
          element("p", "结束电量：预测 " + fmt(c.expected_soc) + "%，实际 " + fmt(r.soc) + "%，误差 " + fmt(c.error_soc_points) + " 个百分点。"),
          element("p", c.range_error_km == null ? "行程提前结束，剩余总里程误差待耗尽行程验证。" : "耗尽里程误差（实际减预测） " + fmt(c.range_error_km) + " km。"));
      } else d.append(element("p", "有效骑行采样不足，未形成可对账预测。"));
      box.append(d);
    }
    const measured = pack.rides.filter(r => r.comparison?.range_error_km != null);
    if (measured.length) box.append(element("p", "最近记录中 " + measured.length + " 次耗尽行程的平均绝对里程误差：" + fmt(measured.reduce((sum, r) => sum + Math.abs(r.comparison.range_error_km), 0) / measured.length) + " km。"));
    return box;
  }
  function blocks(pack, run) {
    const t = pack.telemetry, block = element("div", null, "owner-mobility");
    block.append(element("p", "当前监测 · " + ({ charge: "充电中", idle: "静置" }[t.mode] || "工况未知") + " · 电量 " + fmt(t.soc) + "% · " + fmt(t.temperature) + " °C"));
    if (t.time) block.append(element("small", "采样时间 " + new Date(t.time).toLocaleString("zh-CN")));
    if (pack.rides[0]?.status === "active") block.append(ride(pack, run), outlook(pack));
    else block.append(outlook(pack), ride(pack, run));
    return block;
  }
  return { blocks, clear() { destinations.clear(); loads.clear(); } };
})();
