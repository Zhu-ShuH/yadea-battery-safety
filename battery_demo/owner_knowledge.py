"""Verified owner-facing battery safety knowledge, nameplate checks, and range quick-estimates."""

from __future__ import annotations

import re

from . import riding

EMERGENCY_STEPS = (
    {"step": "1", "title": "立即远离并停止使用", "detail": "立刻停止充电或骑行，远离车辆，切勿用手触碰、移动或自行拆解电池。"},
    {"step": "2", "title": "保障现场与人员安全", "detail": "疏散周边人员和易燃物品；如出现明火、浓烟或剧烈异响，请立即拨打 119 当地应急救援。"},
    {"step": "3", "title": "切勿靠近补拍", "detail": "安全优先，无需靠近车辆拍照或收集数据，脱离危险后再联系授权网点处理。"},
)
# Water ingress and impact raise the urgency of a feedback draft without claiming a现场 hazard.
WATER_IMPACT = re.compile(r"进水|涉水|泡水|摔")

# Verified owner-facing safety and maintenance knowledge base (offline-ready, attributable).
KNOWLEDGE_ENTRIES = (
    {
        "id": "charging_after_ride",
        "title": "骑行后或高温环境下充电建议",
        "pattern": re.compile(r"(?:刚骑完|骑完|骑行后|停好车|暴晒|太阳晒|夏天|高温).{0,10}(?:能|可以|马上|立刻|直接|怎么)?充|发烫.{0,8}充"),
        "answer": (
            "刚结束骑行或暴晒后电池温度偏高，建议先将车辆停放在阴凉通风处静置 20–30 分钟，待电池自然降温后再充电。"
            "高温下立即充电容易加速电芯老化并增加热失控风险；如摸上去异常烫手或有异味，请勿充电并联系网点。"
        ),
        "source": "雅迪演示安全养护指南 · 参考 GB 43854—2024",
        "allowed_text": "20–30 分钟",
        "followups": ["平时怎么充电最省电池？", "现在电池温度正常吗？", "遇到充电异常怎么报修？"],
    },
    {
        "id": "charging_lights",
        "title": "充电器指示灯异常与充不进电排查",
        "pattern": re.compile(
            r"红灯|绿灯|闪灯|闪烁|不转绿|充不进|充不满|充不上|充电器.{0,8}(?:灯|发烫|热|响|异响|坏)|一晚上.{0,8}(?:红灯|没满)"
        ),
        "answer": (
            "常见充电器持续亮红灯不转绿、一直绿灯充不进电或灯异常闪烁，可能与充电器本身故障、插口接触不良、电池保护板触发或电芯老化有关。"
            "请先断电并检查插头是否松动或发黑；若仍异常或充电器明显过热，请立即停止使用该充电器，切勿自行拆修，建议拍下充电器铭牌和现象提交授权网点核查。"
        ),
        "source": "雅迪演示安全养护指南 · 工信部健康评估指引",
        "allowed_text": "",
        "followups": ["帮我看看充电器铭牌", "怎么提交售后反馈？", "附近哪家服务站能检测？"],
    },
    {
        "id": "water_drop",
        "title": "电池淋雨、涉水或跌落磕碰处理",
        "pattern": re.compile(r"进水|淋雨|涉水|泡水|掉地上|摔了|跌落|磕碰|撞了|外壳破|裂了|下雨.{0,8}(?:充|骑|电池)"),
        "answer": (
            "电池若经历涉水、严重淋雨或剧烈跌落磕碰，内部可能出现进水短路或结构损伤。"
            "请务必立刻停用且切勿通电充电，也不要自行拆开擦拭或用电吹风烘烤；请置于室外通风干燥处观察，并拍照提交授权网点由专业人员检测确认后再决定是否继续使用。"
        ),
        "source": "GB 43854—2024 电动自行车用锂离子蓄电池安全技术规范（使用安全提示）",
        "allowed_text": "",
        "followups": ["我想上传现场外观照片", "怎么填写售后反馈？", "附近有哪些授权网点？"],
    },
    {
        "id": "winter_range",
        "title": "冬季低温续航缩水与充电注意事项",
        "pattern": re.compile(r"冬天|冬季|天冷|低温|零下|结冰|寒冬|冷天.{0,10}(?:掉电|续航|充|电池)|掉电.{0,4}(?:快|厉害)"),
        "answer": (
            "冬季低温会降低锂电池内部电化学活性，表显续航通常会比常温减少约 15%–30%，气温回升后大多可恢复，这属于正常物理特性。"
            "低温下尽量避免在 0 °C 以下环境强行大电流充电，可在室外合规集中充电点温度相对温和时段充电，并提前预留返程电量余量。"
        ),
        "source": "雅迪演示安全养护指南 · 锂电池低温使用常识",
        "allowed_text": "15%–30% 0 °C",
        "followups": ["按现在电量估算能跑多远？", "我的电池健康度怎么样？", "平时怎么养护能延长寿命？"],
    },
    {
        "id": "long_storage",
        "title": "长期停放电池存放建议",
        "pattern": re.compile(r"长期不骑|很久不骑|出差|过年|放家里|存放|闲置|放几个月|不骑.{0,8}(?:放|充|保养)"),
        "answer": (
            "车辆若计划闲置 2 周以上，建议将电池电量保持在 50%–60% 左右（既不要满电久放，也不要亏电存放），关闭整车电源后置于阴凉干燥处。"
            "长期存放期间建议每隔 30–60 天检查一次电量并适量补电，防止深度过放损伤电芯。"
        ),
        "source": "雅迪演示安全养护指南",
        "allowed_text": "50%–60% 30–60 天 2 周",
        "followups": ["平时怎么充电最省电池？", "我的电池还能用多久？", "现在电池状态正常吗？"],
    },
    {
        "id": "charging_safety",
        "title": "日常安全充电与过充防护",
        "pattern": re.compile(
            r"怎么充|如何充|安全充电|飞线|楼道|入户|推回家|室内充|过充|充一[整晚夜]|充多久|充几个小时|能不能整夜|浮充|充满.{0,6}(?:拔|继续)"
        ),
        "answer": (
            "请务必使用原装或经确认规格匹配的充电器，在室外合规集中充电点通风干燥处充电，严禁将电池带入室内、楼道充电或私拉飞线。"
            "日常充电通常在 6–8 小时内可充满，转绿灯充满后建议及时拔掉电源，避免整夜长时间无人看管过充。"
        ),
        "source": "GB 43854—2024 · 市场监管总局电动自行车安全使用提示",
        "allowed_text": "6–8 小时",
        "followups": ["帮我核对电池和充电器铭牌", "刚骑完能马上充电吗？", "平时怎么养护能延长寿命？"],
    },
    {
        "id": "daily_care",
        "title": "延长电池寿命与日常养护",
        "pattern": re.compile(r"养护|保养|延长寿命|省电池|浅充浅放|什么时候充|剩多少.{0,6}充|保护电池|电池怎么用"),
        "answer": (
            "日常建议遵循“浅充浅放”，电量用到 20%–30% 左右即可及时补电，尽量避免每次都骑到完全亏电再充，也避免长期满电暴晒或过充。"
            "同时坚持使用原装充电器、避免超载急加速和极端温度充电，可有效减缓容量衰减。"
        ),
        "source": "雅迪演示安全养护指南 · 工信部健康评估工作指引",
        "allowed_text": "20%–30% 20%–80%",
        "followups": ["我的电池健康度怎么样？", "预计还能用多久？", "冬天怎么充电和保养？"],
    },
)

