# 参考仓库登记

登记日期 2026-12-05。范围：团队共享的《参考仓库清单》22 个仓库，加上实施方案 10.1 节列出的 3 个补充仓库。
许可证、是否归档、默认分支 HEAD 与最近提交日期均由 GitHub 接口逐个读取；GitHub 标为「其他」的许可证，已打开仓库内的许可文件人工核对。
星标数为读取当天的数值，仅用于判断活跃度。

## 结论先行

- **许可证与原清单不一致的有 4 处，已按下表更正**：liionpack 现为 MIT；diyBMSv4 为「非商业、相同方式共享」；foxbms-2 的代码与硬件文档分别采用两种许可；ThingsBoard 主分支已不是 Apache-2.0。
- **22 个仓库中 10 个没有许可证文件。** 没有许可证不等于可以复制，代码、数据和模型权重一律只读、不引入。
- **2 个仓库不建议采用**：diyBMSv4（非商业条款）与 diyBMS（GPL-3.0，2019 年后无提交）。
- 与 2 号工作直接相关的是 PyBaMM、liionpack 与 BEEP；BattGP 转 3 号，FastAPI 模板、ThingsBoard、Frappe 转 4 号评估。

## 核验表

「最近提交」指默认分支 HEAD 的提交日期，不等于仓库的最近推送。

