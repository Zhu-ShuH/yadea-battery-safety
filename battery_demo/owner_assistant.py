"""Read-only answers based on one bound vehicle's public owner projection."""
import re

from . import owner_knowledge as kb


EMERGENCY = "请先远离车辆，切勿接触或自行处理电池。存在即时危险时请联系当地应急救援，并通知授权专业人员。无需靠近车辆补拍。"
HAZARD = re.compile(r"冒烟|[冒吐喷飘出].{0,3}[白黑浓青灰]烟|烟雾|起火|明火|着火|自燃|火花|鼓包|鼓胀|膨胀变形|外壳变形|变形|开裂|裂开|凸起|"
                    r"焦糊|烧焦|焦味|糊味|烧糊|烤焦|焦臭|塑料味|化学气味|化学味|臭鸡蛋味|异味|刺鼻.{0,3}味|怪味|臭味|"
                    r"烫手|烫得.{0,4}碰|发烫|很烫|特别烫|非常烫|有点烫|太烫|好烫|真烫|挺烫|"
                    r"(?:摸着|手感|表面|外壳|电池)[^，。；！？,.;!?\n\r不没无未非否]{0,3}烫|"
                    r"过热|异常发热|明显发热|热得.{0,3}烫|漏液|渗液|漏出.{0,3}液|爆炸|剧烈异响|异响|爆裂声|噼啪|麻手|触电|电击|漏电|"
                    r"\b(?:smoking|sparking|on fire|swollen battery|burning smell|overheating|leaking|very hot)\b", re.I)

# A hazard word only counts as a report when the owner states it. A denial right before the word
# ("没有鼓包") or a question about what the word means ("鼓包是什么意思") is not a现场 report.
_CLAUSE_BREAK = re.compile(r"[，。；！？,.;!?\n\r]")
_NEGATION = re.compile(r"(?:没有|并未|没发现|没看到|没闻到|没感觉|没出现|没碰到|没摸到|未|无|不是|并非|排除|不存在|不见|毫无|不曾|没)"
                        r"(?:\s*(?:任何|明显|发生|出现|发现|看到|看见|闻到|感觉|摸到|碰到|见|有|的|过|了|到|什么|啥))*\s*$")
# A bare 不 only denies when it sits right on the word, so "不停的冒烟" stays a report.
_BARE_NEGATION = re.compile(r"不(?:\s*(?:算|太|很|怎么))*\s*$")
_NEGATED_AFTER = re.compile(r"^\s*(?:是|倒是|确实|还)?\s*(?:没有|不存在|没发现|没出现|没看到|没闻到|不见)")
_UNCERTAIN = re.compile(r"不确定|是不是|有没有|可能|会不会|疑似|好像|似乎|万一|如果|担心|怕是|是否")
_INQUIRY_BEFORE = re.compile(r"(?:什么是|什么叫|啥是|啥叫|何为)\s*$")
_INQUIRY_AFTER = re.compile(r"^\s*(?:是指什么|指的是什么|是什么意思|是啥意思|是什么含义|怎么理解|意味着什么|代表什么)")
_CONTEXT_SPAN = 14


def _context(text, start, end):
    """The clause fragment before and after one match, without crossing sentence boundaries."""
    head = text[max(0, start - _CONTEXT_SPAN):start]
    cuts = [cut.end() for cut in _CLAUSE_BREAK.finditer(text[:start])]
    if cuts:
        head = text[max(cuts[-1], start - _CONTEXT_SPAN):start]
    tail = text[end:end + _CONTEXT_SPAN]
    cut = _CLAUSE_BREAK.search(tail)
    return head, (tail[:cut.start()] if cut else tail)


def _denied(head):
    denied, rest = False, head
    while (found := _NEGATION.search(rest) or _BARE_NEGATION.search(rest)) is not None:
        denied, rest = not denied, rest[:found.start()]
    return denied


def reports(pattern, text):
    """Whether `text` states a hazard matched by `pattern`, rather than denying it or asking what it means."""
    for match in pattern.finditer(text or ""):
        head, tail = _context(text, match.start(), match.end())
        if _INQUIRY_BEFORE.search(head) or _INQUIRY_AFTER.match(tail):
            continue
        if _UNCERTAIN.search(head):
            return True
        if not _denied(head) and not _NEGATED_AFTER.match(tail):
            return True
    return False


def reports_hazard(text):
    return reports(HAZARD, text)

SITE_QUERY = re.compile(r"附近.{0,4}(?:网点|服务站|门店|修车)|哪家.{0,4}(?:网点|服务站|门店)|"
                        r"(?:网点|服务站|售后).{0,6}(?:地址|电话|在哪|营业|时间|排队|忙不忙|空闲|怎么去|联系)|"
                        r"城[北东南]站|有哪些.{0,4}(?:网点|服务站)")
