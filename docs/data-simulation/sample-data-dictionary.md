# 样例数据字典

交给 3 号（业务后端），供接口、模型与界面联调使用。数据在 `data/samples/`，全部由 `python -m battery_demo.sample_export` 按固定种子生成，来源标记为模拟。接口未就绪时可先用这些文件做界面与联调，接口就绪后同一份数据可由回放接口逐步得到。

## 文件一览

| 文件 | 内容 | 数据行 | 谁可以读 |
| --- | --- | --- | --- |
| `frames_anomaly_a01_seed20261204.csv` | A01 持续温升与单体压差扩大，逐秒原始帧 | 360 | 在线（界面、模型） |
| `frames_normal_a01_seed20261204.csv` | 正常充电对照，逐秒原始帧 | 360 | 在线 |
| `frames_gap_a01_seed20261204.csv` | 红警后遥测中断对照，逐秒原始帧，缺第 8 窗 | 330 | 在线 |
| `frames_spike_a01_seed20261204.csv` | 瞬时尖峰对照，逐秒原始帧 | 360 | 在线 |
| `windows_<场景>_a01_seed20261204.csv` | 对应场景的 30 秒窗口特征、单窗检测与事件风险，每个 12 行 | 4 个文件 | 在线 |
| `fleet_summary_seed20261204.csv` | 40 包批次演示的逐包结果 | 40 | 在线 |
| `manifest.json` | 生成条件、预期结果、两个告警时刻与每个文件的哈希 | 1 | 在线 |
| `SHA256SUMS` | 数据文件的 SHA-256，可用校验工具核对 | 10 | 在线 |
| `truth_labels_seed20261204.json` | 注入起点、严重节点与离线评估结果 | 3 个场景 | **只供离线评估** |

场景名与接口一致：`anomaly`、`normal`、`gap`、`spike`、`fleet`。

除了真值文件，其余文件只含界面上能看到的内容：注入起点和严重节点不在其中，模型特征和研判输入不会从中拿到答案。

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
| signal | — | **本窗检测结果**：`none`、`yellow`、`red`。只描述这一个窗口，缺样或中断后重新计数 |
| event_risk | — | **当前事件风险**：`normal`、`yellow`、`red`。与回放接口 `packs[].severity` 逐窗一致，列表和详情的风险显示用它 |

原因码：`temperature_rise` 温升越线，`cell_voltage_spread` 压差越线，`insufficient_telemetry` 采样不足。

### `signal` 和 `event_risk` 的区别

`signal` 是检测器对单个窗口的输出。缺样窗口不计数；数据恢复后连续计数从 0 重新开始，所以要再过几个窗口才会重新给出 `yellow`、`red`。

`event_risk` 是事件层面的风险，和回放接口返回的 `severity` 相同：第一次 `yellow` 打开一个事件，`yellow` 事件遇到 `red` 升级，之后一直保持；连续 3 个平静窗口只关闭黄警事件，不关闭红警事件。界面上「当前风险」显示它，不要用 `signal`。

断流场景（`gap`）逐窗对照如下，第 8 窗缺样、第 9 窗数据恢复：

| 窗口 | 1 至 4 | 5 | 6 | 7 | **8（数据不足）** | **9（恢复）** | 10 | 11 | 12 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `data_status` | valid | valid | valid | valid | **insufficient** | valid | valid | valid | valid |
| `signal` | none | yellow | red | red | **none** | **none** | yellow | red | red |
| `event_risk` | normal | yellow | red | red | **red** | **red** | red | red | red |

第 8、9 窗的 `signal` 不是红警，但风险始终是红警。工单同样不受影响（`open_tickets` 保持 1）。`manifest.json` 的 `expected.gap.risk_by_window` 存了这一行，可直接比对。

接口就绪后，同样的数据来自 `GET /api/battery/state`：`packs[].severity` 对应 `event_risk`，`packs[].data_status` 对应 `data_status`，`selected.latest` 是窗口特征（不含 `signal`）。

## 舰队汇总（fleet_summary）

每块电池一行：`battery_id`、`batch`（A 或 B）、`first_yellow_window_no`、`first_red_window_no`、`red_window_count`、`final_signal`（最后一窗的单窗检测）、`final_risk`（回放结束时的当前风险，列表显示用它）。无告警的行窗口号为空。A 批 20 块中 5 块红警，B 批 20 块中 1 块红警，对应质量页的 5/20 对 1/20。

## 清单（manifest.json）

`seed`、`rule_version`、阈值、采样设置、`a01_timeline`（只有第 5 窗黄警、第 6 窗红警两个可观测时刻及其证据值）、`expected`（各场景的预期结果）和每个文件的哈希。`python -m battery_demo.sample_export --check` 会核对它。

## 真值（truth_labels）

**只给离线评估和验收读取。前端特征、在线检测和研判输入都不要读它**，否则会把答案泄漏给模型。

每个场景给出各电池的 `onset_seq`（异常注入起点）和 `severe_seq`（独立模拟严重节点）。`prediction_regression_case` 是给 120 秒预测用的回归算例：回放到 120 秒时，可用的 3 个已封口窗口是第 2、3、4 窗，未来 120 秒内包含严重节点，所以标为正例；它只说明位置关系，不代表模型能在黄警前触发。`offline_evaluation` 是两条规则在两个种子上的检出与平均提前量，由真值算出，同样只供离线使用。

## 做界面时的要点

- **风险用 `event_risk`，数据用 `data_status`，两者分开显示**。断流场景第 8 窗 `data_status` 为 `insufficient`、特征值为空，风险仍是红警，既往告警和工单保持可见。
- **要标出的位置**：异常场景第 5 窗（02:30）黄警、第 6 窗（03:00）红警。证据值：第 5 窗温升 2.038 ℃/min、压差 33.75 mV；第 6 窗 3.318 ℃/min、47.45 mV。
- **曲线**：横轴用 `seq`；左轴温度（`temp_max_c`），右轴压差（`cell_spread_mv`）；再画温升斜率并与 1.23 ℃/min、20.0 mV 两条阈值线比较。
- **不要硬编码数值**：以上数值都写在 `manifest.json` 的 `expected` 与 `a01_timeline` 里，可以直接读取。

## 改了规则以后

规则参数或引擎变化后运行 `python -m battery_demo.sample_export --check`。提示不一致时运行 `python -m battery_demo.sample_export` 重新导出，并把新文件同步给相关同学。自动化测试会拦截「样例与引擎不一致却没有更新」的情况。种子范围是 0 至 2³²−1，和回放接口一致。
