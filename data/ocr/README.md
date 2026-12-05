# OCR 公开实拍参照

本目录收录 13 张公开实拍图，用于核对文字是否来自图中、测试小字和弱对比度，以及定位字段错读。各文件清单记录作者、来源页、复用许可、图像处理方式与所交付文件的 SHA-256。复用时按对应条目保留署名及许可证。

| 目录 | 实际内容 | 可核对的问题 |
|---|---|---|
| [public](public/manifest.json) | 11 张，6 个实物组；含共享单车仪表、电动自行车电池或充电器外观、邻近品类电池等 | 屏上百分数的含义、无标称值的外观图、待机或空白屏幕 |
| [field-examples](field-examples/manifest.json) | 2 张其他用途充电器铭牌，共 14 个配框字段 | 暗底小字、输入与输出、不同电池规格下的电压和电流 |

标注的像素框以该目录中所交付图像的左上角为起点。`object_group` 表示同一实物或拍摄组，同一对象的多角度照与模糊派生图保留在同组。清单中的 `development` 表示这些图已用于查错。清晰合成图、公开实拍图和后续新增的独立实物留出集分别统计。

模糊对照从 3 张合成样图、1 张共享单车实拍仪表和 2 张实拍充电器铭牌出发，保留同尺寸原图并施加固定参数的高斯模糊和水平拖影。每一档都核对预标字段的键、数值、单位及位置。可直接在电脑仿真页面选取“可选样图”目录中的文件。[完整测量](../../outputs/验收/图片解析/模糊对照/模糊对照.json) · [可选样图与归因](../../outputs/验收/图片解析/模糊对照/可选样图/来源与许可.json)

原图与轻度模糊的 YouBike 仪表都读到 95%，系统保留“仪表百分比（待确认）”。中度模糊时该百分数留空。其他用途充电器的铭牌只用于评估识字。[仪表来源](https://commons.wikimedia.org/wiki/File:YouBike_2.0E_display.jpg) · [Canon 铭牌来源](https://commons.wikimedia.org/wiki/File:Canon_Battery_Charger_CB-2LH.jpg) · [Seven Life 铭牌来源](https://commons.wikimedia.org/wiki/File:1.5V_Lithium_Battery_Charger_and_Cable_Back_Picture.png)
