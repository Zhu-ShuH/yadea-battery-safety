# 导入预览与质量报告

对应实施方案 1.1 节「最先实现的导入流程」和数据接入设计里的「仿真与老师样例：列映射预览 + 质量报告」。模块在 `battery_demo/ingest.py`，只依赖标准库。它负责读文件、出报告、给规范化结果，**不做判级、不建回放、不写库**；写库由鉴权后的接口另行处理。

## 做了什么

| 能力 | 说明 |
| --- | --- |
| 读取 CSV | 自动识别 UTF-8（含 BOM）和 GB18030；其他编码报错并提示另存 |
| 列映射预览 | 按别名和编号规则自动识别中英文列名，可人工覆盖；重复映射同一字段会报冲突 |
| 质量报告 | 首末时间、时长、采样间隔的最小值 / 中位数 / 最大值与分布、设备数、乱序行数、重复数与重复率、关键字段覆盖率、被拒行及原因（带原表行号） |
| 规范化结果 | 时间统一转 UTC；工况归一为 charge、idle、discharge、unknown；数值按范围校验；每行保留 `source_row` |
| 抽样对账 | 均匀抽 10 行，同时给出原表值和规范化值；不足 10 行时全量 |
| 来源核验 | 来源未标记「已核实」时状态为 `unverified_source`，文件留在导入区 |

## 标准字段

| 标准字段 | 必需 | 识别示例 | 取值范围 |
| --- | --- | --- | --- |
| ts | 是 | ts、timestamp、时间、时间戳；ISO 8601 或 `2026/12/4 08:00:00` | — |
| battery_id | 是 | battery_id、device_id、电池编号、设备编号、sn | — |
| soc | 是 | soc、soc_pct、电量(%) | 0 至 100 |
| pack_voltage | 是 | pack_voltage_v、voltage、组压、总压(V) | 5 至 1000 V |
| current | 是 | current_a、电流(A) | −200 至 200 A |
| temperature_1…n | 至少一列 | temp_1_c、temperature_2、温度1 | −40 至 125 ℃ |
| cell_voltage_1…n | 否 | cell_01_v、cell_voltage_1、单体电压1 | 0.5 至 5 V |
| mode | 否 | mode、status、工况；充电 / 静置 / 放电 | — |

列名匹配时不区分大小写，并会去掉括号里的单位，所以「电量(%)」和「电量」是同一个候选。缺单体电压列时压差显示未知，`coverage.cell_voltage` 为空。没有时区的时间戳按 UTC 处理，并在报告里计数提示确认。

## 被拒行的原因码

| 原因码 | 含义 |
| --- | --- |
| `missing_<字段>`、`invalid_<字段>`、`out_of_range_<字段>` | 缺值、不是数字、超出取值范围 |
| `invalid_ts` | 时间无法解析 |
| `missing_battery_id` | 电池编号为空 |
| `duplicate_key` | 同一电池同一时间戳重复，保留首行 |

## 状态

| 状态 | 含义 | 后续 |
| --- | --- | --- |
| `ready` | 必需列齐全，全部行通过，来源已核实 | 可进入提交步骤 |
| `needs_attention` | 有被拒行、列映射冲突、时间戳缺时区等 | 看清 `status_reasons` 后由人决定 |
| `unverified_source` | 来源未核实 | 停在导入区 |
| `blocked` | 缺必需列，或没有任何可接受的行 | 修正列映射或文件 |

`status_reasons` 的取值：`missing_required_columns`、`no_accepted_rows`、`mapping_conflicts`、`rejected_rows`、`naive_timestamps`、`source_unverified`。

## 用法

~~~text
python -m battery_demo.ingest data/samples/frames_gap_a01_seed20261204.csv --verified --origin 固定种子仿真回放
python -m battery_demo.ingest 老师样例.csv --json --spot-check
~~~

代码里用三个函数：`preview(path, mapping=None, source=None)` 返回报告；`load_frames(path, mapping=None)` 返回规范化行；`spot_check(path, count=10)` 返回对账行。`mapping` 形如 `{"soc": "SOC", "pack_voltage": "压"}`，用来覆盖自动识别。

对断流样例的输出示例：

~~~text
frames_gap_a01_seed20261204.csv：ready（无）
  接受 330 行，拒绝 0 行，设备 1 个
  时间 2026-12-04T01:00:00Z 至 2026-12-04T01:05:59Z，采样间隔中位数 1.0 秒
  未映射列：scenario、seed、model、batch、firmware、rule_version、seq、temp_max_c、cell_spread_mv
~~~

同一文件的质量报告里，采样间隔最大值为 31 秒，分布中「≤60 秒」一栏为 1，这就是第 8 窗缺的 30 秒。

## 交给 4 号的接口约定

数据接入设计里定的是 `POST /api/console/import/preview` → `/api/console/import/commit`。建议：

| 接口 | 输入 | 返回 |
| --- | --- | --- |
| import/preview | 上传的文件，可选 `mapping`、`source{origin, version, obtained_on, usage_scope, verified}` | 本模块的 `preview()` 结果，外加 `spot_check` |
| import/commit | `sha256` 与 `mapping` | 提交前重新计算哈希并比对；只接受 `ready` 状态；登记版本、来源、取得日期、使用范围和哈希 |

上传文件只保存在授权的本地数据目录。接口需要员工会话和相应岗位授权，这部分由 4 号在双入口鉴权完成后接入。

## 验证情况

`tests/test_ingest.py` 共 14 项：自动映射、中文列名与时区换算、断流样例的 31 秒间隔、被拒行的原因与行号、重复计数、缺单体电压、缺必需列、人工覆盖映射、列冲突、GB18030 编码和命令行输出。

方案要求的「抽查至少 10 行，逐项对照原字段、单位和时间」已执行：对 4 个原始帧样例各抽 10 行，逐项比对时间、电池编号、工况、SOC、组压、电流、3 个探头、13 个单体、最高温与压差，40 行全部一致。测试 `test_spot_check_lists_raw_and_normalized_values_for_at_least_ten_rows` 固定了抽样位置。

## 还没做的

| 事项 | 说明 |
| --- | --- |
| Excel 直接读取 | 目前只支持 CSV，`.xlsx` 会提示另存。保留「工作表引用」需要引入读取库，待 4 号确认依赖后补充 |
| 真实老师样例的试跑 | 尚未拿到文件。拿到后先登记版本、来源、取得日期、使用范围与哈希，再用本模块出质量报告 |
| 提交与回放 | 把规范化行导入历史回放、在页面标明模拟或实测，属于 4 号的接口和 3 号的页面 |
