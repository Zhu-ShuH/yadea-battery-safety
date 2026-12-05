# 雅迪 AI 黑客松｜电池安全预警平台

基于 G15 的固定种子、分窗研判、可追溯事件和独立真值验收方法，实现电池遥测回放与五端业务闭环。电池代码和页面为此演示重新实现。

## 本地启动

在项目目录中使用 Python 3.12 单进程启动。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m battery_demo
~~~

打开 http://127.0.0.1:8787/ 。接口文档位于 /api/docs。SQLite 默认保存在 var/battery-demo.sqlite3。可通过 BATTERY_DB 指定数据库路径，或用 --port 选择其他端口。已提交窗口、风险记录、工单、质量线索和改进单保存在数据库中。新建回放保留历史记录，接口可用 replay_id 查询先前回放。

## 三分钟演示

1. 选择「40 包批次协同演示」，选择 A01，点击「继续回放」。首次启动预热到第 3 个窗口，方便先核对正常曲线。黄警在第 5 个窗口出现，红警在第 6 个窗口出现。可在看到告警后暂停。
2. 打开「查看研判」，核对温升、单体压差和引用。打开售后工单，指派模拟网点，回填核查结果、检测证据和处理措施，再确认结案。
3. 在「企业质量端」查看 A 批次 5/20、B 批次 1/20，查看数据覆盖与已确认数量。若还在中途，继续回放至完成。
4. 从批次线索创建研发改进单，运行规则对比。同一主场景在原种子和独立留出种子上各执行两版规则。表格中的检出、漏报、误报以红警为准，提前量从首次告警开始计算，所有时长都用模拟时钟。

「正常充电」「瞬时尖峰」可复验无红警，「红色预警后遥测中断」可复验独立的缺数提示和红警保留。仿真场景及规则值仅用于演示，真实阈值、BMS 数据和售后系统需要另外标定与授权。

## 安卓车主申请与员工办理

[车主端测试 APK](outputs/android/电安卫士-车主端.apk) 支持 Android 7.0 及以上。电脑端在项目根目录启动同一个服务：

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --tickets
~~~

按提示分别设置员工凭据和车主凭据。默认车主绑定模拟电池 A01。手机打开 USB 调试、连接并授权电脑后，在能运行 Android SDK 平台工具的终端执行：

~~~powershell
adb install -r "outputs/android/电安卫士-车主端.apk"
adb reverse tcp:8787 tcp:8787
~~~

