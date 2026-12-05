"use strict";

/* 在线数据导入对账台（对接 battery_demo/ingest.py）：支持 CSV 与标准库 .xlsx 工作表预览、
 * 列映射/单位确认、10 行抽样对账与 SHA-256 核验提交入库。 */
const importWorkbench = (() => {
  const state = {
    filename: "",
    contentBase64: "",
    preview: null,
    mapping: {},
    units: {},
    sheet: "",
    source: { origin: "", version: "v1.0", obtained_on: "", usage_scope: "教学与链路对账", verified: false },
    committed: null,
    busy: false,
    error: "",
  };

  function readFileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const text = String(reader.result || "");
        const comma = text.indexOf(",");
        resolve(comma >= 0 ? text.slice(comma + 1) : text);
      };
      reader.onerror = () => reject(new Error("读取本地文件失败"));
      reader.readAsDataURL(file);
    });
  }

  function statusLabel(code) {
    return ({
      ready: "就绪（可提交入库）",
      needs_attention: "需人工核对",
      unverified_source: "来源未核实（留在导入区）",
      blocked: "阻断（缺必填列或无有效行）",
    })[code] || code;
  }

  function render(importsList) {
    const p = state.preview;
    const sheets = p?.file?.sheets || [];
    const sheetSelect = sheets.length > 1
      ? `<label class="form-field"><span>Excel 工作表</span><select data-imp-sheet>${sheets.map(s => `<option value="${escapeText(s)}" ${(state.sheet || p.file.sheet_name) === s ? "selected" : ""}>${escapeText(s)}</option>`).join("")}</select></label>`
      : "";
    const unconfirmed = p?.unconfirmed_units || {};
    const unitOverrides = Object.keys(unconfirmed).length
      ? `<div class="subblock"><h3>待确认单位</h3><div class="sandbox-grid">${Object.entries(unconfirmed).map(([field, col]) => `
          <label class="form-field"><span>${shown(field)} ← ${shown(col)}</span>
            <select data-imp-unit="${escapeText(field)}">
              <option value="">请选择确认单位</option>
              <option value="A" ${state.units[field] === "A" ? "selected" : ""}>A</option>
              <option value="mA" ${state.units[field] === "mA" ? "selected" : ""}>mA</option>
              <option value="V" ${state.units[field] === "V" ? "selected" : ""}>V</option>
              <option value="mV" ${state.units[field] === "mV" ? "selected" : ""}>mV</option>
              <option value="℃" ${state.units[field] === "℃" ? "selected" : ""}>℃</option>
              <option value="%" ${state.units[field] === "%" ? "selected" : ""}>%</option>
            </select></label>`).join("")}</div></div>`
      : "";

    const previewCard = p ? (() => {
      const r = p.report;
      const spots = getList(p.spot_check);
      const tone = p.status === "ready" ? "normal" : p.status === "blocked" ? "red" : "yellow";
      const covRows = Object.entries(r.coverage || {}).map(([k, v]) => ({
        cells: [shown(k), v == null ? "未提供（按未知处理）" : percent(v, 1)],
      }));
      const spotRows = spots.map(item => ({
        cells: [
          `第 ${shown(item.source_row)} 行` + (item.sheet_name ? ` (${shown(item.sheet_name)})` : ""),
          shown(item.normalized.battery_id),
          shown(item.normalized.ts),
          `${shown(item.normalized.soc)}% / ${shown(item.normalized.pack_voltage)}V / ${shown(item.normalized.current)}A`,
          Array.isArray(item.normalized.temperatures) ? item.normalized.temperatures.join(", ") + " °C" : "—",
          Array.isArray(item.normalized.cell_voltages) ? `${item.normalized.cell_voltages.length} 串` : "缺单体（压差未知）",
        ],
      }));
      return `<section class="panel">
        ${panelTitle("导入预览与质量报告", `${p.file.name} · SHA-256 ${p.file.sha256.slice(0, 16)}…`, status(tone, statusLabel(p.status)))}
        ${detailRows([
          ["文件编码 / 体积", `${shown(p.file.encoding)} · ${shown(p.file.bytes)} B` + (p.file.sheet_name ? ` · 工作表 ${shown(p.file.sheet_name)}` : "")],
          ["处理记录 / 接受 / 拒绝", `${shown(r.rows)} / ${shown(r.accepted)} / ${shown(r.rejected)}`],
          ["设备数 / 时间范围", `${shown(r.device_count)} 台 · ${shown(r.first_ts)} 至 ${shown(r.last_ts)}`],
          ["采样间隔 (min / med / max)", `${shown(r.sample_interval_seconds?.min)} / ${shown(r.sample_interval_seconds?.median)} / ${shown(r.sample_interval_seconds?.max)} 秒`],
          ["重复率 / 乱序行 / 缺时区行", `${percent(r.duplicate_rate, 2)} / ${shown(r.out_of_order_rows)} / ${shown(r.naive_timestamp_rows)}`],
          ["原因码", p.status_reasons?.length ? p.status_reasons.map(shown).join("、") : "无（全部校验通过）"],
          ["未映射列", p.unmapped_columns?.length ? p.unmapped_columns.map(shown).join("、") : "无"],
        ])}
        ${unitOverrides}
        <div class="subblock"><h3>字段覆盖率</h3>${table(["标准字段", "覆盖率"], covRows, "导入字段覆盖率")}</div>
        ${r.rejected_rows?.length ? `<div class="subblock"><h3>被拒行示例（前 ${r.rejected_rows.length} 行）</h3>${table(["原表行号", "拒绝原因"], r.rejected_rows.slice(0, 15).map(x => ({ cells: [shown(x.row), x.reasons.map(shown).join("、")] })), "被拒行列表")}</div>` : ""}
        <div class="subblock"><h3>抽样对账（${spots.length} 行 · 原表行号 → 规范化值）</h3>
          ${spots.length ? table(["来源位置", "电池", "规范时间 (UTC)", "SOC / 组压 / 电流", "温度探头", "单体电压"], spotRows, "抽样对账表") : '<p class="empty-inline">当前无通过校验的采样行。</p>'}
        </div>
        <div class="form-actions">
          <button type="button" class="button button-primary" data-imp-commit ${p.status !== "ready" || state.busy ? "disabled" : ""}>确认 SHA-256 并提交为独立回放</button>
          ${p.status !== "ready" ? '<small class="hint">仅 ready 状态允许提交入库；请先勾选「来源已核实」并消除阻断/待确认项后重新预览。</small>' : ""}
        </div>
      </section>`;
    })() : "";

    const committedBanner = state.committed ? `<section class="panel">
      ${panelTitle("导入已入库并完成规则分窗", `批次 ${state.committed.import_id} · 回放 ${state.committed.replay.id}`, status("normal", "已入库"))}
      <p>共写入 ${shown(state.committed.row_count)} 帧，覆盖电池：${state.committed.battery_ids.map(idBadge).join(" ")}。导入数据保持独立标记，不覆盖默认仿真回放。</p>
      <div class="form-actions">${mayView("analysis") ? `<a class="button button-primary" href="${routeHref("analysis", { replay: state.committed.replay.id, battery: state.committed.battery_ids[0] })}">在分析工作台查看本次回放</a>` : ""}</div>
    </section>` : "";

    const historyRows = getList(importsList).map(row => ({
      cells: [
        idBadge(row.id),
        `${shown(row.filename)}<br><small>${shown(row.origin || "未填来源")} · ${shown(row.version)}</small>`,
        `${shown(row.battery_count)} 台 / ${shown(row.row_count)} 帧`,
        `${shown(row.imported_by)} · ${dateText(row.created_at)}`,
        mayView("analysis") ? `<a class="button button-secondary" href="${routeHref("analysis", { replay: row.replay_id })}">查看回放</a>` : idBadge(row.replay_id),
      ],
    }));

    return `<div class="stack-grid">
      ${committedBanner}
      <section class="panel">
        ${panelTitle("上传与来源登记", "支持 UTF-8 / GB18030 CSV 与 .xlsx 工作表（零第三方依赖），先预览对账再核实入库。")}
        <form class="form-stack" data-imp-form>
          <label class="form-field"><span>选择数据文件（.csv / .xlsx，≤ 10 MB）</span>
            <input type="file" accept=".csv,.xlsx,.txt" data-imp-file></label>
          ${state.filename ? `<p class="hint">已选择文件：<strong>${shown(state.filename)}</strong></p>` : ""}
          ${sheetSelect}
          <div class="sandbox-grid">
            <label class="form-field"><span>数据来源说明</span><input name="origin" value="${escapeText(state.source.origin)}" placeholder="例如：老师样例 / 固定种子导出"></label>
            <label class="form-field"><span>数据版本</span><input name="version" value="${escapeText(state.source.version)}" placeholder="v1.0"></label>
            <label class="form-field"><span>取得日期</span><input name="obtained_on" value="${escapeText(state.source.obtained_on)}" placeholder="2026-12-05"></label>
            <label class="form-field"><span>使用范围</span><input name="usage_scope" value="${escapeText(state.source.usage_scope)}"></label>
          </div>
          <label class="check-inline"><input type="checkbox" name="verified" ${state.source.verified ? "checked" : ""}><span>我已核实该文件来源、版本与适用范围（未勾选时文件停留在导入预览区）</span></label>
          ${state.error ? `<p class="form-message">${shown(state.error)}</p>` : ""}
          <div class="form-actions">
            <button type="submit" class="button button-primary" ${!state.contentBase64 || state.busy ? "disabled" : ""}>运行预览与质量对账</button>
          </div>
        </form>
      </section>
      ${previewCard}
      <section class="panel">
        ${panelTitle("已登记导入记录", "每次提交均留存 SHA-256、来源元数据与 10 行抽样对账结果。")}
        ${historyRows.length ? table(["导入单号", "文件与来源", "规模", "提交人 / 时间", "操作"], historyRows, "历史导入记录") : '<p class="empty-inline">尚无已提交的外部数据导入记录。</p>'}
      </section>
    </div>`;
  }

  function syncSource(form) {
    if (!form) return;
    state.source = {
      origin: form.elements.origin?.value.trim() || "",
      version: form.elements.version?.value.trim() || "",
      obtained_on: form.elements.obtained_on?.value.trim() || "",
      usage_scope: form.elements.usage_scope?.value.trim() || "",
      verified: Boolean(form.elements.verified?.checked),
    };
  }

  async function runPreview() {
    if (!state.contentBase64 || state.busy) return;
    state.busy = true; state.error = ""; state.committed = null;
    renderContent(true);
    try {
      const units = Object.fromEntries(Object.entries(state.units).filter(([, v]) => v));
      const payload = {
        filename: state.filename,
        content_base64: state.contentBase64,
        mapping: Object.keys(state.mapping).length ? state.mapping : null,
        units: Object.keys(units).length ? units : null,
        sheet: state.sheet || null,
        source: state.source,
      };
      state.preview = await request("/import/preview", { method: "POST", body: payload, timeout: 30000 });
      showToast(`导入预览完成：${statusLabel(state.preview.status)}`);
    } catch (err) {
      state.error = err.message;
      showToast(err.message, true);
    } finally {
      state.busy = false;
      renderContent(true);
    }
  }

  async function runCommit() {
    if (!state.preview || state.preview.status !== "ready" || state.busy) return;
    state.busy = true; state.error = "";
    renderContent(true);
    try {
      const units = Object.fromEntries(Object.entries(state.units).filter(([, v]) => v));
      const res = await request("/import/commit", {
        method: "POST",
        body: {
          sha256: state.preview.file.sha256,
          mapping: Object.keys(state.mapping).length ? state.mapping : null,
          units: Object.keys(units).length ? units : null,
          sheet: state.sheet || null,
          source: state.source,
        },
        timeout: 30000,
      });
      state.committed = res;
      showToast(`导入成功：${res.import_id} → 回放 ${res.replay.id}`);
      await refreshDetails(true);
    } catch (err) {
      state.error = err.message;
      showToast(err.message, true);
    } finally {
      state.busy = false;
      renderContent(true);
    }
  }

  function bind(root) {
    root.addEventListener("change", async (event) => {
      const fileInput = event.target.closest("[data-imp-file]");
      if (fileInput?.files?.[0]) {
        const file = fileInput.files[0];
        state.filename = file.name;
        state.sheet = "";
        state.mapping = {};
        state.units = {};
        state.preview = null;
        state.committed = null;
        state.error = "";
        try {
          state.contentBase64 = await readFileBase64(file);
          if (!state.source.origin) state.source.origin = file.name.replace(/\.[^.]+$/, "");
        } catch (err) {
          state.error = err.message;
        }
        renderContent(true);
        return;
      }
      const sheetSel = event.target.closest("[data-imp-sheet]");
      if (sheetSel) {
        state.sheet = sheetSel.value;
        void runPreview();
        return;
      }
      const unitSel = event.target.closest("[data-imp-unit]");
      if (unitSel) {
        state.units[unitSel.dataset.impUnit] = unitSel.value;
        return;
      }
      const form = event.target.closest("[data-imp-form]");
      if (form) syncSource(form);
    });
    root.addEventListener("submit", (event) => {
      const form = event.target.closest("[data-imp-form]");
      if (!form) return;
      event.preventDefault();
      syncSource(form);
      void runPreview();
    });
    root.addEventListener("click", (event) => {
      if (event.target.closest("[data-imp-commit]")) void runCommit();
    });
  }

  function reset() {
    state.filename = ""; state.contentBase64 = ""; state.preview = null;
    state.mapping = {}; state.units = {}; state.sheet = ""; state.committed = null; state.error = "";
  }

  return { render, bind, reset };
})();
