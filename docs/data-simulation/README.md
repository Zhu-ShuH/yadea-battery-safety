# 2 号 数据与仿真：交付清单与实施清单

依据：实施方案 v1.2（第 1、1.1、3、5、10.1 节）、数据接入设计（Word 文档）、12 月 5 日分工表，以及《参考仓库清单》。
基线：`cebb176`。本页记录 2 号已完成的交付、交给谁、以及按方案顺序排好的后续事项。

分工按 12 月 5 日评审后的口径：**3 号接业务后端**（含导入接口），**4 号负责数据隔离和验收前的独立审查**。评审意见（PR #1）里涉及 2 号的 13 条已全部处理，见文末「评审修正记录」。

## 交给谁

| 交给 | 内容 | 位置 |
| --- | --- | --- |
| 3 号（业务后端） | 导入模块的接口契约：`preview` / `load_frames` / `spot_check` 的入参与返回，单位确认方式，提交前置条件 | [import-preview.md](import-preview.md) 的「交给 3 号的接口契约」 |
| 3 号（业务后端） | 固定种子样例数据与数据字典（含单窗检测 `signal` 与事件风险 `event_risk` 的区别） | `data/samples/`、[sample-data-dictionary.md](sample-data-dictionary.md) |
| 4 号（数据隔离与独立审查） | 导入模块的核验样例与预审口径：要复跑的命令、逐项预期、放行条件 | [import-preview.md](import-preview.md) 的「交给 4 号的核验样例与预审口径」 |
| 4 号 | 回放步骤里断流与恢复期间的逐窗预期，供验收前独立复核 | [replay-steps.md](replay-steps.md) |
| 4 号 | 外部来源登记表（数据隔离审查时核对来源与授权） | `data/source_url_registry.json` |
| 1 号（验收）、5 号（演示） | 回放步骤与预期结果，含逐步核对的接口调用 | [replay-steps.md](replay-steps.md) |
| 3 号 | BattGP 作为预测候选的评估线索 | [reference-repos.md](reference-repos.md) |
| 1 号 | 待登记的市场、政策来源清单（钠电、价格、消费税、公告） | `data/source_url_registry.json` 中状态为 pending 的 4 条 |

## 已完成

| 序号 | 事项 | 依据 | 结果 |
| --- | --- | --- | --- |
| 1 | A01 固定种子回放，标出第 5 窗黄警、第 6 窗红警 | 分工表；方案第 3 节 | 第 5 窗温升 2.038 ℃/min、压差 33.75 mV；第 6 窗 3.318 ℃/min、47.45 mV。两个告警窗口的时刻写入 `manifest.json` 的 `a01_timeline`；注入起点与严重节点只写入离线真值文件 |
| 2 | 对照场景：正常充电、红警后断流，另备瞬时尖峰 | 分工表；方案第 1 节 | 正常充电与尖峰全程零告警；断流在第 8 窗显示数据不足，事件风险在第 6 至 12 窗始终为红警（与回放接口逐窗一致） |
| 3 | 给 3 号的样例数据 | 方案第 1、2 节 | 4 个场景的原始帧与窗口特征、40 包汇总、独立真值文件，共 10 个数据文件并附 SHA-256 |
| 4 | 给 1、5 号的回放步骤与预期结果 | 分工表 | 界面步骤、每个窗口的预期状态、暂停 / 重置 / 重启 / 断网的行为、接口逐步核对 |
| 5 | 导入预览与质量报告 | 方案 1.1「最先实现的导入流程」；接入设计 | `battery_demo/ingest.py`：列映射预览（含单位识别与换算）、质量报告、带行号的规范化结果、10 行抽样对账（文本模式直接输出）、来源未核实时留在导入区 |
| 6 | 参考仓库登记 | 方案 10.1「采用顺序与证据留存」 | 25 个仓库逐一核验许可证、归档、HEAD 与最近提交；4 处与清单不一致已更正；PyBaMM 最小样例已在本机跑通 |
| 7 | 外部来源登记表 | 接入设计「外部平台 URL 登记表」 | 6 个官方来源已核验可访问并记录页面哈希；4 类市场政策来源待 1 号给清单 |
| 8 | 回归测试 | 方案第 9 节「必须用例」 | 评审修正新增 35 项、扩展仿真新增 12 项，连同基线共 81 项通过（另有 13 项子测试）；样例与引擎不一致、清单被改动时测试会报错 |
| 9 | 扩展仿真实现与全量导出 | 扰动矩阵设计稿第九节；后续事项优先 4、5 | `battery_demo/extended.py`：48 窗五阶段时间轴、73 场景表（20 OAT + 6 交叉 + 5 结构族 × 7 种子 + oat/cross 留出 × 6）、导出器与 `registry.jsonl` 登记符、`--check` 目录校验；全量 73 个运行已导出到 `data/extended/`（约 25 MB，逐一校验通过），留出池 80000001–80000042 共 42 次盲测专用 |
| 10 | 预测模型留出池盲测 | 方案第 4、5 节预测盲测；矩阵设计稿种子分账 | `battery_demo/blind_test.py`：完全复刻 3 号特征构造与资格门控（充电模式映射 cc、≥24 帧门控、红警前 scope、120 秒随访），对 3 个冻结模型盲测 42 个留出运行 → 300 可评窗（72 正/228 负）：logistic 精确率 1.0 / 召回 0.5，OLS 与 GBDT 零召回（对车队回放故障曲线过拟合，GBDT 正样本分数恒为 0.257）；全程零误报；打分实现经训练集 84 正样本自检（84/84/80 命中）。报告见 [blind-test-report.md](blind-test-report.md)，逐窗记录见 [blind-test-results.json](blind-test-results.json)；新增 4 项测试 |

