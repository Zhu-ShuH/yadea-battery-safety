"""Offline reading of explicitly labelled battery, charger and dashboard fields."""

import re
import unicodedata
from statistics import median


FIELD_LABELS = {
    "model": "型号",
    "rated_voltage": "额定电压",
    "capacity": "额定容量",
    "input_voltage": "输入电压",
    "input_current": "输入电流",
    "input_frequency": "输入频率",
    "output_voltage": "输出电压",
    "output_current": "输出电流",
    "soc": "显示电量",
    "fault_code": "显示故障码",
    "display_percent": "仪表百分比（待确认）",
    "display_reading_left": "仪表左侧读数（待核对）",
    "display_reading_center": "仪表中央读数（待核对）",
    "display_reading_right": "仪表右侧读数（待核对）",
}
NUMBER = r"(?<![0-9.])(\d+(?:\.\d+)?(?:\s*[-~/至]\s*\d+(?:\.\d+)?)?)\s*"
UNITS = {
    "V": r"(?:VAC|VDC|V|伏特|伏)",
    "A": r"(?:安培|安|A)(?![A-Z时])",
    "mA": r"(?:MA|毫安)",
    "Ah": r"(?:A\s*[·.]?\s*H|安时)",
    "Hz": r"(?:HZ|赫兹)",
    "%": "%",
}
MARKS = re.compile(r"(?:输入|输人|INPUT|输出|OUTPUT)", re.I)
CONDITIONAL_CURRENT = re.compile(r"(\d+(?:\.\d+)?)\s*(MA|A)\s*\(\s*(\d+(?:\.\d+)?)\s*V\s*\)")
CELL_OUTPUT = re.compile(r"(?:DC\s*)?(\d+(?:\.\d+)?)\s*V\s*(AAA|AA)\s*(\d+(?:\.\d+)?)\s*(MA|A)(?![A-Z])")
HEADING = re.compile(
    r"(?:型号|产品型号|MODEL|额定电压|标称电压|电池电压|RATED\s*VOLTAGE|NOMINAL\s*VOLTAGE|"
    r"额定容量|容量|CAPACITY|输入|INPUT|输出|OUTPUT|电量|SOC|故障码|故障代码|FAULT\s*CODE)[:\s]*",
    re.I,
)


def adjacent_values(lines):
    """A table may put a heading and its value into two OCR boxes on the same printed line."""
    for heading in lines:
        if not HEADING.fullmatch(unicodedata.normalize("NFKC", heading["text"]).strip()):
            continue
        x0, y0, x1, y1 = heading["box"]
        height = max(y1 - y0, 1)
        right = []
        for other in lines:
            left, top, _, bottom = other["box"]
            if (
                0 <= left - x1 <= 6 * height
                and abs((top + bottom - y0 - y1) / 2) < height * 0.45
                and re.match(r"^[A-Za-z0-9]", unicodedata.normalize("NFKC", other["text"]).strip())
            ):
                right.append(other)
        if right:
            value = min(right, key=lambda item: item["box"][0])
            yield {
                "text": heading["text"] + " " + value["text"],
                "confidence": min(heading["confidence"], value["confidence"]),
                "box": [x0, min(y0, value["box"][1]), value["box"][2], max(y1, value["box"][3])],
            }


def dashboard_percent(lines):
    """An unlabelled percent near a speed readout is a display reading; its physical meaning is unknown."""
    percentages = [line for line in lines if "%" in unicodedata.normalize("NFKC", line["text"])]
    if len(percentages) != 1:
        return None
    item = percentages[0]
    match = re.fullmatch(r"\s*(\d{1,3})\s*%\s*", unicodedata.normalize("NFKC", item["text"]))
    if not match or int(match[1]) > 100 or item["confidence"] < 0.85:
        return None
    x0, y0, x1, y1 = item["box"]
    for line in lines:
        text = unicodedata.normalize("NFKC", line["text"]).strip()
        if line["confidence"] < 0.85 or not re.fullmatch(r"\d{1,3}(?:\.\d+)?\s*KM\s*/\s*H", text, re.I):
            continue
        left, top, right, bottom = line["box"]
        height = max(y1 - y0, bottom - top, 1)
        if left < x1 + height and x0 < right + height and abs((y1 + y0 - top - bottom) / 2) <= 3 * height:
            return {
                **item,
                "key": "display_percent",
                "label": FIELD_LABELS["display_percent"],
                "value": str(int(match[1])),
                "unit": "%",
            }
    return None


