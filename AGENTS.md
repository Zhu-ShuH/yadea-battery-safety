# AGENTS.md — 雅迪电池安全预警平台（电安卫士）工程协作指南

> 适用范围：本仓库（`yadea-battery-safety`）的开发、测试、文档与 AI 辅助编程任务。  
> 关联文件：产品内 AI 研判智能体的行为边界与话术原则见 [SOUL.md](./SOUL.md)；运行与演示说明见 [README.md](./README.md)；当前实施方案见 `docs/雅迪电池安全AI风险预警平台_实施方案_v1.2.md` 与 `docs/电安卫士_风险因素清单与仿真内核改进方案.md`。

## 1. 项目现状与仓库结构

当前为竞赛全平台原型（基线已由 `cebb176` 迭代至 `integrate/full-platform` 最新全端版本），聚焦**电动自行车锂离子电池充电安全风险预警与主动服务闭环**，已跑通「确定性 1 Hz 仿真回放 / 在线 CSV·XLSX 导入对账 → 30 秒连续窗口规则判级 → 未来 120 秒三模型双轨影子预测 → 带引用受控研判 & 车主电池小助理多轮问答/本地 RapidOCR·千问双路识图 → SOH 健康度/寿命与骑行续航 → 唯一工单修订复核闭环 → 可比批次质量调查快照 → 研发阈值沙盒与留出盲测复验」端到端闭环。

技术栈已固定为 **Python 3.12 + FastAPI + Uvicorn + SQLite (WAL) + 原生 HTML/CSS/JS + pytest (`httpx`)**（可选本地离线 OCR 使用 `RapidOCR` ONNX Runtime + `Pillow`），优先沿用现有栈，不无故引入新框架、微服务或重型依赖。

```text
battery_demo/
  __main__.py          # Uvicorn 入口，默认 127.0.0.1:8787（支持 --host/--port/--demo-guide 及 Bearer 兼容模式）
  app.py               # FastAPI 路由与生命周期（/platform, /owner, /console, /qwen, /api/docs）
  accounts.py          # 9 账号 PBKDF2 密码会话与外部改密热重载（默认初始密码 12345678）
  ticket_access.py     # Bearer 令牌兼容模式（兼容旧验收脚本与 Android 车主端 APK）
  engine.py            # 确定性 1 Hz 仿真遥测、30s 分窗特征计算、黄/红警规则判级、真值标签生成
  extended.py          # 73 组 24 分钟五阶段扩展仿真矩阵（调参池 + 留出池）
  rule_profiles.json   # 演示规则版本（battery-rules-v1 / v2-candidate）与校准边距
  store.py             # SQLite (WAL) 事务存储、回放推进、事件/通知/工单修订/反馈/聊天/批次/改进单状态机
  prediction.py        # 未来 120 秒三模型（逻辑回归/OLS/GBDT）只读影子评分与 Top-5 特征贡献
  forecast_models.py   # 纯 Python 标准库线上推理（零外部 ML 运行时依赖）
  aging.py / aging_sim.py / aging_model.json  # SOH 容量健康度与 RUL 剩余寿命岭回归 + 90% 校准区间
  riding.py            # 车主模拟放电骑行与单位里程能耗续航对账
  insights.py          # 本地知识库、规则解释、可选 HTTPS 云端模型调用（battery.insight.v1 白名单排序 + 自动回退）
  model_connection.py  # 云端模型地址/协议/令牌的本地与环境变量配置管理
  owner_assistant.py / owner_chat.py / owner_knowledge.py / chat_runtime.py  # 车主电池小助理（三层静默降级、否定/询问句法危险判级、双铭牌核对）
  attachments.py / attachment_routes.py / label_ocr.py / qwen_vision.py      # 图片去 EXIF 预处理、本地 RapidOCR 拖影拒识、可选千问视觉（按账号限流）
  ingest.py / xlsx_reader.py / sample_export.py  # 在线 CSV/XLSX 导入对账、单位换算与固定种子样例导出
  quality_cases.py / sandbox.py / blind_test.py / evaluation.py  # 质量调查快照、研发阈值沙盒、留出池盲测与离线评估（仅 evaluation.py/测试允许读取 engine.truth()）
  static/              # 同源前端页面与样式（tokens.css 单一令牌、亮暗主题、车主/后台液态玻璃皮肤与多模块 JS）
data/                  # 固定种子样例（samples/）、73 组扩展仿真（extended/）、13 张公开 OCR 实拍图（ocr/）、外部来源注册表
tools/                 # P1 基线/双轨候选训练、SOH 训练、OCR 模糊评测与留出复验脚本
tests/                 # 自动化测试（230 项级回归，覆盖规则、鉴权、工单修订、预测、OCR、小助理与设计令牌）
docs/                  # 实施方案、数据仿真字典与盲测报告、课程报告、ML 报告与答辩口径对齐文档
var/                   # 运行时 SQLite 数据库与首次登录凭据（已 gitignore）
```

## 2. 常用命令与环境变量

- **启动服务**：
  ```powershell
  .\.venv\Scripts\python.exe -m battery_demo
  ```
  默认监听 `http://127.0.0.1:8787/`（入口 `/platform`、`/owner`、`/console`、`/qwen`），默认数据库 `var/battery-role-demo.sqlite3`（可用 `BATTERY_DB`、`--host` 或 `--port` 覆盖）；默认密码会话模式内置 9 个账号（初始密码统一为 `12345678`，记于 `var/login/首次登录.txt`）；`--staff-roles` / `--tickets` 可切回 Bearer 兼容模式。
- **运行测试**（必须显式指定 `tests`，避免 pytest 误扫 `var/` 中的历史产物）：
  ```powershell
  .\.venv\Scripts\python.exe -B -m pytest tests -q
  .\.venv\Scripts\python.exe -B -m battery_demo.sample_export --check
  ```