FEEDBACK_QUERY = re.compile(r"(?:我的|之前|刚才)?反馈.{0,8}(?:回复|进度|状态|有人|看|怎么|在哪)|"
                            r"(?:售后|平台|客服).{0,4}(?:回复|回我|说了啥|说了什么)|未读回复")
OUTLOOK_QUERY = re.compile(r"未来.{0,4}(?:两分钟|2分钟|120秒)|短时预测|充电预测|复核阈值|提前复核")


def next_step(ticket):
    site = ticket.get("site_label") or "承办网点"
    if ticket.get("review_required"):
        return f"告警已升级，等待{site}按新的告警窗口复核。"
    return {
        "pending": "售后调度待指派；有新情况可在原反馈补充。",
        "assigned": f"{site}正在核查，目前无需重复申请。",
        "reviewed": f"{site}已登记核查，请查看公开说明，等待结案。",
        "closed": "本单已结案。如同一现象再次出现，可引用这张工单另报本次情况。",
    }.get(ticket["status"], "办理状态待确认，请刷新工单。")


def build_ticket_card(ticket):
    if not ticket:
        return None
    stages = ("pending", "assigned", "reviewed", "closed")
    labels = {"pending": "待指派", "assigned": "网点核查", "reviewed": "已核查", "closed": "已结案"}
    current = ticket.get("status", "pending")
    idx = stages.index(current) if current in stages else 0
    return {
        "type": "ticket",
        "id": ticket["id"],
        "battery_id": ticket.get("battery_id"),
        "status": current,
        "status_label": labels.get(current, "处理中"),
        "stage_index": idx,
        "stages": [{"key": s, "label": labels[s], "done": i <= idx} for i, s in enumerate(stages)],
        "site_label": ticket.get("site_label") or "待售后调度指派",
        "review_required": bool(ticket.get("review_required")),
        "public_outcome": ticket.get("public_outcome") or "",
        "public_summary": ticket.get("public_summary") or "",
        "next_step": next_step(ticket),
        "updated_at": ticket.get("updated_at"),
    }


def _base_actions(pack, ticket, *, primary=None):
    actions = []
    if pack.get("event_id") and not pack.get("ticket_id"):
        actions.append({"type": "request", "label": "立即申请网点核查", "event_id": pack["event_id"], "primary": True})
    if ticket:
        actions.append({"type": "ticket", "label": f"查看工单 {ticket['id']}", "ticket_id": ticket["id"],
                        "primary": primary == "ticket" and not actions})
    actions.append({"type": "feedback", "label": "整理对话转售后反馈", "primary": primary == "feedback" and not actions})
    return actions[:3]


