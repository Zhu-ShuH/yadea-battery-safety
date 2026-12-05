# 导入预览与质量报告

对应实施方案 1.1 节「最先实现的导入流程」和数据接入设计里的「仿真与老师样例：列映射预览 + 质量报告」。模块在 `battery_demo/ingest.py`，只依赖标准库。它负责读文件、出报告、给规范化结果，**不做判级、不建回放、不写库**；写库由鉴权后的接口另行处理。

分工：**接口契约交给 3 号（业务后端）**，由 3 号按契约实现导入接口；**核验样例与预审口径交给 4 号（数据隔离与验收前独立审查）**，数据隔离、岗位授权和验收前的独立复核由 4 号负责。

## 做了什么

| 能力 | 说明 |
| --- | --- |
| 读取 CSV | 自动识别 UTF-8（含 BOM）和 GB18030；其他编码报错并提示另存 |
| 列映射预览 | 按别名和编号规则自动识别中英文列名，可人工覆盖；两个字段指向同一列候选时报冲突，人工选定后冲突消除 |
| 单位识别与换算 | 从列名读取单位（`电流(mA)`、`current_a`、`单体电压1(mV)`），自动换算成标准单位后再校验范围；不认识的单位必须人工确认，否则该行被拒 |
| 质量报告 | 首末时间、时长、采样间隔的最小值 / 中位数 / 最大值与分布、设备数、乱序行数、重复数与重复率、关键字段覆盖率、被拒行及原因（带原表行号） |
| 规范化结果 | 时间统一转 UTC 并保留到毫秒；工况归一为 charge、idle、discharge、unknown；数值按标准单位范围校验；每行保留 `source_row` |
| 抽样对账 | 均匀抽 10 行，同时给出原表值和规范化值；不足 10 行时全量；文本模式直接打印 |
| 来源核验 | 来源未标记「已核实」时状态为 `unverified_source`，文件留在导入区 |

## 标准字段

| 标准字段 | 必需 | 识别示例 | 自动换算的单位 | 取值范围（换算后） |
| --- | --- | --- | --- | --- |
| ts | 是 | ts、timestamp、时间、时间戳；ISO 8601 或 `2026/12/4 08:00:00`，可带小数秒 | — | — |
| battery_id | 是 | battery_id、device_id、电池编号、设备编号、sn | — | — |
| soc | 是 | soc、soc_pct、电量(%) | % | 0 至 100 |
| pack_voltage | 是 | pack_voltage_v、voltage、组压、总压(V) | V、mV | 5 至 1000 V |
| current | 是 | current_a、电流(A)、电流(mA) | A、mA | −200 至 200 A |
| temperature_1…n | 至少一列 | temp_1_c、temperature_2、温度1 | ℃ | −40 至 125 ℃ |
| cell_voltage_1…n | 否 | cell_01_v、cell_voltage_1、单体电压1(mV) | V、mV | 0.5 至 5 V |
| mode | 否 | mode、status、工况；充电 / 静置 / 放电 | — | — |

列名匹配时不区分大小写，并会去掉括号里的单位，所以「电量(%)」和「电量」是同一个候选。没有写单位时按标准单位处理（A、V、℃、%）。写了表中没有的单位（例如 kA、°F、0 至 1 的比例）时，状态为 `needs_attention`，原因码 `unconfirmed_units`，对应行以 `unconfirmed_unit_<字段>` 被拒，规范化结果为空。确认方法是在调用时传入 `units={"current": "A"}`，表示「这一列实际就是 A」；确认成不支持的单位会直接报错。

没有时区的时间戳按 UTC 处理，并在报告里计数提示确认。

## 被拒行的原因码

| 原因码 | 含义 |
| --- | --- |
| `missing_<字段>`、`invalid_<字段>`、`out_of_range_<字段>` | 缺值、不是数字、换算后超出取值范围 |
| `unconfirmed_unit_<字段>` | 列名里的单位无法自动换算，等待人工确认 |
| `invalid_ts` | 时间无法解析 |
| `missing_battery_id` | 电池编号为空 |
| `duplicate_key` | 同一电池同一时间戳（精确到毫秒）重复，保留首行 |

## 状态