# Demo dashboard fault code lookup table (explicitly labelled as demonstration reference).
FAULT_CODES = {
    "E01": ("通信异常（演示参考）", "仪表与控制器或 BMS 通信中断，可能导致电量/状态显示异常。建议停稳后重启电源观察，若反复出现请送授权网点排查线束与接口。"),
    "E02": ("转把或调速信号异常（演示参考）", "加速转把信号异常可能导致无法骑行或断续。请勿强行骑行，联系网点检修。"),
    "E03": ("电池过温或温度传感器异常（演示参考）", "系统检测到电池温度偏高或探头读数异常。请立即停止充电和骑行、置于通风处静置观察，切勿强行充电并尽快申请网点核查。"),
    "E04": ("电池欠压保护（演示参考）", "电池电压低于保护下限，请先确认是否电量耗尽；若刚充满仍报欠压，可能存在单体压差过大或电芯衰减，需网点检测。"),
    "E05": ("电池过压或充电异常（演示参考）", "检测到输入或电池电压偏高。请立即拔掉充电器，核对是否误用了非原装高电压充电器，并联系网点复检。"),
    "E06": ("控制器/电机过流保护（演示参考）", "可能由重负载上坡、堵转或电路异常引发。请停车静置，如再次骑行仍报错请送网点检测。"),
    "F1": ("充电温度异常（演示参考）", "充电环境或电池温度超出允许范围。请立即停止充电并静置通风，待恢复正常温度后复查或联系网点。"),
    "F2": ("单体压差/电芯一致性异常（演示参考）", "电芯间电压差异偏大，建议暂停充电并由授权网点用专业设备做健康评估。"),
    "F3": ("BMS 保护锁定（演示参考）", "电池管理系统已触发保护动作。请勿自行拆解或短接，直接申请授权网点检修。"),
}

