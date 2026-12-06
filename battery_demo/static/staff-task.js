(() => {
  "use strict";

  const svgNS = "http://www.w3.org/2000/svg";
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const bright = { green: "var(--staff-mint-55)", blue: "var(--staff-sky-64)", yellow: "var(--staff-yellow-66)", orange: "var(--staff-amber-60)",
    red: "var(--staff-red-67)", purple: "var(--staff-violet-79)", unknown: "var(--staff-neutral-74)" };
  const readoutInk = { green: "var(--staff-mint-25)", blue: "var(--staff-sky-32)", yellow: "var(--staff-amber-29)", orange: "var(--staff-amber-33)",
    red: "var(--staff-red-44)", purple: "var(--staff-violet-47)", unknown: "var(--staff-sky-34)" };
  const tones = { ok: "green", watch: "yellow", alert: "red", unknown: "unknown", info: "blue" };
  let active = null;

  function paint(value, fallback) {
    if (typeof value === "string" && /^var\(--staff-[a-z0-9-]+\)$/.test(value)) return value;
    if (Object.hasOwn(bright, value)) return bright[value];
    return typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value) ? value.toLowerCase() : fallback;
  }

  function taskPaint(task) {
    return paint(task.valueColor, bright[tones[task.state]] || bright.blue);
  }

  function node(tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (value !== undefined && value !== null) element.textContent = String(value);
    return element;
  }

  function svgNode(tag, attrs, value) {
    const element = document.createElementNS(svgNS, tag);
    for (const [key, val] of Object.entries(attrs)) element.setAttribute(key, val);
    if (value !== undefined) element.textContent = String(value);
    return element;
  }

  function icon(path, className) {
    const svg = svgNode("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
      "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": true });
    if (className) svg.setAttribute("class", className);
    svg.append(svgNode("path", { d: path }));
    return svg;
  }

  function formatted(value) {
    return value.toLocaleString("zh-CN", { maximumFractionDigits: 3 });
  }

  function categoryChart(task) {
    const values = task.series || [];
    const present = values.filter(Number.isFinite);
    if (!values.length) return node("div", "tp-empty", "当前无分类记录");
    const low = Math.min(0, ...present), high = Math.max(0, ...present);
    const range = high - low || 1;
    const zero = -low / range * 100;
    const chart = node("div", "tp-category-chart");
    chart.setAttribute("role", "list");
    chart.setAttribute("aria-label", (task.metricLabel || task.metric || task.title || "指标") + "分类对照");
    values.forEach((value, index) => {
      const row = node("div", "tp-category-row");
      row.setAttribute("role", "listitem");
      const color = Number.isFinite(value) ? paint(task.categoryColors?.[index], taskPaint(task)) : bright.unknown;
      row.style.setProperty("--tp-category", color);
      const track = node("div", "tp-category-track");
      track.setAttribute("aria-hidden", "true");
      if (Number.isFinite(value)) {
        const fill = node("i", "tp-category-fill");
        const end = (value - low) / range * 100;
        fill.style.left = Math.min(zero, end) + "%";
        fill.style.width = Math.abs(end - zero) + "%";
        track.append(fill);
      }
      if (low < 0) {
        const baseline = node("i", "tp-category-axis");
        baseline.style.left = zero + "%";
        track.append(baseline);
      }
      const label = task.labels?.[index] ?? ("类别 " + (index + 1));
      row.append(node("span", "tp-category-label", label), track,
        node("span", "tp-category-value tp-numeral", Number.isFinite(value) ? formatted(value) : "缺测"));
      chart.append(row);
    });
    return chart;
  }

  function makePlot(task, width) {
    const values = task.series || [];
    const valid = values.filter(Number.isFinite);
    const height = 200;
    const svg = svgNode("svg", { class: "tp-plot", viewBox: "0 0 " + width + " " + height,
      role: "img", "aria-label": (task.metricLabel || task.metric || task.title || "指标") + "趋势，" + valid.length + " 个有效读数" });
    if (!valid.length) return node("div", "tp-empty", task.emptyLabel || "当前时段无有效读数");

    const low = Math.min(...valid), high = Math.max(...valid);
    const span = high - low || Math.abs(high) * .08 || 1;
    const bottom = low - span * .12;
    const top = high + span * .12;
    const axisLabels = Array.from({ length: 4 }, (_, i) => {
      const value = top - i * (top - bottom) / 3;
      return value.toLocaleString("zh-CN", { maximumFractionDigits: span < 1 ? 2 : span < 20 ? 1 : 0 });
    });
    const left = Math.max(32, Math.max(...axisLabels.map(s => s.length)) * 7 + 10);
    const right = width - 12, upper = 14, lower = height - 31;
    const x = i => values.length > 1 ? left + (right - left) * i / (values.length - 1) : (left + right) / 2;
    const y = value => upper + (top - value) * (lower - upper) / (top - bottom);
    const defs = svgNode("defs", {});
    const wash = svgNode("linearGradient", { id: "tp-plot-wash", x1: "0%", y1: "42%", x2: "100%", y2: "65%" });
    for (const [offset, color] of [[0, "var(--staff-neutral-51)"], [.24, "var(--staff-neutral-33)"], [.48, "var(--staff-cyan-29)"], [.73, "var(--staff-cyan-38)"], [1, "var(--staff-cyan-48)"]]) {
      wash.append(svgNode("stop", { offset, "stop-color": color }));
    }
    defs.append(wash);
    svg.append(defs, svgNode("rect", { x: left - 3, y: upper - 7, width: right - left + 11,
      height: lower - upper + 14, rx: 7, fill: "url(#tp-plot-wash)" }));
    axisLabels.forEach((label, i) => {
      const pos = upper + i * (lower - upper) / 3;
      svg.append(svgNode("line", { x1: left, x2: right, y1: pos, y2: pos, stroke: "var(--staff-cyan-95)", "stroke-opacity": .31, "stroke-dasharray": "2 4" }),
        svgNode("text", { x: left - 7, y: pos + 4, class: "tp-axis-text", "text-anchor": "end" }, label));
    });
    const label = i => String(task.labels?.[i] ?? ("窗 " + (i + 1)));
    const maxLabel = Math.max(1, ...values.map((_, i) => label(i).length));
    const count = Math.max(2, Math.min(5, Math.floor((right - left) / (maxLabel * 8 + 16))));
    const indices = new Set(Array.from({ length: count }, (_, i) => Math.round((values.length - 1) * i / (count - 1))));
    indices.forEach(i => {
      const anchor = values.length === 1 ? "middle" : i === 0 ? "start" : i === values.length - 1 ? "end" : "middle";
      svg.append(svgNode("text", { x: x(i), y: height - 6, class: "tp-axis-text", "text-anchor": anchor }, label(i)));
    });

    let path = "", previousValid = false;
    const segments = [];
    const dots = [];
    const finalValidIndex = values.findLastIndex(Number.isFinite);
    const lineColor = paint(task.historyColor, taskPaint(task));
    values.forEach((value, i) => {
      if (Number.isFinite(value)) {
        const color = paint(task.pointColors?.[i], lineColor);
        path += (previousValid ? " L " : " M ") + x(i) + " " + y(value);
        if (previousValid) {
          segments.push(svgNode("line", { x1: x(i - 1), y1: y(values[i - 1]), x2: x(i), y2: y(value),
            stroke: color, "stroke-width": 2.9, "stroke-linecap": "round" }));
        }
        if (i === finalValidIndex) dots.push(svgNode("circle", { cx: x(i), cy: y(value), r: 7.2,
          fill: "var(--staff-yellow-72)", "fill-opacity": .30, stroke: "var(--staff-yellow-83)", "stroke-opacity": .6 }));
        dots.push(svgNode("circle", { cx: x(i), cy: y(value), r: i === finalValidIndex ? 4.1 : 2.4,
          fill: i === finalValidIndex ? "var(--staff-yellow-71)" : color, stroke: i === finalValidIndex ? "var(--staff-neutral-100)" : "var(--staff-cyan-20)", "stroke-width": 1.2 }));
        previousValid = true;
      } else {
        previousValid = false;
      }
    });
    svg.append(svgNode("path", { d: path, fill: "none", stroke: "var(--staff-sky-18)", "stroke-opacity": .92, "stroke-width": 5,
      "stroke-linecap": "round", "stroke-linejoin": "round" }),
      ...segments, ...dots);
    return svg;
  }

  function frontFace(task) {
    const front = node("section", "tp-face tp-front");
    front.setAttribute("aria-label", "详细图表");
    const reading = node("div", "tp-reading");
    const values = task.series || [];
    const current = values.at(-1);
    const label = task.metricLabel || task.metric || task.title || "指标";
    const categories = task.categories === true || task.kind === "bars";
    if (!values.length && task.emptyLabel) {
      front.append(node("div", "tp-empty", task.emptyLabel));
      return { front, observer: null };
    }
    if (task.kind === "snapshot") {
      front.classList.add("tp-snapshot");
      reading.append(node("span", "tp-reading-label", label),
        node("strong", "tp-readout tp-numeral", Number.isFinite(current) ? formatted(current) : "未知"));
      if (Number.isFinite(current) && task.unit) reading.append(node("span", "tp-unit", task.unit));
      const meta = node("div", "tp-snapshot-meta", "本窗快照" + (task.labels?.at(-1) ? " · " + task.labels.at(-1) : ""));
      front.append(reading, meta);
      return { front, observer: null };
    }
    if (categories) {
      reading.append(node("span", "tp-reading-label", "参与对照"),
        node("strong", "tp-readout tp-numeral", values.length), node("span", "tp-unit", "个类别"));
    } else {
      reading.append(node("span", "tp-reading-label", "末次读数 · " + label),
        node("strong", "tp-readout tp-numeral", Number.isFinite(current) ? formatted(current) : "未知"));
      if (Number.isFinite(current) && task.unit) reading.append(node("span", "tp-unit", task.unit));
    }
    const meta = node("div", "tp-chart-meta");
    const missing = values.length - values.filter(Number.isFinite).length;
    meta.append(node("span", "", label + (task.unit ? " / " + task.unit : "")),
      node("span", "", missing ? "缺测 " + missing + (categories ? " 项" : " 个窗口") : values.length + " 个读数"));
    if (categories) {
      front.append(reading, categoryChart(task), meta);
      return { front, observer: null };
    }
    let plot = makePlot(task, 500);
    front.append(reading, plot, meta);
    const observer = new ResizeObserver(entries => {
      const width = Math.max(180, Math.round(entries[0].contentRect.width));
      const next = makePlot(task, width);
      plot.replaceWith(next);
      plot = next;
    });
    observer.observe(front);
    return { front, observer };
  }

  function dataTable(title, columns, rows, showCaption) {
    const table = node("table");
    if (showCaption) table.append(node("caption", "tp-table-name", title));
    else table.setAttribute("aria-label", title);
    const header = table.createTHead().insertRow();
    columns.forEach(label => {
      const th = node("th", "", label);
      th.scope = "col";
      header.append(th);
    });
    const body = table.createTBody();
    rows.forEach(values => {
      const row = body.insertRow();
      for (const value of values) row.append(node("td", "", value ?? "缺测"));
    });
    return table;
  }

  function backFace(task) {
    const back = node("section", "tp-face tp-back");
    back.setAttribute("aria-label", "完整数据");
    const wrap = node("div", "tp-table-scroll");
    wrap.tabIndex = 0;
    wrap.setAttribute("role", "region");
    wrap.setAttribute("aria-label", "完整数据表，可滚动");
    const usesRows = Array.isArray(task.rows);
    const columns = Array.isArray(task.columns) && task.columns.length ? task.columns : [task.categories || task.kind === "bars" ? "类别" : "窗口", (task.metricLabel || task.metric || "读数") + (task.unit ? " / " + task.unit : "")];
    const rows = usesRows ? task.rows : (task.series || []).map((v, i) => [task.labels?.[i] ?? i + 1, Number.isFinite(v) ? formatted(v) : "缺测"]);
    const extras = (task.tables || []).filter(t => Array.isArray(t.columns) && Array.isArray(t.rows));
    const groups = [{ title: task.tableTitle || task.title || "任务数据", columns, rows }, ...extras];
    for (const group of groups) wrap.append(dataTable(group.title, group.columns, group.rows, groups.length > 1));
    const total = groups.reduce((sum, group) => sum + group.rows.length, 0);
    const countLabel = groups.length > 1 ? groups.length + " 张表 · " : "";
    back.append(wrap, node("div", "tp-count", countLabel + "共 " + total + " 条记录"));
    return back;
  }

  function analysisPanel(task) {
    const aside = node("aside", "tp-analysis");
    const heading = node("div", "tp-analysis-heading");
    const label = task.analysisLabel || "本地研判摘要";
    const origin = "本地规则与当前回放数据";
    heading.append(icon("M2 13h4l3-7 4 13 3-10 2 4h4", "tp-glyph"), node("h3", "", label));
    aside.append(heading, node("p", "tp-preview-note", origin),
      node("p", "tp-analysis-copy", task.analysis || "此任务尚无研判摘要。"));
    if (task.checks?.length) {
      const evidence = node("div", "tp-evidence");
      const list = node("ul");
      task.checks.forEach(text => list.append(node("li", "", text)));
      evidence.append(node("strong", "", "建议核查"), list);
      aside.append(evidence);
    }
    if (task.source) aside.append(node("div", "tp-source", "依据 · " + task.source));
    return aside;
  }

  function setFace(state, face) {
    const data = face === "data";
    state.stage.dataset.face = face;
    state.graphButton.setAttribute("aria-pressed", String(!data));
    state.dataButton.setAttribute("aria-pressed", String(data));
    state.front.inert = data;
    state.back.inert = !data;
    state.front.setAttribute("aria-hidden", String(data));
    state.back.setAttribute("aria-hidden", String(!data));
  }

  function framesFor(source, target) {
    const dx = source.left + source.width / 2 - (target.left + target.width / 2);
    const dy = source.top + source.height / 2 - (target.top + target.height / 2);
    const sx = Math.max(.02, source.width / target.width);
    const sy = Math.max(.02, source.height / target.height);
    return [
      { transform: "translate(" + dx + "px," + dy + "px) scale(" + sx + "," + sy + ")", borderRadius: "35px 48px 32px 42px", opacity: .76, boxShadow: "0 6px 20px var(--staff-neutral-17-a15)", offset: 0 },
      { transform: "translate(" + dx * .015 + "px," + dy * .015 + "px) scale(1.006,1.009)", borderRadius: "23px 24px 26px 22px", opacity: 1, boxShadow: "0 38px 105px -15px var(--staff-neutral-15-a38)", offset: .8 },
      { transform: "translate(0,0) scale(1)", borderRadius: "25px", opacity: 1, boxShadow: "0 32px 100px -20px var(--staff-neutral-15-a33)", offset: 1 }
    ];
  }

  function liveSource(state) {
    if (state.source?.isConnected) return state.source;
    if (location.href !== state.url) return null;
    const scope = document.getElementById(state.scopeId);
    if (!scope) return null;
    const cards = [scope, ...scope.querySelectorAll(".pv-task")];
    return cards.find(card => card.matches(".pv-task")
      && (state.cardKey ? card.dataset.kpiKey === state.cardKey
        : card.querySelector(".pv-open")?.getAttribute("aria-label") === state.openerLabel));
  }

  function restoreFocus(state, attempts = 0) {
    if (active || location.href !== state.url) return;
    const card = liveSource(state);
    const target = state.focusTarget?.isConnected ? state.focusTarget : card?.querySelector(".pv-open");
    if (target) target.focus({ preventScroll: true });
    else if (state.openerLabel && attempts < 4 && document.activeElement === document.body) {
      requestAnimationFrame(() => restoreFocus(state, attempts + 1));
    }
  }

  function finish(state) {
    if (active !== state) return;
    state.observer?.disconnect();
    if (state.dialog.open) state.dialog.close();
    state.dialog.remove();
    active = null;
    restoreFocus(state);
  }

  function close(state) {
    if (state.closing || active !== state) return;
    state.closing = true;
    state.dialog.classList.remove("tp-arriving");
    state.dialog.classList.add("tp-closing");
    if (reduced.matches || !state.dialog.animate) return finish(state);
    if (state.animation?.playState === "running") {
      state.animation.reverse();
      state.animation.onfinish = () => finish(state);
      return;
    }
    const rect = liveSource(state)?.getBoundingClientRect() || state.sourceRect;
    const animation = state.dialog.animate(framesFor(rect, state.dialog.getBoundingClientRect()), {
      direction: "reverse", duration: 235, easing: "cubic-bezier(.18,.65,.26,1)", fill: "both"
    });
    animation.onfinish = () => finish(state);
  }

  window.openTaskPanel = function openTaskPanel(sourceElement, task) {
    if (!task || active) return;
    const dialog = node("dialog", "tp-dialog");
    dialog.setAttribute("aria-labelledby", "tp-task-title");
    dialog.setAttribute("closedby", "closerequest");
    const source = sourceElement?.closest(".pv-task") || sourceElement;
    const opener = source?.querySelector(".pv-open");
    const focusTarget = opener || (source?.matches("button, a[href], [tabindex]") ? source : document.activeElement);
    const sourceRect = source?.getBoundingClientRect() || new DOMRect(innerWidth / 2 - 25, innerHeight / 2 - 25, 50, 50);
    const head = node("header", "tp-head");
    const title = node("h2", "", task.title || "任务详情");
    title.id = "tp-task-title";
    title.tabIndex = -1;
    const meta = node("div", "tp-meta");
    const stateLabels = { ok: "正常", watch: "关注", alert: "告警", unknown: "数据不足", info: "业务指标" };
    for (const [value, css] of [[task.role, ""], [task.id, "tp-id"], [task.subtitle, ""], [stateLabels[task.state] || task.state, ""]]) {
      if (value) meta.append(node("span", css, value));
    }
    head.append(title, meta);
    const layout = node("div", "tp-layout");
    const data = node("section", "tp-data");
    const controls = node("div", "tp-controls");
    const tabs = node("div", "tp-tabs");
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "任务面板视图");
    const graphButton = node("button", "", "图表");
    const dataButton = node("button", "", "完整数据");
    tabs.append(graphButton, dataButton);
    controls.append(node("h3", "", "任务数据"), tabs);
    const stage = node("div", "tp-stage");
    const faces = node("div", "tp-faces");
    const { front, observer } = frontFace(task);
    const back = backFace(task);
    faces.append(front, back);
    stage.append(faces);
    data.append(controls, stage);
    layout.append(data, analysisPanel(task));
    const footer = node("footer", "tp-foot");
    const collapse = node("button", "tp-close");
    collapse.append(icon("M3 3l7 7M10 4v6H4m17 11l-7-7m0 6v-6h6"), document.createTextNode("收回面板"));
    collapse.type = "button";
    footer.append(collapse);
    dialog.append(head, layout, footer);
    const color = taskPaint(task);
    const tone = Object.keys(bright).find(name => bright[name] === color);
    dialog.style.setProperty("--tp-readout", readoutInk[tone] || "var(--staff-sky-28)");
    dialog.style.setProperty("--tp-plot", paint(task.historyColor, color));
    const state = { dialog, front, back, stage, graphButton, dataButton, observer, source, sourceRect, focusTarget,
      url: location.href, scopeId: source?.closest("[id]")?.id, cardKey: source?.dataset.kpiKey,
      openerLabel: opener?.getAttribute("aria-label") };
    active = state;
    graphButton.onclick = () => setFace(state, "chart");
    dataButton.onclick = () => setFace(state, "data");
    collapse.onclick = () => close(state);
    dialog.addEventListener("cancel", event => { event.preventDefault(); close(state); });
    dialog.addEventListener("close", () => finish(state), { once: true });
    setFace(state, "chart");
    document.body.append(dialog);
    dialog.showModal();
    title.focus({ preventScroll: true });
    if (!reduced.matches && dialog.animate) {
      dialog.classList.add("tp-arriving");
      state.animation = dialog.animate(framesFor(sourceRect, dialog.getBoundingClientRect()), {
        duration: 340, easing: "cubic-bezier(.18,.65,.26,1)"
      });
      state.animation.onfinish = () => dialog.classList.remove("tp-arriving");
    }
  };
})();