| 状态 | 含义 | 后续 |
| --- | --- | --- |
| `ready` | 必需列齐全，全部行通过，来源已核实 | 可进入提交步骤 |
| `needs_attention` | 有被拒行、列映射冲突、单位待确认、时间戳缺时区等 | 看清 `status_reasons` 后由人决定 |
| `unverified_source` | 来源未核实 | 停在导入区 |
| `blocked` | 缺必需列，或没有任何可接受的行 | 修正列映射或文件 |

`status_reasons` 的取值：`missing_required_columns`、`no_accepted_rows`、`mapping_conflicts`、`unconfirmed_units`、`rejected_rows`、`naive_timestamps`、`source_unverified`。

## 用法

~~~text
python -m battery_demo.ingest data/samples/frames_gap_a01_seed20261204.csv --verified --origin 固定种子仿真回放 --spot-check
python -m battery_demo.ingest 老师样例.csv --verified --spot-check
python -m battery_demo.ingest 老师样例.csv --json --spot-check
~~~

加 `--spot-check` 后，文本模式会在报告下面直接打印抽样对账；`--json` 把抽样行放进 `spot_check` 字段。

对断流样例的输出示例（节选）：

~~~text
frames_gap_a01_seed20261204.csv：ready（无）
  接受 330 行，拒绝 0 行，设备 1 个
  时间 2026-12-04T01:00:00Z 至 2026-12-04T01:05:59Z，采样间隔中位数 1.0 秒
  未映射列：scenario、seed、model、batch、firmware、rule_version、seq、temp_max_c、cell_spread_mv
抽样对账 10 行（原表值 → 规范化值）
  第 2 行
    ts: 2026-12-04T01:00:00Z → 2026-12-04T01:00:00Z
    battery_id: A01 → A01
    mode: charge → charge
    soc_pct: 37.0 → 37.0
    pack_voltage_v: 47.229 → 47.229
    current_a: 3.209 → 3.209
    temp_1_c 24.153、temp_2_c 24.417、temp_3_c 24.279 → [24.153, 24.417, 24.279]
    cell_01_v 3.6274、… → [3.6274, …]
  第 38 行
    …
~~~

同一文件的质量报告里，采样间隔最大值为 31 秒，分布中「≤60 秒」一栏为 1，这就是第 8 窗缺的 30 秒。

有单位换算时会多一行，例如 `单位换算：电流(mA) mA → A（×0.001）`；有待确认的单位时会多一行 `单位待确认：current ← 电流(kA)`。

## 交给 3 号的接口契约

模块对外是三个函数，签名与返回如下。它们都是同步的纯函数，不写库、不判级，可以放在任何鉴权层后面。

| 函数 | 入参 | 返回 |
| --- | --- | --- |
| `preview(path, mapping=None, source=None, units=None)` | `mapping`：`{"标准字段": "列名"}`，覆盖自动识别；单探头可写 `{"temperature": "探头"}`，模块规范为第 1 个探头。`source`：`{"origin", "verified", …}`。`units`：`{"标准字段": "单位"}`，人工确认无法自动换算的单位 | 报告字典，`schema_version` 为 `battery.import.preview.v1` |
| `load_frames(path, mapping=None, units=None)` | 同上，去掉 `source` | 规范化行列表；每行有 `source_row`、`battery_id`、`ts`、`mode`、`soc`、`pack_voltage`、`current`、`temperatures`、`cell_voltages`，数值已是标准单位 |
| `spot_check(path, mapping=None, count=10, units=None)` | 同上，`count` 为抽样行数 | 每项含 `source_row`、`raw`（原表一行）、`normalized` |

报告里的字段：

| 字段 | 说明 |
| --- | --- |
| `status`、`status_reasons` | 见上文的「状态」 |
| `file` | 文件名、字节数、`sha256`、编码、原始列名 |
| `mapping`、`unmapped_columns`、`conflicting_columns`、`missing_required` | 列映射结果 |
| `units` | 每个数值列实际采用的单位与换算系数，按列名索引 |
| `unconfirmed_units` | 等待人工确认的单位，`{标准字段: 列名}` |
| `report` | 质量报告。`rows` 是实际处理的记录数，`lines` 是物理行数（含表头）；覆盖率和重复率按记录数计算 |
| `source` | 原样带回的来源信息 |

