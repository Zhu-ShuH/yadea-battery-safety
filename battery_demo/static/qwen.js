"use strict";
const form = document.querySelector("form"), statusText = form.querySelector("[role=status]");
const disconnect = document.querySelector("#disconnect");
async function configure(method) {
  const submit = form.querySelector("[type=submit]");
  submit.disabled = disconnect.disabled = true;
  try {
    const opts = {method, cache:"no-store"};
    if (method === "PUT") {
      opts.headers = {"Content-Type":"application/json"};
      opts.body = JSON.stringify(Object.fromEntries(new FormData(form)));
      statusText.textContent = "正在用测试图片验证密钥和视觉模型…";
    }
    const response = await fetch("/api/battery/qwen", opts);
    const data = await response.json();
    if (response.status === 401) {location.reload(); return;}
    if (!response.ok) throw Error(response.status === 403 ? "请使用管理员账号登录。" : typeof data.detail === "string" ? data.detail : "配置无效。");
    statusText.textContent = data.configured ? "已连接 " + data.model + "。小助理文字对话和图片共用这个模型。" : "尚未连接百炼。";
    if (data.configured) {form.elements.region.value = data.region; form.elements.model.value = data.model;}
    if (method === "PUT") form.elements.key.value = "";
    disconnect.hidden = !data.configured;
  } catch (error) {statusText.textContent = error.message;}
  finally {submit.disabled = disconnect.disabled = false;}
}
form.onsubmit = e => { e.preventDefault(); void configure("PUT"); };
disconnect.onclick = () => configure("DELETE");
void configure("GET");
