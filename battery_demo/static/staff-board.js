"use strict";

const staffFilters = {text:"", state:"", category:""};
function isFeedbackDesk() {
  return app.route.view==="service" && app.route.desk==="feedback" && app.session?.can_control_replay;
}
function resetStaffBoard() {
  for (const id of ["asset-list","telemetry-column","assessment-summary","staff-ticker"]) byId(id).replaceChildren();
  for (const id of ["asset-column","telemetry-column","assessment-summary","desk-feedback"]) byId(id).hidden=true;
  byId("asset-search").value=byId("asset-level").value="";
  staffFilters.text=staffFilters.state=staffFilters.category="";
  delete byId("telemetry-column").dataset.html;
  delete byId("staff-board").dataset.layout;
}
function assetInventory() {
  const q=byId("asset-search").value.trim().toLowerCase(), level=byId("asset-level").value;
  const packs=getList(app.data?.packs);
  const matches=packs.filter(p=>[p.battery_id,p.batch,p.model].join(" ").toLowerCase().includes(q)
    && (!level || effectiveSeverity(p)===level || level==="unknown" && p.data_status!=="valid"));
  byId("asset-count").textContent=matches.length+" / "+packs.length;
  byId("asset-list").innerHTML=matches.map(p=>`<a href="${routeHref("analysis",{battery:p.battery_id,replay:app.route.replay})}" aria-current="${p.battery_id===app.batteryId?"true":"false"}"><b>${shown(p.battery_id)}</b>${status(effectiveSeverity(p))}<small>批次 ${shown(p.batch)} · ${shown(p.model)}</small></a>`).join("") || '<p class="empty-inline">没有匹配的电池。</p>';
}
function staffSlope(windows) {
  if (!windows.some(w=>w.valid && isNumber(w.slope))) return '<p class="empty-inline">等待有效温升窗口</p>';
  const limit=windows.find(w=>isNumber(w.slope_limit))?.slope_limit;
  const values=windows.filter(w=>w.valid&&isNumber(w.slope)).map(w=>w.slope);
  const lo=Math.min(0,...values), hi=Math.max(1,limit||0,...values);
  const x=i=>12+276*i/Math.max(1,windows.length-1), y=v=>95-(v-lo)/(hi-lo)*85;
  let path="",keep=false,dots="";
  windows.forEach((w,i)=>{
    if(!w.valid||!isNumber(w.slope)){keep=false;return;}
    path+=(keep?" L":" M")+x(i)+" "+y(w.slope);keep=true;
    dots+=`<circle cx="${x(i)}" cy="${y(w.slope)}" r="2.7"><title>第 ${i+1} 窗 · ${fixed(w.slope,3)} °C/min</title></circle>`;
  });
  return `<svg class="slope-plot" viewBox="0 0 300 105" role="img" aria-label="温升斜率折线，缺窗处中断"><path d="M10 95H290 M10 54H290 M10 12H290" class="gridline"/>${isNumber(limit)?`<path class="limit" d="M10 ${y(limit)} H290"/>`:""}<path class="reading" d="${path}"/>${dots}</svg><small>第 1–${windows.length} 窗 · 越限值 ${fixed(limit,3)} °C/min</small>`;
}
function telemetryBoard(pack) {
  const windows=getList(pack.windows), latest=pack.latest, valid=latest?.valid;
  const sample=valid?getList(pack.samples).filter(s=>s.seq>=latest.start_seq && s.seq<latest.end_seq).at(-1):null;
  const cells=getList(sample?.cell_voltages), health=pack.capacity_health, counts=app.data.counts;
  const batchMap=new Map();
  for(const p of app.data.packs){const b=batchMap.get(p.batch)||{total:0,valid:0,yellow:0,red:0};b.total++;if(p.data_status==="valid")b.valid++;if(["yellow","red"].includes(p.severity))b[p.severity]++;batchMap.set(p.batch,b);}
  const body=`<div class="staff-kpis">${[["回放资产",counts.batteries],["当前黄警",counts.yellow],["当前红警",counts.red],["待结工单",counts.open_tickets]].map(([l,v])=>`<div${Number(v)===0?' class="is-zero"':''}><small>${l}</small><b>${shown(v)}</b></div>`).join("")}</div>
  <section class="board-card"><h2>实时遥测与判级 <small>${shown(pack.battery_id)}</small></h2>
  <div class="board-body"><h3>温升斜率 · 30 秒窗口</h3>${staffSlope(windows)}
  <h3>单体电压矩阵 <small>${cells.length?cells.length+" 串 · V":"无有效采样"}</small></h3>
  <div class="cell-matrix">${cells.map((v,i)=>`<div><small>C${String(i+1).padStart(2,"0")}</small><b>${fixed(v,3)}</b></div>`).join("")}</div>
  <h3>SOH 与剩余寿命</h3>${detailRows([["容量健康度",health?.status==="available"?fixed(health.soh,1)+" %":"数据不足"],["预计剩余寿命",health?.status==="available"?fixed(health.months,1)+" 个月":"数据不足"]])}
  <small>长期老化仿真 · 至容量降至额定值的 80%</small></div></section>
  <section class="board-card"><h2>批次风险对照 <small>本回放当前窗</small></h2>${table(["批次","资产","有效","黄警","红警"],Array.from(batchMap,([key,b])=>({cells:[shown(key),b.total,b.valid,b.yellow,b.red]})),"当前窗口批次风险")}</section>`;
  const mid=byId("telemetry-column");if(mid.dataset.html!==body){mid.innerHTML=body;mid.dataset.html=body;}
  byId("assessment-summary").innerHTML=`<section class="board-card"><h2>风险评估 <small>${shown(app.data.replay.rule_version)}</small></h2><div class="board-body">${status(effectiveSeverity(pack))} ${shown(pack.battery_id)}
  ${detailRows([["数据质量",label(pack.data_status)+" · "+fixed(latest?.valid_count)+" / 30 帧"],["最高温 / 电芯压差",fixed(valid?latest.temp_max:null,1)+" °C / "+fixed(valid?latest.spread:null,1)+" mV"],["工况 / SOC",label(latest?.mode)+" / "+fixed(sample?.soc,1)+" %"]])}
  <button class="button button-secondary" id="download-evidence">导出证据包</button></div></section>`;
}
function staffBoardChrome(){
  const analysis=app.route.view==="analysis" && !!app.data?.selected;
  const desk=isFeedbackDesk(), service=app.route.view==="service" && app.session?.can_control_replay;
  byId("staff-board").dataset.layout=analysis?"monitor":"workspace";
  for(const id of ["asset-column","telemetry-column","assessment-summary"])byId(id).hidden=!analysis;
  byId("desk-feedback").hidden=!service;
  const count=getList(app.extras.service?.feedback).filter(f=>!f.reply).length;
  byId("desk-feedback").textContent=count?"反馈中心 "+count:"反馈中心";
  byId("desk-feedback").setAttribute("aria-pressed",String(!!desk));
  byId("desk-internal").setAttribute("aria-pressed",String(!desk));
  byId("staff-ticker").textContent=analysis?`当前回放 · ${app.data.counts.red} 红警 / ${app.data.counts.yellow} 黄警`:(app.data?.replay?.id||"");
  if(desk){byId("view-title").textContent="客户反馈中心";byId("view-description").textContent="按车辆、问题类型和处理状态核查车主反馈。";}
  if(analysis){assetInventory();telemetryBoard(app.data.selected);}
}
function staffFeedbackDesk(source){
  const items=getList(source);
  if(!items.length)return '<section class="board-card"><h2>客户反馈队列</h2><p class="empty-inline">暂无车主反馈。</p></section>';
  const selected=items.find(f=>f.id===app.route.feedback)||items[0];
  const snapshot=JSON.parse(selected.snapshot);
  const types=[...new Set(items.map(f=>f.category))];
  return `<div class="feedback-desk"><section class="board-card"><h2>客户反馈队列 <small>${items.length} 条</small></h2>
    <div class="asset-filters"><input id="feedback-search" aria-label="搜索反馈" placeholder="搜索编号、电池或内容" value="${escapeText(staffFilters.text)}">
    <select id="feedback-state" aria-label="反馈状态">${[["","全部状态"],["pending","待受理"],["replied","已回复"]].map(([v,t])=>`<option value="${v}" ${staffFilters.state===v?"selected":""}>${t}</option>`).join("")}</select>
    <select id="feedback-type" aria-label="问题类型">${["",...types].map(t=>`<option value="${escapeText(t)}" ${staffFilters.category===t?"selected":""}>${shown(t,"全部类型")}</option>`).join("")}</select></div>
    <div class="feedback-list">${items.map(f=>`<a data-fid="${escapeText(f.id)}" href="${routeHref("service",{desk:"feedback",feedback:f.id})}" aria-current="${selected.id===f.id}"><b>${shown(f.battery_id)} · ${shown(f.category)}</b><small>${shown(f.id)} · ${f.reply?"已回复":"待受理"}</small></a>`).join("")}<p id="feedback-empty" hidden>没有匹配的反馈。</p></div></section>
    <div class="stack-grid"><div class="staff-kpis"><div><small>全部反馈</small><b>${items.length}</b></div><div${items.filter(f=>!f.reply).length===0?' class="is-zero"':''}><small>待受理</small><b>${items.filter(f=>!f.reply).length}</b></div><div${items.filter(f=>f.reply).length===0?' class="is-zero"':''}><small>已回复</small><b>${items.filter(f=>f.reply).length}</b></div></div>
    ${feedbackPanel([selected]).replace("车主问题反馈","反馈详情与处置")}
    <section class="board-card"><h2>反馈与平台判定对照 <small>提交时快照</small></h2><div class="board-body">${detailRows([["客户描述",shown(selected.description)],["规则判级",label(snapshot.severity)],["遥测质量",label(snapshot.data_status)],["来源回放",shown(snapshot.replay_id)]])}</div></section></div></div>`;
}
function filterStaffFeedback(){
  const items=getList(app.extras.service?.feedback);
  let visible=0;
  for(const link of document.querySelectorAll("[data-fid]")){
    const f=items.find(row=>row.id===link.dataset.fid);
    link.hidden=!f||![f.id,f.battery_id,f.description].join(" ").toLowerCase().includes(staffFilters.text.trim().toLowerCase())||!!(staffFilters.state && staffFilters.state!==(f.reply?"replied":"pending"))||!!(staffFilters.category && staffFilters.category!==f.category);
    if(!link.hidden)visible++;
  }
  if(byId("feedback-empty"))byId("feedback-empty").hidden=!!visible;
  const selected=document.querySelector(".feedback-list a[aria-current=true]");
  const details=document.querySelector(".feedback-desk > .stack-grid");
  if(details && selected)details.hidden=selected.hidden;
}
function bindStaffBoard(){
  byId("asset-search").addEventListener("input",assetInventory);
  byId("asset-level").addEventListener("change",assetInventory);
  byId("desk-internal").onclick=()=>{if(app.session)location.hash=routeHref(app.route.view);};
  byId("desk-feedback").onclick=()=>{if(app.session?.can_control_replay)location.hash=routeHref("service",{desk:"feedback"});};
  document.addEventListener("input",e=>{
    const k={"feedback-search":"text","feedback-state":"state","feedback-type":"category"}[e.target.id];
    if(k){staffFilters[k]=e.target.value;filterStaffFeedback();}
  });
  byId("assessment-summary").addEventListener("click",e=>{
    if(e.target.id!=="download-evidence" || app.route.view!=="analysis")return;
    const p=app.data.selected;
    const file=new Blob([JSON.stringify({source:"本地仿真",replay:app.data.replay,battery:p.battery_id,windows:p.windows,alerts:p.alerts,capacity_health:p.capacity_health},null,2)],{type:"application/json"});
    const a=document.createElement("a");a.href=URL.createObjectURL(file);a.download=p.battery_id+"-"+app.data.replay.id+"-证据.json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  });
}