数据接入设计里定的是 `POST /api/console/import/preview` → `/api/console/import/commit`。建议：

| 接口 | 输入 | 返回 |
| --- | --- | --- |
| import/preview | 上传的文件，可选 `mapping`、`units`、`source{origin, version, obtained_on, usage_scope, verified}` | `preview()` 的结果，外加 `spot_check` |
| import/commit | `sha256`、`mapping`、`units` | 提交前重新计算哈希并比对；只接受 `ready` 状态；用同一组 `mapping` 与 `units` 调 `load_frames()`；登记版本、来源、取得日期、使用范围和哈希 |

两点要注意：提交时必须带上预览时用的 `mapping` 和 `units`，否则规范化结果会和预览不一致；`source.verified` 只能由有授权的岗位设置，这部分授权与数据隔离由 4 号负责。

## 交给 4 号的核验样例与预审口径

验收前独立审查时按下面的顺序复跑，每一步都有固定的预期。

| 步骤 | 命令或样例 | 预期 |
| --- | --- | --- |
| 1 | `python -m pytest -q tests/test_ingest.py` | 20 项全部通过 |
| 2 | `python -m battery_demo.ingest data/samples/frames_anomaly_a01_seed20261204.csv --verified --spot-check` | `ready（无）`；接受 360 行；文本里有「抽样对账 10 行」 |
| 3 | 同上，换 `frames_gap_a01_seed20261204.csv` | `ready（无）`；接受 330 行；采样间隔最大值 31 秒 |
| 4 | 同上，去掉 `--verified` | `unverified_source`，退出码 1 |
| 5 | 列名写成 `电流(mA)`、值 `3209` 的 CSV | `ready`，规范化电流 3.209 A，报告里有一行单位换算 |
| 6 | 列名写成 `电流(A)`、值 `3.209` 的 CSV | `ready`，规范化电流 3.209 A |
| 7 | 列名写成 `电流(kA)` 的 CSV | `blocked`，原因含 `unconfirmed_units`，规范化结果为空；传 `units={"current": "A"}` 后变 `ready` |
| 8 | 两条采样 `…00.100Z`、`…00.800Z` | 两行都接受，时间差 0.7 秒，首末时间带毫秒 |
| 9 | 唯一温度列 `probe`，映射 `{"temperature": "probe"}` | `ready`，探头数 1，温度覆盖率 1.0 |
| 10 | 同时有「工况」「状态」两列，映射 `{"mode": "状态"}` | `ready`，`conflicting_columns` 为空 |
| 11 | 备注里有带引号的换行 | 记录数 1、物理行 3，覆盖率 1.0，溯源行号为 2 |

第 5 至 11 步的样例都在 `tests/test_ingest.py` 里，可以直接取用。放行条件：第 1 至 4 步全部符合，且导入接口按上面的契约实现——提交时重算哈希、只接受 `ready`、带上同一组 `mapping` 与 `units`。

## 验证情况

`tests/test_ingest.py` 共 20 项：自动映射、中文列名与时区换算、断流样例的 31 秒间隔、被拒行的原因与行号、重复计数、缺单体电压、缺必需列、人工覆盖映射、列冲突、单位换算与待确认单位、小数秒时间戳、单探头映射、覆盖映射后的冲突、带引号换行的记录、GB18030 编码和命令行输出。

方案要求的「抽查至少 10 行，逐项对照原字段、单位和时间」已执行：对 4 个原始帧样例各抽 10 行，逐项比对时间、电池编号、工况、SOC、组压、电流、3 个探头、13 个单体、最高温与压差，40 行全部一致。测试 `test_spot_check_lists_raw_and_normalized_values_for_at_least_ten_rows` 固定了抽样位置。

## 还没做的

| 事项 | 说明 |
| --- | --- |
| Excel 直接读取 | 目前只支持 CSV，`.xlsx` 会提示另存。保留「工作表引用」需要引入读取库，待 3 号确认依赖后补充 |
| 真实老师样例的试跑 | 尚未拿到文件。拿到后先登记版本、来源、取得日期、使用范围与哈希，再用本模块出质量报告，交 4 号预审 |
| 导入接口与页面 | 接口由 3 号按上面的契约实现；页面标明模拟或实测；数据隔离与授权由 4 号负责 |