FAULT_CODE_RE = re.compile(r"\b([EF]0?[1-9])\b", re.I)

# Nominal battery voltage -> typical full-charge output voltage bands (Li-ion / LiFePO4).
NOMINAL_CHARGER_BANDS = {
    36: (40.5, 44.5, "42.0 V 左右"),
    48: (52.5, 59.5, "54.6 V（三元）或 58.4 V（铁锂）"),
    60: (65.5, 74.0, "67.2 V–73.0 V"),
    72: (82.0, 89.0, "84.0 V–87.6 V"),
}

RANGE_DISTANCE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:公里|千米|km)", re.I)
ROUND_TRIP_RE = re.compile(r"来回|往返|双程|去再回|一去一回")
COMPAT_QUERY_RE = re.compile(r"配不配|匹不匹配|匹配吗|能不能用|能用吗|通用吗|混用|一起用|配套|合适吗|充这[块个]?电池")


def match_knowledge(question: str) -> dict | None:
    """Return a verified owner knowledge entry when the question matches a known topic."""
    code_match = FAULT_CODE_RE.search(question)
    if code_match and re.search(r"故障|报错|代码|显示|亮|什么意思|啥意思|怎么回事|怎么办|查", question):
        raw_code = code_match.group(1).upper()
        if len(raw_code) == 2 and raw_code.startswith("E"):
            normalized = f"E0{raw_code[1]}"
        else:
            normalized = raw_code
        if normalized in FAULT_CODES:
            title, desc = FAULT_CODES[normalized]
            return {
                "id": f"fault_code_{normalized.lower()}",
                "title": f"仪表故障码 {normalized} · {title}",
                "answer": f"演示故障码参考：{normalized} 通常对应「{title}」。{desc}",
                "source": "演示仪表故障码速查表（实际以本车说明书及网点检测为准）",
                "allowed_text": "",
                "followups": ["我要上传仪表照片给网点看", "怎么申请网点核查？", "附近哪家网点空闲？"],
            }
        return {
            "id": "fault_code_unknown",
            "title": f"故障码 {raw_code} 暂未收录",
            "answer": (
                f"当前演示资料库未收录故障码 {raw_code} 的确切定义，无法确认其具体含义。"
                "建议停稳车辆后拍下清晰仪表照片，通过售后反馈发给授权网点核实，切勿忽略报警继续高负载骑行。"
            ),
            "source": "演示仪表故障码速查表",
            "allowed_text": "",
            "followups": ["上传仪表照片给网点", "怎么填写售后反馈？"],
        }
    if re.search(r"故障码|报错代码|错误码|亮.{0,4}故障灯|仪表.{0,6}(?:感叹号|报错|红灯)", question):
        return {
            "id": "fault_code_general",
            "title": "仪表故障码与告警灯处理建议",
            "answer": (
                "你可以直接告诉我仪表显示的故障码（如 E03、F2），或者拍一张清晰的仪表屏照片发给我。"
                "如同时伴随发热、异味或充不进电，请先停用车辆并联系授权网点检测。"
            ),
            "source": "雅迪演示安全养护指南",
            "allowed_text": "",
            "followups": ["E03 是什么意思？", "我想拍照传仪表图", "怎么填写售后反馈？"],
        }
    for entry in KNOWLEDGE_ENTRIES:
        if entry["pattern"].search(question):
            return entry
    return None


def _parse_single_voltage(text: str) -> float | None:
    match = re.search(r"(?<![\d.])(\d{2,3}(?:\.\d+)?)\s*V(?![A-Za-z])", str(text), re.I)
    if not match:
        return None
    if re.search(r"\d+\s*[-~/至]\s*\d+", str(text)):
        return None
    return float(match.group(1))