def extract_fields(lines):
    """Accept only named fields with visible units. Conflicting readings require manual review."""
    observed = {}
    ambiguous = set()
    preceding_outputs = []
    for line in [*lines, *adjacent_values(lines)]:
        text = unicodedata.normalize("NFKC", line["text"]).upper().translate(str.maketrans("‐‑–—", "----"))
        if line["confidence"] < 0.78:
            continue

        def add(base_key, value, unit="", *, variant="", condition=""):
            key = base_key + variant
            value = re.sub(r"\s+", "", value)
            if key in observed and observed[key]["value"] != value:
                ambiguous.add(key)
            elif key not in observed or line["confidence"] > observed[key]["confidence"]:
                label = FIELD_LABELS[base_key] + (f"（{condition}）" if condition else "")
                observed[key] = {
                    **line,
                    "key": key,
                    "base_key": base_key,
                    "label": label,
                    "value": value,
                    "unit": unit,
                    "qualifier": condition,
                }

        def quantity(part, key, unit):
            for match in re.finditer(NUMBER + UNITS[unit] + r"(?![A-Z])", part, re.I):
                add(key, match[1], unit)

        for key, label in (
            ("model", r"(?:产品型号|型号|MODEL)"),
            ("fault_code", r"(?:故障代码|故障码|错误码|FAULT\s*CODE|ERROR\s*CODE)"),
        ):
            match = re.search(label + r"[\s:=-]*([A-Z0-9][A-Z0-9._/-]{0,39})", text)
            if match:
                add(key, match[1])
        printed_model = re.match(r"^BATTERY\s*CHARGER[\s:]+([A-Z]{1,6}-[A-Z0-9-]*\d[A-Z0-9-]*)\b", text)
        if printed_model:
            add("model", printed_model[1])
        markers = list(MARKS.finditer(text))
        if not markers and CELL_OUTPUT.match(text):
            # Some labels list multiple cell formats consecutively under a single OUTPUT heading.
            left, top, right, bottom = line["box"]
            if any(
                0 <= top - old[1] <= 2.5 * max(bottom - top, old[3] - old[1])
                and left < old[2]
                and right > old[0]
                for old in preceding_outputs
            ):
                text = "OUTPUT " + text
                markers = list(MARKS.finditer(text))
        for index, mark in enumerate(markers):
            prefix = "output" if mark.group() in ("输出", "OUTPUT") else "input"
            part = text[mark.end() : markers[index + 1].start() if index + 1 < len(markers) else None]
            if prefix == "output":
                preceding_outputs.append(line["box"])
                for match in CELL_OUTPUT.finditer(part):
                    cond = match[2]
                    add("output_voltage", match[1], "V", variant="_" + cond.lower(), condition=cond)
                    add(
                        "output_current",
                        match[3],
                        "mA" if match[4] == "MA" else "A",
                        variant="_" + cond.lower(),
                        condition=cond,
                    )
                part = CELL_OUTPUT.sub(" ", part)
            for match in CONDITIONAL_CURRENT.finditer(part):
                add(
                    prefix + "_current",
                    match[1],
                    "mA" if match[2] == "MA" else "A",
                    variant="_at_" + match[3] + "v",
                    condition=match[3] + " V",
                )
            part = CONDITIONAL_CURRENT.sub(" ", part)
            part = re.sub(r"(\d+)\s*V\s*([-~至])\s*(?=\d+(?:\.\d+)?\s*V)", r"\1\2", part)
            quantity(part, prefix + "_voltage", "V")
            quantity(part, prefix + "_current", "A")
            quantity(part, prefix + "_current", "mA")
            if prefix == "input":
                quantity(part, "input_frequency", "Hz")
        if not markers and re.search(r"额定电压|标称电压|电池电压|RATED\s*VOLTAGE|NOMINAL\s*VOLTAGE", text):
            quantity(text, "rated_voltage", "V")
        if re.search(r"容量|CAPACITY", text):
            quantity(text, "capacity", "Ah")
        if re.search(r"电量|SOC|剩余电|BATTERY\s*LEVEL", text):
            quantity(text, "soc", "%")
    result = [field for key, field in observed.items() if key not in ambiguous]
    if "soc" not in observed:
        percentage = dashboard_percent(lines)
        if percentage:
            result.append(percentage)
    return result


