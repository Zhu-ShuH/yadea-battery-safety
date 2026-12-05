"""Dashboard boxes are in the original photograph, including for the magnified screen pass."""

import pytest

from battery_demo.label_ocr import dashboard_bounds, panel_readings, read_document


def screen(*, offset=(0, 0), scale=1, right_unit="W%", speed_unit="km/h"):
    values = [
        ("08:41", (10, 10, 60, 24)), ("READY", (100, 10, 144, 24)),
        ("POWER", (188, 39, 232, 51)), ("ODO331km", (200, 122, 255, 136)),
        ("031", (96, 45, 145, 85)), ("64", (188, 58, 222, 81)),
        (speed_unit, (103, 86, 139, 98)), (right_unit, (195, 83, 219, 96)),
        ("73%", (100, 117, 130, 131)), ("258", (31, 62, 60, 82)),
    ]
    return [
        {"text": text, "confidence": 0.98, "weak_detail": False,
         "box": [round(value * scale) + offset[i % 2] for i, value in enumerate(box)]}
        for text, box in values
    ]


@pytest.mark.parametrize("offset, scale", [((0, 0), 1), ((610, 390), 0.65), ((45, 55), 1.8)])
def test_units_stay_with_their_readout_in_different_parts_of_a_photo(offset, scale):
    lines = screen(offset=offset, scale=scale)
    result = panel_readings(lines, dashboard_bounds(lines))
    assert result["center"]["value"] == "031"
    assert result["center"]["unit"] == "km/h"
    assert result["center"]["box"] == lines[4]["box"]
    assert result["right"]["value"] == "64"
    assert result["right"]["position"] == "right"
    assert result["right"]["unit"] == ""
    assert result["right"]["base_key"] == "display_reading_right"


def test_percent_requires_a_legible_local_unit_and_does_not_assign_battery_meaning():
    lines = screen(right_unit="％", speed_unit="k?/h")
    result = panel_readings(lines, dashboard_bounds(lines))
    assert result["center"]["unit"] == ""
    assert (result["right"]["key"], result["right"]["unit"]) == ("display_reading_right", "%")
    lines[7]["confidence"] = 0.6
    assert panel_readings(lines, dashboard_bounds(lines))["right"]["unit"] == ""
    lines[5]["confidence"] = 0.75
    assert "right" not in panel_readings(lines, dashboard_bounds(lines))


def test_nameplate_numbers_unrelated_text_and_ambiguous_primary_readout_are_not_gauges():
    rows = screen()
    assert dashboard_bounds(rows[4:6]) is None
    label = [{**row, "text": text} for row, text in zip(rows, ["POWER", "INPUT", "OUTPUT", "73%", "031", "64"])]
    assert dashboard_bounds(label) is None
    rows.append({**rows[4], "text": "02", "box": [151, 42, 188, 82]})
    assert panel_readings(rows, dashboard_bounds(rows)) == {}


def test_detail_pass_maps_boxes_back_and_rejects_disagreement_between_the_two_views():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    original = screen(offset=(450, 210))
    (x0, y0, x1, y1), height = dashboard_bounds(original)
    margin = round(3 * height)
    left, top = x0 - margin, y0 - margin
    scale = min(3, 1024 / max(x1 - x0 + 2 * margin, y1 - y0 + 2 * margin))

    def rows(lines, x=0, y=0, factor=1):
        for line in lines:
            l, t, r, b = line["box"]
            points = [[(u - x) * factor, (v - y) * factor] for u, v in [(l, t), (r, t), (r, b), (l, b)]]
            yield points, line["text"], line["confidence"]

    def engine(data):
        if isinstance(data, bytes):
            return list(rows(original)), None
        assert abs(data.shape[1] - (x1 - x0 + 2 * margin) * scale) <= 1
        detail = [dict(line) for line in original]
        detail[5]["text"] = "84"  # Both OCR passes are confident about conflicting digits.
        return list(rows(detail, left, top, scale)), None

    grey = np.random.default_rng(3).integers(0, 256, (650, 1024), dtype=np.uint8)
    _, fields = read_document(cv2.imencode(".png", grey)[1].tobytes(), engine)
    assert [(field["value"], field["unit"], field["box"]) for field in fields] == [
        ("031", "km/h", original[4]["box"])
    ]


def tachometer(*, label="Gear", primary="124", unit="km/h"):
    # The gear is deliberately taller than the separate left readout. Several ticks
    # lie on the same baseline as these two readouts.
    values = [
        ("TRIP A", (20, 146, 89, 163)), ("RPM×1000", (286, 142, 358, 162)),
        ("12:03", (285, 23, 333, 44)), ("SPORT", (94, 61, 139, 77)),
        (primary, (16, 53, 89, 100)), (unit, (20, 96, 50, 109)),
        (label, (189, 86, 216, 102)), ("4", (218, 63, 257, 121)),
        ("8", (176, 45, 188, 61)), ("9", (191, 30, 203, 48)),
        ("10", (211, 25, 235, 44)), ("13", (291, 79, 315, 99)), ("14", (286, 103, 314, 123)),
    ]
    return [{"text": text, "box": list(box), "confidence": 0.99, "weak_detail": False} for text, box in values]


def test_left_speed_and_labelled_gear_ignore_the_surrounding_tachometer_scale():
    lines = tachometer()
    readings = panel_readings(lines, dashboard_bounds(lines))
    assert set(readings) == {"left", "center"}
    assert (readings["left"]["value"], readings["left"]["unit"]) == ("124", "km/h")
    assert readings["center"]["semantic"] == "gear"
    assert (readings["center"]["value"], readings["center"]["unit"]) == ("4", "")
    assert readings["center"]["box"] == lines[7]["box"]


@pytest.mark.parametrize("label", ["Ger", "LEVEL"])
def test_missing_gear_label_and_unclear_speed_unit_are_not_inferred(label):
    lines = tachometer(label=label, unit="km?")
    readings = panel_readings(lines, dashboard_bounds(lines))
    assert set(readings) == {"left"}
    assert readings["left"]["unit"] == ""
    # Even a correctly spelled label cannot assign a remote tick or gear.
    lines[6].update(text="GEAR", box=[329, 4, 362, 20])
    assert "center" not in panel_readings(lines, dashboard_bounds(lines))


def test_a_series_of_neighboring_tachometer_ticks_is_not_a_second_readout():
    lines = tachometer(primary="11", unit="")
    lines.append({**lines[4], "text": "12", "box": [98, 68, 132, 98]})
    readings = panel_readings(lines, dashboard_bounds(lines))
    assert set(readings) == {"center"}
    lines[6]["confidence"] = 0.60
    assert panel_readings(lines, dashboard_bounds(lines)) == {}


@pytest.mark.parametrize("mirrored", [False, True])
def test_positions_follow_the_panel_even_when_gear_is_off_center(mirrored):
    lines = tachometer()
    for index in (6, 7):
        x0, y0, x1, y1 = lines[index]["box"]
        lines[index]["box"] = [x0 + 89, y0, x1 + 89, y1]
    if mirrored:
        for line in lines:
            x0, y0, x1, y1 = line["box"]
            line["box"] = [400 - x1, y0, 400 - x0, y1]
    result = panel_readings(lines, dashboard_bounds(lines))
    speed, gear = ("right", "left") if mirrored else ("left", "right")
    assert set(result) == {"left", "right"}
    assert (result[speed]["value"], result[speed]["unit"]) == ("124", "km/h")
    assert result[gear]["semantic"] == "gear"
    assert result[gear]["position"] == gear
