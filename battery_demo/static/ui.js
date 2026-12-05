/* 共享交互组件：轻提示（toast）、自助改密弹窗、可选答辩脚本浮条。
 * 颜色一律取自 /static/tokens.css，不写死任何颜色常量。
 */
(function () {
  const DURATIONS = { info: 4500, success: 4500, warn: 8000, error: 0 };

  function host(container) {
    const activeDialog = container || [...document.querySelectorAll("dialog[open]")].at(-1) || null;
    if (activeDialog) {
      let stack = activeDialog.querySelector(":scope > .toast-stack--in-dialog");
      if (!stack) {
        stack = document.createElement("div");
        stack.className = "toast-stack toast-stack--in-dialog";
        stack.setAttribute("aria-live", "polite");
        activeDialog.append(stack);
      }
      return stack;
    }
    let stack = document.querySelector("body > .toast-stack, .toast-stack:not(.toast-stack--in-dialog)");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("aria-live", "polite");
      document.body.append(stack);
    }
    return stack;
  }

  function showToast(message, tone = "info", options = {}) {
    if (!message) return null;
    const opts = options && typeof options === "object" ? options : {};
    const item = document.createElement("div");
    item.className = "toast";
    item.dataset.tone = tone;
    item.setAttribute("role", tone === "error" ? "alert" : "status");
    const text = document.createElement("span");
    text.className = "toast__text";
    text.textContent = String(message);
    let timer = 0;
    const dismiss = () => {
      if (timer) window.clearTimeout(timer);
      item.remove();
    };
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast__close";
    close.setAttribute("aria-label", "关闭提示");
    close.textContent = "×";
    close.addEventListener("click", dismiss);
    item.append(text);
    if (opts.actionLabel && typeof opts.onAction === "function") {
      const actionBtn = document.createElement("button");
      actionBtn.type = "button";
      actionBtn.className = "toast__action";
      actionBtn.textContent = String(opts.actionLabel);
      actionBtn.addEventListener("click", () => {
        dismiss();
        opts.onAction();
      });
      item.append(actionBtn);
    }
    item.append(close);
    host(opts.container).append(item);
    const duration = typeof opts.duration === "number" ? opts.duration : (DURATIONS[tone] ?? DURATIONS.info);
    if (duration > 0) timer = window.setTimeout(dismiss, duration);
    return item;
  }

  function clearToasts() {
    for (const stack of document.querySelectorAll(".toast-stack")) {
      stack.replaceChildren();
    }
  }

  function busy(button, state) {
    if (!button) return;
    if (state) button.setAttribute("aria-busy", "true");
    else button.removeAttribute("aria-busy");
  }

  function bindPasswordDialog(trigger, area) {
    if (!trigger || !area) return;
    const dialog = document.createElement("dialog");
    dialog.className = "pw-dialog";
    dialog.setAttribute("aria-labelledby", "pw-dialog-title");
    dialog.innerHTML = `
      <form class="pw-form" autocomplete="off">
        <div class="pw-head"><h2 id="pw-dialog-title">修改登录密码</h2>
          <button type="button" class="button button-secondary" data-pw-close>关闭</button></div>
        <label class="pw-field"><span>当前密码</span>
          <input type="password" name="current_password" required autocomplete="current-password" maxlength="256"></label>
        <label class="pw-field"><span>新密码（8–256 位，不含空格）</span>
          <input type="password" name="new_password" required minlength="8" maxlength="256" autocomplete="new-password"></label>
        <label class="pw-field"><span>确认新密码</span>
          <input type="password" name="confirm_password" required minlength="8" maxlength="256" autocomplete="new-password"></label>
        <div class="field-hint-live" data-pw-hint hidden></div>
        <p class="pw-msg" role="status" hidden></p>
        <div class="pw-actions"><button type="submit" class="button button-primary">保存新密码</button></div>
      </form>`;
    document.body.append(dialog);
    const form = dialog.querySelector("form");
    const msg = dialog.querySelector(".pw-msg");
    const hint = dialog.querySelector("[data-pw-hint]");
    const submit = form.querySelector("[type=submit]");
    function syncHint() {
      const next = form.elements.new_password.value;
      const confirm = form.elements.confirm_password.value;
      if (!next && !confirm) {
        hint.hidden = true;
        return;
      }
      hint.hidden = false;
      if (/\s/.test(next)) {
        hint.dataset.state = "warn";
        hint.textContent = "密码不能包含空格";
      } else if (next.length < 8) {
        hint.dataset.state = "warn";
        hint.textContent = `还差 ${8 - next.length} 位（至少 8 位）`;
      } else if (confirm && next !== confirm) {
        hint.dataset.state = "warn";
        hint.textContent = "两次输入的新密码不一致";
      } else if (confirm && next === confirm) {
        hint.dataset.state = "ok";
        hint.textContent = "新密码格式符合要求且两次一致";
      } else {
        hint.dataset.state = "ok";
        hint.textContent = "长度符合要求，请再次确认";
      }
    }
    form.elements.new_password.addEventListener("input", syncHint);
    form.elements.confirm_password.addEventListener("input", syncHint);
    trigger.addEventListener("click", () => {
      form.reset();
      msg.hidden = true;
      hint.hidden = true;
      dialog.showModal();
      form.elements.current_password.focus();
    });
    dialog.querySelector("[data-pw-close]").addEventListener("click", () => dialog.close());
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = Object.fromEntries(new FormData(form));
      if (data.new_password !== data.confirm_password) {
        msg.textContent = "两次输入的新密码不一致。";
        msg.hidden = false;
        return;
      }
      submit.disabled = true;
      busy(submit, true);
      msg.hidden = true;
      try {
        const res = await fetch(`/api/account/password/${encodeURIComponent(area)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify({ current_password: data.current_password, new_password: data.new_password }),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "密码修改失败，请核对输入。");
        dialog.close();
        showToast("登录密码已更新，当前会话已刷新。", "success");
      } catch (err) {
        msg.textContent = err.message || "修改失败，请重试。";
        msg.hidden = false;
      } finally {
        submit.disabled = false;
        busy(submit, false);
      }
    });
  }

  function initDemoGuide() {
    if (document.documentElement.dataset.demoGuide !== "1") return;
    if (document.querySelector(".demo-guide")) return;
    const guide = document.createElement("aside");
    guide.className = "demo-guide";
    guide.setAttribute("aria-label", "答辩三分钟脚本提示");
    guide.innerHTML = `
      <details>
        <summary>三分钟答辩脚本提示（仅展示，不绕过鉴权）</summary>
        <ol>
          <li><b>0:00 预测</b>：调度推进至第 4 窗（120s），分析岗选 A01 核对三模型评分与逻辑回归贡献，提交预测复核线索。</li>
          <li><b>0:25 车主申请</b>：推进至第 5 窗黄警，owner-a 首屏点「申请核查」记下 WO 单号。</li>
          <li><b>0:50 升红派单</b>：推进至第 6 窗确认同号升红；dispatch 派单至城北站，城东站不可见。</li>
          <li><b>1:15 核查结案</b>：north 勾选核查清单、填内部证据与对外公开说明后结案；owner-a 查站名与公开结论。</li>
          <li><b>2:05 批次与研发</b>：推进至第 12 窗，quality 看 5/20 对 1/20 与结论分布并建改进单；engineering 跑标准复验、沙盒压测并查看盲测看板与报告导出。</li>
        </ol>
      </details>`;
    document.body.append(guide);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initDemoGuide, { once: true });
  } else {
    initDemoGuide();
  }

  window.ui = Object.assign(window.ui || {}, { showToast, clearToasts, busy, bindPasswordDialog });
  window.showToast = showToast;
})();