DASHBOARD_MARKS = (
    ("odometer", r"(?:ODO(?:METER)?|TRIP)[A-Z]?\d*(?:\.\d+)?(?:KM|TIME)?|(?:总里程|小计里程|里程)"),
    ("speed", r"(?:\d{1,3}(?:\.\d+)?)?(?:KM/H|KPH)|(?:时速|车速)"),
    ("ready", r"READY"),
    ("power", r"POWER|功率"),
    ("gear", r"GEAR|挡位|档位"),
    ("rpm", r"(?:RPM|RP|PM)\s*[X×*]\s*(?:100|1000)|RPM|转速"),
    ("mode", r"SPORT|ECO|TOURING"),
    ("clock", r"(?:[01]?\d|2[0-3]):[0-5]\d"),
    ("distance", r"\d+(?:\.\d+)?KM"),
    ("percent", r"\d{1,3}%"),
)
GAUGE_NUMBER = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)(KM/H|KPH|%)?")


def compact_text(line):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", line["text"])).upper()


def box_center(line):
    left, top, right, bottom = line["box"]
    return (left + right) / 2, (top + bottom) / 2


def box_height(line):
    return line["box"][3] - line["box"][1]


def dashboard_mark(line):
    token = compact_text(line)
    for kind, pattern in DASHBOARD_MARKS:
        # A partially legible multiplier can help locate the dial, never a numerical reading.
        minimum = 0.75 if kind == "rpm" else 0.82
        if line["confidence"] >= minimum and re.fullmatch(pattern, token):
            return kind
    return None


def dashboard_bounds(lines):
    """Locate a group of instrument markings, including its clock and secondary readouts."""
    marks = []
    for line in lines:
        if kind := dashboard_mark(line):
            marks.append((kind, line))
    panels = []
    for kind, anchor in marks:
        if kind not in {"odometer", "ready", "speed", "rpm", "gear"}:
            continue
        x, y = box_center(anchor)
        height = box_height(anchor)
        nearby = [
            (name, line) for name, line in marks
            if abs(box_center(line)[0] - x) <= 29 * height and abs(box_center(line)[1] - y) <= 15 * height
        ]
        names = {name for name, _ in nearby}
        # A percentage and speed on their own are handled by dashboard_percent.
        if len(names) < 3 or len(names & {"odometer", "ready", "speed", "power", "gear", "rpm", "mode"}) < 2:
            continue
        boxes = [line["box"] for _, line in nearby]
        bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        mark_height = median(box_height(line) for _, line in nearby)
        if bounds[2] - bounds[0] >= 5 * mark_height:
            panels.append((len(names), len(boxes), bounds, mark_height))
    if panels:
        _, _, bounds, mark_height = max(panels)
        return bounds, mark_height
    return None


def gauge_unit(digit, printed_unit, lines):
    """Only associate a whole unit token beside or immediately above/below these digits."""
    units = {printed_unit} if printed_unit else set()
    left, top, right, bottom = digit["box"]
    x, y = box_center(digit)
    height = box_height(digit)
    for line in lines:
        token = compact_text(line)
        if line["confidence"] < 0.88 or token not in {"KM/H", "KPH", "%"}:
            continue
        ax, ay = box_center(line)
        al, at, _, ab = line["box"]
        stacked = abs(ax - x) <= 0.42 * height and min(abs(at - bottom), abs(ab - top)) <= 0.42 * height
        if token in {"KM/H", "KPH"} and left <= ax <= right and abs(ay - y) >= 0.22 * height:
            # A rotated readout can overlap its unit in axis-aligned coordinates.
            stacked |= min(abs(at - bottom), abs(ab - top)) <= 0.38 * height
        beside = 0 <= al - right <= 0.55 * height and abs(ay - y) <= 0.4 * height
        if stacked or beside:
            units.add(token)
    canonical = {"km/h" if unit in {"KM/H", "KPH"} else unit for unit in units}
    return canonical.pop() if len(canonical) == 1 else ""


def belongs_to_scale(pair, digits):
    line, number = pair
    if number[2] or not number[1].isdigit():
        return False
    x, y = box_center(line)
    height = box_height(line)
    for other, match in digits:
        if match[2] or not match[1].isdigit() or abs(int(number[1]) - int(match[1])) != 1:
            continue
        ox, oy = box_center(other)
        if 0.6 * height <= box_height(other) <= 1.65 * height and max(abs(x - ox), abs(y - oy)) < 3 * height:
            return True
    return False