### 样例数据的一个变化

`data/samples/` 里的 4 个原始帧 CSV 和 4 个窗口 CSV 的原有列没有变化，其中原始帧文件逐字节不变。窗口 CSV 末尾新增一列 `event_risk`（事件风险），舰队汇总新增一列 `final_risk`；`manifest.json` 只保留界面上可观测的两个告警时刻，离线评估结果移入 `truth_labels_seed20261204.json`。已经拿到旧文件的同事需要更新窗口 CSV、舰队汇总、清单和真值文件。另有 `SHA256SUMS`。

## 验证方法

~~~text
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -B -m pytest -q
.\.venv\Scripts\python.exe -B -m battery_demo.sample_export --check
.\.venv\Scripts\python.exe -B -m battery_demo.ingest data\samples\frames_anomaly_a01_seed20261204.csv --verified --spot-check
~~~

第三条命令同时核对数据文件和 `manifest.json`：种子、规则版本、预期窗口、文件哈希，以及清单里记录的生成提交是否存在于仓库。导出与校验的种子范围是 0 至 2³²−1，与回放接口一致，超出范围直接报错。最后一条命令在文本模式下直接打印 10 行抽样对账。

仓库对引擎和规则配置固定使用 LF 行尾，以便 Windows 和 Linux 签出得到相同的源文件哈希。修改这两个文件后，重新导出清单并运行 `--check`，确认数据和来源记录一致。

依赖需要从官方源安装时加上 `-i https://pypi.org/simple`；本机默认的镜像源没有收录 `fastapi==0.165.1`。本机没有 Python 3.12，以上在 Python 3.13.14 上通过。

## 后续清单

按方案「采用顺序」排列。后续事项优先 4（扩展仿真）的扰动矩阵设计稿见 [extended-scenario-matrix.md](extended-scenario-matrix.md)，其中已包含优先 5（实验清单）的字段设计与种子分账。优先 1 的「训练集.csv」已登记数据字典与质量报告：[training-set-dictionary.md](training-set-dictionary.md)。

