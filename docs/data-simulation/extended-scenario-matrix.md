# 扩展仿真：场景扰动矩阵（设计稿）

依据：实施方案「扩展仿真与真实对照」；交付清单后续事项优先 4、5。基线 `501d040`。
本页只做设计，不改引擎。实现约束放在文末「实现顺序与约束」。

## 一、总原则

1. **纯增量**：现有 5 场景、12 窗、种子 20261204 的输出逐字节不变（`data/samples/` 哈希已被 `.gitattributes` 与测试钉住）。扩展逻辑走新模块，不改 `SCENARIOS` 现有路径。
2. **一次一因子（OAT）为主，交叉组合做考核**：基线档位就是现有默认参数，其余因子逐个偏离，另设少量交互组合专门考核误报/漏报边界。
3. **调参池与留出池严格分账**：留出种子只出现在本文档和实验清单里，不参与任何规则、阈值调整；盲测时可复算。
4. **真值隔离不放松**：所有注入锚点（冻结起点、缺列起点、乱序位置、换装时刻等）只进 `truth.json`，窗口/原始帧交接文件不带锚点。

## 二、扩展时间轴与充电阶段

标准扩展时间轴：**48 窗 × 30 秒 = 24 分钟**（允许 40–60 窗覆盖 20–30 分钟档位）。
阶段调度（`mode` 字段沿用现有取值，新增 `precharge`、`cv` 两个取值；规则引擎把 `precharge`/`cc`/`cv` 都按现有 `charge` 口径计分）：

| 窗口 | 阶段 | mode | 电流口径 |
| --- | --- | --- | --- |
| W0–W3 | 静置 2 分钟 | idle | 0.03 A |
| W4–W7 | 预充 | precharge | 0.2 C 档 |
| W8–W27 | 恒流 CC（10 分钟，默认故障注入区间） | cc | 因子 `charge_current_a` |
| W28–W39 | 恒压 CV，电流线性衰减 | cv | 3.2 A → 0.5 A 线性 |
| W40–W47 | 静置 | idle | 0.03 A |

默认故障起点 W14（CC 中段）、默认持续到结束；`duration_windows` 因子控制提前恢复。

## 三、扰动因子与档位（异常族，OAT）

基线档位标 *，即现有默认参数搬进 48 窗时间轴。

| 因子 | 基线 | 扰动档位 | 预期考核点 |
| --- | --- | --- | --- |
| `ambient_temp_c` | 24 * | 15 / 33 / 41 | 高温抬高绝对温度但不抬斜率；低温语境 |
| `charge_current_a`（CC 段） | 3.2 * | 2.0 / 5.0 / 7.0 | 大电流快充抬高温升斜率，误报压力 |
| `initial_soc_pct` | 35 * | 15 / 70 / 90 | 满电续充的压差特征 |
| `noise_scale` | 1.0 * | 0.5 / 2.0 / 4.0 | 噪声放大后的斜率假信号 |
| `onset_window` | 14 * | 8 / 20 / 28 | 早期、临尾段故障 |
| `fault_scale` | 1.0 * | 0.6 / 1.5 | 弱故障漏报、强故障早报 |
| `duration_windows` | 到结束 * | 4 / 12 | 短促自恢复，连续窗口计数是否回落 |

OAT 运行数：3+3+3+3+3+2+2 = **19 档 + 1 基线 = 20 次运行**。

## 四、交互组合（6 次运行）

| 组合 | 配置 | 考核点 |
| --- | --- | --- |
| X1 | 41 ℃ + 5.0 A | 高温大电流快充：真实发热 vs 故障的区分 |
| X2 | 41 ℃ + noise 2.0 | 高温高噪误报 |
| X3 | 15 ℃ + 7.0 A | 低温大电流（低温充电风险语境） |
| X4 | SOC 90 + 3.2 A | 满电续充压差 |
| X5 | noise 4.0 + fault_scale 0.6 | 高噪弱故障：漏报考核 |
| X6 | onset 28 + duration 4 | 临尾短促异常：黄警是否来得及确认 |

## 五、结构性场景族（5 族，每族 7 个种子）

叠加在基线档位之上，注入方式超出"数值扰动"，需要新的注入器：