def answer(overview, question, *, sites=None):
    pack = overview["batteries"][0]
    telemetry = pack.get("telemetry") or {}
    severity = pack["severity"]
    sampled = telemetry.get("time")
    source = "本地仿真 · 已提交的充电窗口"
    warning = ""
    hazard = reports_hazard(question)
    if hazard:
        warning = "你描述了现场危险现象。" + EMERGENCY
    elif severity == "red":
        warning = "本车已有规则红警。" + EMERGENCY
    tickets = overview.get("tickets", [])
    ticket = next((t for t in tickets if t["id"] == pack.get("ticket_id")), None)
    ticket = ticket or next(iter(tickets), None)
    suggestion = "request" if pack.get("event_id") and not pack.get("ticket_id") else "feedback"
    if ticket and pack.get("ticket_id") == ticket["id"]:
        suggestion = "ticket"

    cards = []
    basis = ""
    followups = []
    actions = None

    if SITE_QUERY.search(question):
        source = "本机售后 · 公开服务网点目录"
        sampled = None
        site_list = list(sites or ())
        if site_list:
            brief = "；".join(
                f"{s['label']}（{s.get('busy_label', '可受理')}，营业时间 {s.get('hours', '08:30–18:30')}）"
                for s in site_list
            )
            message = f"当前平台公开的授权服务网点（模拟）：{brief}。你可以先在下方提交反馈或核查申请，由售后调度按负荷就近派单。"
            cards.append({"type": "sites", "items": site_list})
        else:
            message = "当前可提交问题反馈或核查申请，售后调度将为你指派就近授权服务网点。"
        basis = "网点地址、电话与排队忙闲度均为本机演示公开目录，不含他人具体工单信息。"
        followups = ["怎么提交售后反馈？", "我的工单到哪一步了？"]
    elif FEEDBACK_QUERY.search(question):
        source = "本机售后 · 我的问题反馈"
        feedbacks = pack.get("feedback") or []
        if feedbacks:
            latest = feedbacks[0]
            sampled = latest.get("updated_at") or latest.get("created_at")
            state_map = {"pending": "待受理", "replied": "售后已回复", "resolved": "已解决"}
            state = state_map.get(latest.get("status"), "处理中")
            reply_text = latest.get("reply") or ""
            unread = pack.get("unread_feedback_count") or 0
            message = f"你最近一条反馈（{latest['id']}，{latest.get('category', '问题反馈')}）当前状态为「{state}」。"
            if reply_text:
                message += f" 平台回复：{reply_text}"
            elif latest.get("ticket_id"):
                message += f" 已转入核查工单 {latest['ticket_id']}。"
            else:
                message += " 售后调度尚未回复，如有新情况可在首页该反馈下补充文字或图片。"
            if unread:
                message += f"（当前共有 {unread} 条未读回复）"
            if latest.get("ticket_id"):
                linked = next((t for t in tickets if t["id"] == latest["ticket_id"]), None)
                if linked:
                    cards.append(build_ticket_card(linked))
                    suggestion = "ticket"
            followups = ["我的工单到哪一步了？", "我还想补充一条新反馈"]
        else:
            sampled = None
            message = "这辆车暂未提交过问题反馈。如果遇到电池、充电或提醒疑问，可以随时点下方提交反馈并附上照片。"
            followups = ["今天电池状态正常吗？", "附近有哪些授权网点？"]
    elif re.search(r"工单|报修|办理|进度|派给|受理|网点|核查到|维修|联系|预约|售后", question):
        source = "本机售后 · 公开办理记录"
        sampled = ticket.get("updated_at") if ticket else None
        message = next_step(ticket) if ticket else "这辆车暂无工单。可以向售后反馈遇到的情况。"
        if ticket:
            suggestion = "ticket"
            if ticket.get("public_summary"):
                message += " 网点公开说明：" + ticket["public_summary"]
            cards.append(build_ticket_card(ticket))
            followups = ["附近有哪些授权网点？", "电池现在状态怎么样？"]
        else:
            followups = ["附近有哪些授权网点？", "怎么提交问题反馈？"]
    elif OUTLOOK_QUERY.search(question):
        outlook = pack.get("charge_outlook") or {}
        status = outlook.get("status")
        source = "本地仿真 · 未来 120 秒充电风险提示"
        if status == "review_suggested":
            message = "本车最近三个连续充电窗的综合特征已达到提前复核提醒线，建议留意本次充电温度与状态，必要时提前结束充电并申请网点复检。"
        elif status == "below_threshold":
            message = "本车最近三个连续有效充电窗暂未达到提前复核提醒线，但仍建议保持正常安全充电习惯。"
        elif status == "outside_model_scope":
            message = "本车已触发规则红警，短时预测已停止首次事件评估，请优先按安全指引停充并跟进网点核查。"
        else:
            message = "当前缺少连续三个有效充电窗（每窗需满足有效采样要求），暂时无法给出未来 120 秒充电风险提示。"
        basis = "短时预测仅作提前关注辅助，不替代或覆盖电池安全规则告警，车主侧不展示内部算法原始分值。"
        followups = ["今天电池状态正常吗？", "平时怎么充电更安全？"]
    elif re.search(r"寿命|多久要换|健康|衰减|还能用多久", question):
        aging = pack.get("aging") or {}
        source, sampled = "长期容量仿真 · 标准容量测量", None
        if aging.get("status") == "available":
            low, high = (days / 30.4375 for days in aging["days_band"])
            source += f" · 使用第 {aging['history'][-1]['day']} 天"
            message = (f"六次容量测量估算健康度约 {aging['soh']:.1f}%，"
                       f"到额定容量 80% 的模拟剩余寿命约 {aging['months']:.1f} 个月，"
                       f"90% 预测区间 {low:.1f}–{high:.1f} 个月。")
            basis = (f"额定容量 {aging.get('rated_ah', '—')} Ah，按近期日均 {aging.get('cycles_per_day', 0):.2f} 个等效满循环、"
                     f"均温 {aging.get('temperature_c', 0):.1f} °C 推算；温度与使用频率变化会影响实际寿命。")
            followups = ["平时怎么养护能延长寿命？", "现在电池状态正常吗？"]
        else:
            message = "容量历史或模型暂不可用。需要六次有效的标准容量测量才能估算。"
            followups = ["平时怎么养护能延长寿命？", "怎么查看本车提醒？"]
    elif re.search(r"续航|里程|跑多远|公里|够不够|能跑|能骑", question) and (
        re.search(r"续航|里程|跑多远|公里|km", question, re.I)
    ):
        dest = kb.estimate_destination_range(pack, question)
        if dest is not None:
            message = dest["answer"]
            source = dest["source"]
            sampled = dest["as_of"]
            basis = dest.get("basis", "")
            if dest.get("card"):
                cards.append(dest["card"])
            followups = dest.get("followups", [])
            actions = [
                {"type": "ride", "label": "打开模拟骑行精算", "primary": False},
                *_base_actions(pack, ticket),
            ][:3]
        else:
            trip = next(iter(pack.get("rides", [])), {})
            forecast = trip.get("forecast") or {}
            source, sampled = "本地模拟骑行 · 近期行程能耗", trip.get("started_at")
            if trip.get("status") == "active" and forecast.get("km") is not None:
                band = ""
                if forecast.get("low_km") is not None and forecast.get("high_km") is not None:
                    band = f"（波动范围约 {forecast['low_km']:.1f}–{forecast['high_km']:.1f} 公里）"
                message = f"按本次骑行近期能耗估计，剩余约 {forecast['km']:.1f} 公里{band}。载重或坡度改变时估算会更新。"
                basis = f"近 5 分钟能耗约 {forecast.get('wh_km', 0):.1f} Wh/km，预计还可骑行约 {forecast.get('minutes', 0):.0f} 分钟。"
            else:
                message = "暂无当前行程的有效续航估算。模拟行程积累能耗和里程后可查看。"
                if pack.get("data_status") == "valid" and telemetry.get("soc") is not None:
                    message += f" 你也可以直接问我具体距离（例如“去 12 公里外够不够”），我可结合当前 {telemetry['soc']:.0f}% 电量做参考估算。"
            followups = ["去 15 公里外能跑个来回吗？", "冬天为什么掉电更快？"]
            actions = [
                {"type": "ride", "label": "去测算目的地续航", "primary": False},
                *_base_actions(pack, ticket),
            ][:3]
    elif (knowledge := kb.match_knowledge(question)) is not None:
        source = knowledge["source"]
        sampled = None
        message = knowledge["answer"]
        cards.append({"type": "knowledge", "title": knowledge["title"], "source": knowledge["source"]})
        basis = f"知识出处：{knowledge['source']}。以上为通用安全与养护建议，涉及具体异常请以授权网点现场检测为准。"
        followups = list(knowledge.get("followups") or [])
    elif re.search(r"报警|预警|提醒|数据|离线|安全|风险|状态|充电|发热|温度|电量|电池怎么", question):
        mode_text = {"charge": "充电中", "idle": "静置"}.get(telemetry.get("mode"), "")
        message = {"red": "已有充电高风险提醒，请跟进本次核查。",
                   "yellow": "连续充电窗口触发了规则提醒，可以申请网点核查。"
                   }.get(severity, "当前已提交的充电窗口未见规则提醒。")
        if pack["data_status"] != "valid":
            message = "最新采样不足，当前状态未知。" + (message if severity in ("red", "yellow") else "等待新的有效窗口。")
        else:
            details = []
            if mode_text:
                details.append(f"当前处于{mode_text}")
            if telemetry.get("soc") is not None:
                details.append(f"电量约 {telemetry['soc']:.0f}%")
            if telemetry.get("temperature") is not None:
                details.append(f"近 30 秒最高温度 {telemetry['temperature']:.1f} °C")
            if details:
                message += " " + "，".join(details) + "。"
        if pack.get("charge_outlook", {}).get("status") == "review_suggested":
            message += " 模拟短时预测提示关注后续充电窗口。"
        tips = pack.get("charging_tips") or []
        if tips and severity == "normal" and pack["data_status"] == "valid":
            basis = "养护提示：" + tips[0]
        followups = (["现在该怎么安全处理？", "我的工单到哪一步了？"] if severity in ("red", "yellow")
                     else ["电池还能用多久？", "平时怎么充电更安全？", "去 15 公里外够不够？"])
    elif hazard:
        message = "现场情况可补充给售后。办理进度以工单回执为准。"
        followups = ["附近哪家服务站可以联系？", "我的工单到哪一步了？"]
    else:
        message = "现有资料不足以回答这个问题。可以询问本车提醒、寿命、续航、安全充电养护或工单进度，也可以把具体情况提交给售后。"
        followups = kb.quick_prompts(pack, tickets)[:3]

    if actions is None:
        actions = _base_actions(pack, ticket, primary=suggestion)
    result = {
        "battery_id": pack["battery_id"],
        "source": source,
        "as_of": sampled,
        "warning": warning,
        "answer": message,
        "action": suggestion,
        "ticket_id": ticket["id"] if ticket else None,
        "event_id": pack.get("event_id"),
    }
    if warning:
        result["emergency_steps"] = list(kb.EMERGENCY_STEPS)
    if cards:
        result["cards"] = cards
    if actions:
        result["actions"] = actions
    if followups:
        result["followups"] = followups[:3]
    if basis:
        result["basis"] = basis
    return result
