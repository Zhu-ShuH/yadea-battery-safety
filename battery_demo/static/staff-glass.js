/* Preview layer for the existing /console. Native filters, forms and routes keep their handlers. */
(() => {
  "use strict";
  const board = document.getElementById("staff-board");
  if (!board) return;
  const workspace = document.getElementById("workspace");
  const rail = document.getElementById("asset-column");
  const list = document.getElementById("asset-list");
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  const desktop = matchMedia("(min-width: 1051px)");
  const hover = matchMedia("(hover: hover) and (pointer: fine)");
  const iconPaths = {
    layers: '<path d="m3 8 9-5 9 5-9 5-9-5Zm0 4 9 5 9-5M3 16l9 5 9-5"/>',
    chevron: '<path d="m9 5 7 7-7 7"/>',
    expand: '<path d="M14 4h6v6m0-6-7 7M10 20H4v-6m0 6 7-7"/>',
    swap: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M11 5v14"/>',
    battery: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 10v4M7 10v4m4-4v4"/>',
    activity: '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
    alert: '<path d="m10.3 4.6-8 13.8A1.7 1.7 0 0 0 3.8 21h16.4a1.7 1.7 0 0 0 1.5-2.6l-8-13.8a2 2 0 0 0-3.4 0Z"/><path d="M12 9v5m0 3v.1"/>',
    tickets: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4m8-4v4M8 11h8m-8 4h5"/>',
    note: '<path d="M5 3h12l3 3v15H5zM8 9h8m-8 4h7m-7 4h4"/>',
    user: '<circle cx="12" cy="8" r="3"/><path d="M5 20a7 7 0 0 1 14 0"/>',
    arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>'
  };
  const icon = name => '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' + iconPaths[name] + '</svg>';
  const cardSelector = ".staff-kpis > div, .status-strip > div, .board-card:not(#asset-column), .panel:not(#staff-access)";
  document.body.classList.add("pv");

  const tools = document.createElement("div");
  tools.className = "pv-tools";
  const topbar = document.querySelector(".topbar");
  topbar.insertBefore(tools, document.getElementById("staff-ticker").nextSibling);
  const materialToggle = document.createElement("button");
  // The masked rim samples the pixels underneath it. The data and text stay on a flat plane.
  const optics = document.createElementNS("http://www.w3.org/2000/svg","svg");
  optics.setAttribute("width","0");
  optics.setAttribute("height","0");
  optics.setAttribute("aria-hidden","true");
  optics.style.position = "absolute";
  optics.innerHTML = '<defs><filter id="pv-lens-edge" color-interpolation-filters="sRGB"><feTurbulence type="fractalNoise" baseFrequency=".012 .04" numOctaves="1" seed="7" result="surface"/><feDisplacementMap in="SourceGraphic" in2="surface" scale="13" xChannelSelector="R" yChannelSelector="G"/></filter></defs>';
  document.body.append(optics);
  materialToggle.type = "button";
  materialToggle.className = "pv-material";
  tools.prepend(materialToggle);
  let material = new URLSearchParams(location.search).get("glass");
  try { material ??= sessionStorage.getItem("pv-material"); } catch {}
  function setMaterial(next) {
    material = next === "frost" ? "frost" : "liquid";
    document.body.dataset.glass = material;
    materialToggle.textContent = material === "liquid" ? "液态玻璃" : "毛玻璃";
    materialToggle.setAttribute("aria-pressed",String(material === "liquid"));
    materialToggle.ariaLabel = materialToggle.title = material === "liquid" ? "切换为毛玻璃" : "切换为液态玻璃";
    try { sessionStorage.setItem("pv-material",material); } catch {}
  }
  setMaterial(material);
  materialToggle.onclick = () => {
    setMaterial(material === "liquid" ? "frost" : "liquid");
    const url = new URL(location.href);
    url.searchParams.set("glass",material);
    history.replaceState(null,"",url);
  };
  let glintFrame = 0;
  let litSurface;
  document.addEventListener("pointermove",event => {
    if (material !== "liquid" || reduce.matches || !hover.matches) return;
    cancelAnimationFrame(glintFrame);
    const surface = event.target.closest(".pv-task,.replay,.tp-dialog,.pv-rail");
    const {clientX,clientY} = event;
    glintFrame = requestAnimationFrame(() => {
      if (surface !== litSurface) litSurface?.style.removeProperty("--glint-x");
      litSurface = surface;
      if (!surface) return;
      const bounds = surface.getBoundingClientRect();
      surface.style.setProperty("--glint-x",((clientX-bounds.left)/bounds.width*100).toFixed(1)+"%");
      surface.style.setProperty("--glint-y",((clientY-bounds.top)/bounds.height*100).toFixed(1)+"%");
    });
  },{passive:true});

  // Extend the original asset column and its live, searchable list in place.
  rail.classList.add("pv-rail");
  const railHead = rail.querySelector("h2");
  const railCount = document.getElementById("asset-count");
  const railToggle = document.createElement("button");
  railToggle.type = "button";
  railToggle.id = "rail-toggle";
  railToggle.setAttribute("aria-controls", "asset-list");
  railToggle.innerHTML = '<span class="pv-rail-icon">' + icon("layers") + '</span><span class="pv-rail-name">资产清单</span><span class="pv-caret">' + icon("chevron") + '</span>';
  railHead.replaceChildren(railToggle);
  const listHead = document.createElement("div");
  listHead.className = "pv-list-head";
  listHead.append("回放资产", railCount);
  const frame = document.createElement("div");
  frame.className = "pv-list-frame";
  list.before(listHead, frame);
  const highlight = document.createElement("div");
  highlight.className = "pv-asset-highlight";
  frame.append(highlight, list);
  const note = document.createElement("button");
  note.type = "button";
  note.className = "pv-note";
  note.innerHTML = '<span class="pv-note-icon">' + icon("note") + '</span><strong>值班交接</strong><span class="pv-note-arrow">' + icon("arrow") + '</span><small></small>';
  rail.append(note);
  let pinned = desktop.matches;
  let peek = false;
  let suppress = false;
  let hoverTimer;
  function showRail() {
    const open = pinned || peek;
    rail.dataset.open = String(open);
    board.dataset.railOpen = String(open);
    railToggle.setAttribute("aria-expanded", String(open));
    railToggle.title = railToggle.ariaLabel = open ? "收起资产清单" : "展开资产清单";
    queueHighlight();
  }
  railToggle.onclick = () => {
    clearTimeout(hoverTimer);
    pinned = !pinned;
    suppress = !pinned;
    peek = false;
    showRail();
  };
  rail.addEventListener("pointerenter", () => {
    if (!hover.matches || pinned || suppress) return;
    hoverTimer = setTimeout(() => { peek = true; showRail(); }, 85);
  });
  rail.addEventListener("pointerleave", () => {
    clearTimeout(hoverTimer);
    peek = false;
    suppress = false;
    showRail();
  });
  desktop.addEventListener("change", e => { pinned = e.matches; peek = false; showRail(); });
  function moveHighlight() {
    const active = list.querySelector('a[aria-current="true"]');
    if (!active || !frame.offsetHeight) { highlight.hidden = true; return; }
    const rect = active.getBoundingClientRect(), outer = frame.getBoundingClientRect();
    highlight.hidden = false;
    highlight.style.top = "0";
    highlight.style.height = rect.height + "px";
    highlight.style.left = "0";
    highlight.style.width = rect.width + "px";
    highlight.style.transform = "translate(" + (rect.left - outer.left) + "px," + (rect.top - outer.top) + "px)";
  }
  let highlightTick;
  function queueHighlight() {
    cancelAnimationFrame(highlightTick);
    highlightTick = requestAnimationFrame(moveHighlight);
  }
  list.addEventListener("scroll", () => {
    highlight.classList.add("pv-scrolling");
    moveHighlight();
    clearTimeout(list._pvScrollEnd);
    list._pvScrollEnd = setTimeout(() => highlight.classList.remove("pv-scrolling"), 100);
  }, {passive: true});
  new ResizeObserver(queueHighlight).observe(frame);
  showRail();
  function updateNote() {
    if (!app.data?.counts) return;
    const {red, yellow, open_tickets} = app.data.counts;
    const line = red + " 红警 · " + yellow + " 黄警 · " + open_tickets + " 张待结工单";
    const small = note.querySelector("small");
    if (small.textContent !== line) small.textContent = line;
    note.ariaLabel = "值班交接，" + line;
  }
  note.onclick = () => {
    const source = document.querySelector('[data-kpi-key="batteries"]');
    if (!source) return;
    const task = StaffVisuals.taskFor(source);
    const {red, yellow, open_tickets} = app.data.counts;
    task.title = "值班交接";
    task.analysis = "当前回放有 " + red + " 包处于红警，" + yellow + " 包处于黄警。售后还有 " + open_tickets + " 张待结工单。";
    task.tables = [...(task.tables || []), {title:"值班统计",columns:["项目","计数"],
      rows:[["红警电池",red+" 包"],["黄警电池",yellow+" 包"],["待结工单",open_tickets+" 张"]]}];
    openTaskPanel(note, task);
  };


  const previous = new Map();
  const prepared = new WeakSet();
  const entered = new Set();
  const instrumentFrames = new WeakMap();
  let lastObservation = "";
  function animateInstruments() {
    const telemetry = document.getElementById("telemetry-column");
    const pack = app.data?.selected;
    if (reduce.matches || app.route.view !== "analysis" || !pack || telemetry.hidden) return;
    const frameKey = [app.data.replay.id, pack.battery_id, app.data.replay.completed_windows].join("/");
    const matrix = telemetry.querySelector(".cell-matrix");
    if (!matrix || lastObservation === frameKey) return;
    lastObservation = frameKey;
    Array.from(matrix.children).forEach((cell,i) => {
      cell.animate([{opacity:.45,translate:"0 3px"},{opacity:1,translate:"0 0"}],
        {duration:230,delay:Math.min(i,15)*14,easing:"ease-out",fill:"backwards"});
    });
    const ring = telemetry.querySelector(".ring-fill");
    const value = telemetry.querySelector(".soh-ring strong");
    if (!ring || !value || !value.textContent.includes("%")) return;
    const end = Number(ring.getAttribute("stroke-dashoffset"));
    if (!Number.isFinite(end)) return;
    const start = instrumentFrames.get(telemetry) ?? Number(ring.getAttribute("stroke-dasharray"));
    instrumentFrames.set(telemetry,end);
    if (Number.isFinite(start) && start !== end)
      ring.animate([{strokeDashoffset:start},{strokeDashoffset:end}],{duration:680,easing:"cubic-bezier(.17,.74,.25,1)"});
  }
  const kpiInfo = {
    batteries: ["battery", "blue", "包"], yellow: ["activity", "watch", "包"],
    red: ["alert", "danger", "包"], open_tickets: ["tickets", "purple", "张"]
  };
  function enhanceNumber(card, node, title) {
    if (!node || !/^-?\d+(\.\d+)?$/.test(node.textContent.trim())) return;
    const target = node.textContent.trim();
    const value = Number(target), key = app.route.view + "/" + title;
    const start = previous.get(key) ?? 0;
    previous.set(key, value);
    if (reduce.matches || start === value) return;
    const decimals = (target.split(".")[1] || "").length;
    const begins = performance.now();
    node.setAttribute("aria-label", target);
    function tick(t) {
      if (!node.isConnected || reduce.matches) { node.textContent = target; return; }
      const f = Math.min(1, (t - begins) / 590);
      node.textContent = f === 1 ? target : (start + (value - start) * (1 - Math.pow(1 - Math.max(f,0), 3))).toFixed(decimals);
      if (f < 1) requestAnimationFrame(tick);
    }
    tick(begins);
  }
  function prepareCards() {
    for (const card of board.querySelectorAll(cardSelector)) {
      if (prepared.has(card) && card.querySelector(".pv-open")) continue;
      const metric = card.matches(".staff-kpis > div, .status-strip > div");
      const heading = card.querySelector(metric ? "small" : "h2");
      if (!heading) continue;
      const title = heading.firstChild?.textContent.trim() || heading.textContent.trim();
      const action = document.createElement("button");
      action.type = "button";
      action.className = "pv-open";
      action.title = action.ariaLabel = "展开" + title + "任务面板";
      const key = card.dataset.kpiKey, info = kpiInfo[key];
      action.innerHTML = icon(info?.[0] || "expand");
      if (metric) {
        const number = card.querySelector("b, .eyed-number");
        const tone = info?.[1] || ["blue","teal","watch","purple"][Array.from(card.parentNode.children).indexOf(card) % 4];
        card.dataset.tone = (key === "yellow" || key === "red") && Number(number?.textContent) === 0 ? "teal" : tone;
        if (info && number) number.dataset.unit = info[2];
        card.append(action);
        enhanceNumber(card, number, title);
      } else {
        (heading.closest(".panel-head") || heading).append(action);
        const focusBlocks = {"核查工单":"service", "批次调查":"quality", "独立留出与实验归档":"engineering"};
        if (Object.hasOwn(focusBlocks,title)) card.dataset.pvBlock = focusBlocks[title];
      }
      prepared.add(card);
      card.classList.add("pv-task");
      const entranceKey = app.route.view + "/" + title;
      if (!entered.has(entranceKey) && !reduce.matches) {
        const column = card.closest("#work-column") ? 1 : 0;
        const position = metric ? Array.from(card.parentElement.children).indexOf(card) : 4 + column;
        card.animate([{opacity:.5,translate:"0 6px"},{opacity:1,translate:"0 0"}],
          {duration:300,delay:Math.min(6, position) * 45,easing:"cubic-bezier(.17,.72,.28,1)",fill:"backwards"});
        entered.add(entranceKey);
      }
    }
  }
  const nativeInteractive = "button,a,input,select,textarea,summary,label,form,canvas,[data-tip-title]";
  board.addEventListener("click", e => {
    const expand = e.target.closest(".pv-open");
    const card = e.target.closest(".pv-task");
    if (!card || (!expand && (e.target.closest(nativeInteractive) || getSelection()?.toString()))) return;
    if (!window.StaffVisuals) return;
    if (expand) expand.focus({preventScroll:true});
    openTaskPanel(card, StaffVisuals.taskFor(card));
  });
  let frameId;
  function alignBusinessCards() {
    if (board.dataset.layout !== "workspace") return;
    // Keep paired cards in one row. Let the last card before a full-width section span both tracks.
    let unpaired = null;
    for (const item of document.getElementById("view-content").children) {
      if (item.classList.contains("panel")) {
        item.removeAttribute("data-pv-wide");
        unpaired = unpaired ? null : item;
      } else if (unpaired) {
        unpaired.dataset.pvWide = "true";
        unpaired = null;
      }
    }
    if (unpaired) unpaired.dataset.pvWide = "true";
  }
  function update() {
    if (!app.data || app.staffLocked) return;
    updateNote();
    prepareCards();
    alignBusinessCards();
    window.StaffVisuals?.enhanceTelemetry();
    animateInstruments();
    queueHighlight();
  }
  function schedule() {
    cancelAnimationFrame(frameId);
    frameId = requestAnimationFrame(update);
  }
  // Observe native rerenders, not the text frames of the counters.
  new MutationObserver(records => {
    if (records.some(r => !r.target.closest?.(".pv-open,.pv-scenes,.pv-note") &&
      [...r.addedNodes, ...r.removedNodes].some(n => n.nodeType === 1))) schedule();
  }).observe(workspace, {childList:true, subtree:true});
  addEventListener("battery:staff-locked", () => {
    document.querySelector(".tp-dialog[open]")?.close();
    note.querySelector("small").textContent = "";
    note.ariaLabel = "值班交接";
    previous.clear();
    entered.clear();
  });
  addEventListener("hashchange", schedule);
  schedule();
})();