| 族 | 注入内容 | 真值锚点（只进 truth.json） | 考核点 |
| --- | --- | --- | --- |
| F1 `hot_normal` | 环境温度 41 ℃，全程无故障 | 无（期望零告警） | 绝对温度高但斜率正常：平台不能只看温度绝对值误报 |
| F2 `probe_frozen` | 探头 2 自 W_f 起数值冻结（方差为 0） | `frozen_probe: {probe: 2, from_seq}` | 冻结探头下温升特征失效，数据质量提示 |
| F3 `missing_cell_voltage` | 单体 7 的电压自 W_f 起整列缺失 | `missing_cell: {cell: 7, from_seq}` | 压差特征降级而非崩溃 |
| F4 `disorder_duplicates` | 指定窗口内乱序 + 重复帧 | `disorder: {dup_seqs, ooo_seqs}` | 导入质量报告的重复率/乱序检出 |
| F5 `reinstall_id` | W_f 后电池 A01 → C01，参数曲线连续 | `reinstall: {at_seq, old_id, new_id}` | 换装后身份连续性，事件风险不断链 |

每族种子分配：1 个调参种子 + 6 个留出种子 = 7 次运行 × 5 族 = 35 次。

## 六、种子分账

种子范围与回放接口一致：0 至 2³²−1。

| 池 | 种子 | 用途 |
| --- | --- | --- |
| 主演示 | 20261204 | 现有 12 窗样例，不动 |
| 标定 | 684125 | 现有规则标定，不动 |
| 扩展调参池 | 70000001 – 70000096 | OAT 与交互组合的运行种子，可参与规则调整 |
| F1 留出 | 80000001 – 80000006 | 盲测专用，未参与调参 |
| F2 留出 | 80000007 – 80000012 | 同上 |
| F3 留出 | 80000013 – 80000018 | 同上 |
| F4 留出 | 80000019 – 80000024 | 同上 |
| F5 留出 | 80000025 – 80000030 | 同上 |

规则：留出种子**不得**出现在任何调参、阈值拟合、规则候选对比的输入里；实验清单里 `holdout: true` 的行由 4 号独立审查。每族留出种子做盲测时按时间切分（与方案第 4、5 节的预测盲测共用口径）。

## 七、实验清单字段（后续事项优先 5 的数据结构）

每次运行在 `data/extended/registry.jsonl` 追加一行：

~~~json
{
  "scenario_id": "anomaly48-amb41-s80000001",
  "family": "oat|cross|hot_normal|probe_frozen|missing_cell|disorder|reinstall",
  "profile": {"ambient_temp_c": 41, "charge_current_a": 3.2, "initial_soc_pct": 35,
              "noise_scale": 1.0, "onset_window": 14, "fault_scale": 1.0,
              "duration_windows": null, "window_count": 48},
  "seed": 80000001,
  "generator": {"git_commit": "<40 位提交号>", "engine_sha256": "<engine.py 哈希>"},
  "rule_version": "battery-rules-v1",
  "files": {"frames": "sha256:…", "windows": "sha256:…", "truth": "sha256:…"},
  "truth_file": "data/extended/<scenario_id>/truth.json",
  "holdout": true,
  "created_at": "<ISO8601>"
}
~~~

`scenario_id` 格式：`<族>-<关键档位>-s<种子>`，一旦写入不改名。

## 八、产出目录

~~~text
data/extended/
  registry.jsonl
  <scenario_id>/
    frames.csv
    windows.csv
    truth.json
    SHA256SUMS
~~~

每目录自带 `SHA256SUMS`；`.gitattributes` 增加 `data/extended/** -text` 规则保护字节。

## 九、实现顺序与约束

1. 新模块 `battery_demo/extended.py`：参数化生成（吃 profile dict），复用 `_measure` 与标定逻辑；不修改 `_sample_window` 现有分支。
2. 阶段调度 + 5 个族注入器，各带独立函数与真值产出。
3. 导出器：写目录、算哈希、登记 registry.jsonl；复用 `sample_export --check` 的核对思路。
4. 测试新增：(a) 同 profile 同 seed 两次生成逐字节一致；(b) 现有 `data/samples/` 哈希不变；(c) 交接文件无锚点；(d) 留出种子行 `holdout` 标记正确；(e) 每族至少一条「真值与逐窗 signal 对账」用例。
5. 每个档位导出前先冒烟复跑一次，核对逐窗 `signal`/`event_risk` 与真值期望一致，再入库。
6. 不触碰 `engine.py` 现有 5 场景路径；若实现中必须改 `engine.py`，重新导出全部现有样例并通知 3 号。

## 十、运行总量

20（OAT）+ 6（交叉）+ 35（5 族 × 7 种子）= **61 次运行**，全部有实验清单登记，其中 30 次为留出盲测。
