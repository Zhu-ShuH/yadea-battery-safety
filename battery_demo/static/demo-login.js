"use strict";
const demoRoles = {
  owner: {"owner-a": "车主 A · A01", "owner-b": "车主 B · B01"},
  staff: {admin: "管理员", analyst: "分析岗", dispatch: "售后调度", north: "北区网点", east: "东区网点", quality: "质量岗", engineering: "研发岗"}
};
const message = document.querySelector("[role=status]");
if (!["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) {
  message.textContent = "请在本机演示服务中打开。";
} else {
  for (const [area, roles] of Object.entries(demoRoles)) {
    for (const [username, label] of Object.entries(roles)) {
      const button = document.createElement("button");
      button.className = "button button-secondary";
      button.type = "button";
      button.textContent = label;
      button.dataset.account = username;
      button.onclick = async () => {
        const buttons = document.querySelectorAll(".roles button");
        buttons.forEach(item => {item.disabled = true;});
        message.textContent = "正在登录" + label + "…";
        try {
          const result = await fetch("/api/login/" + area, {method:"POST", credentials:"same-origin",
            headers:{"Content-Type":"application/json"}, body:JSON.stringify({username, password:"12345678"})});
          if (!result.ok) throw Error("此账号未启用统一演示密码，请从普通登录页进入。");
          location.assign(area === "owner" ? "/owner" : "/console");
        } catch (error) {
          message.textContent = error.message;
          buttons.forEach(item => {item.disabled = false;});
        }
      };
      document.getElementById(area).append(button);
    }
  }
}
