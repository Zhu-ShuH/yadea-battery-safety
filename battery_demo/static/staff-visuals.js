/* Read-only presentation adapters for the original staff workbench. No transport or model calls. */
(() => {
  "use strict";
  const list = value => Array.isArray(value) ? value : [];
  const finite = Number.isFinite;
  const text = node => (node?.innerText || node?.textContent || "").trim();
  const number = value => finite(value) ? value : null;
  const display = value => value == null ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
  const titleOf = card => {
    const node = card.querySelector("h2, h3, small")?.cloneNode(true);
    node?.querySelectorAll("small,button").forEach(el=>el.remove());
    return text(node) || card.getAttribute("aria-label") || "任务详情";
  };
  const state = value => ({red:"alert",yellow:"watch",normal:"ok",unknown:"unknown",insufficient:"unknown"}[value] || "info");
  const roleLabel = {analysis:"智能分析",service:"售后调度",quality:"质量管理",engineering:"研发复验"};
  const severityName = {red:"红警",yellow:"黄警",normal:"正常",unknown:"未知"};
  const statusLabels = {pending:"待指派",assigned:"待核查",reviewed:"已核查",closed:"已关闭"};
  const colors={normal:"var(--staff-mint-55)",approaching:"var(--staff-yellow-66)",yellow:"var(--staff-amber-60)",red:"var(--staff-red-67)",unknown:"var(--staff-neutral-74)",
    assets:"var(--staff-sky-64)",tickets:"var(--staff-violet-79)",quality:"var(--staff-sky-64)",research:"var(--staff-violet-79)",aqua:"var(--staff-cyan-65)"};
  const namesByTone={normal:"参考范围内",approaching:"接近参考线",yellow:"超过参考线",red:"越限且已触发红警",unknown:"数据不足"};
  const categorical=[colors.assets,colors.tickets,colors.normal,colors.approaching,colors.yellow,colors.red];
  const categoryTone={正常:colors.normal,黄警:colors.yellow,红警:colors.red,未知:colors.unknown,
    待指派:colors.yellow,待核查:colors.assets,已核查:colors.tickets,已关闭:colors.normal,创建:colors.quality,指派:colors.assets,核查:colors.tickets,关闭:colors.normal};
  function observationTones(rows,measure,pack) {
    const limitKey=measure==="spread"?"spread_limit":"slope_limit";
    const alerts=list(pack?.alerts).slice().sort((a,b)=>b.window_index-a.window_index);
    return rows.map((w,i)=>{
      const value=w[measure],limit=w[limitKey];
      if(w.valid===false||w.valid===0||!finite(value)||!finite(limit))return "unknown";
      if(value<=limit)return limit>0&&value>=limit*.8?"approaching":"normal";
      const index=w.window_index??i;
      const latestIndex=pack?.latest?.window_index;
      const rule=index===latestIndex ? effectiveSeverity(pack) : alerts.find(a=>a.window_index<=index)?.severity;
      return rule==="red"?"red":"yellow";
    });
  }
  function applyObservation(task,rows,measure,pack) {
    const tones=observationTones(rows,measure,pack);
    task.pointColors=tones.map(t=>colors[t]);
    task.valueColor=colors[tones.at(-1)||"unknown"];
    const lastMeasured=task.series.findLastIndex(finite);
    task.historyColor=task.pointColors[lastMeasured]||colors.aqua;
    task.colorLabel=namesByTone[tones.at(-1)||"unknown"];
    return task;
  }
  function windowLabel(row,i) {return "W"+String((row.window_index ?? i)+1).padStart(2,"0");}
  function chart(task,kind,metric,unit,values,labels) {
    Object.assign(task,{kind,metric,unit,series:values.map(number),labels:labels.map(String)});
    if(kind==="bars")task.categoryColors=task.labels.map((name,i)=>categoryTone[name]||categorical[i%categorical.length]);
    return task;
  }
  function cleanCell(td) {
    const parts = td.cloneNode(true);
    parts.querySelectorAll("br").forEach(br=>br.replaceWith(" · "));
    parts.querySelectorAll("small,.ticket-reference").forEach(el=>el.prepend(" "));
    return parts.textContent.trim().replace(/\s+/g," ");
  }
  function cardTables(card) {
    const tables = Array.from(card.querySelectorAll("table"),t=>({
      title:t.closest("[aria-label]")?.getAttribute("aria-label") || "原始记录",
      columns:Array.from(t.tHead?.rows[0]?.cells||[],cleanCell),
      rows:Array.from(t.tBodies).flatMap(body=>Array.from(body.rows,row=>Array.from(row.cells,cleanCell)))
    }));
    const details=Array.from(card.querySelectorAll("dl dt"),n=>[text(n),text(n.nextElementSibling)]);
    const facts=Array.from(card.querySelectorAll(".timeline li,.reason-list li,.citation,.empty-inline,.prediction-message,.prediction-note,.pack-links,.feedback-list a"),el=>{
      const heading=el.closest("section.subblock")?.querySelector("h3");
      return [text(heading) || (el.matches(".timeline li")?"轨迹":"记录"),text(el)];
    });
    if(details.length+facts.length) tables.push({title:"相关字段",columns:["项目","原始记录"],rows:[...details,...facts]});
    const fields=Array.from(card.querySelectorAll("form label")).flatMap(label=>{
      const field=label.querySelector("select,textarea,input:not([type=password]):not([type=hidden]):not([type=file])");
      if(!field)return [];
      const heading=label.cloneNode(true);
      heading.querySelectorAll("select,textarea,input").forEach(q=>q.remove());
      const val=field.tagName==="SELECT"?field.selectedOptions[0]?.textContent:field.type==="checkbox"?(field.checked?"已勾选":"未勾选"):field.value;
      return [[text(heading)||field.name,display(val || "尚未填写")]];
    });
    if(fields.length)tables.push({title:"当前表单参数",columns:["项目","当前值"],rows:fields});
    return tables;
  }
  function withTables(task,tables) {
    const [main,...others]=tables;
    if(main) Object.assign(task,{columns:main.columns,rows:main.rows,tables:others});
    return task;
  }
  function entries(items,fields,names) {
    return {columns:names,rows:items.map(row=>fields.map(f=>display(row[f])))};
  }
  const nameMap={window_index:"窗口索引",start_seq:"起始帧",end_seq:"结束帧（不含）",valid_count:"有效帧",
    temp_max:"最高温 / ℃",spread:"单体压差 / mV",slope:"温升 / ℃·min⁻¹",slope_limit:"温升参考 / ℃·min⁻¹",
    spread_limit:"压差参考 / mV",mode:"工况",valid:"窗口有效",reason_codes:"规则命中原因",rule_version:"规则版本",soc:"SOC / %"};
  function windowTable(rows) {
    const keys = [...new Set(["window_index","valid_count","slope","spread","temp_max","mode",...rows.flatMap(Object.keys)])];
    return entries(rows,keys,keys.map(k=>nameMap[k]||k));
  }
  function currentCard(card) {
    const t=titleOf(card);
    const role=app.route?.view;
    const replay=app.data?.replay;
    return {id:replay?.id || "—",title:t,role:roleLabel[role] || "后台工作台",subtitle:card.querySelector(".panel-head p")?.textContent || replay?.scenario_label || "",
      kind:"series",metric:t,unit:"",series:[],labels:[],state:"info",valueColor:({analysis:colors.assets,service:colors.tickets,quality:colors.quality,engineering:colors.research})[role]||colors.assets,columns:["项目","记录"],rows:[],
      analysisLabel:"本地研判摘要",analysis:"本卡尚无可用的量化读数。可在数据面核查本次记录。",checks:["按同一回放和观察范围复核所列记录。"],
      source:[replay?.source_kind==="imported"?"导入回放":"本地仿真",replay?.id,t].filter(Boolean).join(" · "),emptyLabel:"此卡以业务记录为主，请翻面核对。"};
  }
  function monitoringTask(card,task,pack) {
    const kpi=card.dataset.kpiKey, packs=list(app.data?.packs);
    const counts=app.data?.counts || {};
    if(kpi) {
      const value=number(counts[kpi]);
      const names={batteries:"回放资产",yellow:"当前黄警",red:"当前红警",open_tickets:"待结工单"};
      const label=names[kpi]; if(!label) return false;
      chart(task,"snapshot",label,kpi==="open_tickets"?"张":"包",[value],["本窗"]);
      task.state=value==null?"unknown":value>0?({yellow:"watch",red:"alert"}[kpi]||"info"):"ok";
      task.valueColor=value==null?colors.unknown:({yellow:value>0?colors.yellow:colors.normal,red:value>0?colors.red:colors.normal,batteries:colors.assets,open_tickets:colors.tickets})[kpi];
      task.analysis=value==null?"回放未提供此项计数。":"当前回放记录"+label+" "+value+" "+task.unit+"。";
      if(kpi==="open_tickets"){
        Object.assign(task,{columns:["回放","指标","计数"],rows:[[display(app.data?.replay?.id),label,display(value)]],
          checks:["售后工单队列可核对当前状态、指派和关闭记录。"]});
      } else {
        const rows=packs.filter(p=>kpi==="batteries"||p.severity===kpi);
        if(kpi==="batteries"){
          const levels=["normal","yellow","red","unknown"];
          chart(task,"bars","回放资产按当前等级","包",levels.map(level=>packs.filter(p=>effectiveSeverity(p)===level).length),levels.map(level=>severityName[level]));
        } else {
          const batches=[...new Set(packs.map(p=>p.batch))];
          chart(task,"bars","各批次"+label,"包",batches.map(batch=>rows.filter(p=>p.batch===batch).length),batches.map(batch=>"批次 "+display(batch)));
          task.categoryColors=task.series.map(n=>n>0?colors[kpi]:colors.normal);
        }
        withTables(task,[entries(rows,["battery_id","batch","model","data_status","severity","latest_temp_max","latest_spread"],
          ["电池","批次","型号","数据状态","事件等级","最高温 / ℃","压差 / mV"])]);
        task.checks=["同时核查采样完整性与既有告警等级。"];
      }
      return true;
    }
    if(!pack) return false;
    const windows=list(pack.windows);
    const level=effectiveSeverity(pack);
    if(/实时遥测|风险评估|遥测证据/.test(task.title)){
      const isRisk=task.title.includes("风险评估");
      const observed=task.title.includes("遥测证据")?list(app.extras?.analysis?.event?.windows):windows;
      const measure=isRisk?"spread":"slope";
      chart(task,"series",isRisk?"单体压差":"温升斜率",isRisk?"mV":"℃/min",observed.map(w=>w.valid===false||w.valid===0?null:w[measure]),observed.map(windowLabel));
      applyObservation(task,observed,measure,pack);
      const latest=observed.at(-1);
      task.id=pack.battery_id;
      task.subtitle=[pack.model,app.data?.replay?.rule_version].filter(Boolean).join(" · ");
      task.state=state(level);
      const value=task.series.at(-1);
      const limitKey=isRisk?"spread_limit":"slope_limit";
      const validReadings=observed.filter(w=>w.valid && finite(w[measure]) && finite(w[limitKey]));
      const exceed=validReadings.filter(w=>w[measure]>w[limitKey]);
      const pretty=v=>Number(v.toFixed(isRisk?2:3)).toString();
      if(value==null) {
        task.analysis="当前窗口缺少有效"+task.metric+"。本窗数据状态未知，已有事件保留"+(severityName[level]||"未知")+"状态。";
      } else {
        const reference=number(latest[limitKey]);
        task.analysis="本窗"+task.metric+"为 "+pretty(value)+" "+task.unit+"。";
        if(reference!==null) task.analysis+="同窗仿真参考值为 "+pretty(reference)+" "+task.unit+"。";
        if(validReadings.length) task.analysis+="在 "+validReadings.length+" 个可比窗口中，"+exceed.length+" 个超过参考值。";
        task.analysis+="当前规则状态为"+(severityName[level]||"未知")+"。";
      }
      task.checks=[exceed.length ? "在完整数据中核对 "+windowLabel(exceed[0],observed.indexOf(exceed[0]))+" 的首次越限读数及有效帧数。" : "在完整数据中核对本窗有效帧数和相邻窗口。","结合温升与单体压差复核告警时间线。"];
      const tables=[windowTable(observed)];
      if(!task.title.includes("遥测证据")&&latest){
        const sample=latest.valid ? list(pack.samples).filter(s=>s.seq>=latest.start_seq&&s.seq<latest.end_seq).at(-1):null;
        const cells=list(sample?.cell_voltages);
        if(cells.length)tables.push({title:"当前有效单体电压",columns:["单体","电压 / V"],rows:cells.map((v,i)=>["C"+String(i+1).padStart(2,"0"),display(v)])});
        if(pack.capacity_health)tables.push({title:"容量健康度与剩余寿命",columns:["字段","值"],rows:Object.entries(pack.capacity_health).map(([k,v])=>[k,display(v)])});
      }
      withTables(task,tables);
      return true;
    }
    if(task.title.includes("批次风险对照")){
      const grouped=new Map();
      for(const p of packs) grouped.set(p.batch,(grouped.get(p.batch)||0)+(p.severity==="red"?1:0));
      chart(task,"bars","各批次红警资产","组",[...grouped.values()],[...grouped.keys()]);
      task.analysis="本回放包含 "+grouped.size+" 个批次。可按批次核对红警资产与有效采样资产数。";
      return true;
    }
    if(["风险事件","风险解释","告警时间线"].includes(task.title)){
      const event=app.extras?.analysis?.event, exp=app.extras?.analysis?.explain;
      if(!event)return true;
      const evidence=list(event.windows);
      chart(task,"series","事件窗温升斜率","℃/min",evidence.map(w=>w.valid===false||w.valid===0?null:w.slope),evidence.map(windowLabel));
      applyObservation(task,evidence,"slope",pack);
      task.id=event.id;task.state=state(event.severity);
      task.analysis="所选事件 "+event.id+" 记录 "+evidence.length+" 个证据窗口，等级为"+(severityName[event.severity]||"未知")+"。";
      const checks=list(exp?.checks).filter(c=>typeof c==="string");
      if(checks.length)task.checks=checks;
      return true;
    }
    return false;
  }
  function predictionTask(card,task) {
    if(!card.matches(".prediction-panel"))return false;
    const evidence=card.querySelector('[aria-label="预测输入窗口及有效采样"] table');
    if(evidence){
      const rows=Array.from(evidence.tBodies[0].rows);
      const val=str=>str.trim()!==""&&Number.isFinite(Number(str))?Number(str):null;
      chart(task,"series","输入窗温升","℃/min",rows.map(r=>r.cells[3]?.textContent.includes("不足")?null:val(r.cells[5]?.textContent||"")),rows.map(r=>"W"+String(Number(r.cells[0].textContent)+1)));
      const pack=app.data?.selected;
      const related=rows.map((row,i)=>list(pack?.windows).find(w=>w.window_index===Number(row.cells[0]?.textContent)) || {slope:task.series[i]});
      applyObservation(task,related,"slope",pack);
    }
    task.analysis=text(card.querySelector(".prediction-message")) || "本卡列出当前展示的影子模型输入和评分状态。模型输出用于内部复核。";
    task.emptyLabel="当前没有可绘制的已授权输入窗口。";
    task.checks=["核对输入窗口是否连续、充电工况是否符合评分范围。","分别核对模型输出类型、复核阈值及评分状态。"];
    return true;
  }
  function groupedTask(task,rows,key,metric,unit,cols,labels={}) {
    const counts=new Map();
    rows.forEach(r=>{const k=labels[r[key]]||r[key]||"未知";counts.set(k,(counts.get(k)||0)+1);});
    chart(task,"bars",metric,unit,[...counts.values()],[...counts.keys()]);
    if(cols)withTables(task,[entries(rows,cols,cols.map(k=>nameMap[k]||k))]);
  }
  function businessTask(card,task) {
    const extra=app.extras||{}, title=task.title;
    if(app.route.view==="service"){
      const service=extra.service||{},tickets=list(service.tickets);
      if(card.closest(".feedback-desk") && (card.closest(".staff-kpis") || title.includes("反馈队列"))){
        const feedback=list(service.feedback);
        const records=feedback.filter(f=>{
          const pending=(f.status || (f.reply?"replied":"pending"))==="pending";
          return title==="待受理"?pending:title.includes("已回复")?!pending:true;
        });
        const field=["id","battery_id","category","description","status"];
        withTables(task,[entries(records,field,["反馈","电池","类型","描述","状态"])]);
        chart(task,"snapshot",title,"条",[records.length],["当前队列"]);
        task.analysis="所选反馈范围内有 "+records.length+" 条记录。";return;
      }
      if(card.hasAttribute("data-service-queue")){
        const visible=new Set(Array.from(card.querySelectorAll(".ticket-reference"),text));
        const items=tickets.filter(t=>visible.has(String(t.id)));
        groupedTask(task,items,"status","队列按工单状态","单",null,statusLabels);
        task.analysis="当前筛选命中 "+items.length+" 单。各状态按可见队列统计。";
        return;
      }
      const selected=tickets.find(t=>String(t.id)===String(app.route.ticket??app.serviceTicketId));
      if(["核查工单","处置轨迹"].includes(title)&&selected){
        task.id=selected.id;task.state=state(selected.rule_severity);
        const history=list(selected.history);
        groupedTask(task,history,"action","已登记处置动作","次",null,{created:"创建",assigned:"指派",reviewed:"核查",closed:"关闭"});
        task.analysis="工单 "+selected.id+" 当前"+(statusLabels[selected.status]||display(selected.status))+"，已记录 "+history.length+" 次处置动作。";
        task.checks=["核对处置轨迹与关联工单的复核结论。"];
        return;
      }
    }
    if(app.route.view==="quality"){
      const batches=list(extra.quality?.batches),signals=list(extra.quality?.signals);
      if(title==="批次调查"){
        chart(task,"bars","批次可比观察分母","包",batches.map(b=>b.observed),batches.map(b=>b.batch));
        task.analysis="当前有 "+batches.length+" 个批次可供调查。保存快照时会冻结所选观察期与两批可比范围。";
        task.checks=["核对参与调查的型号、固件、目标及对照批次。","核对起止窗与已登记材料。"];return;
      }
      if(card.closest(".status-strip")){
        const eligible=batches.reduce((n,r)=>n+(number(r.observed)||0),0);
        const affected=batches.reduce((n,r)=>n+(number(r.affected)||0),0);
        const item={"已登记批次":[batches.length,"批"],"纳入统计电池":[eligible,"包"],"同类高风险电池":[affected,"包"],"批次线索":[signals.length,"条"]}[title];
        if(item){
          chart(task,"snapshot",title,item[1],[item[0]],["当前口径"]);
          withTables(task,[title==="批次线索"?entries(signals,["id","batch","baseline_batch","difference"],["编号","异常批次","对照批次","异常率差值"]):
            entries(batches,["batch","total","observed","affected","confirmed"],["批次","登记","纳入","受影响","人工确认"])]);
          task.analysis="当前回放"+title+"为 "+item[0]+" "+item[1]+"。";
          task.checks=["核对观察分母与人工确认数。"];return;
        }
      }
      if(title.includes("脱敏核查")){
        chart(task,"bars","同类红警电池","组",batches.map(b=>b.affected),batches.map(b=>b.batch));
        task.analysis="按当前筛选纳入 "+batches.reduce((n,b)=>n+(number(b.observed)||0),0)+" 组可比电池；红警与人工确认分别统计。";
        task.checks=["核对型号、固件和观察分母。","核对各批次人工确认数。"];return;
      }
      if(title.includes("批次质量线索")){
        chart(task,"bars","异常率差值","百分点",signals.map(s=>finite(s.difference)?s.difference*100:null),signals.map(s=>s.batch+" / "+s.baseline_batch));
        task.analysis="当前有 "+signals.length+" 条批次排查线索。";return;
      }
    }
    if(app.route.view==="engineering"){
      if(title==="更新改进记录"||title==="登记改进记录"){
        const records=list(extra.engineering?.improvements);
        const id=card.querySelector("form[data-id]")?.dataset.id;
        const selected=records.find(r=>String(r.id)===String(id));
        if(selected){
          const comp=list(selected.comparison).length, sim=list(selected.sandbox_runs).length;
          chart(task,"bars","已登记复验","项",[comp,sim],["标准对照行","沙盒运行"]);
          task.id=selected.id;
          task.analysis="改进单 "+selected.id+" 已登记 "+comp+" 行标准仿真对照与 "+sim+" 次沙盒运行。";
        }return;
      }
      if(title.includes("留出池盲测")){
        const models=Object.values(extra.blindTest?.baseline?.models||{});
        chart(task,"bars","冻结基线召回率","%",models.map(m=>finite(m.recall)?m.recall*100:null),models.map(m=>m.model_id));
        task.analysis="当前首组盲测含 "+models.length+" 个冻结基线模型，数据面同时列出其他可用盲测组。";
        task.checks=["按同一批留出运行及可评窗口比较各模型。","核对 TP、FP、FN、TN 及对应的评估分母。"];return;
      }
      if(title.includes("仿真复验对照")){
        const records=list(extra.engineering?.improvements);
        const selected=records.find(r=>String(r.id)===String(app.route.improvement))||records.find(r=>String(r.signal_id)===String(app.route.signal))||records[0];
        const comparison=list(selected?.comparison);
        chart(task,"bars","检出事件","次",comparison.map(r=>r.detected),comparison.map(r=>[r.rule_version?.replace("battery-rules-",""),r.seed].join(" / ")));
        task.analysis="该改进单有 "+comparison.length+" 项同种子仿真结果。";return;
      }
      if(title.includes("校准规则")){
        const rules=Object.entries(extra.rules?.profiles||{});
        chart(task,"bars","温升参考线","℃/min",rules.map(([,p])=>p.slope_limit_c_per_min),rules.map(([k])=>k.replace("battery-rules-","")));
        task.analysis="当前比较 "+rules.length+" 个模拟规则版本的温升限值。";return;
      }
      if(title.includes("实验归档")){
        const models=Object.entries(extra.blindTest?.new_holdout?.models||{});
        chart(task,"bars","留出事件提前命中","次",models.map(([,m])=>m.event_hits),models.map(([k])=>k));
        task.analysis="当前列出 "+models.length+" 个模型的独立仿真留出结果，完整事件分母见数据面。";return;
      }
    }
    // Common fallback retains each original field/table. Categorical counts are records, never forecasting scores.
    if(task.rows.length && task.columns[0]!=="项目"){
      chart(task,"snapshot","当前主表记录","条",[task.rows.length],["当前筛选"]);
      task.analysis="当前主表有 "+task.rows.length+" 条记录，数据面保留原列与附表。";
    } else if(task.rows.length) {
      task.analysis="本卡包含 "+task.rows.length+" 项原始记录，数据面可逐项核对。";
    }
  }
  function taskFor(card) {
    const task=withTables(currentCard(card),cardTables(card));
    if(predictionTask(card,task))return task;
    if(app.route?.view==="analysis"&&monitoringTask(card,task,app.data?.selected))return task;
    businessTask(card,task);
    return task;
  }
  const svgNS="http://www.w3.org/2000/svg";
  let previousPlot="";
  let plotObserver=null;
  let flowPaused=false;
  function flowStrip(replay) {
    const host=document.querySelector(".replay");
    if(!host || host.hidden || !replay)return;
    let strip=host.querySelector(".pv-flow-strip");
    if(!strip){
      strip=document.createElement("div");
      strip.className="pv-flow-strip";
      const label=document.createElement("span");
      label.className="pv-flow-label";
      label.textContent="演示流向";
      strip.append(label);
      const stops=["遥测采集","连续分窗","规则判级","事件记录"];
      stops.forEach((name,i)=>{
        if(i){
          const trace=document.createElement("span");
          trace.className="pv-trace";
          trace.setAttribute("aria-hidden","true");
          trace.style.setProperty("--pv-delay",(-.55*i)+"s");
          strip.append(trace);
        }
        const stop=document.createElement("span");stop.className="pv-flow-stage";stop.textContent=name;strip.append(stop);
      });
      const toggle=document.createElement("button");
      toggle.className="pv-flow-toggle";toggle.type="button";
      toggle.setAttribute("aria-label","暂停流向演示");toggle.setAttribute("aria-pressed","false");toggle.title="暂停流向演示";
      toggle.onclick=()=>{
        flowPaused=!flowPaused;
        strip.dataset.running=String(!flowPaused);
        toggle.setAttribute("aria-pressed",String(flowPaused));
        toggle.setAttribute("aria-label",flowPaused?"播放流向演示":"暂停流向演示");
        toggle.title=toggle.getAttribute("aria-label");
      };
      strip.append(toggle);
      host.append(strip);
    }
    strip.dataset.running=String(!flowPaused);
    strip.dataset.unknown=String(app.route?.view==="analysis"&&app.data?.selected?.data_status==="insufficient");
    strip.title=strip.dataset.unknown==="true"?"演示流向 · 当前缺测，判级和记录段中断。":"演示流向 · 展示数据处理顺序，与回放进度独立。";
  }
  function enhanceTelemetry() {
    const replay=app.data?.replay;
    flowStrip(replay);
    const pack=app.data?.selected;
    if(!pack||app.route?.view!=="analysis")return;
    const plot=document.querySelector("#telemetry-column .slope-plot");
    if(!plot || plot.dataset.previewEnhanced)return;
    plot.dataset.previewEnhanced="true";
    const windows=list(pack.windows);
    const latest=windows.at(-1);
    const wrap=plot.parentElement;
    const value=latest?.valid?number(latest.slope):null;
    const m=document.createElement("div");m.className="pv-slope-read";
    const title=document.createElement("span");title.textContent="本窗温升";
    const read=document.createElement("b");read.textContent=value==null?"缺测":value.toFixed(3);
    const unit=document.createElement("span");unit.textContent=value==null?"":"℃/min";
    m.append(title,read,unit);
    const head=document.createElement("div");head.className="pv-slope-head";
    const legend=document.createElement("div");legend.className="pv-plot-keys";legend.setAttribute("aria-label","观测图例");
    const limit=windows.find(w=>finite(w.slope_limit))?.slope_limit;
    const tones=observationTones(windows,"slope",pack);
    wrap.dataset.level=tones.at(-1)||"unknown";
    wrap.style.setProperty("--pv-reading",colors[wrap.dataset.level]);
    const lastValid=windows.findLastIndex(w=>w.valid&&finite(w.slope));
    wrap.style.setProperty("--pv-history",colors[tones[lastValid]]||colors.aqua);
    for(const [tone,name] of Object.entries(namesByTone)){
      if(!tones.includes(tone))continue;
      const item=document.createElement("span"),dot=document.createElement("i");
      dot.style.setProperty("--key",colors[tone]);
      if(tone==="approaching")item.title="已达到本窗模拟参考值的 80%，尚未超过参考线。";
      item.append(dot,document.createTextNode(name));legend.append(item);
    }
    if(finite(limit)){
      const key=document.createElement("span"),dash=document.createElement("i");
      dash.className="pv-limit-key";key.append(dash,"仿真参考线");legend.append(key);
    }
    head.append(m,legend);wrap.prepend(head);
    const observed=windows.filter(w=>w.valid && finite(w.slope)).map(w=>w.slope);
    if(observed.length){
      const reading=plot.querySelector(".reading");
      const outline=reading.cloneNode(false);
      outline.setAttribute("class","pv-trace-outline");reading.before(outline);
      // Keep every native focusable sample and draw each true interval in its ending window's observed colour.
      const nativeDots=[...plot.querySelectorAll(".data-dot")];
      let step=0,previous=null;
      windows.forEach((w,i)=>{
        if(!w.valid||!finite(w.slope)){previous=null;return;}
        const dot=nativeDots[step++];
        if(!dot)return;
        const point=[dot.getAttribute("cx"),dot.getAttribute("cy")];
        dot.style.setProperty("--pv-point",colors[tones[i]]);
        dot.dataset.tipSub=(dot.dataset.tipSub?dot.dataset.tipSub+" · ":"")+namesByTone[tones[i]];
        if(previous){
          const segment=document.createElementNS(svgNS,"path");
          segment.setAttribute("class","pv-line-segment");
          segment.setAttribute("d","M"+previous.join(" ")+"L"+point.join(" "));
          segment.style.stroke=colors[tones[i]];
          reading.after(segment);
        }
        previous=point;
      });
      const low=Math.min(0,...observed),high=Math.max(1,limit||0,...observed);
      const ticks=[];
      const axis=(value,anchor)=>{
        const el=document.createElementNS(svgNS,"text");
        el.setAttribute("text-anchor",anchor);
        el.setAttribute("class","pv-slope-tick");el.textContent=value;plot.append(el);
        ticks.push(el);
      };
      axis(high.toFixed(1),"end");axis(((high+low)/2).toFixed(1),"end");axis(low.toFixed(1),"end");
      axis(windowLabel(windows[0],0),"start");
      if(windows.length>1)axis(windowLabel(latest,windows.length-1),"end");
      const middle=Math.floor(windows.length/2);
      if(windows.length>4)axis(windowLabel(windows[middle],middle),"middle");
      const paths=Array.from(plot.querySelectorAll("path"));
      const dots=Array.from(plot.querySelectorAll("circle"),el=>({el,x:Number(el.getAttribute("cx")),y:Number(el.getAttribute("cy"))}));
      function fitPlot(){
        const width=plot.clientWidth,height=plot.clientHeight;
        if(width<60||height<50)return;
        plot.setAttribute("viewBox","0 0 "+width+" "+height);
        const left=34,right=width-12,top=10,bottom=height-24;
        const sx=(right-left)/276,sy=(bottom-top)/85;
        const ox=left-12*sx,oy=top-10*sy;
        // Only the polyline geometry scales. Native dot radii and axis glyphs retain their CSS pixel sizes.
        for(const path of paths)path.setAttribute("transform", "matrix("+[sx,0,0,sy,ox,oy].join(" ")+")");
        for(const d of dots){d.el.setAttribute("cx",d.x*sx+ox);d.el.setAttribute("cy",d.y*sy+oy);}
        const coords=[[left-7,top+4],[left-7,(top+bottom)/2+4],[left-7,bottom+4],[left,height-6],[right,height-6],
          [left+(right-left)*middle/Math.max(1,windows.length-1),height-6]];
        ticks.forEach((tick,i)=>{tick.setAttribute("x",coords[i][0]);tick.setAttribute("y",coords[i][1]);});
      }
      plotObserver?.disconnect();
      plotObserver=new ResizeObserver(fitPlot);
      plotObserver.observe(plot);
      fitPlot();
    }
    // Preserve the original path geometry, discontinuities, focusable dots and tooltips.
    const currentPlot=[replay?.id,pack.battery_id].join("/");
    if(currentPlot!==previousPlot) {
      const traces=document.createElementNS(svgNS,"g");
      traces.setAttribute("class","pv-enter-trace");
      traces.append(...plot.querySelectorAll(".area,.pv-trace-outline,.reading,.pv-line-segment,.reading-flow,.data-dot,.live-dot,.live-dot-pulse"));
      plot.append(traces);
      previousPlot=currentPlot;
    }
    if(value==null)plot.querySelectorAll(".live-dot,.live-dot-pulse").forEach(dot=>dot.setAttribute("visibility","hidden"));
  }
  window.StaffVisuals={taskFor,enhanceTelemetry};
})();