def _nearest_nominal(voltage: float) -> int | None:
    for nominal in (36, 48, 60, 72):
        if abs(voltage - nominal) <= 3.0:
            return nominal
    return None


def _extract_photo_params(photos: list[dict]) -> dict:
    """Collect normalized battery and charger electrical values across current photo(s)."""
    params: dict[str, object] = {}
    for item in photos:
        for field in item.get("图片字段") or []:
            if field.startswith("额定电压 "):
                v = _parse_single_voltage(field)
                if v is not None:
                    params["battery_voltage"] = v
                    params["battery_voltage_text"] = field.split(" ", 1)[1]
            elif field.startswith("额定容量 "):
                params["battery_capacity_text"] = field.split(" ", 1)[1]
            elif field.startswith("输出电压"):
                v = _parse_single_voltage(field)
                if v is not None:
                    params["charger_output_voltage"] = v
                    params["charger_output_voltage_text"] = field.split(" ", 1)[1]
            elif field.startswith("输出电流"):
                params["charger_output_current_text"] = field.split(" ", 1)[1]
            elif field.startswith("型号 "):
                params.setdefault("models", []).append(field.split(" ", 1)[1])
        for reading in item.get("千问读数") or []:
            label = reading.get("label", "")
            val = f"{reading.get('value', '')}{reading.get('unit', '')}".strip()
            if label == "输出电压" and "charger_output_voltage" not in params:
                v = _parse_single_voltage(val)
                if v is not None:
                    params["charger_output_voltage"] = v
                    params["charger_output_voltage_text"] = val
            elif label == "输出电流" and "charger_output_current_text" not in params:
                params["charger_output_current_text"] = val
            elif label == "电压" and "battery_voltage" not in params:
                v = _parse_single_voltage(val)
                if v is not None:
                    params["battery_voltage"] = v
                    params["battery_voltage_text"] = val
            elif label == "额定容量" and "battery_capacity_text" not in params:
                params["battery_capacity_text"] = val
    return params


def compare_nameplates(pack: dict, photos: list[dict], question: str) -> dict | None:
    """Compare battery vs charger nameplate voltage parameters without claiming formal certification."""
    if not photos:
        return None
    params = _extract_photo_params(photos)
    # Fall back to vehicle model hint (e.g. "YD-48V-20Ah" or rated voltage if printed in model) when no battery photo.
    batt_v = params.get("battery_voltage")
    batt_source = "本次图片"
    if batt_v is None:
        model_str = str(pack.get("model") or "")
        model_v = _parse_single_voltage(model_str)
        if model_v is not None:
            batt_v = model_v
            batt_source = f"登记型号（{model_str}）"
    charger_v = params.get("charger_output_voltage")
    asks_compat = bool(COMPAT_QUERY_RE.search(question))
    if not asks_compat and not (batt_v is not None and charger_v is not None and len(photos) >= 2):
        return None
    if charger_v is None and batt_v is None:
        return None
    if charger_v is None or batt_v is None:
        if not asks_compat:
            return None
        missing = "充电器铭牌（输出电压/电流）" if charger_v is None else "电池铭牌（额定电压）"
        return {
            "answer": (
                f"当前图片中还缺少{missing}，暂时无法对照两者电压参数。"
                "你可以把电池铭牌和充电器铭牌都发给我（支持关联多张图），我帮你并列核对。"
            ),
            "card": None,
            "followups": ["怎么看铭牌上的 V 和 Ah？", "使用非原装充电器有什么风险？"],
        }
    nominal = _nearest_nominal(float(batt_v))
    rows = [
        {"label": f"电池额定电压（{batt_source}）", "value": f"{batt_v:g} V"},
        {"label": "充电器输出电压（待核对）", "value": f"{charger_v:g} V"},
    ]
    if params.get("battery_capacity_text"):
        rows.append({"label": "电池额定容量", "value": str(params["battery_capacity_text"])})
    if params.get("charger_output_current_text"):
        rows.append({"label": "充电器输出电流", "value": str(params["charger_output_current_text"])})
    if nominal and nominal in NOMINAL_CHARGER_BANDS:
        low, high, typical = NOMINAL_CHARGER_BANDS[nominal]
        if low <= float(charger_v) <= high:
            status = "nominal_aligned"
            headline = "标称电压等级接近，仍须核对原装规格与化学体系"
            answer = (
                f"对照可见：电池标称 {batt_v:g} V，充电器输出 {charger_v:g} V（常见 {nominal} V 电池对应充电输出约 {typical}）。"
                "两者电压体系接近，但仅凭铭牌不能确认完全兼容，仍须核对电池化学体系（三元/磷酸铁锂）、接口极性与原厂说明，建议以原装配件或授权网点确认为准。"
            )
        else:
            status = "mismatch_warning"
            headline = "电压参数不一致，切勿混用！"
            answer = (
                f"警示：电池标称 {batt_v:g} V，而充电器输出为 {charger_v:g} V（常见 {nominal} V 电池通常对应 {typical}）。"
                "两者电压规格明显不一致，混用存在过充、电池损坏甚至热失控风险，请勿混用并核对原装充电器。"
            )
    else:
        status = "manual_check"
        headline = "请对照原厂规格人工确认"
        answer = (
            f"已列出对照参数：电池 {batt_v:g} V，充电器输出 {charger_v:g} V。"
            "因非标准标称电压档位，无法自动比对，请严格对照原厂说明书或咨询授权网点，切勿盲目混用。"
        )
    return {
        "answer": answer,
        "card": {
            "type": "compatibility",
            "status": status,
            "title": headline,
            "rows": rows,
            "note": "仅为铭牌标称参数核对提示，不替代正式配件兼容性认证。",
        },
        "followups": ["安全充电要注意什么？", "联系网点核对配件"],
    }


