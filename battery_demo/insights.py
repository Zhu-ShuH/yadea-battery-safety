"""Evidence-backed battery triage with a local knowledge base and optional HTTPS model.

BATTERY_MODEL_URL opts an operator into a custom HTTPS JSON webhook. The optional
BATTERY_MODEL_TOKEN is sent only to that configured endpoint as a Bearer token.
The webhook receives the anonymous schema defined by _model_request and returns
the hypothesis_ids, check_ids, and citation_ids it selected. The server owns the
wording, the quantitative facts and every possible citation.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MODEL_TIMEOUT_SECONDS = 2.5
DEEPSEEK_TIMEOUT_SECONDS = 15.0
MAX_MODEL_RESPONSE_BYTES = 32_768
Transport = Callable[[dict[str, Any], float], object]

_KNOWLEDGE = {
    "gb43854": {
        "id": "gb43854",
        "title": "GB 43854—2024 电动自行车用锂离子蓄电池安全技术规范",
        "url": "https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=E14253B5634B9F3E9D243E27E1060A0C",
        "summary": "电动自行车用锂离子蓄电池的产品安全要求与试验依据。演示风险线来自仿真配置。",
        "topics": ("charge",),
    },
    "samr-bms": {
        "id": "samr-bms",
        "title": "市场监管总局 · 电动自行车用锂离子蓄电池安全技术规范九问九答",
        "url": "https://www.samr.gov.cn/xw/sj/art/2024/art_50e7ecc5c0a546c384cf130f57ec1794.html",
        "summary": "第五问说明电池组唯一编码，以及充放电过程中采集电池电压和电池组电压、温度、电流的要求。",
        "topics": ("charge", "temperature", "spread", "service"),
    },
    "miit-assessment": {
        "id": "miit-assessment",
        "title": "工业和信息化部 · 电动自行车用锂离子电池健康评估工作指引解读",
        "url": "https://www.miit.gov.cn/zwgk/zcjd/art/2024/art_0e77c0da28154b79a262cb94f85f6038.html",
        "summary": "第四问介绍专业评估网点使用专用设备检测内阻、最大输出电压和放电容量的适用场景。",
        "topics": ("red", "service"),
    },
    "demo-review-sop": {
        "id": "demo-review-sop",
        "title": "演示核查流程 · 充电双信号",
        "url": "#demo-review-sop",
        "summary": "先核验工况和遥测质量，再由服务人员记录专业检查。结果回填为确认异常、未确认或数据问题。",
        "topics": ("temperature", "spread", "quality", "service"),
    },
}

_HYPOTHESES = {
    "thermal-context": (
        "复核温升趋势与充电工况是否匹配，并核对环境和充电过程。",
        "demo-review-sop",
    ),
    "cell-variation": (
        "单体电压差异值得进一步核对。回看同一型号及相近荷电状态下的充电窗口。",
        "demo-review-sop",
    ),
    "telemetry-quality": (
        "测量连续性仍待核对。采样缺失或读数异常会降低对趋势的判断把握。",
        "samr-bms",
    ),
}

_CHECKS = {
    "trace-window": (
        "核对触发窗口的充电状态、电流、温度和单体电压曲线，记录遥测完整性。",
        "samr-bms",
    ),
    "compare-charge": (
        "复核近期可比的充电窗口，记录压差和温升是否同时重复出现。",
        "demo-review-sop",
    ),
    "professional-assessment": (
        "请专业网点按适用的企业流程选择检测项目，并回填核查结果和证据。",
        "miit-assessment",
    ),
    "verify-telemetry": (
        "先查采集时间、重复记录和缺失比例，再继续判断电池状态。",
        "demo-review-sop",
    ),
}

_MODE_MESSAGE = {
    "offline": "规则解释已生成，使用本地知识库。",
    "timeout": "模型响应超时，已使用规则解释和本地知识库。",
    "invalid_response": "模型输出未通过校验，已使用规则解释和本地知识库。",
    "unavailable": "模型服务暂不可用，已使用规则解释和本地知识库。",
    "model": "模型根据当前证据选择了核查方向和参考资料。",
}

_CAUSE_TOPICS = {
    "charge_dual_signal": ("temperature", "spread"),
    "temperature_rise": ("temperature",),
    "temp_slope": ("temperature",),
    "cell_voltage_spread": ("spread",),
    "cell_spread": ("spread",),
    "insufficient_telemetry": ("quality",),
    "data_low_coverage": ("quality",),
}


class _RejectRedirect(HTTPRedirectHandler):
    """Keep the request and optional token on the explicitly configured endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _InvalidModelResponse(ValueError):
    pass


def _number(value: object) -> int | float | None:
    if type(value) is int and abs(value) <= 1_000_000:
        return value
    if type(value) is float and math.isfinite(value) and abs(value) <= 1_000_000:
        return value
    return None