def dial_readings(lines, digits, panel):
    """Locate the tagged gear and look on the other side of the panel for a separate readout."""
    (left, _, right, _), mark_height = panel
    gear_labels = [line for line in lines if compact_text(line) in {"GEAR", "挡位", "档位"} and line["confidence"] >= 0.88]
    gear_options = []
    for label in gear_labels:
        lx, ly = box_center(label)
        for pair in digits:
            line, number = pair
            if number[2] or len(number[1]) != 1:
                continue
            x, y = box_center(line)
            height = box_height(line)
            if height >= 1.35 * box_height(label) and abs(x - lx) < 1.15 * height and abs(y - ly) < 0.55 * height:
                gear_options.append(pair)
    found = {}
    gear_position = None
    if len(gear_options) == 1:
        relative_x = (box_center(gear_options[0][0])[0] - left) / (right - left)
        gear_position = "left" if relative_x < 0.24 else "right" if relative_x > 0.76 else "center"
        found[gear_position] = gear_options[0]
    dial_xs = [
        box_center(line)[0] for line in lines if dashboard_mark(line) in {"gear", "rpm"}
        and left <= box_center(line)[0] <= right
    ]
    if not dial_xs:
        return found, gear_position
    dial_x = (median(dial_xs) - left) / (right - left)
    primary = {"left": [], "right": []}
    for pair in digits:
        line, _ = pair
        x, _ = box_center(line)
        relative_x = (x - left) / (right - left)
        if relative_x <= 0.39 and dial_x >= 0.46:
            position = "left"
        elif relative_x >= 0.61 and dial_x <= 0.54:
            position = "right"
        else:
            continue
        if position in found or box_height(line) < 1.5 * mark_height:
            continue
        if gear_position:
            gear = found[gear_position][0]
            if abs(box_center(gear)[0] - x) < 1.35 * box_height(gear):
                continue
        # A narrow vertical OCR box on a tachometer often joins several small printed ticks.
        if line["box"][2] - line["box"][0] >= 0.65 * box_height(line) and not belongs_to_scale(pair, digits):
            primary[position].append(pair)
    for position, candidates in primary.items():
        candidates.sort(key=lambda pair: box_height(pair[0]), reverse=True)
        if candidates and (len(candidates) == 1 or box_height(candidates[1][0]) < 0.7 * box_height(candidates[0][0])):
            found[position] = candidates[0]
    return found, gear_position


def centered_readings(digits, panel):
    (left, _, right, _), mark_height = panel
    width = right - left
    center_options = [
        pair for pair in digits if 0.22 <= (box_center(pair[0])[0] - left) / width <= 0.72
        and box_height(pair[0]) >= 1.4 * mark_height
    ]
    if not center_options:
        return {}
    center_options.sort(key=lambda pair: box_height(pair[0]), reverse=True)
    center, number = center_options[0]
    if len(center_options) > 1 and box_height(center_options[1][0]) >= 0.85 * box_height(center):
        return {}
    found = {"center": (center, number)}
    cx, cy = box_center(center)
    height = box_height(center)
    right_options = [
        pair for pair in digits if box_center(pair[0])[0] - cx >= 0.85 * height
        and abs(box_center(pair[0])[1] - cy) <= 0.52 * height
        and box_height(pair[0]) >= max(0.38 * height, 1.05 * mark_height)
    ]
    if len(right_options) == 1:
        found["right"] = right_options[0]
    return found


def panel_readings(lines, panel, *, dial=None):
    (left, top, right, bottom), mark_height = panel
    if dial is None:
        dial = has_dial(lines, panel)
    digits = []
    for line in lines:
        x, y = box_center(line)
        number = GAUGE_NUMBER.fullmatch(compact_text(line))
        if (number and line["confidence"] >= 0.90 and not line["weak_detail"]
                and top - mark_height <= y <= bottom + mark_height and left - mark_height <= x <= right + 2 * mark_height):
            digits.append((line, number))
    if dial:
        found, gear_position = dial_readings(lines, digits, panel)
    else:
        found, gear_position = centered_readings(digits, panel), None
    fields = {}
    for position, (line, number) in found.items():
        key = "display_reading_" + position
        unit = gauge_unit(line, number[2], lines)
        if unit == "%" and float(number[1]) > 100:
            continue
        fields[position] = {
            **line, "key": key, "base_key": key, "label": FIELD_LABELS[key], "value": number[1],
            "unit": unit, "position": position, "qualifier": "",
        }
        if position == gear_position:
            fields[position].update(semantic="gear", label="仪表挡位（待核对）", unit="")
    return fields


def has_dial(lines, panel):
    (left, top, right, bottom), margin = panel
    for line in lines:
        x, y = box_center(line)
        if left - margin <= x <= right + margin and top - margin <= y <= bottom + margin:
            if dashboard_mark(line) in {"rpm", "gear"}:
                return True
    return False


