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

## 双入口与鉴权

原型提供车主端（`/api/app`）与员工后台（`/api/console`）两组鉴权接口，登录会话经 `/api/auth/login` 签发。演示账号首次建库自动生成：

| 用户名 | 密码 | 角色 |
| --- | --- | --- |
| owner01 | yadea-owner-01 | 车主（owner） |
| owner02 | yadea-owner-02 | 车主（owner） |
| staff01 | yadea-staff-01 | 员工（staff） |

鉴权规则：无会话 / token 失效返回 401；角色不符返回 403；访问非本人绑定的电池返回 404。车主只能查看本人已绑定电池与本人工单进度，员工在后台处理工单。接口请求/返回样例与错误码见 [docs/接口样例.md](docs/接口样例.md)。

## 真机联调（手机访问）

默认只监听本机 `127.0.0.1`。需要安卓真机访问时，用局域网地址启动：

~~~powershell
.\.venv\Scripts\python.exe -m battery_demo --host 0.0.0.0
~~~

随后在手机浏览器访问 `http://<电脑局域网IP>:8787/`（电脑与手机须在同一局域网，必要时放行防火墙入站端口 8787）。

## 三分钟演示

1. 选择「40 包批次协同演示」，选择 A01，点击「继续回放」。首次启动预热到第 3 个窗口，方便先核对正常曲线。黄警在第 5 个窗口出现，红警在第 6 个窗口出现。可在看到告警后暂停。
2. 打开「查看研判」，核对温升、单体压差和引用。打开售后工单，指派模拟网点，回填核查结果、检测证据和处理措施，再确认结案。
3. 在「企业质量端」查看 A 批次 5/20、B 批次 1/20，查看数据覆盖与已确认数量。若还在中途，继续回放至完成。
4. 从批次线索创建研发改进单，运行规则对比。同一主场景在原种子和独立留出种子上各执行两版规则。表格中的检出、漏报、误报以红警为准，提前量从首次告警开始计算，所有时长都用模拟时钟。

「正常充电」「瞬时尖峰」可复验无红警，「红色预警后遥测中断」可复验独立的缺数提示和红警保留。仿真场景及规则值仅用于演示，真实阈值、BMS 数据和售后系统需要另外标定与授权。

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

## 数据与仿真

固定种子样例数据在 data/samples，供界面联调和验收使用。帧与窗口特征由引擎生成，注入真值单独放在 truth_labels 文件里，只供离线评估读取。

~~~powershell
.\.venv\Scripts\python.exe -B -m battery_demo.sample_export            # 重新导出样例
.\.venv\Scripts\python.exe -B -m battery_demo.sample_export --check    # 校验样例与当前引擎一致
.\.venv\Scripts\python.exe -B -m battery_demo.ingest data\samples\frames_anomaly_a01_seed20261204.csv --verified --spot-check
~~~

第三条命令对导入文件做列映射预览并输出质量报告，目前支持 CSV。交付清单、回放步骤与预期结果、样例数据字典、导入说明和参考仓库登记见 [docs/data-simulation](docs/data-simulation/README.md)。