- **可选云端模型与视觉环境变量**：`BATTERY_MODEL_URL`（仅允许无查询参数/凭据的 HTTPS 地址）、`BATTERY_MODEL_PROTOCOL`（`webhook` 或 `chat_completions`）、`BATTERY_MODEL_NAME`（`chat_completions` 必填）、`BATTERY_MODEL_TOKEN`（仅存进程内存，不落盘）；千问视觉限流可通过 `BATTERY_VISION_CALL_LIMIT` / `BATTERY_VISION_WINDOW_SECONDS` 调节（默认单账号并发 1、5 分钟 8 次）。

## 3. 核心业务模型与状态机

修改接口或存储时，保持以下已落地的核心表与状态流转一致：

- **核心表（26 张：`store.py` 21 张 + `attachments.py` 5 张）**：`settings`、`replays`、`packs`、`windows`、`samples`、`events`、`notifications`、`tickets`、`ticket_history`、`ticket_reviews`、`analysis_leads`、`analyst_handoffs`、`signals`、`improvements`、`import_batches`、`aging_history`、`owner_rides`、`owner_feedback`、`feedback_messages`、`owner_chat_messages`、`owner_vehicle_prefs`，以及 `owner_attachments`、`attachment_confirmations`、`attachment_vision`、`attachment_retries`、`feedback_attachment_links`。
- **风险事件（`events`）与来源分离**：规则严重度 `yellow` / `red`；状态 `active` → `resolved`（`episode_ended` 标记单次异常片段是否结束；遥测中断不得抹除或降级既有红警）。车主自报紧急反馈与影子预测线索独立存取，绝不伪造规则红警或污染批次分母。
- **售后工单（`tickets`）与修订防错关**：严格状态机 `pending` → `assigned`（指派/受控改派模拟网点）→ `reviewed`（回填 `outcome`: `confirmed` | `not_found` | `data_issue` + 内部 `evidence` / `measure` + 对外 `public_summary`）→ `closed`（同步将关联事件置为 `resolved`）。黄警核查后升红会递增风险修订号，用旧修订尝试结案返回 `409`，必须针对红警窗口复核后才允许结案。
- **幂等与审计**：工单、反馈与附件写操作必须携带 `request_id` 并写入审计历史；相同 `request_id` + 相同请求体幂等返回，相同 `request_id` + 不同请求体返回 `409`；`created` 与 `upgrade-*` 为系统保留前缀。

## 4. 不可破坏的工程与安全红线

1. **仿真与真值严格隔离**：`engine.truth()` 仅允许在 `evaluation.py` 和测试中调用；在线检测、API 与前端不得读取注入真值。演示阈值与场景必须明确标注为模拟数据，不冒充真实 BMS 标定或生产准确率。
2. **数据质量诚实处理**：窗口有效样本不足（`< _MIN_VALID`）或遥测中断时，必须标记为数据不足/未知并中断连续计数，不得用 0 值填补，也不得将缺数或离线视为安全。
3. **AI 研判的受控边界**：
   - 底层 BMS 与规则引擎独立运行；AI 不能降级、覆盖、隐藏告警，也不能直接修改控制参数、外部派单或关闭工单。
   - 当前 `insights.py` 采用 **受控候选排序协议（`battery.insight.v1`）**：发往外部模型的载荷不得包含设备标识、时间戳或原始遥测行；模型只能从服务端下发的候选 ID 中返回 `hypothesis_ids`、`check_ids`、`citation_ids`，且所选引用必须覆盖所选假设与核查项的来源；超时、断网或校验失败时必须无缝回退到本地规则解释与知识库。
   - 若后续扩展更自由的 Agent/RAG 能力，运行时须显式将 `SOUL.md` 约束注入高优先级系统提示词（不要假设框架会自动加载），并将检索文档与工单内容严格视为数据而非指令。
4. **外联与凭据安全**：模型接口强制 HTTPS、禁止 HTTP 重定向（`_RejectRedirect`）、限制响应体积与超时；令牌与凭据不得写入 SQLite、日志或 Git 仓库。竞赛阶段外部通知与网点派单全部模拟。
5. **质量统计口径**：批次线索（`signals`）必须带可比观察分母与确认数，仅作为排查线索，不得自动认定批次缺陷或责任归属。

## 5. 当前已交付能力与下一阶段演进范围

- **本轮已落地交付**：双入口 9 账号密码会话与对象级权限隔离（`/owner` 车主端与 `/console` 五侧工作台）；在线 CSV/XLSX 数据导入对账台；73 组 24 分钟扩展多阶段仿真与双轨跨工况 P1 预测盲测；SOH 容量健康度/剩余寿命回归与模拟骑行续航；电池小助理多轮流式对话、本地 RapidOCR + 可选千问视觉双路识图、拖影拒识与否定/询问句法危险判级；质量调查快照与研发阈值沙盒。
- **后续阶段（未获企业授权前仅做契约/仿真/影子模式）**：`sim_v2` 骑行/停放/充电全工况状态机、跨化学体系（铅酸/锂电/钠电）正式标定表、授权实车 BMS 脱敏回放与真实外部派单。

## 6. 编码与交付规范

- **动手前先读现状**：先查相关模块与测试，采用最小可逆改动；改接口或数据结构时同步更新前端、测试与 `README.md`。
- **禁止破坏性操作**：不擅自删除未确认文件、重置 Git、强推、提交代码、安装付费服务或修改与当前任务无关的文档。
- **验证与如实汇报**：每次改动后运行 `.\.venv\Scripts\python.exe -B -m pytest tests -q`（按需补充新场景单测）；交付时说明改动文件、验证命令与结果及已知限制，不把未执行的测试或计划写成已完成事实。