def ocr_lines(rows, grey, *, left=0, top=0, scale=1):
    import cv2
    import numpy as np

    lines = []
    for points, raw_text, confidence in rows or []:
        xs, ys = zip(*points)
        x0, y0 = max(0, left + round(min(xs) / scale)), max(0, top + round(min(ys) / scale))
        x1 = min(grey.shape[1], left + round(max(xs) / scale))
        y1 = min(grey.shape[0], top + round(max(ys) / scale))
        if x1 <= x0 or y1 <= y0:
            continue
        region = grey[y0:y1, x0:x1]
        dx = cv2.Sobel(region, cv2.CV_32F, 1, 0)
        dy = cv2.Sobel(region, cv2.CV_32F, 0, 1)
        horizontal, vertical = float(np.mean(dx * dx)), float(np.mean(dy * dy))
        # A single direction carrying >8× the orthogonal edge energy can erase decimal points.
        # This is an OCR review heuristic. Preserve the raw line for the owner's visual comparison.
        balance = min(horizontal, vertical) / max(1, horizontal, vertical)
        lines.append(
            {
                "text": str(raw_text)[:500],
                "confidence": round(float(confidence), 4),
                "box": [x0, y0, x1, y1],
                "weak_detail": balance < 0.125,
            }
        )
    return lines


def magnified_lines(engine, image, grey, box, scale):
    import cv2

    left, top, right, bottom = box
    crop = cv2.resize(image[top:bottom, left:right], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    rows, _ = engine(crop)
    return [line for line in ocr_lines(rows, grey, left=left, top=top, scale=scale) if not line["weak_detail"]]


def verify_local_unit(engine, image, grey, reading):
    """Recover small units without confusing a neighboring tile or trusting a unit alone."""
    left, top, right, bottom = reading["box"]
    height = box_height(reading)
    pad = round(0.53 * height)
    box = (max(0, left - pad), max(0, top - pad), min(grey.shape[1], right + pad), min(grey.shape[0], bottom + pad))
    scale = min(3.0, 840 / max(box[2] - box[0], box[3] - box[1]))
    crop_lines = magnified_lines(engine, image, grey, box, scale)
    cx, cy = box_center(reading)
    for line in crop_lines:
        x, y = box_center(line)
        match = GAUGE_NUMBER.fullmatch(compact_text(line))
        if (match and match[1] == reading["value"] and line["confidence"] >= 0.90
                and abs(x - cx) <= 0.3 * height and abs(y - cy) <= 0.3 * height):
            unit = gauge_unit(line, match[2], crop_lines)
            if unit in {"km/h", "%"} and not (unit == "%" and float(match[1]) > 100):
                return unit
    return ""


def read_document(image_bytes, engine):
    # All coordinates are pixels in the orientation-corrected image stored by the upload service.
    import cv2
    import numpy as np

    encoded = np.frombuffer(image_bytes, np.uint8)
    grey = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
    rows, _ = engine(image_bytes)
    lines = ocr_lines(rows, grey)
    clear = [line for line in lines if not line["weak_detail"]]
    fields = extract_fields(clear)
    panel = dashboard_bounds(clear)
    if panel is None:
        return lines, fields
    dial = has_dial(clear, panel)
    (x0, y0, x1, y1), height = panel
    margin = round(3 * height)
    left, top = max(0, x0 - margin), max(0, y0 - margin)
    right, bottom = min(grey.shape[1], x1 + margin), min(grey.shape[0], y1 + margin)
    scale = min(3.0, 1024 / max(right - left, bottom - top))
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    scans = [clear]
    if scale > 1.1:
        detail = magnified_lines(engine, image, grey, (left, top, right, bottom), scale)
        dial |= has_dial(detail, panel)
        scans.append(detail)
    views = [panel_readings(scan, panel, dial=dial) for scan in scans]
    for position in ("left", "center", "right"):
        readings = [view[position] for view in views if position in view]
        if not readings or len({item["value"] for item in readings}) != 1:
            continue
        reading = max(readings, key=lambda item: item["confidence"])
        units = {item["unit"] for item in readings if item["unit"]}
        if dial and "semantic" not in reading and not units:
            verified = verify_local_unit(engine, image, grey, reading)
            if verified:
                units.add(verified)
        fields.append({**reading, "unit": units.pop() if len(units) == 1 else ""})
    return lines, fields