| 优先 | 事项 | 依据 | 前置条件 | 负责配合 |
| --- | --- | --- | --- | --- |
| 1 | 老师资料与样例接入：资料索引、数据字典与质量报告、一段可回放样例 | 方案 1.1 | 老师的文件到位；先登记版本、来源、取得日期、使用范围与哈希 | 3 号（接口）、4 号（预审） |
| 2 | Excel 直接读取并保留工作表引用 | 方案 1.1 | 确定引入哪个读取库 | 3 号 |
| 3 | 导入接口 `import/preview` 与 `import/commit` | 接入设计 | 4 号完成数据隔离与岗位授权；3 号按接口契约实现 | 3 号、4 号 |
| 4 | 扩展仿真：情景扩到 20 至 30 分钟，覆盖多个充电阶段；分别扰动环境温度、充电电流、初始 SOC、噪声、异常的起点幅度与持续时间；加入环境偏热但正常、温度探头冻结、缺单体电压、乱序重复、换装后 ID 变更；每类保留未参与调参的种子与场景族 | 方案「扩展仿真与真实对照」 | 无 | 2 号 |
| 5 | 实验清单：保存场景标识、生成器版本、seed、数据哈希与真值单文件引用 | 同上；方案 10.1 | 第 4 项 | 2 号 |
| 6 | 预测样本与盲测脚本：在 t 对 (t, t+120 秒] 标注，L2 正则逻辑回归，按时间切分并冻结，独立盲测可复算 | 方案第 4、5 节 | 第 4 项；与 3 号确认特征口径 | 3 号 |
| 7 | 外部市场与政策数据层登记（钠电、锂电价格、税收政策） | 接入设计 | 1 号提供来源清单；只作可引用的情报层，不进入安全判级证据链 | 1 号 |
| 8 | PyBaMM 温度曲线补充的参数校核 | 方案 10.1 | 拿到适用型号的参数集，由专业人员校核 | 2 号 |

## 评审修正记录（PR #1，2026-12-05）

| 评审意见 | 处理 | 证据 |
| --- | --- | --- |
| 文本模式不输出抽样行 | `--spot-check` 在文本模式下打印 10 行原表值与规范化值 | `test_cli_text_mode_prints_the_spot_check` |
| 导出接受 `--seed -1`，回放接口返回 422 | 导出与校验改为 0 至 2³²−1，超范围报错 | `test_seed_range_is_the_one_the_replay_api_accepts` |
| 分工调整 | 接口契约交 3 号，核验样例与预审口径交 4 号 | 本页与 [import-preview.md](import-preview.md) |
| `电流(mA)` 被当成 A，差 1,000 倍 | 识别列名里的单位并换算；不认识的单位要先确认，否则该行被拒 | `test_units_in_column_names_are_converted_and_other_units_need_confirmation` |
| 按数据字典把 `signal` 当风险会在断流时抹掉红警 | 窗口表新增 `event_risk`，与回放接口 `severity` 逐窗核对 | `test_event_risk_equals_the_replay_api_severity_in_every_window` |
| 含小数秒的时间戳输出被截到整秒 | 规范化、去重、质量统计统一到毫秒 | `test_fractional_second_timestamps_keep_milliseconds_everywhere` |
| 单探头显式映射后读不到温度 | `{"temperature": "探头"}` 规范化为第 1 个探头 | `test_single_probe_mapped_by_hand_becomes_the_first_probe` |
| 人工选定后冲突列仍残留 | 覆盖映射后该字段不再计冲突 | `test_overriding_one_column_settles_its_conflict` |
| 带引号换行的记录被算成两行 | 溯源行号与记录数分开保存，覆盖率和重复率按记录数 | `test_a_record_with_a_quoted_line_break_counts_once` |
| `manifest.json` 带出注入起点与严重节点 | 清单只留两个告警时刻，评估结果移入离线真值 | `test_frontend_handoff_files_carry_no_injection_anchors` |
| `--check` 跳过 `manifest.json` | 校验清单存在及稳定字段，生成提交单独核对 | `test_check_covers_the_manifest_itself` |
| 没有红警时导出抛 `StopIteration` | 允许告警窗为空 | `test_export_copes_with_a_rule_that_never_raises_red` |
| 断流时间表写早 30 秒 | 更正为 04:00 数据不足、04:30 恢复 | [replay-steps.md](replay-steps.md) |

## 本页各文件的维护规则

- 改了 `engine.py` 或 `rule_profiles.json` 后重新导出样例，并通知 3 号。
- 新增参考仓库时在 [reference-repos.md](reference-repos.md) 追加一行，许可证要打开文件核对。
- 新增外部来源时在 `data/source_url_registry.json` 追加一条，没有核实授权条款的 `license` 写 `unverified`。