def _metrics(evidence: dict) -> dict[str, int | float]:
    trigger = evidence.get("trigger")
    if not isinstance(trigger, dict):
        return {}

    output = {}
    limits = {
        "slope_limit": "red_slope_limit",
        "spread_limit": "red_spread_limit",
    }
    for key in ("slope", "spread", "temp_max", "valid_count", "slope_limit", "spread_limit"):
        source = key
        if evidence.get("severity") == "red" and key in limits and limits[key] in trigger:
            source = limits[key]
        if (value := _number(trigger.get(source))) is not None:
            output[key] = value
    return output


def _format_measurements(metrics: dict[str, int | float]) -> list[str]:
    facts = []
    for key, label, unit in (
        ("slope", "温升斜率", "°C/min"),
        ("spread", "单体压差中位数", "mV"),
    ):
        if key not in metrics:
            continue
        fact = f"{label} {metrics[key]:.2f} {unit}"
        if (limit := metrics.get(f"{key}_limit")) is not None:
            fact += f"，本级仿真规则线 {limit:.2f} {unit}"
        facts.append(f"{fact}。")

    if (temperature := metrics.get("temp_max")) is not None:
        facts.append(f"触发窗口最高温度 {temperature:.2f} °C。")
    if (count := metrics.get("valid_count")) is not None and count >= 0 and int(count) == count:
        facts.append(f"触发窗口包含 {int(count)} 个有效采样点。")
    if not facts:
        facts.append("当前事件未提供完整的窗口证据。")
    return facts


def _topics(evidence: dict, metrics: dict) -> set[str]:
    topics = {"service"}
    trigger = evidence.get("trigger")
    mode = evidence.get("mode")
    tokens = [evidence.get("cause")]
    reason_sources = [evidence]
    if isinstance(trigger, dict):
        mode = mode or trigger.get("mode")
        reason_sources.append(trigger)

    if mode in ("charge", "charging"):
        topics.add("charge")
    if evidence.get("severity") == "red":
        topics.add("red")
    for source in reason_sources:
        reason_codes = source.get("reason_codes")
        if isinstance(reason_codes, (list, tuple)):
            tokens.extend(reason_codes)
    for token in tokens:
        if isinstance(token, str):
            topics.update(_CAUSE_TOPICS.get(token, ()))
    if "slope" not in metrics or "spread" not in metrics:
        topics.add("quality")
    return topics


def _candidate_ids(topics: set[str]) -> tuple[list[str], list[str]]:
    hypotheses = []
    checks = ["trace-window"]
    if "temperature" in topics:
        hypotheses.append("thermal-context")
    if "spread" in topics:
        hypotheses.append("cell-variation")
    hypotheses.append("telemetry-quality")

    if "temperature" in topics and "spread" in topics:
        checks.append("compare-charge")
    if "quality" in topics:
        checks.insert(0, "verify-telemetry")
    if topics.intersection(("red", "temperature", "spread")):
        checks.append("professional-assessment")
    return hypotheses, checks


def _retrieve_knowledge(topics: set[str]) -> list[str]:
    relevance = {
        source_id: len(topics.intersection(source["topics"]))
        for source_id, source in _KNOWLEDGE.items()
    }
    return sorted(
        (source_id for source_id, score in relevance.items() if score),
        key=lambda source_id: -relevance[source_id],
    )


def _source_ids(hypotheses: list[str], checks: list[str]) -> set[str]:
    return {_HYPOTHESES[option][1] for option in hypotheses} | {
        _CHECKS[option][1] for option in checks
    }


def _citation(source_id: str) -> dict[str, str]:
    return {
        key: _KNOWLEDGE[source_id][key]
        for key in ("id", "title", "url", "summary")
    }


def _model_request(
    topics: set[str],
    metrics: dict[str, int | float],
    hypotheses: list[str],
    checks: list[str],
    citations: list[str],
) -> dict[str, Any]:
    """Build the allowlisted payload, with no identity, timestamps or raw rows."""
    return {
        "schema_version": "battery.insight.v1",
        "task": "根据仿真证据选择、排序待核查假设和核查建议。仅返回下面允许的 ID，附上所引用的资料 ID。",
        "evidence": {"topics": sorted(topics), "measurements": metrics.copy()},
        "candidates": {
            "hypotheses": [
                {"id": option, "text": _HYPOTHESES[option][0], "citation_id": _HYPOTHESES[option][1]}
                for option in hypotheses
            ],
            "checks": [
                {"id": option, "text": _CHECKS[option][0], "citation_id": _CHECKS[option][1]}
                for option in checks
            ],
            "citations": [
                {key: _KNOWLEDGE[option][key] for key in ("id", "title", "summary")}
                for option in citations
            ],
        },
        "return_fields": ["hypothesis_ids", "check_ids", "citation_ids"],
    }


def _selection(
    result: object,
    hypotheses: list[str],
    checks: list[str],
    citations: list[str],
) -> tuple[list[str], list[str], list[str]]:
    allowed = {"hypothesis_ids": hypotheses, "check_ids": checks, "citation_ids": citations}
    if not isinstance(result, dict) or result.keys() != allowed.keys():
        raise _InvalidModelResponse

    for key, options in allowed.items():
        choice = result[key]
        if not isinstance(choice, list) or not choice:
            raise _InvalidModelResponse
        if any(not isinstance(item, str) or item not in options for item in choice):
            raise _InvalidModelResponse
        if len(set(choice)) != len(choice):
            raise _InvalidModelResponse

    selected = (result["hypothesis_ids"], result["check_ids"], result["citation_ids"])
    if not _source_ids(selected[0], selected[1]).issubset(selected[2]):
        raise _InvalidModelResponse
    return selected


