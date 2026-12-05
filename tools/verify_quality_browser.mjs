// Isolated two-account Chrome smoke test. Set CHROME_BIN to run with another Chromium build.
import {spawn} from "node:child_process";
import {mkdir, mkdtemp, readFile, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import path from "node:path";
import net from "node:net";
import {setTimeout as delay} from "node:timers/promises";
import {fileURLToPath} from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const temp = await mkdtemp(path.join(tmpdir(), "battery-quality-test-"));
const out = path.join(root,"outputs","验收","质量研发实验归档");
await mkdir(out, {recursive:true});
async function port() {
  const socket = net.createServer();
  await new Promise(resolve => socket.listen(0,"127.0.0.1",resolve));
  const result = socket.address().port;
  await new Promise(resolve => socket.close(resolve));
  return result;
}
async function retry(fn, label) {
  const end = Date.now() + 30000;
  let error;
  while (Date.now() < end) {
    try { const result = await fn(); if (result) return result; } catch (e) { error = e; }
    await delay(200);
  }
  throw new Error(`Timeout: ${label}: ${error?.message || ""}`);
}
const httpPort = await port(), debugPort = await port();
const origin = `http://127.0.0.1:${httpPort}`, debugging = `http://127.0.0.1:${debugPort}`;
const dbPath = path.join(temp, "demo.db"), loginDir = path.join(temp,"login");
const setup = [
  "import sys, uvicorn", "from battery_demo.app import create_app",
  "uvicorn.run(create_app(sys.argv[1],auto_tick=False),host='127.0.0.1',port=int(sys.argv[2]),log_level='warning')"
].join("\n");
const python = process.env.PYTHON_BIN || path.join(root,".venv",process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
const server = spawn(python,["-B","-c",setup,dbPath,String(httpPort)],{cwd:root,windowsHide:true,
  env:{...process.env,BATTERY_PASSWORD_LOGIN:"1",BATTERY_ACCOUNT_DIR:loginDir},stdio:["ignore","ignore","inherit"]});
let browser, socket;
try {
  console.log("Isolated quality test at",origin);
  await retry(async()=>{
    if (server.exitCode !== null) throw new Error("server exit " + server.exitCode);
    const status = (await fetch(origin+"/owner")).status;
    if (status !== 200) throw new Error("HTTP " + status);
    return true;
  },"local service");
  const passwords = new Map((await readFile(path.join(loginDir,"首次登录.txt"),"utf8")).trim().split(/\r?\n/)
    .filter(s => s.includes("\t")).map(s=>s.split("\t")));
  const cookies = new Map();
  async function api(who, endpoint, data, expected=200) {
    const headers = {"Content-Type":"application/json"};
    if (cookies.has(who)) headers.Cookie = cookies.get(who);
    const res = await fetch(origin + endpoint, {method:data === undefined ? "GET" : "POST",headers,
      body:data === undefined ? undefined : JSON.stringify(data)});
    if (res.status !== expected) throw new Error(`${endpoint}: ${res.status} ${await res.text()}`);
    if (endpoint.startsWith("/api/login/")) cookies.set(who,res.headers.getSetCookie().map(s=>s.split(";")[0]).join("; "));
    return res.json();
  }
  for (const who of ["dispatch","north","owner-a"]) {
    await api(who,"/api/login/" + (who === "owner-a" ? "owner":"staff"),{username:who,password:passwords.get(who)});
  }
  const initial = (await api("dispatch","/api/battery/state")).replay;
  const step = () => api("dispatch",`/api/battery/replays/${initial.id}/control`,{action:"step"});
  for (let i=initial.completed_windows; i<5; i++) await step();
  const yellow = (await api("owner-a","/api/owner/overview")).batteries[0];
  if (yellow.severity !== "yellow") throw new Error("expected W5 yellow");
  const ticket = await api("owner-a",`/api/owner/events/${yellow.event_id}/request`,{});
  const action = `/api/battery/tickets/${ticket.id}/action`;
  await api("dispatch",action,{action:"assign",site:"north",request_id:"north-assign"});
  const yellowReview = await api("north",action,{action:"review",request_id:"yellow-check",expected_revision:1,
    outcome:"not_found",evidence:"第5窗黄警模拟复查",measure:"跟踪后续充电窗",public_summary:"初次核查完成，请留意后续提醒。"});
  await step();
  const red = (await api("owner-a","/api/owner/overview")).batteries[0];
  if (red.severity !== "red" || red.event_id !== yellow.event_id || red.ticket_id !== ticket.id) throw Error("missing same-event upgrade");
  await api("north",action,{action:"close",request_id:"stale",expected_revision:1},409);
  const redReview = await api("north",action,{action:"review",request_id:"red-check",expected_revision:2,
    outcome:"confirmed",evidence:"第6窗红警完成模拟双信号复核",measure:"复核最近数据并登记",public_summary:"已按升级后提醒完成网点复核。"});
  await api("north",action,{action:"close",request_id:"confirmed-close",expected_revision:2});
  const publicTicket = await api("owner-a",`/api/owner/tickets/${ticket.id}`);
  if (publicTicket.status !== "closed" || !publicTicket.public_summary) throw Error("missing owner outcome");
  for (let i=6; i<initial.total_windows; i++) await step();
  browser = spawn(process.env.CHROME_BIN || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    ["--headless=new","--disable-gpu","--disable-background-networking","--no-first-run",
      `--remote-debugging-port=${debugPort}`,`--user-data-dir=${path.join(temp,"chrome")}`,"--window-size=1365,950","about:blank"],
    {windowsHide:true,stdio:"ignore"});
  const tab = await retry(async()=>(await (await fetch(debugging+"/json/list")).json()).find(t=>t.type==="page"),"browser");
  socket = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((ok,no)=>{socket.onopen=ok; socket.onerror=no;});
  let serial = 0;
  const pending = new Map();
  socket.onmessage = event => {
    const msg = JSON.parse(event.data), action = pending.get(msg.id);
    if (!action) return;
    pending.delete(msg.id);
    if (msg.error) action.reject(new Error(msg.error.message)); else action.resolve(msg.result);
  };
  function call(method, params={}) {
    const id = ++serial;
    return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
  }
  async function page(expression) {
    const reply = await call("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
    if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.text);
    return reply.result.value;
  }
  async function navigate(url) {
    await call("Page.navigate",{url});
    await retry(()=>page("document.readyState==='complete' && location.href.startsWith("+JSON.stringify(origin)+")"), "navigate");
  }
  async function form(kind, data) {
    const selector = `form[data-form="${kind}"]`;
    await retry(()=>page(`!!document.querySelector(${JSON.stringify(selector)})`), kind);
    await page(`(() => {const f=document.querySelector(${JSON.stringify(selector)}); const d=f.closest('details'); if(d) d.open=true;
      for(const [k,v] of Object.entries(${JSON.stringify(data)})){ f.elements[k].value=v; f.elements[k].dispatchEvent(new Event('input',{bubbles:true})); }
      if(!f.reportValidity()) throw Error('invalid form'); f.requestSubmit(); return true;})()`);
  }
  async function login(who, section) {
    await navigate(origin+"/console#"+section);
    await retry(()=>page("!!document.querySelector('input[name=username]')"),"login form");
    await page(`(()=>{const f=document.querySelector('form');f.username.value=${JSON.stringify(who)};f.password.value=${JSON.stringify(passwords.get(who))};f.requestSubmit()})()`);
  }
  async function screenshot(name) {
    const img = await call("Page.captureScreenshot",{format:"png"});
    await writeFile(path.join(out,name),Buffer.from(img.data,"base64"));
  }
  await login("quality","quality");
  await form("research-investigation",{});
  await form("research-case",{hypothesis:"弱故障条件下仍有可观测提前量",owner:"研发演示岗",action:"用新留出集检验提前目标"});
  await retry(()=>page("document.body.innerText.includes('研发演示岗')"),"saved improvement");
  await screenshot("01-批次调查.png");
  await page("fetch('/api/logout/staff',{method:'POST'}).then(r=>r.ok)");
  await login("engineering","engineering");
  await form("research-experiment",{min_paired:"6",min_lead_gain_seconds:"60"});
  await form("research-decision",{choice:"collect_more",reason:"配对提前量不足60秒，保留异常输入案例"});
  await retry(()=>page("document.body.innerText.includes('配对提前量不足60秒')"),"archived decision");
  await screenshot("02-实验评审.png");
  const id = await page("document.querySelector('button[data-experiment]').dataset.experiment");
  const archive = await page(`fetch('/api/battery/engineering/experiments/${id}/report').then(r=>r.json())`);
  const md = await page(`fetch('/api/battery/engineering/experiments/${id}/report?format=markdown').then(r=>r.text())`);
  if (archive.gate !== "not_met" || archive.decision?.choice !== "collect_more") throw Error("wrong decision");
  const [a,b] = archive.investigation.groups;
  const reference = a.references.find(r=>r.ticket_id === ticket.id && r.event_id === yellow.event_id);
  if (!reference || a.confirmed !== 1 || a.affected !== 5 || a.observed !== 20 || b.affected !== 1 || b.observed !== 20)
    throw Error("quality denominators or ticket provenance changed");
  const chain = {replay_id:initial.id,seed:initial.seed,battery_id:yellow.battery_id,event_id:yellow.event_id,
    ticket_id:ticket.id,first_review:yellowReview.review_history[0],red_review:redReview.review_history[1],
    stale_close_status:409,owner_public_ticket:publicTicket,investigation_id:archive.investigation.id,
    groups:[a,b].map(g=>({batch:g.batch,observed:g.observed,affected:g.affected,confirmed:g.confirmed})),
    quality_reference:reference,improvement_id:archive.improvement_id,experiment_id:id,gate:archive.gate,
    decision:archive.decision,scope:"隔离数据库的模拟回放，工单经三个独立账号办理，质量和研发使用真实 Chrome 表单。"};
  await writeFile(path.join(out,"A01同回放五侧链路.json"),JSON.stringify(chain,null,2)+"\n","utf8");
  await writeFile(path.join(out,"实验归档.json"),JSON.stringify(archive,null,2)+"\n","utf8");
  await writeFile(path.join(out,"实验归档.md"),md,"utf8");
  console.log(JSON.stringify({investigation:archive.investigation.id,improvement:archive.improvement_id,
    experiment:id,gate:archive.gate,reviewer:archive.decision.reviewer,decision:archive.decision.choice},null,2));
} finally {
  socket?.close();
  browser?.kill();
  server.kill();
}
