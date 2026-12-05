/* 主题运行时：跟随系统 / 手动浅色 / 手动深色。
 *
 * 本脚本在 <head> 内同步执行（不加 defer），于首屏绘制前把最终主题写进
 * <html data-theme>，避免深色模式下的白屏闪烁。
 *
 * 对外接口：window.diananTheme.set("system" | "light" | "dark")
 * URL 参数 ?theme=light|dark|system 可临时覆盖，便于验收截图。
 */
(function () {
  const KEY = "dianan-theme";
  const MODES = ["system", "light", "dark"];
  const LABELS = { system: "跟随系统", light: "浅色", dark: "深色" };
  const root = document.documentElement;
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const override = new URLSearchParams(location.search).get("theme");

  function read() {
    if (override === "light" || override === "dark" || override === "system") return override;
    try {
      const saved = localStorage.getItem(KEY);
      if (saved === "light" || saved === "dark" || saved === "system") return saved;
    } catch (error) {
      /* 隐私模式下无法持久化，忽略即可 */
    }
    return "system";
  }

  let mode = read();

  function resolved() {
    return mode === "dark" || (mode === "system" && media.matches);
  }

  function renderSwitches() {
    for (const button of document.querySelectorAll("[data-theme-switch]")) {
      button.dataset.mode = mode;
      const label = `主题：${LABELS[mode]}（点击切换）`;
      button.setAttribute("aria-label", label);
      button.title = label;
    }
  }

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let themeTransitionTimer = 0;

  function apply(animate = false) {
    const dark = resolved();
    if (animate && !reduceMotion.matches) {
      root.classList.add("theme-transitioning");
      window.clearTimeout(themeTransitionTimer);
      themeTransitionTimer = window.setTimeout(() => root.classList.remove("theme-transitioning"), 220);
    }
    root.dataset.theme = dark ? "dark" : "light";
    root.dataset.themeMode = mode;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", dark ? "#070b12" : "#f1f5f9");
    renderSwitches();
    window.dispatchEvent(new CustomEvent("dianan:themechange", { detail: { dark, mode } }));
  }

  apply(false);

  /* 脚本在 <head> 内执行，此时页面还没有主题按钮，DOM 就绪后再渲染一次。 */
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", renderSwitches);
  } else {
    renderSwitches();
  }

  if (media.addEventListener) {
    media.addEventListener("change", () => { if (mode === "system") apply(true); });
  } else if (media.addListener) {
    media.addListener(() => { if (mode === "system") apply(true); });
  }

  window.diananTheme = {
    get mode() { return mode; },
    get dark() { return resolved(); },
    set(next) {
      mode = next === "light" || next === "dark" || next === "system" ? next : "system";
      try { localStorage.setItem(KEY, mode); } catch (error) { /* 忽略 */ }
      apply(true);
    },
    toggle() { this.set(resolved() ? "light" : "dark"); },
    cycle() {
      this.set(MODES[(MODES.indexOf(mode) + 1) % MODES.length]);
    },
  };

  /* 主题切换控件：点击在「跟随系统 → 浅色 → 深色」之间循环。 */
  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-theme-switch]");
    if (!button) return;
    event.preventDefault();
    window.diananTheme.cycle();
  });
})();