def _validate_endpoint(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or any(ord(character) < 33 for character in url)
    ):
        raise ValueError("Invalid configured model endpoint")

def _https_post(
    url: str, payload: dict[str, Any], timeout: float, token: str | None
) -> object:
    _validate_endpoint(url)
    headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    request = Request(url, data=body, headers=headers, method="POST")
    with build_opener(_RejectRedirect()).open(request, timeout=timeout) as response:
        raw = response.read(MAX_MODEL_RESPONSE_BYTES + 1)
    if len(raw) > MAX_MODEL_RESPONSE_BYTES:
        raise _InvalidModelResponse
    try:
        return json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeError) as error:
        raise _InvalidModelResponse from error


_CHAT_SYSTEM_PROMPT = (
    "你是电池遥测风险研判的建议排序助手。只考虑 user 消息提供的匿名证据及候选项。"
    "只返回一个 JSON 对象，包含 hypothesis_ids、check_ids、citation_ids 三个非空数组。"
    "数组项只能来自相应候选列表，不能重复；每条已选假设和核查项引用的资料均须选入 citation_ids。"
    "不要添加事实、数值、操作建议、字段、Markdown 或任何 JSON 之外的文字。"
)


def build_transport(
    endpoint: str, protocol: str, model: str | None, token: str | None
) -> Transport:
    """Build a custom supplier transport for an exact HTTPS endpoint.

    A webhook accepts the anonymous evidence document directly. A chat completions
    compatible endpoint receives that same document as the user message.
    Authentication uses the explicit token only.
    """
    _validate_endpoint(endpoint)
    if protocol not in ("webhook", "chat_completions"):
        raise ValueError("Unsupported model protocol")
    if protocol == "chat_completions" and (not isinstance(model, str) or not model.strip()):
        raise ValueError("Model name required for chat completions")

    def transport(payload: dict[str, Any], timeout: float) -> object:
        if protocol == "webhook":
            return _https_post(endpoint, payload, timeout, token)

        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": _CHAT_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(payload, ensure_ascii=False, allow_nan=False),
                },
            ],
        }
        if urlsplit(endpoint).hostname == "api.deepseek.com":
            timeout = DEEPSEEK_TIMEOUT_SECONDS
        response = _https_post(endpoint, body, timeout, token)
        try:
            content = response["choices"][0]["message"]["content"]
            return json.loads(content) if isinstance(content, str) else content
        except (IndexError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise _InvalidModelResponse from error

    return transport


def _reply(
    reason: str,
    facts: list[str],
    hypotheses: list[str],
    checks: list[str],
    citations: list[str],
) -> dict[str, Any]:
    return {
        "mode": "cloud" if reason == "model" else "rules",
        "reason": reason,
        "message": _MODE_MESSAGE[reason],
        "facts": facts,
        "hypotheses": [_HYPOTHESES[option][0] for option in hypotheses],
        "checks": [_CHECKS[option][0] for option in checks],
        "citations": [_citation(source_id) for source_id in citations],
    }


def explain(
    evidence: dict, transport: Transport | None = None, *, use_environment: bool = True
) -> dict[str, Any]:
    """Explain a rule decision and retrieve relevant Chinese knowledge.

    Tests or an embedding application may inject transport(payload, timeout_seconds).
    Set use_environment to False for an explicitly managed or cleared configuration.
    Identifiers and raw telemetry never enter its payload. Only a validated choice
    from the curated text can affect the returned hypothesis, checks and citations.
    """
    metrics = _metrics(evidence)
    facts = _format_measurements(metrics)
    topics = _topics(evidence, metrics)
    hypotheses, checks = _candidate_ids(topics)
    citations = _retrieve_knowledge(topics)

    url = os.environ.get("BATTERY_MODEL_URL", "").strip() if transport is None and use_environment else ""
    if transport is None and not url:
        return _reply("offline", facts, hypotheses, checks, citations)

    payload = _model_request(topics, metrics, hypotheses, checks, citations)
    try:
        if transport is None:
            result = _https_post(
                url, payload, MODEL_TIMEOUT_SECONDS, os.environ.get("BATTERY_MODEL_TOKEN")
            )
        else:
            result = transport(payload, MODEL_TIMEOUT_SECONDS)
        selected = _selection(result, hypotheses, checks, citations)
    except TimeoutError:
        reason = "timeout"
    except URLError as error:
        reason = "timeout" if isinstance(error.reason, TimeoutError) else "unavailable"
    except _InvalidModelResponse:
        reason = "invalid_response"
    except Exception:
        reason = "unavailable"
    else:
        return _reply("model", facts, *selected)
    return _reply(reason, facts, hypotheses, checks, citations)
