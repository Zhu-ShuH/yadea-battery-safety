/* 共享交互组件：轻提示（toast）。
 *
 * 同一套提示在员工后台与车主端复用，避免「四套反馈通道」继续分叉：
 * - info / success：自动消失
 * - warn：稍长停留
 * - error：停留到用户手动关闭
 */
(function () {
  const DURATIONS = { info: 4500, success: 4500, warn: 8000, error: 0 };

  function host() {
    let stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("aria-live", "polite");
      document.body.append(stack);
    }
    return stack;
  }

  function showToast(message, tone = "info") {
    if (!message) return null;
    const item = document.createElement("div");
    item.className = "toast";
    item.dataset.tone = tone;
    item.setAttribute("role", tone === "error" ? "alert" : "status");
    const text = document.createElement("span");
    text.className = "toast__text";
    text.textContent = String(message);
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast__close";
    close.setAttribute("aria-label", "关闭提示");
    close.textContent = "×";
    close.addEventListener("click", () => item.remove());
    item.append(text, close);
    host().append(item);
    const duration = DURATIONS[tone] ?? DURATIONS.info;
    if (duration) setTimeout(() => item.remove(), duration);
    return item;
  }

  function clearToasts() {
    const stack = document.querySelector(".toast-stack");
    if (stack) stack.replaceChildren();
  }

  /* 忙碌态：按钮显示转圈并对读屏软件播报「处理中」，但保留原文字，避免宽度跳动。 */
  function busy(button, state) {
    if (!button) return;
    if (state) button.setAttribute("aria-busy", "true");
    else button.removeAttribute("aria-busy");
  }

  window.ui = Object.assign(window.ui || {}, { showToast, clearToasts, busy });
  window.showToast = showToast;
})();