| 仓库 | 分类 | 代码许可证（核验） | 已归档 | 最近提交 | 星标 | 采用状态 |
| --- | --- | --- | --- | --- | --- | --- |
| [pybamm-team/PyBaMM](https://github.com/pybamm-team/PyBaMM) | 仿真与物理模型 | BSD-3-Clause | 否 | 2026-12-04 | 1752 | 已验证可运行 |
| [pybamm-team/liionpack](https://github.com/pybamm-team/liionpack) | 仿真与物理模型 | MIT（清单写 BSD-3-Clause，已更正） | 否 | 2025-07-28 | 121 | 阅读参考 |
| [TRI-AMDD/beep](https://github.com/TRI-AMDD/beep) | 数据与样例特征 | Apache-2.0 | 否 | 2026-02-08 | 164 | 流程借鉴 |
| [pauljgasper/awesome-battery-data](https://github.com/pauljgasper/awesome-battery-data) | 数据与样例特征 | 无许可证文件 | 否 | 2026-11-02 | 90 | 阅读参考 |
| [XiuzeZhou/NASA](https://github.com/XiuzeZhou/NASA) | 数据与样例特征 | 无许可证文件 | 否 | 2024-05-12 | 204 | 阅读参考 |
| [microsoft/BatteryML](https://github.com/microsoft/BatteryML) | 数据与样例特征 | MIT | **是** | 2024-12-18 | 790 | 阅读参考 |
| [foxBMS/foxbms-2](https://github.com/foxBMS/foxbms-2) | BMS遥测与监控 | 代码 BSD-3-Clause；硬件与文档 CC-BY-4.0 | 否 | 2026-10-06 | 521 | 阅读参考 |
| [stuartpittaway/diyBMSv4](https://github.com/stuartpittaway/diyBMSv4) | BMS遥测与监控 | CC BY-NC-SA 2.0 UK（非商业、相同方式共享） | 否 | 2026-10-25 | 1146 | 不采用 |
| [stuartpittaway/diyBMS](https://github.com/stuartpittaway/diyBMS) | BMS遥测与监控 | GPL-3.0 | 否 | 2019-07-16 | 678 | 不采用 |
| [Green-bms/SmartBMS](https://github.com/Green-bms/SmartBMS) | BMS遥测与监控 | CC BY-SA 4.0（相同方式共享） | 否 | 2023-12-08 | 756 | 阅读参考 |
| [Louisvdw/dbus-serialbattery](https://github.com/Louisvdw/dbus-serialbattery) | BMS遥测与监控 | MIT | 否 | 2026-06-25 | 592 | 阅读参考 |
| [patman15/BMS_BLE-HA](https://github.com/patman15/BMS_BLE-HA) | BMS遥测与监控 | Apache-2.0 | 否 | 2026-11-30 | 382 | 阅读参考 |
| [JoachimSchaeffer/BattGP](https://github.com/JoachimSchaeffer/BattGP) | 预测与健康状态 | BSD-3-Clause | 否 | 2025-01-07 | 53 | 阅读参考（转 3 号） |
| [Ranjith0203/Battery-Internal-States-Estimation](https://github.com/Ranjith0203/Battery-Internal-States-Estimation) | 预测与健康状态 | 无许可证文件 | 否 | 2025-11-30 | 65 | 阅读参考 |
| [sautee/battery-state-of-charge-estimation](https://github.com/sautee/battery-state-of-charge-estimation) | 预测与健康状态 | 无许可证文件 | 否 | 2023-04-10 | 88 | 阅读参考 |
| [dsr-18/long-live-the-battery](https://github.com/dsr-18/long-live-the-battery) | 预测与健康状态 | 无许可证文件 | 否 | 2019-07-02 | 97 | 阅读参考 |
| [DariusRoman/Machine-learning-pipeline-for-battery-state-of-health-estimation](https://github.com/DariusRoman/Machine-learning-pipeline-for-battery-state-of-health-estimation) | 预测与健康状态 | MIT | 否 | 2021-11-19 | 78 | 阅读参考 |
| [gaurangsahane2050/ev-battery-thermal-ai](https://github.com/gaurangsahane2050/ev-battery-thermal-ai) | 热失控与安全预警 | 无许可证文件 | 否 | 2026-10-20 | 1 | 阅读参考 |
| [AMEER0801/ev-battery-thermal-digital-twin](https://github.com/AMEER0801/ev-battery-thermal-digital-twin) | 热失控与安全预警 | 无许可证文件 | 否 | 2026-02-19 | 1 | 阅读参考 |
| [Saurav08s/EV-Battery-Thermal-Runaway-Early-Warning-System](https://github.com/Saurav08s/EV-Battery-Thermal-Runaway-Early-Warning-System) | 热失控与安全预警 | 无许可证文件 | 否 | 2026-02-08 | 2 | 阅读参考 |
| [murali0127/thermal-runaway-detection-unet](https://github.com/murali0127/thermal-runaway-detection-unet) | 热失控与安全预警 | 无许可证文件 | 否 | 2026-09-14 | 1 | 阅读参考 |
| [suseesuresh2007/predict_BMS](https://github.com/suseesuresh2007/predict_BMS) | 热失控与安全预警 | 无许可证文件 | 否 | 2026-10-05 | 1 | 阅读参考 |
| [thingsboard/thingsboard](https://github.com/thingsboard/thingsboard) | 方案 10.1 补充 | v4.3.1 为 Apache-2.0；4.4.0 起为 BUSL-1.1 | 否 | 2026-12-04 | 22752 | 阅读参考（转 4 号） |
| [fastapi/full-stack-fastapi-template](https://github.com/fastapi/full-stack-fastapi-template) | 方案 10.1 补充 | MIT | 否 | 2026-12-04 | 46416 | 流程借鉴（转 4 号） |
| [frappe/frappe](https://github.com/frappe/frappe) | 方案 10.1 补充 | MIT | 否 | 2026-12-04 | 11206 | 阅读参考（转 4 号） |

## 版本固定

表中为各仓库在登记当天的 HEAD。采用某个文件时，把提交号写进代码注释或实验清单，链接使用固定到提交的永久链接。

| 仓库 | 分支 | 提交 |
| --- | --- | --- |
| pybamm-team/PyBaMM | main | [`702f05d10476`](https://github.com/pybamm-team/PyBaMM/commit/702f05d10476b0f00a626bc6e60046539dc7ed42) |
| pybamm-team/liionpack | develop | [`02365eb2f2ae`](https://github.com/pybamm-team/liionpack/commit/02365eb2f2ae4ad413e80fcd0ee8079897159a37) |
| TRI-AMDD/beep | main | [`f2b984e4bbf5`](https://github.com/TRI-AMDD/beep/commit/f2b984e4bbf54554d9514c1defc81d09ac2a3dee) |
| pauljgasper/awesome-battery-data | main | [`e1f4f1d95f34`](https://github.com/pauljgasper/awesome-battery-data/commit/e1f4f1d95f34ea87965a64172446ba6ca2a99b9a) |
| XiuzeZhou/NASA | main | [`1dc5a6f31c09`](https://github.com/XiuzeZhou/NASA/commit/1dc5a6f31c092b2682126d76cebb94a2baff2fdc) |
| microsoft/BatteryML | main | [`2861ae3b8c79`](https://github.com/microsoft/BatteryML/commit/2861ae3b8c79938c7fc8e6fe9986b799ca71c7dd) |
| foxBMS/foxbms-2 | master | [`73dbde670f7e`](https://github.com/foxBMS/foxbms-2/commit/73dbde670f7e9ec59afc33855bcf27576bd874de) |
| stuartpittaway/diyBMSv4 | master | [`7cfd12425bcd`](https://github.com/stuartpittaway/diyBMSv4/commit/7cfd12425bcd6d37e57d97b2f2049c3cde93a5d6) |
| stuartpittaway/diyBMS | master | [`fbb3a6768bcf`](https://github.com/stuartpittaway/diyBMS/commit/fbb3a6768bcf161922cc269b395a237fadc689d8) |
| Green-bms/SmartBMS | master | [`79c58b889876`](https://github.com/Green-bms/SmartBMS/commit/79c58b889876aebecd4a350e50a3ce604371f631) |
| Louisvdw/dbus-serialbattery | master | [`c226cc114df4`](https://github.com/Louisvdw/dbus-serialbattery/commit/c226cc114df402464d463390e8dda9b785397ffe) |
| patman15/BMS_BLE-HA | main | [`1141fdfe6072`](https://github.com/patman15/BMS_BLE-HA/commit/1141fdfe60723ac3c0d00727a0b4e9b3e8d66742) |
| JoachimSchaeffer/BattGP | main | [`6d5e1db3337f`](https://github.com/JoachimSchaeffer/BattGP/commit/6d5e1db3337f0de5f3a533acbc09eddccc178e9d) |
| Ranjith0203/Battery-Internal-States-Estimation | main | [`460854646655`](https://github.com/Ranjith0203/Battery-Internal-States-Estimation/commit/4608546466553ec558e152987649071ad8510553) |
| sautee/battery-state-of-charge-estimation | main | [`d35c37e90056`](https://github.com/sautee/battery-state-of-charge-estimation/commit/d35c37e900568a3ae7604b22008b0a5912df6eba) |
| dsr-18/long-live-the-battery | master | [`303153247025`](https://github.com/dsr-18/long-live-the-battery/commit/303153247025135ae9da58d653335134558dfccb) |
| DariusRoman/Machine-learning-pipeline-for-battery-state-of-health-estimation | main | [`f7e53b99ba33`](https://github.com/DariusRoman/Machine-learning-pipeline-for-battery-state-of-health-estimation/commit/f7e53b99ba3359691e38815bf898f3e55288a870) |
| gaurangsahane2050/ev-battery-thermal-ai | main | [`9e262db48a29`](https://github.com/gaurangsahane2050/ev-battery-thermal-ai/commit/9e262db48a29f506cb2aa4c1bcf4ac84a320c59d) |
| AMEER0801/ev-battery-thermal-digital-twin | main | [`b372c9b9182d`](https://github.com/AMEER0801/ev-battery-thermal-digital-twin/commit/b372c9b9182d32eb69bb225d6f434614aaab0817) |
| Saurav08s/EV-Battery-Thermal-Runaway-Early-Warning-System | main | [`33ff2b8e7e62`](https://github.com/Saurav08s/EV-Battery-Thermal-Runaway-Early-Warning-System/commit/33ff2b8e7e6237f49a44938588e1a97a928b8953) |
| murali0127/thermal-runaway-detection-unet | main | [`5dd505eb13a6`](https://github.com/murali0127/thermal-runaway-detection-unet/commit/5dd505eb13a6a16a8bdc1e8ca67ab922d5fb5915) |
| suseesuresh2007/predict_BMS | main | [`39a64ff4308c`](https://github.com/suseesuresh2007/predict_BMS/commit/39a64ff4308ca9a389e18d1c89a46c5c205924d6) |
| thingsboard/thingsboard | 标签 v4.3.1 | [`490482cdd140`](https://github.com/thingsboard/thingsboard/commit/490482cdd140267b265c765c182aa0ef200b11bc) |
| thingsboard/thingsboard | master | [`b5386a566cba`](https://github.com/thingsboard/thingsboard/commit/b5386a566cba85a76b19377333edfafaca4826e7) |
| fastapi/full-stack-fastapi-template | master | [`856b271bf0a6`](https://github.com/fastapi/full-stack-fastapi-template/commit/856b271bf0a694ad4f927353a6bde1f379ef072b) |
| frappe/frappe | develop | [`05ccd2fc0a98`](https://github.com/frappe/frappe/commit/05ccd2fc0a980bb05eabb4c6cade1d0637f2b533) |

## 采用范围

| 仓库 | 本项目的使用边界 |
| --- | --- |
| PyBaMM | 离线补充温度曲线。本机隔离环境已跑通最小样例；默认参数集不对应 48V 电动车包，使用前需输入适用参数并校核。不加入原型依赖。 |
| liionpack | 基于 PyBaMM 的电池包级仿真，可用于 13 串包级热仿真扩展，按需安装。 |
| BEEP | 借鉴「校验 → 结构化 → 特征提取」的流程和按设备格式分列的做法。本项目导入模块为独立实现，未复制代码。 |
| awesome-battery-data | 只作公开数据集与建模资源的索引；使用其中任何数据集前，逐条核对该数据集自身的许可与引用要求。 |
| XiuzeZhou/NASA | NASA PCoE 老化数据集的分析，属寿命预测基准，与短时热风险的标签口径不同。 |
| BatteryML | 已归档，留作退化与寿命基准的研究参考；短时风险另做标签和验证。 |
| foxbms-2 | 对照遥测字段与状态定义；引用硬件和文档时按 CC-BY-4.0 署名。 |
| diyBMSv4 | 许可含非商业与相同方式共享条款，不适用于企业试点，不采用。 |
| diyBMS | GPL-3.0 且 2019 年后无提交，不采用。 |
| SmartBMS | 仅阅读架构；相同方式共享条款下不复制代码。 |
| dbus-serialbattery | 多种 BMS 协议驱动的字段映射方式，可供后续真实协议接入参考。 |
| BMS_BLE-HA | JBD、JiKong、Daly 等协议的解析与设备实体建模，可参考字段命名。 |
| BattGP | 高斯过程在线健康监测与故障概率，最贴近短时预测模块，交 3 号评估是否作为逻辑回归之外的候选。 |
| Battery-Internal-States-Estimation | SOC、SOH 算法对比，属长时状态估计，不解决 120 秒风险标签。 |
| battery-state-of-charge-estimation | SOC 预测与 Web 应用，2023 年后无提交。 |
| long-live-the-battery | 循环寿命预测，2023 年后无提交；按设备切分的思路可读，代码不采用。 |
| Machine-learning-pipeline-for-battery-state-of-health-estimation | SOH 估计流水线，2021 年后无提交。 |
| ev-battery-thermal-ai | FastAPI 后端与温度异常检测同栈，可读接口组织方式；无许可证，代码与数据不得复制。 |
| ev-battery-thermal-digital-twin | 风险评分与漂移检测的脚本组织方式；无许可证，仅阅读。 |
| EV-Battery-Thermal-Runaway-Early-Warning-System | 仓库内附充电热失控数据集，但无许可证，数据不得引入；模型思路仅阅读。 |
| thermal-runaway-detection-unet | 热成像视觉路线，与遥测路线互补，本轮不使用。 |
| predict_BMS | TELEMETRY.md 的遥测契约写法可参考；无许可证，代码不采用。 |
| ThingsBoard | 遥测、时间序列与趋势看板的对照，只按标签 v4.3.1 阅读；交 4 号。 |
| FastAPI 全栈模板 | 资源归属过滤与 API 测试的写法，用于双入口鉴权；保留本项目四岗位与网点规则。交 4 号。 |
| Frappe Framework | 访客 Portal 与内部 Desk 的入口结构，仅借鉴导航设计，继续沿用 FastAPI。交 4 号。 |

## 已核对的文件

以下路径均在上面固定的提交号下确认存在，链接已固定到提交。

| 用途 | 文件 |
| --- | --- |
| 温度曲线补充的最小样例 | PyBaMM [examples/scripts/thermal_lithium_ion.py](https://github.com/pybamm-team/PyBaMM/blob/702f05d10476b0f00a626bc6e60046539dc7ed42/examples/scripts/thermal_lithium_ion.py)、[thermal-models.ipynb](https://github.com/pybamm-team/PyBaMM/blob/702f05d10476b0f00a626bc6e60046539dc7ed42/docs/source/examples/notebooks/models/thermal-models.ipynb) |
| 包级热仿真 | liionpack [examples/thermal_external.py](https://github.com/pybamm-team/liionpack/blob/02365eb2f2ae4ad413e80fcd0ee8079897159a37/examples/thermal_external.py) |
| 导入校验流程 | BEEP [beep/structure/validate.py](https://github.com/TRI-AMDD/beep/blob/f2b984e4bbf54554d9514c1defc81d09ac2a3dee/beep/structure/validate.py)、[beep/structure/base.py](https://github.com/TRI-AMDD/beep/blob/f2b984e4bbf54554d9514c1defc81d09ac2a3dee/beep/structure/base.py)、[beep/structure/neware.py](https://github.com/TRI-AMDD/beep/blob/f2b984e4bbf54554d9514c1defc81d09ac2a3dee/beep/structure/neware.py) |
| 遥测契约写法 | predict_BMS [TELEMETRY.md](https://github.com/suseesuresh2007/predict_BMS/blob/39a64ff4308ca9a389e18d1c89a46c5c205924d6/TELEMETRY.md)、[server/telemetry.ts](https://github.com/suseesuresh2007/predict_BMS/blob/39a64ff4308ca9a389e18d1c89a46c5c205924d6/server/telemetry.ts) |
| 故障概率评估（转 3 号） | BattGP [src/batt_models/fault_evaluation.py](https://github.com/JoachimSchaeffer/BattGP/blob/6d5e1db3337f0de5f3a533acbc09eddccc178e9d/src/batt_models/fault_evaluation.py)、[src/batt_models/fault_probabilities.py](https://github.com/JoachimSchaeffer/BattGP/blob/6d5e1db3337f0de5f3a533acbc09eddccc178e9d/src/batt_models/fault_probabilities.py) |
| 资源归属过滤（转 4 号） | FastAPI 全栈模板 [backend/app/api/routes/items.py](https://github.com/fastapi/full-stack-fastapi-template/blob/856b271bf0a694ad4f927353a6bde1f379ef072b/backend/app/api/routes/items.py) |
| 许可依据 | ThingsBoard [LICENSE @ v4.3.1](https://github.com/thingsboard/thingsboard/blob/v4.3.1/LICENSE) 与 [LICENSE @ master](https://github.com/thingsboard/thingsboard/blob/b5386a566cba85a76b19377333edfafaca4826e7/LICENSE)；foxbms-2 [LICENSE.md](https://github.com/foxBMS/foxbms-2/blob/73dbde670f7e9ec59afc33855bcf27576bd874de/LICENSE.md)；diyBMSv4 [LICENSE](https://github.com/stuartpittaway/diyBMSv4/blob/7cfd12425bcd6d37e57d97b2f2049c3cde93a5d6/LICENSE)；SmartBMS [License](https://github.com/Green-bms/SmartBMS/blob/79c58b889876aebecd4a350e50a3ce604371f631/License) |

## 最小可复现样例（PyBaMM）

只在本机隔离的虚拟环境里运行，用来证明「离线补充温度曲线」这条路可行，不加入原型依赖。在独立目录建一个虚拟环境后安装 pybamm，再运行：

~~~python
import pybamm

model = pybamm.lithium_ion.SPM({"thermal": "lumped"})
experiment = pybamm.Experiment(["Charge at 1C until 4.2 V", "Hold at 4.2 V until C/20"])
solution = pybamm.Simulation(model, experiment=experiment).solve(calc_esoh=False)
temp = solution["Volume-averaged cell temperature [K]"]
print(solution.t[-1] / 60, max(temp.entries) - 273.15)
~~~

2026-12-05 在本机的结果：PyBaMM 26.11.0.1，求解约 0.3 秒，充电时长 29.0 分钟，最高温度 25.1 ℃。

读法：默认参数集是一块 5 Ah 的小容量软包电芯，1C 充电只升温约 0.1 ℃，与样例里 48V 电动车包的工况没有对应关系。要用于 13 串电池包，需要换用适用参数集并经 liionpack 做包级求解，结果由专业人员校核后，才可作为离线补充的温度曲线。

## 后续登记规则

新增候选时沿用本表字段：仓库、分类、许可证（打开文件核对）、是否归档、默认分支 HEAD、最近提交、采用文件的永久链接、采用状态与使用边界。代码、数据、模型权重与配图分别核对许可。