def estimate_destination_range(pack: dict, question: str) -> dict | None:
    """Estimate reachability for a specific destination distance using active ride or conservative SOC fallback."""
    match = RANGE_DISTANCE_RE.search(question)
    if not match:
        return None
    base_km = float(match.group(1))
    if base_km <= 0 or base_km > 500:
        return None
    round_trip = bool(ROUND_TRIP_RE.search(question))
    target_km = round(base_km * (2 if round_trip else 1), 1)
    trip_desc = f"往返约 {target_km:g} 公里（单程 {base_km:g} 公里）" if round_trip else f"{target_km:g} 公里"

    rides = pack.get("rides") or []
    active = next((r for r in rides if r.get("status") == "active"), None)
    forecast = (active or {}).get("forecast") or {}
    if active and forecast.get("low_km") is not None and forecast.get("high_km") is not None:
        low_km = float(forecast["low_km"])
        mid_km = float(forecast["km"])
        high_km = float(forecast["high_km"])
        basis = f"按当前进行中行程近 5 分钟实测能耗（{forecast.get('wh_km', 0):.1f} Wh/km）估算"
        source = "本地模拟骑行 · 近期行程能耗"
        as_of = active.get("started_at")
    else:
        telemetry = pack.get("telemetry") or {}
        soc = telemetry.get("soc")
        if pack.get("data_status") != "valid" or soc is None:
            return {
                "answer": f"当前缺少有效的电池电量采样，无法判断 {trip_desc} 续航是否足够。请等待有效采样恢复或先确认电量。",
                "source": "本地仿真 · 采样状态",
                "as_of": telemetry.get("time"),
                "card": None,
                "followups": ["为什么现在数据不足？", "查看电池当前状态"],
            }
        aging = pack.get("aging") or {}
        soh = float(aging["soh"]) if aging.get("status") == "available" and aging.get("soh") else 100.0
        usable_wh = riding.CAPACITY_WH * (soh / 100.0) * (float(soc) / 100.0)
        # Prefer last finished ride average Wh/km if available, else conservative demo city band 13–18 Wh/km.
        last_done = next((r for r in rides if r.get("status") != "active" and (r.get("km") or 0) >= 1.0), None)
        if last_done and last_done.get("forecast") and last_done["forecast"].get("wh_km"):
            avg_wh = max(10.0, float(last_done["forecast"]["wh_km"]))
            low_wh, high_wh = avg_wh * 0.88, avg_wh * 1.18
            basis = f"按当前电量 {soc:.0f}%、估算健康度 {soh:.1f}% 及上次模拟行程能耗参考估算"
        else:
            low_wh, high_wh = 13.0, 18.0
            basis = f"暂无进行中行程，按当前电量 {soc:.0f}%、估算健康度 {soh:.1f}% 及城市演示参考能耗（13–18 Wh/km）估算"
        low_km = round(usable_wh / high_wh, 1)
        high_km = round(usable_wh / low_wh, 1)
        mid_km = round((low_km + high_km) / 2, 1)
        source = "本地仿真 · 当前电量与演示参考能耗"
        as_of = telemetry.get("time")

    if target_km <= low_km:
        verdict, verdict_label = "reachable", "预计可达"
        advice = f"目标 {trip_desc}，按当前口径预计剩余续航约 {low_km:.1f}–{high_km:.1f} 公里，预计可达。"
    elif target_km <= high_km:
        verdict, verdict_label = "tight", "余量偏紧，建议提前补电"
        advice = f"目标 {trip_desc}，按当前口径预计剩余续航约 {low_km:.1f}–{high_km:.1f} 公里，余量较小，遇上坡、载重或低温可能不足，建议提前补电。"
    else:
        verdict, verdict_label = "insufficient", "预计续航不足"
        advice = f"目标 {trip_desc}，按当前口径预计剩余续航约 {low_km:.1f}–{high_km:.1f} 公里，预计续航不足，建议先安全补电再出发。"

    if pack.get("severity") == "red":
        advice = "注意：本车当前存在高风险预警，真实用车请勿继续骑行！以下仅为离线续航估算参考：" + advice

    return {
        "answer": advice,
        "source": source,
        "as_of": as_of,
        "basis": basis + "。路况、载重、气温变化都会影响实际里程。",
        "card": {
            "type": "range",
            "verdict": verdict,
            "verdict_label": verdict_label,
            "target_km": target_km,
            "round_trip": round_trip,
            "low_km": round(low_km, 1),
            "mid_km": round(mid_km, 1),
            "high_km": round(high_km, 1),
            "basis": basis,
        },
        "followups": ["冬天为什么掉电更快？", "怎么延长电池寿命？"],
    }


