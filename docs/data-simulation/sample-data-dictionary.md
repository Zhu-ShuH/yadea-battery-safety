# 样例数据字典

交给 3 号（AI 与前端）。数据在 `data/samples/`，全部由 `python -m battery_demo.sample_export` 按固定种子生成，来源标记为模拟。接口未就绪时可先用这些文件做界面与联调，接口就绪后同一份数据可由回放接口逐步得到。

## 文件一览

| 文件 | 内容 | 数据行 |
| --- | --- | --- |
| `frames_anomaly_a01_seed20261204.csv` | A01 持续温升与单体压差扩大，逐秒原始帧 | 360 |
| `frames_normal_a01_seed20261204.csv` | 正常充电对照，逐秒原始帧 | 360 |
| `frames_gap_a01_seed20261204.csv` | 红警后遥测中断对照，逐秒原始帧，缺第 8 窗 | 330 |
| `frames_spike_a01_seed20261204.csv` | 瞬时尖峰对照，逐秒原始帧 | 360 |
| `windows_<场景>_a01_seed20261204.csv` | 对应场景的 30 秒窗口特征与判级，每个 12 行 | 4 个文件 |
| `fleet_summary_seed20261204.csv` | 40 包批次演示的逐包结果 | 40 |
| `truth_labels_seed20261204.json` | 注入起点与严重节点，**只供离线评估** | 3 个场景 |
| `manifest.json` | 生成条件、预期结果、时间轴与每个文件的哈希 | 1 |
| `SHA256SUMS` | 数据文件的 SHA-256，可用校验工具核对 | 10 |

场景名与接口一致：`anomaly`、`normal`、`gap`、`spike`、`fleet`。

## 原始帧（frames）

一行是一块电池的一秒采样。

| 列 | 单位 | 说明 |
| --- | --- | --- |
| scenario, seed, battery_id, model, batch, firmware, rule_version | — | 回放标识。型号 DEMO-48V，批次 A，固件 demo-1.0，规则 battery-rules-v1 |
| seq | 秒 | 从 0 开始的模拟秒序号，画横轴优先用它 |
| ts | — | 采样时刻，UTC，`YYYY-MM-DDTHH:MM:SSZ`。起始 2026-12-04 01:00:00Z，显示时换算到本地时区（北京时间 09:00:00） |
| mode | — | 工况：`charge` 充电、`idle` 静置 |
| soc_pct | % | 荷电状态 |
| pack_voltage_v | V | 组压 |
| current_a | A | 电流，充电时约 3.2 A |
| temp_1_c、temp_2_c、temp_3_c | ℃ | 3 个温度探头。第 2 个探头读数最高，异常主要出现在它上面 |
| cell_01_v 至 cell_13_v | V | 13 个单体电压。第 2 个单体在异常时被拉低 |
| temp_max_c | ℃ | 每秒最高探头温度，已算好 |
| cell_spread_mv | mV | 每秒单体压差（最大值减最小值）×1000，已算好 |

## 窗口特征（windows）

一行是一个 30 秒窗口，窗口起点含、终点不含。

| 列 | 单位 | 说明 |
| --- | --- | --- |
| window_index | — | 从 0 开始 |
| window_no | — | 从 1 开始，界面和文档里说的「第几窗」就是它 |
| start_seq, end_seq | 秒 | 窗口范围 |
| first_sample_ts, last_sample_ts | — | 窗内首末采样时刻；缺样窗口为空 |
| mode | — | `charge`、`idle`，缺样窗口为 `unknown` |
| valid, valid_count | — | 有效采样是否达到 24 个，及实际采样数 |
| data_status | — | `valid` 或 `insufficient`，对应界面的「数据有效」「数据不足」 |
| slope_c_per_min | ℃/min | 窗内最高探头温度对时间拟合直线的斜率 |
| spread_mv | mV | 窗内每秒单体压差的中位数 |
| temp_max_c, soc_pct | ℃、% | 窗内最高温度、窗末 SOC |
| slope_limit_c_per_min, spread_limit_mv | ℃/min、mV | 适用阈值，1.23 与 20.0 |
| temperature_streak, spread_streak, red_streak | — | 各特征连续越线的窗口数、两项同时越线的窗口数 |
| reason_codes, confirmed_reason_codes | — | 本窗越线的特征、已满足连续条件的特征，多个用 `\|` 分隔 |
| signal | — | `none`、`yellow`、`red`，对应界面「无活动预警」「风险预警」「高风险预警」 |

原因码：`temperature_rise` 温升越线，`cell_voltage_spread` 压差越线，`insufficient_telemetry` 采样不足。

## 舰队汇总（fleet_summary）

每块电池一行：`battery_id`、`batch`（A 或 B）、`first_yellow_window_no`、`first_red_window_no`、`red_window_count`、`final_signal`。无告警的行窗口号为空。A 批 20 块中 5 块红警，B 批 20 块中 1 块红警，对应质量页的 5/20 对 1/20。

## 真值（truth_labels）

每个场景给出各电池的 `onset_seq`（异常注入起点）和 `severe_seq`（独立模拟严重节点）。这份文件只给离线评估和验收读取，**前端特征、在线检测和研判输入都不要读它**，否则会把答案泄漏给模型。A01 的起点是 90 秒，严重节点是 225 秒。

`prediction_regression_case` 是给 120 秒预测用的回归算例：回放到 120 秒时，可用的 3 个已封口窗口是第 2、3、4 窗，未来 120 秒内包含 225 秒的锚点，所以标为正例。它只说明位置关系，不代表模型能在黄警前触发。

## 做界面时的要点

- **风险和数据分开**：风险看 `signal`，数据看 `data_status`。断流场景第 8 窗 `data_status` 为 `insufficient`、特征值为空，但此前第 6 窗已经红警，红警要保持可见。
- **要标出的位置**：异常场景第 5 窗（02:30）黄警、第 6 窗（03:00）红警。证据值：第 5 窗温升 2.038 ℃/min、压差 33.75 mV；第 6 窗 3.318 ℃/min、47.45 mV。
- **曲线**：横轴用 `seq`；左轴温度（`temp_max_c`），右轴压差（`cell_spread_mv`）；再画温升斜率并与 1.23 ℃/min、20.0 mV 两条阈值线比较。
- **与接口字段的对应**：`GET /api/battery/state` 返回的 `selected.latest` 就是窗口行，`selected.samples` 是原始帧，`packs[].severity` 与 `data_status` 是列表状态。
- **不要硬编码数值**：以上数值都写在 `manifest.json` 的 `expected` 与 `a01_timeline` 里，可以直接读取。

## 改了规则以后

规则参数或引擎变化后运行 `python -m battery_demo.sample_export --check`。提示不一致时运行 `python -m battery_demo.sample_export` 重新导出，并把新文件同步给相关同学。自动化测试会拦截「样例与引擎不一致却没有更新」的情况。
