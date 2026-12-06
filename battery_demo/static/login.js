"use strict";

(function () {
  const area = document.documentElement.dataset.accountArea === "owner" ? "owner" : "staff";
  const form = document.querySelector("#login-form") || document.querySelector("form");
  const areaBadge = document.querySelector("#area");
  const subtitle = document.querySelector("#area-subtitle");
  const areaTip = document.querySelector("#area-tip");
  const alertBox = form.querySelector("[role=alert]");
  const submitBtn = form.querySelector("button[type=submit], button");
  const usernameInput = form.elements.username;
  const passwordInput = form.elements.password;
  const chipsHost = document.querySelector("#login-role-chips");

  const ROLES = {
    owner: [
      { id: "owner-a", label: "车主 A · 2 台电池" },
      { id: "owner-b", label: "车主 B · 1 台电池" },
    ],
    staff: [
      { id: "analyst", label: "分析岗" },
      { id: "dispatch", label: "调度岗" },
      { id: "north", label: "城北网点" },
      { id: "east", label: "城东网点" },
      { id: "quality", label: "质量岗" },
      { id: "engineering", label: "研发岗" },
      { id: "admin", label: "平台运维" },
    ],
  };

  const OWNER_SET = new Set(ROLES.owner.map((item) => item.id));
  const STAFF_SET = new Set(ROLES.staff.map((item) => item.id));

  if (areaBadge) {
    areaBadge.textContent = area === "owner" ? "车主服务" : "员工工作台";
  }
  if (subtitle) {
    subtitle.textContent = area === "owner"
      ? "查看本人绑定电池状态、电池小助理问答与透明工单进度。"
      : "按岗位进入遥测分析、工单调度、网点核查、批次质量或研发复验工作台。";
  }

  for (const link of document.querySelectorAll("[data-switch-area]")) {
    if (link.dataset.switchArea === area) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }

  if (chipsHost) {
    chipsHost.replaceChildren(...ROLES[area].map((role) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "login-role-chip";
      const code = document.createElement("span");
      code.textContent = role.id;
      const desc = document.createElement("small");
      desc.textContent = role.label;
      btn.append(code, desc);
      btn.addEventListener("click", () => {
        usernameInput.value = role.id;
        syncAreaTip();
        hideAlert();
        passwordInput.focus();
      });
      return btn;
    }));
  }

  const isLocalHost = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
  if (isLocalHost && (location.port === "8809" || document.documentElement.dataset.demoGuide === "1")) {
    const link = document.createElement("a");
    link.href = "/static/demo-login.html";
    link.className = "login-demo-link";
    link.textContent = "演示快捷登录 · 选择身份 →";
    form.append(link);
  }

  function detectMismatch(name) {
    const clean = String(name || "").trim().toLowerCase();
    if (!clean) return null;
    if (area === "owner" && STAFF_SET.has(clean)) {
      return { target: "/console", label: "员工工作台", roleType: "员工岗位账号" };
    }
    if (area === "staff" && OWNER_SET.has(clean)) {
      return { target: "/owner", label: "车主服务", roleType: "车主账号" };
    }
    return null;
  }

  function setRichMessage(el, prefixText, linkText, href) {
    el.replaceChildren(document.createTextNode(prefixText));
    if (linkText && href) {
      const a = document.createElement("a");
      a.href = href;
      a.textContent = linkText;
      el.append(a);
    }
    el.hidden = false;
  }

  function hideAlert() {
    if (!alertBox) return;
    alertBox.hidden = true;
    alertBox.textContent = "";
  }

  function syncAreaTip() {
    if (!areaTip) return;
    const mismatch = detectMismatch(usernameInput.value);
    if (!mismatch) {
      areaTip.hidden = true;
      areaTip.textContent = "";
      return;
    }
    setRichMessage(
      areaTip,
      `「${usernameInput.value.trim()}」属于${mismatch.roleType}，请前往`,
      `${mismatch.label}入口登录 →`,
      mismatch.target
    );
  }

  usernameInput.addEventListener("input", () => {
    syncAreaTip();
    hideAlert();
  });
  passwordInput.addEventListener("input", hideAlert);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const username = usernameInput.value.trim();
    const password = passwordInput.value;

    if (!username || !password) {
      setRichMessage(alertBox, !username ? "请先输入登录账号。" : "请输入登录密码。", "", "");
      (!username ? usernameInput : passwordInput).focus();
      return;
    }

    const mismatch = detectMismatch(username);
    if (mismatch) {
      setRichMessage(
        alertBox,
        `账号「${username}」属于${mismatch.roleType}，当前入口无法登录。请切换至`,
        `${mismatch.label} →`,
        mismatch.target
      );
      return;
    }

    hideAlert();
    submitBtn.disabled = true;
    window.ui?.busy(submitBtn, true);

    try {
      const response = await fetch("/api/login/" + area, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) {
        const errText = response.status === 401
          ? "账号或密码不正确，请核对密码（本地默认初始密码为 12345678，见 var/login/首次登录.txt）后重试。"
          : "登录请求失败，请稍后重试。";
        throw new Error(errText);
      }
      location.reload();
    } catch (error) {
      setRichMessage(alertBox, error.message || "登录失败，请重试。", "", "");
      passwordInput.select();
    } finally {
      submitBtn.disabled = false;
      window.ui?.busy(submitBtn, false);
    }
  });
})();
