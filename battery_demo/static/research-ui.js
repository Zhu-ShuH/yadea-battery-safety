"use strict";

const researchGate = {met: "达到预设目标", not_met: "未达到目标", insufficient_evidence: "配对样本不足"};
const researchChoice = {collect_more: "继续收证", abandon: "放弃候选", internal_review: "提交内部复核"};

function researchOptions(values, selected) {
  return [...new Set(values)].map(value =>
    `<option value="${escapeText(value)}" ${value === selected ? "selected" : ""}>${escapeText(value)}</option>`).join("");
}

function researchReplay(quality) {
  return `<label class="form-field"><span>调查回放</span><select class="research-replay">
    ${quality.replay_choices.map(r => `<option value="${escapeText(r.id)}" ${r.id === quality.replay_id ? "selected" : ""}>
      ${escapeText(r.label)} · ${escapeText(r.id)}</option>`).join("")}</select></label>`;
}

document.addEventListener("change", event => {
  if (event.target.matches(".research-replay")) location.hash = routeHref(app.route.view, {replay: event.target.value});
});

const researchMessage = '<p class="form-message" role="status" hidden></p>';

function researchQuality(quality) {
  if (!quality?.replay_id) return "";
  const metadata = Object.entries(quality.metadata || {});
  const values = field => metadata.filter(([, data]) => data[field].verified).map(([, data]) => data[field].value);
  const batches = [...new Set(values("batch"))];
  const scopes = quality.investigations || [];
  const metaForm = quality.source_kind === "imported" ? `<details><summary>核实型号、批次和固件来源</summary>
    <form class="form-stack" data-form="research-metadata" data-id="${escapeText(quality.replay_id)}">
    <label class="form-field"><span>电池</span><select name="battery_id">${researchOptions(metadata.map(([bid]) => bid))}</select></label>
    <label class="form-field"><span>核实字段</span><select name="field"><option value="model">型号</option>
    <option value="batch">批次</option><option value="firmware">固件</option></select></label>
    <label class="form-field"><span>核实值</span><input name="value" required maxlength="100"></label>
    <label class="form-field"><span>可回查的授权资料来源</span><input name="source" required maxlength="400"></label>
    <button class="button button-secondary">保存核实来源</button>${researchMessage}</form>
    ${table(["电池", "型号", "批次", "固件"], metadata.map(([id,d]) => ({cells:[shown(id),
      ...["model","batch","firmware"].map(k => d[k].verified ? shown(d[k].value) + " · " + shown(d[k].source) : "待核实")]})), "资料核实情况")}
    </details>` : "";
  const compareForm = batches.length >= 2 ? `<form class="form-stack" data-form="research-investigation" data-id="${escapeText(quality.replay_id)}">
    <div class="sandbox-grid">${[["model","型号",values("model")],["firmware","固件",values("firmware")],
      ["batch","目标批次",batches],["baseline_batch","对照批次",batches]].map(([name,title,opts]) =>
        `<label class="form-field"><span>${title}</span><select name="${name}">${researchOptions(opts, opts[name === "baseline_batch" ? 1 : 0])}</select></label>`).join("")}
    <label class="form-field"><span>起始窗口（含，从 0 计）</span><input name="start_window" type="number" required min="0" value="0"></label>
    <label class="form-field"><span>截止窗口（不含）</span><input name="end_window" type="number" required min="1" max="${Number(quality.observed_window_range[1])}" value="${Number(quality.observed_window_range[1])}"></label></div>
    <button class="button button-primary">保存可复算的调查快照</button>${researchMessage}</form>` :
    '<p class="empty-inline">需要有已核实型号、批次和固件的两个批次才能建立调查。</p>';
  const list = scopes.map(q => `<details><summary>${shown(q.id)} · ${shown(q.groups[0].batch)} 对 ${shown(q.groups[1].batch)}</summary>
    <p>同型号 ${shown(q.model)} · 固件 ${shown(q.firmware)} · 充电窗 [${q.window_range.join(", ")})。</p>
    ${table(["批次","登记","纳入","红警电池","人工确认","有效窗口不足"],q.groups.map(g=>({cells:[
      shown(g.batch),g.registered,g.observed,g.affected,g.confirmed,g.excluded.length]})), "冻结的观察分母")}
    <p>红警率差 ${q.difference === null ? "无法计算" : (q.difference*100).toFixed(1)+" 个百分点"}。
    待补材料有 ${q.supplementary.feedback} 条反馈、${q.supplementary.attachments} 张图片、${q.supplementary.shadow_leads} 条影子线索。</p>
    <form class="form-stack" data-form="research-case" data-id="${escapeText(q.id)}">
      <label class="form-field"><span>待核查假设</span><input name="hypothesis" required maxlength="1500"></label>
      <label class="form-field"><span>负责人</span><input name="owner" required maxlength="100"></label>
      <label class="form-field"><span>计划复验措施</span><input name="action" required maxlength="1500"></label>
      <button class="button button-secondary">转研发改进单</button>${researchMessage}</form></details>`).join("");
  return `<section class="panel">${panelTitle("批次调查", "比较同型号、同固件在相同充电观察期内的去重电池。")}
    ${researchReplay(quality)}${metaForm}${compareForm}${list}</section>`;
}