def suggest_feedback_draft(question: str, history: list[dict], pack: dict, hazard: bool = False) -> dict:
    """Build an editable pre-filled feedback draft from recent owner chat turns."""
    user_lines = [t["content"].strip() for t in history[-6:] if t.get("role") == "user" and t.get("content", "").strip()]
    if question.strip() and (not user_lines or user_lines[-1] != question.strip()):
        user_lines.append(question.strip())
    merged = "；".join(user_lines[-3:])[:600]
    if len(merged) < 5:
        merged = "车主通过电池小助理咨询异常情况，申请售后协助核查。"

    text = " ".join(user_lines)
    category = "电池异常"
    if re.search(r"充电器|充电|红灯|绿灯|充不进|插头|飞线", text):
        category = "充电异常"
    elif re.search(r"不上报|离线|断流|没数据|数据不足|没更新", text):
        category = "数据不上报"
    elif re.search(r"提醒|预警|红警|黄警|误报|为什么报", text):
        category = "对提醒有疑问"
    elif re.search(r"网点|售后|工单|维修|服务站|预约|回复", text):
        category = "售后与网点"

    urgency = "一般咨询"
    # Deferred import: owner_assistant imports this module for the knowledge base.
    from .owner_assistant import reports, reports_hazard

    reported = any(reports_hazard(line) or reports(WATER_IMPACT, line) for line in user_lines)
    if hazard or pack.get("severity") == "red" or reported:
        urgency = "涉及安全，请尽快处理"
    elif pack.get("severity") == "yellow" or re.search(r"充不进|故障码|异常|尽快|急", text):
        urgency = "希望尽快回复"

    return {"category": category, "urgency": urgency, "description": merged}


def quick_prompts(pack: dict, tickets: list[dict]) -> list[str]:
    """Context-aware quick question chips shown on a fresh assistant dialog."""
    severity = pack.get("severity")
    if severity == "red":
        return ["现在该怎么安全处理？", "为什么触发了高风险提醒？", "我的工单到哪一步了？", "附近哪家网点可以检修？"]
    if severity == "yellow":
        return ["为什么有风险提醒？", "现在还能继续充电吗？", "我的电池还能用多久？", "怎么申请网点核查？"]
    prompts = ["今天电池状态正常吗？"]
    if (pack.get("charge_outlook") or {}).get("status") == "review_suggested":
        prompts.append("未来两分钟充电提示是什么意思？")
    else:
        prompts.append("电池还能用多久？")
    prompts.append("去 15 公里外能跑个来回吗？")
    if pack.get("unread_feedback_count"):
        prompts.append("售后回复我什么了？")
    elif tickets:
        prompts.append("我的工单到哪一步了？")
    else:
        prompts.append("平时怎么充电更安全护电池？")
    return prompts[:4]
