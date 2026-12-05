# 雅迪 AI 黑客松｜电池安全预警平台

基于 G15 的固定种子、分窗研判、可追溯事件和独立真值验收方法，实现电池遥测回放与五端业务闭环。电池代码和页面为此演示重新实现。

## 本地启动

在项目目录中使用 Python 3.12 单进程启动。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m battery_demo
~~~

根路径 `/` 打开[综合演示](http://127.0.0.1:8787/)。按身份验收工单时，请按下文启用工单凭据，从[车主网页](http://127.0.0.1:8787/owner)和[员工后台](http://127.0.0.1:8787/console)分别登录。接口文档位于 `/api/docs`。SQLite 默认保存在 `var/battery-demo.sqlite3`。可通过 `BATTERY_DB` 指定数据库路径，或用 `--port` 选择其他端口。新建回放保留已提交的窗口、风险记录与工单，接口可用 `replay_id` 查询历史回放。

## 三分钟演示

1. 选择「40 包批次协同演示」，选择 A01，点击「继续回放」。首次启动预热到第 3 个窗口，方便先核对正常曲线。黄警在第 5 个窗口出现，红警在第 6 个窗口出现。可在看到告警后暂停。
2. 打开「查看研判」，核对温升、单体压差和引用。打开售后工单，指派模拟网点，回填核查结果、检测证据和处理措施，再确认结案。
3. 在「企业质量端」查看 A 批次 5/20、B 批次 1/20，查看数据覆盖与已确认数量。若还在中途，继续回放至完成。
4. 从批次线索创建研发改进单，运行规则对比。同一主场景在原种子和独立留出种子上各执行两版规则。表格中的检出、漏报、误报以红警为准，提前量从首次告警开始计算，所有时长都用模拟时钟。

「正常充电」「瞬时尖峰」可复验无红警，「红色预警后遥测中断」可复验独立的缺数提示和红警保留。仿真场景及规则值仅用于演示，真实阈值、BMS 数据和售后系统需要另外标定与授权。

## 车主网页申请与员工后台办理

在项目根目录运行以下命令。按提示为员工和 A01 车主分别设置凭据。

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --tickets
~~~

也可直接使用下节的 `--staff-roles` 验收人员分工。两种启动方式均在同一端口提供以下入口。

1. 在电脑上用一个浏览器窗口打开[员工后台](http://127.0.0.1:8787/console)，使用员工凭据登录。岗位模式使用售后调度凭据。默认 40 包回放在新数据库中预热到第 3 窗。点两次「单步推进」，停在 A01 出现黄警的第 5 窗。若使用已有数据库，先新建同场景，再逐步推进到第 5 窗。
2. 在同一台电脑的另一窗口打开[车主网页](http://127.0.0.1:8787/owner)，用 A01 车主凭据登录。车主页在手机上单列显示，在电脑上以最多 440 像素宽度居中显示。底部「电池」显示风险提醒和最近两张工单，「工单」可查全部历史。要验证具体机型尺寸，可在 Chrome 用 F12 打开开发者工具，按 Ctrl+Shift+M 切换设备模式。
3. 在车主网页找到 A01 的提醒，点「申请核查」，记下 `WO-` 开头的工单号。员工在「核查队列」核对同一工单，指派网点并办理。岗位模式中，用网点凭据登录后登记核查和结案。车主在这张工单的详情中核对办理进度。

### 核对断网重试是否复用工单

1. 另开一次 40 包回放，停在第 5 窗。确认本次 A01 黄警尚未建单，保持员工页在线及回放暂停。进入第 6 窗会触发红警自动建单，影响观察首次申请。
2. 在自动化浏览器或测试代理中拦截车主的首次 `POST /api/owner/events/{id}/request`，记录事件号。先把请求转发给真实服务并等待其成功建单，再丢弃发往车主页的响应，模拟提交时失联。员工页记录该事件对应的工单号。若先在开发者工具选择「Offline」再点申请，请求会停在浏览器，只能验证恢复后能否首次建单。
3. 恢复车主页的连接，保持同一账号、同一事件，点击「重试申请」。核对车主收到的工单号、员工最初记录的工单号，以及该事件在队列中的工单数量。两个号码相同且同一事件只有一张单，才算通过。需要核对落库次数时，按该工单号检查 `ticket_history`，应只有一条 `create` 记录。

手机端样式在 320、390、430 像素宽度下均为单列，在 820 和 1440 像素桌面宽度下居中显示。393 × 852 像素的 Chrome 验收中，首次提交和重连重试都对应 `WO-D189428D1B`。SQLite 中只有一张工单和一条创建记录，车主随后依次看到已指派、已核查和已结案。[手机端验收记录](outputs/验收/车主网页手机端/audit.json) · [断网时的车主页](outputs/验收/车主网页手机端/02-offline-outcome-unknown.png) · [结案进度](outputs/验收/车主网页手机端/04-closed-history.png)

初版车主页的独立验收也复用了原单 `WO-2DF7CDBD2D`。[初版断网验收记录](outputs/验收/车主网页断网重试/audit.json)

车主首页分别展示遥测提醒和工单进度。可额外核对第 5 窗黄警在工单结案后是否仍然保留，以及第 6 窗升红后是否重开原单。

无人值守启动可配置 `BATTERY_STAFF_TOKEN` 及 `BATTERY_OWNER_BINDINGS`。后者是 JSON 账户列表，每项包含独立的 `token` 和绑定电池号数组 `batteries`。单个演示账户可用 `--tickets --owner-batteries A01 A02` 设置多块电池。启用工单身份验证的数据库会记住保护状态，重启时请重新提供原配置。若同时验收预测功能，加上 `--analyst` 配置分析岗凭据。

### 安卓 APK 兼容方式

电脑 Chrome 的设备模式使用电脑的 `127.0.0.1`。实体手机的 `127.0.0.1` 指向手机自身。需要在手机上使用电脑本地服务时，可在已授权 USB 调试的设备上执行下列命令安装[车主端测试 APK](outputs/android/电安卫士-车主端.apk)并转发默认端口。

~~~powershell
adb install -r "outputs/android/电安卫士-车主端.apk"
adb reverse tcp:8787 tcp:8787
~~~

APK 支持 Android 7.0 及以上。完成转发后，在 App 登录页填写 `http://127.0.0.1:8787` 和车主凭据。使用已部署的服务时填写手机可达的 HTTPS 地址。自行构建需配置 JDK 17、Android SDK 35 和 Build Tools 35.0.0，再运行 `android\build.ps1`。

## 四个员工岗位与网点预审

在项目根目录运行以下命令，员工从[浏览器后台](http://127.0.0.1:8787/console)进入，A01 和 B01 车主分别用自己的凭据登录[车主网页](http://127.0.0.1:8787/owner)。

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --staff-roles
~~~

按终端提示设置六份员工凭据和两份车主凭据。分别给分析岗、售后调度、城北站、城东站、质量岗、研发岗以及 A01、B01 车主使用，每份凭据都应不同。凭据只用于本次进程，重新启动时重新提供。测试在一个模拟组织内进行。上述命令默认使用独立的 `var/battery-role-demo.sqlite3`。如显式将 `BATTERY_DB` 指向已有数据库，该库会记住岗位模式，以后重启也需要提供岗位配置。

| 登录身份 | 可在后台核对的业务 |
| --- | --- |
| 分析岗 | 查看模拟电池、告警窗口及引用，比较同一时点的逻辑回归概率、普通线性回归风险分和梯度提升树概率。 |
| 售后调度 | 推进当前回放，查看核查队列，向已配置办理账号的网点派单。默认可选城北、城东。 |
| 城北站、城东站 | 查看已派给本站的工单及对应告警依据，登记核查、结案。新申请先进入调度队列。 |
| 质量岗 | 查看批次、覆盖口径及待调查线索。同一线索可为不同假设分别登记改进单，工作台列出全部关联单号。 |
| 研发岗 | 查看改进单，记录改进措施、运行规则复验并填写复验结论。 |

两个浏览器窗口并行操作时，调度页会跟随当前回放。另一个窗口刚切换回放时，陈旧页面的单步操作会提示刷新。分析页从多包回放切换到单包回放时自动选中仍可查看的电池，带有历史回放和事件号的链接可继续查看原告警。

**同号工单核对。** 售后调度用默认 40 包场景停在第 5 窗。A01 车主在车主网页申请核查，记下工单号。调度推进至第 6 窗，确认 A01 由黄转红，沿用第 5 窗的工单。调度把该单派给城北站。用两个独立浏览器窗口分别登录城北站、城东站，城北站能看到该单并办理，城东站的队列里没有这张单。城北站结案后，A01 车主在原单看到公开进度，B01 车主的工单列表中没有这张单。

**接口交接。** 员工调用 `GET /api/battery/session` 可核对当前岗位、网点、可访问模块与操作权限。队列使用 `GET /api/battery/tickets?scope=all`，办理使用 `POST /api/battery/tickets/{id}/action`，网点可读取本单关联的 `/api/battery/events/{id}` 和 `/api/battery/events/{id}/explain`。车主使用 `GET /api/owner/overview`、`POST /api/owner/events/{id}/request`、`GET /api/owner/tickets/{id}`。请求用 `Authorization: Bearer <本人的凭据>`。缺少有效凭据返回 401，岗位无权返回 403，网点范围外的工单与不存在的工单均返回 404。

无人值守联调可通过 `BATTERY_STAFF_ACCOUNTS` 和 `BATTERY_OWNER_BINDINGS` 传入 JSON 账号列表。员工账号包含 `token`、`role`，其中 `role` 取 `analysis`、`service`、`quality`、`engineering`。`service` 账号省略 `site` 表示售后调度，指定 `north`、`east` 或 `south` 表示对应网点。车主账号使用 `token` 和 `batteries`。两类账号均在服务端配置。共用员工凭据的 `--tickets` 用于原单机演示，岗位预审使用 `--staff-roles`。

岗位权限及同号办理的接口回归可用 `.\.venv\Scripts\python.exe -B -m pytest tests/test_staff_roles.py -q` 复跑。上述车主网页断网验收使用独立的回放和工单号，每次联调请记录本次观察值。

## 分析岗的未来 120 秒预测

在项目目录运行以下命令，在终端设置本次演示的分析岗凭据。输入时字符隐藏。已有启动环境可通过 `BATTERY_ANALYST_TOKEN` 提供凭据。

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --analyst
~~~

在 `--staff-roles` 模式，用分析岗账号登录[员工后台](http://127.0.0.1:8787/console#analysis)。单独使用 `--analyst` 时，在[智能分析端](http://127.0.0.1:8787/#analysis)的预测面板输入凭据。选中电池后，三个模型使用同一评分时点和同一组已完成的充电窗口。面板列出各自的读数、复核阈值和复核判断，下方可查三个窗口的起止秒数、有效帧数、最高温、温升斜率及电芯压差。

| 模型 | 面板读数 | 复核阈值（约） |
| --- | --- | ---: |
| 逻辑回归基线 `p1-logit-v2` | 未来 120 秒首次严重事件的校准概率 | 98.7503% |
| 普通线性回归 `p1-ols-v1` | 连续风险分，可为负数或大于 1 | 0.942607 |
| 梯度提升树 `p1-gradient-v1` | 未来 120 秒首次严重事件的校准概率 | 99.6532% |

复核判断使用模型参数的完整精度。演示时，调度在默认的「40 包批次协同演示」回放中推进至第 4 窗（120 秒），分析岗选择 A01。默认种子的三个读数依次约为 **99.7843%、0.986129、99.6532%**，对应窗口是 [30,60)、[60,90)、[90,120) 秒。

独立验收时，调度通过 `POST /api/battery/replays` 传入 `{"scenario":"fleet","seed":2149731463}` 新建回放。在同一电池、同一时点，Chrome 实测读数为 **99.7178%、0.982502、99.6532%**。8 个新根种子的 1,788 个可评窗口中，接口返回的三个模型分别命中 93、91、96 个正窗，误报均为 0，与冻结的离线结果一致。缺窗、红警后停评、车主及其他岗位的权限可运行 `python -m pytest tests/test_prediction.py tests/test_staff_roles.py -q` 复查。[分析岗界面实测截图](outputs/验收/分析岗三模型/A01-120秒.png) · [线性回归函数与离线验证](docs/课程报告/机器学习/预测模型/线性回归函数与验证.md)

预测仅供分析岗内部核查。车主页面与通用状态响应均不含预测结果。`GET /api/battery/prediction` 使用分析岗 Bearer 凭据，必填 `replay_id` 和 `battery_id`，可选 `window_index` 为从 0 起算的已提交窗口号，省略时取最新已提交窗口。返回的 `models` 数组逐一给出模型 ID、读数类型（`output_kind`）、状态、评分、阈值和复核判断。顶层 `status`、`score`、`threshold` 与 `flagged` 延续逻辑回归基线的含义。某个模型文件不可用时，该模型单独标记，其余模型仍可评分。

三个模型仅在同一电池的三个相邻充电窗口均有效、每窗至少 24 个有效采样时评分。窗口不足或遥测缺失时面板显示“数据不足”。线上推理使用随库冻结的参数和 Python 标准库。

规则红警是评分时已经可观察到的信号，可能早于仿真标注的严重事件。首次红警出现后，该电池在这次回放中停止评分，面板给出首次红警时刻。如果此后又缺窗，面板同时保留两项说明。查询历史窗口只使用当时已经出现的红警。三个留出种子中的 87 个事后窗口均已停止评分，另有 36 个事件发生前的正窗因规则先报红而提前停评。样本分布与指标见[离线评估报告](docs/课程报告/机器学习/逻辑回归基线/评估报告.md)。

离线重训可选用以下命令。它们读取随库提供的两张 CSV，将复算结果写入独立目录。线上预测直接加载已交付的模型参数。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ml.txt
.\.venv\Scripts\python.exe tools/run_p1_baseline.py --output-dir var/p1-reproduction
~~~

## 配置雅迪云模型

在本机综合演示页面 `/`，右上角「模型接入」默认未配置。拿到许可的服务地址和协议后，输入完整 HTTPS 接口地址，选择协议，按需填写模型代码和 Bearer 令牌。保存后点「测试连接」，系统只发送一条匿名模拟事件。设置保留在本地，令牌仅保存在当前进程内，重开服务后需重新输入。可在同一弹窗清除设置。

- **兼容 Chat Completions**。使用供应商给出的完整接口地址与模型代码。请求包含 model 和 messages。读取 choices[0].message.content 中的 JSON。
- **自定义 JSON Webhook**。请求包含 schema_version（battery.insight.v1）、task、evidence、candidates 及 return_fields。evidence 仅包含主题和汇总数值。candidates 列出各假设、核查项与引用允许使用的 ID 和文本。
- **响应字段**。两种协议均要求 hypothesis_ids、check_ids、citation_ids 三个非空数组，引用需要与所选假设和核查项匹配。接口超时、缺引用或格式无效时，界面回到本地规则说明和知识引文。

也支持用环境变量 BATTERY_MODEL_URL、BATTERY_MODEL_PROTOCOL（webhook 或 chat_completions）、BATTERY_MODEL_NAME 和 BATTERY_MODEL_TOKEN 配置启动默认值。演示默认使用本地解释、模拟通知和模拟网点。先确认实际供应商协议，再用「测试连接」联调。

## 验证

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest tests -q
~~~

测试覆盖规则的连续窗口、样本覆盖、可复现性、故障分片回滚、重启续跑、工单幂等、批次口径、改进回放、两个模型协议和断网回退。测试使用独立临时数据库。演示规则版本及校准边距在 battery_demo/rule_profiles.json。

## 数据与仿真

固定种子样例数据在 data/samples，供界面联调和验收使用。帧与窗口特征由引擎生成，注入真值单独放在 truth_labels 文件里，只供离线评估读取。

~~~powershell
.\.venv\Scripts\python.exe -B -m battery_demo.sample_export            # 重新导出样例
.\.venv\Scripts\python.exe -B -m battery_demo.sample_export --check    # 校验样例与当前引擎一致
.\.venv\Scripts\python.exe -B -m battery_demo.ingest data\samples\frames_anomaly_a01_seed20261204.csv --verified --spot-check
~~~

第三条命令对导入文件做列映射预览并输出质量报告，目前支持 CSV。交付清单、回放步骤与预期结果、样例数据字典、导入说明和参考仓库登记见 [docs/data-simulation](docs/data-simulation/README.md)。
