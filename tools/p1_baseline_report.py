"""Render the offline P1 results from the same metrics and scores used for export."""

from collections import defaultdict
from statistics import median


SPLIT_NAMES = {"train": "训练", "calibration": "校准", "test": "测试"}


def _number(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def _brier(value):
    return "—" if value is None else f"{value:.5g}"


def _interval(bounds):
    if bounds is None:
        return "—"
    return f"{bounds[0]:.1%} 至 {bounds[1]:.1%}"


def _table(headers, rows):
    def line(cells):
        return "| " + " | ".join(map(str, cells)) + " |"

    return "\n".join([line(headers), line(["---"] * len(headers)), *map(line, rows)])


def _lead_pairing(rows):
    groups = defaultdict(list)
    for row in rows:
        if row["label_120s"] == 1:
            groups[(row["replay_key"], row["battery_id"], row["event_seq"])].append(row)

    differences, missed_first = [], []
    for windows in groups.values():
        windows.sort(key=lambda row: row["end_seq_excl"])
        model_hit = next((row for row in windows if row["predicted"]), None)
        rule_hit = next((row for row in windows if row["rule_predicted"]), None)
        if model_hit is not None and rule_hit is not None:
            differences.append(rule_hit["end_seq_excl"] - model_hit["end_seq_excl"])
        if not windows[0]["predicted"]:
            missed_first.append((windows[0], model_hit))

    if differences:
        early = sum(delta > 0 for delta in differences)
        same = differences.count(0)
        late = len(differences) - early - same
        pairing = (f"两种方法共同命中 {len(differences)} 个事件。按同一事件配对，模型首次命中"
                   f"比规则早 {early} 次、同刻 {same} 次、晚 {late} 次。提前量差值（模型减规则）"
                   f"的中位数为 {median(differences):+g} 秒，范围为 "
                   f"{min(differences):+g} 至 {max(differences):+g} 秒。")
    else:
        pairing = "两种方法共同命中 0 个事件，无法计算配对提前量。"

    if missed_first:
        first, hit = min(missed_first, key=lambda pair: (
            pair[0]["root_seed"], pair[0]["battery_id"], pair[0]["end_seq_excl"]))
        end, event = first["end_seq_excl"], first["event_seq"]
        example = (f"模型漏掉了 {len(missed_first)}/{len(groups)} 个事件的首个可评正窗。"
                   f"例如种子 `{first['root_seed']}` 的 `{first['battery_id']}` 在第 {end} 秒"
                   f"距锚点还有 {event - end} 秒，模型概率为 {_number(first['probability'], 6)}，"
                   f"未达阈值。")
        if hit is None:
            example += "该事件此后的可评正窗也未触发模型。"
        else:
            example += f"模型在第 {hit['end_seq_excl']} 秒首次命中，距锚点 {event - hit['end_seq_excl']} 秒。"
    elif groups:
        example = f"模型命中了全部 {len(groups)} 个事件的首个可评正窗。"
    else:
        example = "本组没有包含可评正窗的事件。"
    return pairing + "\n\n" + example


def render_report(metrics, model, manifest, prediction_rows) -> str:
    """Build the Chinese Markdown report without reading files or fitting a model."""
    splits = metrics["splits"]
    window, rule = splits["test"]["window"], splits["test"]["rule_window"]
    event, rule_event = splits["test"]["event"], splits["test"]["rule_event"]
    group_rows = []
    for split, name in SPLIT_NAMES.items():
        seeds = [row for row in manifest if row["split"] == split]
        evaluable = splits[split]["window"]
        group_rows.append([name, "、".join(str(row["root_seed"]) for row in seeds), *(
            sum(row[column] for row in seeds)
            for column in ("total", "positive", "negative", "prior_event", "incomplete_followup")),
            f"{evaluable['positives']}/{evaluable['negatives']}"])

    train_rate = splits["train"]["window"]["no_skill_positive_rate"]
    test_rate = window["no_skill_positive_rate"]
    constant_brier = rule_brier = None
    if window["n"]:
        rule_brier = (rule["fp"] + rule["fn"]) / rule["n"]
        if train_rate is not None:
            constant_brier = test_rate * (1 - train_rate) ** 2 + (1 - test_rate) * train_rate ** 2
    score_rows = []
    for name, values, brier in (("逻辑回归＋Platt", window, window["brier"]),
                                 ("当前规则 v1", rule, rule_brier)):
        score_rows.append([name, *(_number(values[key]) for key in (
            "precision", "recall", "f1", "average_precision", "roc_auc")), _brier(brier)])
    score_rows.append(["常数概率", "—", "—", "—", _number(test_rate) if window["positives"] else "—",
                       "0.500" if window["positives"] and window["negatives"] else "—", _brier(constant_brier)])

    delta_text = ""
    if window["f1"] is not None and rule["f1"] is not None:
        delta_text = f"模型与规则的窗口 F1 相差 {window['f1'] - rule['f1']:+.3f}（模型减规则）。"
    event_rows = []
    for name, item in (("逻辑回归", event), ("规则 v1", rule_event)):
        event_rows.append([name, f"{item['hit_events']}/{item['eligible_events']}", item["missed_events"],
                           _number(item["lead_median_s"], 1), _number(item["lead_p10_s"], 1),
                           item["false_positive_windows"], f"{item['false_positive_sessions']}/{item['evaluable_sessions']}"])

    seed_rows = []
    for seed, values in sorted(metrics["test_by_seed"].items(), key=lambda item: int(item[0])):
        w, e, rw, re = (values[key] for key in ("window", "event", "rule_window", "rule_event"))
        seed_rows.append([seed, f"{w['positives']}/{w['negatives']}", _number(w["f1"]), _number(rw["f1"]),
                          f"{e['hit_events']}/{e['eligible_events']}", f"{re['hit_events']}/{re['eligible_events']}"])

    scope = metrics["test_scope"]
    withheld = scope["withheld_by_label"]
    sections = [
        "# P1 离线基线：未来 120 秒首次严重事件预测",
        f"独立保留的测试回放共有 {window['n']} 个可评窗口，覆盖 {event['eligible_events']} 个可评严重事件。"
        f"模型命中 {event['hit_events']} 个，规则 v1 命中 {rule_event['hit_events']} 个。{delta_text}",
        "## 样本怎样分组",
        "每个时点 t 只使用同一回放、同一电池最近三个已完成的 30 秒充电窗口。下表列出原始标签分布，末列给出筛选后用于训练、校准或测试的正负样本数。"
        "严重事件时刻在 t 及以前的窗口标为事件已发生；其余窗口随访不足 120 秒时标为随访不足。"
        "剩余窗口中，独立模拟严重事件时刻落在 (t, t+120] 时为正例。",
        _table(["分组", "根种子", "全部窗口", "正例", "负例", "事件已发生", "随访不足", "可评正例/负例"], group_rows),
        "一个根种子的整段回放只进一组。默认根种子 20261204 进入训练，其余根种子按 "
        "`sha256('p1-logit-v1:' + str(seed))` 的十六进制摘要升序排列，前六个进训练、随后两个进校准、末三个进测试。",
        "## 首次严重事件的评分范围",
        "模型 p1-logit-v2 保留原分组、14 项特征及逻辑回归算法，在新的适用范围内重新训练并校准。"
        "同一回放中的同一电池，一旦在评分时点或此前触发过规则红警，就停止估计首次严重事件概率。"
        "规则红警是在线可观察的保守代理，可能早于离线严重事件锚点。工单结案、断流或恢复都不会重新开启该回放的首次事件预测。",
        "离线表按时间顺序，从三个完整充电窗口重建 v1 双指标连续越限的首个红警；线上使用当时已提交的红警通知。"
        "训练、校准和有标签的测试指标仅使用首个红警前的可评窗口；随访不足的窗口仍可产生在线评分。"
        "部署端不能观察离线锚点，若规则漏报，其适用范围与真实事件时刻仍可能不同。",
        f"本批测试共 {scope['total_windows']} 个窗口，因已观测到红警停止评分 {scope['outside_model_scope']} 个。"
        f"其中 {withheld['prior_event']} 个已发生窗口及 {withheld['positive']} 个锚点前正窗被排除；"
        f"保留 {window['positives']} 个正窗、{window['negatives']} 个负窗计算指标。"
        "停止评分的窗口在测试集预测 CSV 中保留时间、标签、首次红警观测时刻和规则信号，模型概率与判定留空。",
        "## 怎样评分和选择阈值",
        "模型使用 14 项特征：三个窗口各自的温度、温升斜率、电芯压差，这三项的末窗减首窗差值，"
        "以及末窗的荷电状态和电流。标识、时间、规则判定和未来标签均从模型输入中排除。"
        "标准化和 L2 逻辑回归只在训练组拟合，校准组用原始决策分数拟合 Platt 概率。"
        f"预先约定在校准组取 F1 最大的阈值，平局优先召回率，再取较高阈值。模型在概率 ≥ `{model['threshold']}` "
        f"时标记供分析岗复核，选定时的校准 F1 为 {_number(splits['calibration']['window']['f1'])}。测试沿用该阈值。",
        "规则 v1 在同一时点按当前窗判级，温升斜率严格大于 1.230 °C/min 或电芯压差严格大于 20.000 mV，"
        "同一指标连续两窗越线即黄警，两项均连续三窗越线即红警。两种颜色均计为一次该窗预警。",
        "## 保留测试回放的结果",
        _table(["方法", "精确率", "召回率", "F1", "平均精确率 AP", "ROC AUC", "Brier ↓"], score_rows),
        f"模型 TP/FP/TN/FN 为 {window['tp']}/{window['fp']}/{window['tn']}/{window['fn']}，"
        f"规则为 {rule['tp']}/{rule['fp']}/{rule['tn']}/{rule['fn']}。AP 的无技巧基准为测试阳性率 "
        f"{_number(test_rate)}。常数预测始终输出训练阳性率 {_number(train_rate)}。规则用 0/1 分数计算 AP、ROC AUC 与 Brier。"
        f"模型校准前后的 Brier 分别为 {_brier(window['raw_brier'])}、{_brier(window['brier'])}，越低越好。",
        _table(["方法", "命中/可评事件", "漏事件", "中位提前秒数", "P10 提前秒数", "误报窗口", "有误报/可评电池回放"], event_rows),
        "每个事件至少有一个可评正窗。提前量从首个命中的正窗算到严重锚点，仅统计命中事件。"
        f"按事件计算的召回率名义 95% Wilson 区间，模型为 {_interval(event['event_recall_wilson95'])}，"
        f"规则为 {_interval(rule_event['event_recall_wilson95'])}。三个测试根种子共用仿真模板，"
        "同一回放的事件可能相关，该区间只描述本批事件。",
        "误报按负窗计数，同一回放中同一电池有多次误报时，最后一列只计一次。"
        f"测试累计可评暴露量为 {_number(event['evaluable_scoring_hours'])} 电池小时（每个可评时点计 30 秒）。"
        f"将同一电池回放连续的误报窗合并后，模型有 {event['false_alert_episodes']} 次误报，"
        f"规则有 {rule_event['false_alert_episodes']} 次，折合每千可评电池小时分别为 "
        f"{_number(event['false_alert_episodes_per_1000_evaluable_hours'], 2)} 次、"
        f"{_number(rule_event['false_alert_episodes_per_1000_evaluable_hours'], 2)} 次。",
        _lead_pairing([r for r in prediction_rows if r["prediction_status"] == "available"]),
        _table(["测试根种子", "正窗/负窗", "模型 F1", "规则 F1", "模型命中/事件", "规则命中/事件"], seed_rows),
        "## 适用范围与复现",
        "这些种子沿用同一仿真器、同一批电池标识和故障注入机制，邻近窗口还共享原始遥测。"
        "分组可以检验同一机制下的新回放表现，真实车辆、新故障机制与长期误报负担仍需独立数据验证。"
        "同一校准组同时用于概率校准和决策阈值选择，校准组的 F1 仅供选阈。此结果用于课程离线对照。",
        "在仓库根目录使用含 `numpy`、`scipy`、`scikit-learn` 的 Python 环境运行：",
        "```sh\npython tools/run_p1_baseline.py\n```",
    ]
    return "\n\n".join(sections) + "\n"