function researchEngineering(details, quality, dashboard) {
  if (!quality || !details) return "";
  const h = dashboard?.new_holdout;
  const summary = h ? `<p>${h.run_count} 次独立仿真，首次红警前 ${h.scored}/${h.eligible} 个候选窗口可评分。</p>
    ${table(["模型","提前命中 / 完整事件","误报事件 / 有效小时","配对数","中位提前增益","P10 提前增益"],
      Object.entries(h.models).map(([id,m])=>({cells:[shown(id),`${m.event_hits}/${m.event_denominator}`,
        `${m.false_events} / ${fixed(m.valid_charge_hours,2)} h`,m.paired_events,`${shown(m.paired_median_gain_seconds)} s`,
        `${shown(m.paired_p10_gain_seconds)} s`]})), "未见根种子实验")}` : "";
  const cases = details.improvements.filter(c => c.investigation_id);
  const forms = cases.map(c => `<details ${cases.length === 1 ? "open" : ""}><summary>${shown(c.id)} · 调查 ${shown(c.investigation_id)}</summary>
    <form class="form-stack" data-form="research-experiment" data-id="${escapeText(c.id)}">
    <div class="sandbox-grid"><label class="form-field"><span>候选模型（对照为冻结逻辑回归）</span><select name="candidate">
      ${researchOptions(Object.keys(h?.models || {}).filter(id=>id !== h?.baseline), "p1-logit-v3-cross")}</select></label>
    <label class="form-field"><span>最少配对事件</span><input name="min_paired" type="number" min="1" max="10000" value="20" required></label>
    <label class="form-field"><span>中位提前量至少增加（秒）</span><input name="min_lead_gain_seconds" type="number" min="30" max="120" value="30" required></label>
    <label class="form-field"><span>待核对的物料或工艺版本（选填）</span><input name="material_process_version" maxlength="100"></label>
    <label class="form-field"><span>授权资料来源</span><input name="authorized_source" maxlength="400"></label></div>
    <button class="button button-primary">按登记目标复核留出结果</button>${researchMessage}</form>
    ${c.experiments.map(e=>`<article class="subblock"><h3>${shown(e.id)} · ${shown(researchGate[e.gate])}</h3>
      ${e.decision ? `<p>${shown(researchChoice[e.decision.choice])} · ${shown(e.decision.reason)} · ${shown(e.decision.reviewer)}</p>` :
        `<form class="form-stack" data-form="research-decision" data-id="${escapeText(e.id)}">
        <label class="form-field"><span>评审决定</span><select name="choice"><option value="collect_more">继续收证</option><option value="abandon">放弃候选</option>
          ${e.gate === "met" ? '<option value="internal_review">提交内部复核</option>' : ""}</select></label>
        <label class="form-field"><span>决定理由</span><input name="reason" required minlength="2" maxlength="1500"></label>
        <button class="button button-secondary">确认归档决定</button>${researchMessage}</form>`}
      ${["json","markdown"].map(fmt=>`<button type="button" class="button button-secondary" data-experiment="${escapeText(e.id)}" data-format="${fmt}">导出 ${fmt === "json" ? "JSON" : "Markdown"}</button>`).join(" ")}
      </article>`).join("")}</details>`).join("");
  return `<section class="panel">${panelTitle("独立留出与实验归档", "实验绑定冻结的质量快照，并分别记录完成情况、门槛和评审决定。")}
    ${researchReplay(quality)}${summary}${forms || '<p>质量岗从调查快照建立改进单后，可在此登记正式实验。</p>'}</section>`;
}

async function submitResearch(form, values) {
  const id = form.dataset.id;
  const action = form.dataset.form;
  let data = {...values}, path, method = "POST";
  const signature = JSON.stringify(values);
  if (form.dataset.signature !== signature) {
    form.dataset.signature = signature;
    form.dataset.requestId = crypto.randomUUID?.() || `web-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
  if (action === "research-metadata") {
    method = "PATCH"; path = "/quality/metadata";
    data = {replay_id:id,battery_id:values.battery_id,fields:{[values.field]:{value:values.value,source:values.source,verified:true}}};
  } else if (action === "research-investigation") {
    path = "/quality/investigations";
    Object.assign(data, {replay_id:id,request_id:form.dataset.requestId,start_window:Number(values.start_window),end_window:Number(values.end_window)});
  } else if (action === "research-case") {
    path = "/improvements"; data.investigation_id = id;
  } else if (action === "research-experiment") {
    path = `/improvements/${apiPath(id)}/experiments`;
    Object.assign(data,{request_id:form.dataset.requestId,min_paired:Number(values.min_paired),min_lead_gain_seconds:Number(values.min_lead_gain_seconds)});
  } else {
    path = `/engineering/experiments/${apiPath(id)}/decision`; data.request_id = form.dataset.requestId;
  }
  const result = await request(path, {method, body:data});
  delete form.dataset.dirty;
  showToast(result.id ? `已保存 ${result.id}` : "资料已核实");
  await refresh({force:true});
}

document.addEventListener("click", async event => {
  const button = event.target.closest("[data-experiment]");
  if (!button) return;
  try {
    const id = button.dataset.experiment, format = button.dataset.format;
    const headers = app.staffToken ? {Authorization:`Bearer ${app.staffToken}`} : {};
    const res = await fetch(`${API}/engineering/experiments/${apiPath(id)}/report?format=${format}`,
      {credentials:"same-origin",cache:"no-store",headers});
    if (!res.ok) throw new Error(`导出失败（${res.status}）`);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await res.blob()); a.download = `${id}.${format === "json" ? "json" : "md"}`;
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch (err) { showToast(err.message, true); }
});
