"use strict";
const area = document.documentElement.dataset.accountArea;
document.querySelector("#area").textContent = area === "owner" ? "车主服务" : "员工工作台";
document.querySelector("form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector("button"), message = form.querySelector("[role=alert]");
  button.disabled = true;
  try {
    const response = await fetch("/api/login/" + area, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    if (!response.ok) throw Error(response.status === 401 ? "账号、密码或登录入口不正确。" : "登录失败，请重试。");
    location.reload();
  } catch (error) { message.textContent = error.message; }
  finally { button.disabled = false; }
});
