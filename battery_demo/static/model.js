(() => {
  "use strict";

  const trigger = document.querySelector("#model-setup");
  if (!trigger) return;

  const resource = "/api/battery/model";
  const dialog = document.createElement("dialog");
  dialog.className = "model-dialog";
  dialog.id = "model-section";
  dialog.setAttribute("aria-labelledby", "model-heading");
  dialog.innerHTML = `
    <header class="model-dialog__header">
      <div>
        <h2 id="model-heading" tabindex="-1">雅迪云模型设置</h2>
        <p>按主办方提供的接口资料填写，保存后即可测试。</p>
      </div>
      <button class="button button-secondary model-dialog__close" type="button" data-model-close>关闭</button>
    </header>
    <form class="model-dialog__form" autocomplete="off" novalidate>
      <p class="model-dialog__connection" data-model-connection>正在读取配置…</p>
      <fieldset class="model-dialog__fields" aria-label="雅迪接口配置" disabled>
        <div class="model-dialog__field">
          <label for="model-protocol">接口协议</label>
          <select id="model-protocol">
            <option value="chat_completions">兼容 Chat Completions</option>
            <option value="webhook">自定义 JSON Webhook</option>
          </select>
        </div>
        <div class="model-dialog__field">
          <label for="model-endpoint">完整接口地址</label>
          <input id="model-endpoint" type="url" inputmode="url" autocomplete="off"
                 autocapitalize="none" spellcheck="false" maxlength="600" required
                 aria-describedby="model-endpoint-help">
          <small id="model-endpoint-help">使用 HTTPS，填写主办方提供的完整地址及路径。令牌单独填写。</small>
        </div>
        <div class="model-dialog__field">
          <label for="model-name">模型代码 <span data-model-name-note>可选</span></label>
          <input id="model-name" type="text" autocomplete="off" autocapitalize="none" spellcheck="false">
        </div>
        <div class="model-dialog__field">
          <label for="model-token">访问令牌 <span>可选</span></label>
          <input id="model-token" type="password" autocomplete="off" maxlength="2000"
                 aria-describedby="model-token-help">
          <small id="model-token-help">令牌仅保留在服务内存中。重启服务后请重新输入令牌。</small>
          <label class="model-dialog__checkbox" data-model-clear-token-wrap hidden>
            <input type="checkbox" data-model-clear-token>
            <span>保存时清除同一地址的现有令牌</span>
          </label>
        </div>
      </fieldset>
      <footer class="model-dialog__footer">
        <p>测试连接会向已保存的地址发送一条模拟研判样例。</p>
        <p class="model-dialog__feedback" role="status" aria-live="polite" aria-atomic="true"></p>
        <div class="model-dialog__actions">
          <button class="button model-dialog__clear" type="button" data-model-clear disabled>清除配置</button>
          <button class="button button-secondary" type="button" data-model-test disabled>测试连接</button>
          <button class="button button-primary" type="submit" disabled>保存配置</button>
        </div>
      </footer>
    </form>`;
  document.body.append(dialog);
  trigger.setAttribute("aria-haspopup", "dialog");
  trigger.setAttribute("aria-controls", dialog.id);

  const form = dialog.querySelector("form");
  const fields = dialog.querySelector("fieldset");
  const endpoint = dialog.querySelector("#model-endpoint");
  const protocol = dialog.querySelector("#model-protocol");
  const model = dialog.querySelector("#model-name");
  const token = dialog.querySelector("#model-token");
  const removeToken = dialog.querySelector("[data-model-clear-token]");
  const removeTokenWrap = dialog.querySelector("[data-model-clear-token-wrap]");
  const nameNote = dialog.querySelector("[data-model-name-note]");
  const connection = dialog.querySelector("[data-model-connection]");
  const messageBox = dialog.querySelector(".model-dialog__feedback");
  const saveButton = dialog.querySelector("[type=submit]");
  const clearButton = dialog.querySelector("[data-model-clear]");
  const testButton = dialog.querySelector("[data-model-test]");
  let saved = null;
  let busy = "";

  function message(text, tone = "") {
    messageBox.textContent = text;
    messageBox.dataset.tone = tone;
  }

  function refreshControls() {
    const ready = Boolean(saved);
    const configured = Boolean(saved?.configured);
    const chat = protocol.value === "chat_completions";
    const sameEndpoint = Boolean(saved?.endpoint && endpoint.value.trim() === saved.endpoint);
    const canClearToken = sameEndpoint && saved.has_token;
    const changed = ready && (
      endpoint.value.trim() !== (saved.endpoint ?? "") ||
      protocol.value !== saved.protocol ||
      model.value.trim() !== (saved.model ?? "") ||
      token.value !== "" ||
      removeToken.checked
    );

    fields.disabled = Boolean(busy) || !ready;
    form.setAttribute("aria-busy", String(Boolean(busy)));
    model.required = chat;
    nameNote.textContent = chat ? "必填" : "可选";
    removeTokenWrap.hidden = !canClearToken;
    if (!canClearToken) removeToken.checked = false;
    token.disabled = removeToken.checked;
    saveButton.disabled = Boolean(busy) || !ready;
    clearButton.disabled = Boolean(busy) || !configured;
    testButton.disabled = Boolean(busy) || !configured || changed;
    saveButton.textContent = busy === "save" ? "正在保存…" : "保存配置";
    clearButton.textContent = busy === "clear" ? "正在清除…" : "清除配置";
    testButton.textContent = busy === "test" ? "正在测试…" : "测试连接";

    if (!ready) {
      connection.textContent = busy === "load" ? "正在读取配置…" : "配置未读取";
    } else if (changed) {
      connection.textContent = "有未保存的修改，保存后可测试连接。";
    } else if (configured) {
      const source = saved.source === "environment" ? "环境变量" : "本机设置";
      connection.textContent = "已配置 · " + source + (saved.has_token ? " · 令牌已载入" : " · 未设置令牌");
    } else {
      connection.textContent = "使用本地知识库解释，尚未接入雅迪云模型。";
    }
    connection.dataset.configured = String(configured && !changed);
  }

  function applySettings(settings) {
    saved = settings;
    endpoint.value = settings.endpoint ?? "";
    protocol.value = settings.protocol;
    model.value = settings.model ?? "";
    token.value = "";
    removeToken.checked = false;
  }

  async function request(path, method, body) {
    const options = { method, cache: "no-store", credentials: "same-origin" };
    if (body !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    const payload = await response.json().catch(() => null);
    if (!response.ok || !payload) {
      const detail = typeof payload?.detail === "string" ? payload.detail : "";
      throw new Error(detail || "服务暂时无法访问，请稍后重试。");
    }
    return payload;
  }

  async function run(operation, action) {
    if (busy) return;
    busy = operation;
    message("");
    refreshControls();
    try {
      await action();
    } catch (error) {
      message(error.message || "操作失败，请重试。", "error");
    } finally {
      busy = "";
      refreshControls();
    }
  }

  trigger.addEventListener("click", () => {
    if (dialog.open) return;
    dialog.showModal();
    dialog.querySelector("h2").focus();
    run("load", async () => {
      saved = null;
      refreshControls();
      applySettings(await request(resource, "GET"));
    });
  });

  dialog.querySelector("[data-model-close]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    token.value = "";
    removeToken.checked = false;
    trigger.focus();
  });
  form.addEventListener("input", () => {
    endpoint.removeAttribute("aria-invalid");
    model.removeAttribute("aria-invalid");
    token.removeAttribute("aria-invalid");
    message("");
    refreshControls();
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (busy || !saved) return;

    const endpointValue = endpoint.value.trim();
    const modelValue = model.value.trim();
    let url;
    try {
      url = new URL(endpointValue);
    } catch {
      url = null;
    }
    if (!url || !endpointValue.startsWith("https://") || url.protocol !== "https:" ||
        url.username || url.password || url.search || url.hash || /\s/.test(endpointValue)) {
      endpoint.setAttribute("aria-invalid", "true");
      message("请输入 HTTPS 完整接口地址，去掉账号、密码和查询参数。", "error");
      endpoint.focus();
      return;
    }
    if (model.required && !modelValue) {
      model.setAttribute("aria-invalid", "true");
      message("兼容 Chat Completions 需要填写主办方提供的模型代码。", "error");
      model.focus();
      return;
    }
    if (!removeToken.checked && /\s/.test(token.value)) {
      token.setAttribute("aria-invalid", "true");
      message("令牌不能包含空格或换行，请重新输入。", "error");
      token.value = "";
      token.focus();
      return;
    }

    const update = { endpoint: endpointValue, protocol: protocol.value, model: modelValue };
    if (removeToken.checked) update.token = "";
    else if (token.value) update.token = token.value;
    token.value = "";
    run("save", async () => {
      const pending = request(resource, "PUT", update);
      delete update.token;
      applySettings(await pending);
      message("已保存配置，可以测试连接。", "success");
      window.dispatchEvent(new Event("battery:model-changed"));
    });
  });

  clearButton.addEventListener("click", () => run("clear", async () => {
    token.value = "";
    applySettings(await request(resource, "DELETE"));
    message("已清除云模型配置，已切回本地知识库解释。", "success");
    window.dispatchEvent(new Event("battery:model-changed"));
  }));

  testButton.addEventListener("click", () => run("test", async () => {
    const result = await request(resource + "/test", "POST", {});
    const feedback = result.message || (result.ok ? "雅迪云模型连接成功。" : "连接测试失败，请核对配置。");
    message(feedback, result.ok ? "success" : "error");
  }));
})();