1. 电脑打开 [员工售后后台](http://127.0.0.1:8787/console)，使用员工凭据登录。新数据库的默认 40 包回放预热到第 3 窗，点两次「单步推进」停在第 5 窗，A01 此时有黄警可申请。若使用已运行的数据库，可新建同场景并逐步推进至第 5 窗。
2. 手机打开「电安卫士」，使用默认服务地址 `http://127.0.0.1:8787` 和车主凭据登录，在 A01 下点「申请核查」，记下工单号。重复提交同一事件复用同一张工单；若红警已经自动建单，直接进入该工单即可。
3. 员工在「核查队列」找到相同工单号，指派模拟网点、填写核查结果和措施，然后结案。手机停留在「工单详情」时每 5 秒同步一次，可看到待处理、已指派、已核查、已结案的公开进度；重开 App 后用同一凭据登录，可在历史工单中继续查看。

USB 调试依赖上述端口转发。使用已部署的 HTTPS 服务时，在手机登录页输入手机可达的服务地址。应用只需联网权限，凭据保存在当前会话内存。员工录入的检测证据、处置措施和内部备注仅在后台可见。

无人值守启动可配置 `BATTERY_STAFF_TOKEN` 及 `BATTERY_OWNER_BINDINGS`。后者是 JSON 账户列表，每项包含独立的 `token` 和绑定电池号数组 `batteries`。单个演示账户可用 `--tickets --owner-batteries A01 A02` 设置多块电池。启用工单身份验证的数据库会记住保护状态，重启时请重新提供原配置。若同时验收预测功能，加上 `--analyst` 配置分析岗凭据。

要自行构建 APK，配置 JDK 17、Android SDK 35 和 Build Tools 35.0.0，运行 `android\build.ps1`。脚本构建调试包、校验签名并更新上述 APK。

## 四个员工岗位与网点预审

3 号交付给 4 号的预审入口与安卓 App 共用同一服务。在项目根目录运行以下命令，员工打开 [浏览器后台](http://127.0.0.1:8787/console)，车主使用上节的 APK 和 USB 转发。

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --staff-roles
~~~

按终端提示设置六份员工凭据和两份车主凭据。分别给分析岗、售后调度、城北站、城东站、质量岗、研发岗以及 A01、B01 车主使用，每份凭据都应不同。凭据只用于本次进程，重新启动时重新提供。测试在一个模拟组织内进行。上述命令默认使用独立的 `var/battery-role-demo.sqlite3`。如显式将 `BATTERY_DB` 指向已有数据库，该库会记住岗位模式，以后重启也需要提供岗位配置。

| 登录身份 | 可在后台核对的业务 |
| --- | --- |
| 分析岗 | 查看模拟电池、告警窗口、引用和未来 120 秒预测，登录后直接查看评分。 |
| 售后调度 | 推进演示回放，查看未指派及已指派工单，向模拟网点派单并跟进办理。 |
| 城北站、城东站 | 查看已派给本站的工单及对应告警依据，登记核查、结案。新申请先进入调度队列。 |
| 质量岗 | 查看批次、覆盖口径及待调查线索，从线索登记改进单交给研发岗。 |
| 研发岗 | 查看改进单，记录改进措施并运行规则复验。 |

**同号工单核对。** 售后调度用默认 40 包场景停在第 5 窗。A01 车主在手机上申请核查，记下工单号。调度推进至第 6 窗，确认 A01 由黄转红，沿用第 5 窗的工单。调度把该单派给城北站。用两个独立浏览器窗口分别登录城北站、城东站，城北站能看到该单并办理，城东站的队列里没有这张单。城北站结案后，A01 车主在原单看到公开进度，B01 车主的工单列表中没有这张单。

**接口交接。** 员工调用 `GET /api/battery/session` 可核对当前岗位、网点、可访问模块与操作权限。队列使用 `GET /api/battery/tickets?scope=all`，办理使用 `POST /api/battery/tickets/{id}/action`，网点可读取本单关联的 `/api/battery/events/{id}` 和 `/api/battery/events/{id}/explain`。车主使用 `GET /api/owner/overview`、`POST /api/owner/events/{id}/request`、`GET /api/owner/tickets/{id}`。请求用 `Authorization: Bearer <本人的凭据>`。缺少有效凭据返回 401，岗位无权返回 403，网点范围外的工单与不存在的工单均返回 404。

无人值守联调可通过 `BATTERY_STAFF_ACCOUNTS` 和 `BATTERY_OWNER_BINDINGS` 传入 JSON 账号列表。员工账号包含 `token`、`role`，其中 `role` 取 `analysis`、`service`、`quality`、`engineering`。`service` 账号省略 `site` 表示售后调度，指定 `north`、`east` 或 `south` 表示对应网点。车主账号使用 `token` 和 `batteries`。两类账号均在服务端配置。共用员工凭据的 `--tickets` 用于原单机演示，岗位预审使用 `--staff-roles`。

3 号开发自测使用独立临时数据库。在 Chrome 验收中，车主接口于第 5 窗申请 `WO-5123E0DDC1`，第 6 窗转为红警后再次申请得到原号。调度在后台派给城北，城北查看告警依据并结案，城东队列与 B01 车主均看不到该单，A01 车主接口返回 `closed`。这条记录使用临时测试数据，每次复跑都会产生新工单号。用 `.\.venv\Scripts\python.exe -B -m pytest tests/test_staff_roles.py -q` 可复测权限及同号办理。执行表第 13、14 行的实体手机、断网恢复与独立预审另行记录。

## 分析岗的未来 120 秒预测

在项目目录运行以下命令，在终端设置本次演示的分析岗凭据。输入时字符隐藏。已有启动环境可通过 `BATTERY_ANALYST_TOKEN` 提供凭据。

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --analyst
~~~

打开 [智能分析端](http://127.0.0.1:8787/#analysis)，选择电池，在预测面板输入同一凭据。面板显示从当前评分时点起未来 120 秒内发生模拟严重事件的概率、是否达到核查阈值，以及从早到晚三个充电窗口的起止秒数、有效帧数、最高温、温升斜率与单体压差。默认种子的 A01 在第四个窗口封口时可核对第 30 至 120 秒的数据。开启「红色预警后遥测中断」回放，可检查缺窗后的“数据不足”和仍在显示的原规则红警。

预测仅供分析岗内部核查。车主页面与通用状态响应均不含预测结果。切换出分析端会清除页面内的凭据。新接口 `GET /api/battery/prediction` 使用分析岗 Bearer 凭据，必填参数为 `replay_id` 和 `battery_id`，可选 `window_index` 为从 0 起算的已提交窗口号，省略时取最新已提交窗口。

服务从 [冻结的模型参数](docs/课程报告/机器学习/逻辑回归基线/模型参数.json) 读取训练时的标准化、逻辑回归和概率校准参数。评分使用同一回放、同一电池的三个相邻充电窗，每窗至少 24 个有效采样；任一输入窗不足时，概率留空。模型文件不可用时，面板单独提示模型状态。上述评分使用模拟时钟，原规则继续独立判级。

离线重训可选用以下命令。它们读取随库提供的两张 CSV，将复算结果写入独立目录。线上预测直接加载已交付的模型参数。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
.\.venv\Scripts\python.exe tools/run_p1_baseline.py --output-dir var/p1-reproduction
~~~

## 配置雅迪云模型

右上角「模型接入」默认未配置。拿到许可的服务地址和协议后，输入完整 HTTPS 接口地址，选择协议，按需填写模型代码和 Bearer 令牌。保存后点「测试连接」，系统只发送一条匿名模拟事件。设置保留在本地，令牌仅保存在当前进程内，重开服务后需重新输入。可在同一弹窗清除设置。

- **兼容 Chat Completions**。使用供应商给出的完整接口地址与模型代码。请求包含 model 和 messages。读取 choices[0].message.content 中的 JSON。
- **自定义 JSON Webhook**。请求包含 schema_version（battery.insight.v1）、task、evidence、candidates 及 return_fields。evidence 仅包含主题和汇总数值。candidates 列出各假设、核查项与引用允许使用的 ID 和文本。
- **响应字段**。两种协议均要求 hypothesis_ids、check_ids、citation_ids 三个非空数组，引用需要与所选假设和核查项匹配。接口超时、缺引用或格式无效时，界面回到本地规则说明和知识引文。

也支持用环境变量 BATTERY_MODEL_URL、BATTERY_MODEL_PROTOCOL（webhook 或 chat_completions）、BATTERY_MODEL_NAME 和 BATTERY_MODEL_TOKEN 配置启动默认值。演示默认使用本地解释、模拟通知和模拟网点。先确认实际供应商协议，再用「测试连接」联调。

## 验证

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
~~~

测试覆盖规则的连续窗口、样本覆盖、可复现性、故障分片回滚、重启续跑、工单幂等、批次口径、改进回放、两个模型协议和断网回退。测试使用独立临时数据库。演示规则版本及校准边距在 battery_demo/rule_profiles.json。
