import hashlib
import json
from pathlib import Path

import pytest

from battery_demo import ingest

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
ANOMALY = str(SAMPLES / "frames_anomaly_a01_seed20261204.csv")
VERIFIED = {"origin": "固定种子仿真回放", "verified": True, "usage_scope": "演示与回归"}


def _write(tmp_path, text, name="source.csv", encoding="utf-8-sig"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


HEADER = "时间,电池编号,工况,电量(%),总压(V),电流(A),温度1,温度2,单体电压1,单体电压2,备注\n"
GOOD = "2026-12-04T08:00:00+08:00,A01,充电,37.0,47.229,3.209,24.153,24.417,3.6274,3.6300,x\n"


def test_sample_frames_map_automatically_and_pass_every_quality_check():
    report = ingest.preview(ANOMALY, source=VERIFIED)
    assert report["status"] == "ready" and report["status_reasons"] == []
    assert report["mapping"] == {
        "battery_id": "battery_id", "ts": "ts", "mode": "mode", "soc": "soc_pct",
        "pack_voltage": "pack_voltage_v", "current": "current_a",
        "temperature_1": "temp_1_c", "temperature_2": "temp_2_c", "temperature_3": "temp_3_c",
        "cell_voltage_01": "cell_01_v", "cell_voltage_13": "cell_13_v",
    } | {f"cell_voltage_{number:02d}": f"cell_{number:02d}_v" for number in range(1, 14)}
    assert report["unmapped_columns"] == [
        "scenario", "seed", "model", "batch", "firmware", "rule_version", "seq", "temp_max_c", "cell_spread_mv",
    ]
    assert report["file"]["columns"][:3] == ["scenario", "seed", "battery_id"]
    assert report["file"]["sha256"] == hashlib.sha256(open(ANOMALY, "rb").read()).hexdigest()
    quality = report["report"]
    assert (quality["rows"], quality["accepted"], quality["rejected"], quality["device_count"]) == (360, 360, 0, 1)
    assert (quality["first_ts"], quality["last_ts"], quality["duration_seconds"]) == (
        "2026-12-04T01:00:00Z", "2026-12-04T01:05:59Z", 359,
    )
    assert quality["sample_interval_seconds"] == {
        "min": 1.0, "median": 1.0, "max": 1.0, "histogram": {"<=1s": 359, "<=5s": 0, "<=60s": 0, ">60s": 0},
    }
    assert quality["duplicate_rate"] == 0 and quality["out_of_order_rows"] == 0
    assert quality["coverage"] == {
        "ts": 1.0, "battery_id": 1.0, "soc": 1.0, "pack_voltage": 1.0, "current": 1.0,
        "temperature": 1.0, "mode": 1.0, "cell_voltage": 1.0,
    }
    assert (quality["temperature_probes"], quality["cell_count"]) == (3, 13)


def test_gap_scenario_reports_the_missing_thirty_seconds():
    quality = ingest.preview(str(SAMPLES / "frames_gap_a01_seed20261204.csv"), source=VERIFIED)["report"]
    assert (quality["rows"], quality["accepted"]) == (330, 330)
    interval = quality["sample_interval_seconds"]
    assert (interval["min"], interval["median"], interval["max"]) == (1.0, 1.0, 31.0)
    assert interval["histogram"] == {"<=1s": 328, "<=5s": 0, "<=60s": 1, ">60s": 0}


def test_unverified_source_stays_in_the_import_area():
    report = ingest.preview(ANOMALY, source={"origin": "老师样例"})
    assert (report["status"], report["status_reasons"]) == ("unverified_source", ["source_unverified"])
    assert report["report"]["accepted"] == 360
    assert ingest.main([ANOMALY]) == 1 and ingest.main([ANOMALY, "--verified"]) == 0


def test_chinese_columns_and_offset_timestamps_are_normalized(tmp_path):
    rows = [GOOD] + [GOOD.replace("+08:00", "+08:01")] + [GOOD.replace("+08:00", "+08:02")]
    path = _write(tmp_path, HEADER + "".join(rows))
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "ready"
    assert report["mapping"] == {
        "ts": "时间", "battery_id": "电池编号", "mode": "工况", "soc": "电量(%)", "pack_voltage": "总压(V)",
        "current": "电流(A)", "temperature_1": "温度1", "temperature_2": "温度2",
        "cell_voltage_1": "单体电压1", "cell_voltage_2": "单体电压2",
    }
    assert report["unmapped_columns"] == ["备注"]
    frame = ingest.load_frames(path)[0]
    assert frame == {
        "source_row": 2, "battery_id": "A01", "ts": "2026-12-04T00:00:00Z", "mode": "charge", "soc": 37.0,
        "pack_voltage": 47.229, "current": 3.209, "temperatures": [24.153, 24.417],
        "cell_voltages": [3.6274, 3.63],
    }
    assert ingest.load_frames(path)[2]["source_row"] == 4


def test_spot_check_lists_raw_and_normalized_values_for_at_least_ten_rows():
    rows = ingest.spot_check(ANOMALY)
    assert len(rows) == 10
    assert [row["source_row"] for row in rows] == [2, 38, 74, 110, 146, 182, 218, 254, 290, 326]
    first = rows[0]
    assert (first["raw"]["soc_pct"], first["normalized"]["soc"]) == ("37.0", 37.0)
    assert first["normalized"]["temperatures"] == [24.153, 24.417, 24.279]
    assert first["raw"]["temp_2_c"] == "24.417" and first["normalized"]["cell_voltages"][12] == 3.638
    small = ingest.spot_check(str(SAMPLES / "frames_gap_a01_seed20261204.csv"), count=400)
    assert len(small) == 330


def test_problem_rows_are_rejected_with_reasons_and_row_numbers(tmp_path):
    bad = [
        GOOD.replace("37.0", "150"),                                      # SOC 超出范围
        GOOD.replace("3.209", "abc"),                                      # 电流不是数字
        GOOD.replace("24.417", ""),                                        # 缺温度探头 2
        GOOD,                                                              # 第一条正常行
        GOOD,                                                              # 与上一行键重复
        GOOD.replace("2026-12-04T08:00:00+08:00", "昨晚"),                   # 时间无法解析
        GOOD.replace("A01", ""),                                           # 缺电池编号
        GOOD.replace("2026-12-04T08:00:00+08:00", "2026-12-04T09:10:00+08:00"),
        GOOD.replace("2026-12-04T08:00:00+08:00", "2026-12-04T08:05:00+08:00"),  # 乱序
    ]
    path = _write(tmp_path, HEADER + "".join(bad))
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "needs_attention" and report["status_reasons"] == ["rejected_rows"]
    quality = report["report"]
    assert (quality["rows"], quality["accepted"], quality["rejected"]) == (9, 3, 6)
    assert quality["rejected_rows"] == [
        {"row": 2, "reasons": ["out_of_range_soc"]},
        {"row": 3, "reasons": ["invalid_current"]},
        {"row": 4, "reasons": ["missing_temperature"]},
        {"row": 6, "reasons": ["duplicate_key"]},
        {"row": 7, "reasons": ["invalid_ts"]},
        {"row": 8, "reasons": ["missing_battery_id"]},
    ]
    assert quality["duplicate_count"] == 1 and quality["duplicate_rate"] == 0.1111
    assert quality["rejected_by_reason"] == {
        "out_of_range_soc": 1, "invalid_current": 1, "missing_temperature": 1, "duplicate_key": 1,
        "invalid_ts": 1, "missing_battery_id": 1,
    }
    assert quality["coverage"]["soc"] == round(3 / 9, 4)
    assert quality["coverage"]["temperature"] == round(3 / 9, 4)
    assert quality["out_of_order_rows"] == 1


def test_duplicates_are_counted_and_keep_the_first_row(tmp_path):
    path = _write(tmp_path, HEADER + GOOD * 3 + GOOD.replace("37.0", "38.0") + GOOD)
    quality = ingest.preview(path, source=VERIFIED)["report"]
    assert (quality["rows"], quality["accepted"], quality["rejected"]) == (5, 1, 4)
    assert quality["duplicate_count"] == 4 and quality["duplicate_rate"] == 0.8
    assert [item["row"] for item in quality["rejected_rows"]] == [3, 4, 5, 6]
    assert quality["coverage"]["soc"] == 0.2


def test_missing_cell_voltage_leaves_the_spread_unknown(tmp_path):
    header = HEADER.replace("单体电压1,单体电压2,", "")
    path = _write(tmp_path, header + GOOD.replace("3.6274,3.6300,", ""))
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "ready"
    assert report["report"]["coverage"]["cell_voltage"] is None
    assert report["report"]["cell_count"] == 0
    assert ingest.load_frames(path)[0]["cell_voltages"] is None


def test_missing_required_column_blocks_the_import(tmp_path):
    path = _write(tmp_path, HEADER.replace("电流(A),", "") + GOOD)
    report = ingest.preview(path, source=VERIFIED)
    assert (report["status"], report["missing_required"]) == ("blocked", ["current"])
    assert report["status_reasons"] == [
        "missing_required_columns", "rejected_rows", "no_accepted_rows",
    ]
    assert report["report"]["rejected_by_reason"]["missing_current"] == 1
    empty = _write(tmp_path, HEADER, name="empty.csv")
    assert ingest.preview(empty, source=VERIFIED)["status_reasons"] == ["no_accepted_rows"]
    assert ingest.main([str(path), "--verified"]) == 1
    assert ingest.main([str(path), "--verified", "--json"]) == 1


def test_explicit_mapping_overrides_the_guess_and_unknown_columns_are_reported(tmp_path):
    header = "记录时间,设备编号,SOC,压,流,温度1,单体电压1,备注\n"
    values = "2026-12-04T08:00:00+08:00,A01,37.0,47.229,3.209,24.153,3.6274,x\n"
    path = _write(tmp_path, header + values)
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "blocked" and report["missing_required"] == ["pack_voltage", "current"]
    assert report["mapping"]["ts"] == "记录时间" and report["mapping"]["soc"] == "SOC"
    assert {"压", "流", "备注"} <= set(report["unmapped_columns"])
    report = ingest.preview(path, source=VERIFIED, mapping={"pack_voltage": "压", "current": "流"})
    assert report["status"] == "ready"
    assert (report["mapping"]["pack_voltage"], report["mapping"]["current"]) == ("压", "流")
    assert report["unmapped_columns"] == ["备注"]
    assert report["report"]["temperature_probes"] == 1 and report["report"]["cell_count"] == 1
    with pytest.raises(ingest.IngestError, match="不存在的列"):
        ingest.preview(path, mapping={"soc": "没有这一列"})


def test_two_columns_for_one_field_are_reported_as_a_conflict(tmp_path):
    header = "时间,电池编号,工况,状态,电量(%),总压(V),电流(A),温度1\n"
    path = _write(tmp_path, header + "2026-12-04T08:00:00+08:00,A01,充电,充电,37.0,47.229,3.209,24.153\n")
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "needs_attention" and report["status_reasons"] == ["mapping_conflicts"]
    assert report["conflicting_columns"] == ["状态"] and report["mapping"]["mode"] == "工况"


def test_naive_timestamps_are_reported_and_excel_is_not_read_yet(tmp_path):
    path = _write(tmp_path, HEADER + GOOD.replace("T08:00:00+08:00", " 08:00:00"))
    report = ingest.preview(path, source=VERIFIED)
    assert report["report"]["naive_timestamp_rows"] == 1
    assert (report["status"], report["status_reasons"]) == ("needs_attention", ["naive_timestamps"])
    excel = tmp_path / "source.xlsx"
    excel.write_bytes(b"PK\x03\x04")
    with pytest.raises(ingest.IngestError, match="Excel"):
        ingest.preview(excel)
    assert ingest.main([str(excel), "--json"]) == 2


def test_gb18030_encoded_file_is_read(tmp_path):
    path = _write(tmp_path, HEADER + GOOD, encoding="gb18030")
    report = ingest.preview(path, source=VERIFIED)
    assert report["file"]["encoding"] == "gb18030" and report["status"] == "ready"


def test_cli_prints_a_json_report(tmp_path, capsys):
    assert ingest.main([ANOMALY, "--verified", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == "battery.import.preview.v1"
    assert "frames" not in report and "rejected_rows" in report["report"]


def _unit_file(tmp_path, name, header, rows):
    return _write(tmp_path, header + "".join(rows), name=name)


BASE_HEADER = "时间,电池编号,工况,电量(%),总压(V),{current},温度1,温度2,单体电压1{cell},单体电压2{cell},备注\n"
BASE_ROW = "2026-12-04T08:00:00+08:00,A01,充电,37.0,47.229,{current},24.153,24.417,{cell1},{cell2},x\n"


def test_units_in_column_names_are_converted_and_other_units_need_confirmation(tmp_path):
    def file(name, current, cells, value, cell_values):
        return _unit_file(
            tmp_path, name,
            BASE_HEADER.format(current=current, cell=cells),
            [BASE_ROW.format(current=value, cell1=cell_values[0], cell2=cell_values[1])],
        )

    milli = file("milli.csv", "电流(mA)", "(mV)", "3209", ("3627.4", "3630.0"))
    report = ingest.preview(milli, source=VERIFIED)
    assert report["status"] == "ready" and report["unconfirmed_units"] == {}
    assert report["units"]["电流(mA)"] == {"field": "current", "unit": "mA", "factor": 0.001}
    assert report["units"]["总压(V)"] == {"field": "pack_voltage", "unit": "V", "factor": 1.0}
    frame = ingest.load_frames(milli)[0]
    assert frame["current"] == 3.209 and frame["cell_voltages"] == [3.6274, 3.63]

    ampere = file("ampere.csv", "电流(A)", "", "3.209", ("3.6274", "3.6300"))
    assert ingest.load_frames(ampere)[0]["current"] == 3.209
    assert ingest.preview(ampere, source=VERIFIED)["units"]["电流(A)"]["unit"] == "A"

    # The range is checked after conversion: 250000 mA is 250 A and is out of range either way.
    heavy = file("heavy.csv", "电流(mA)", "(mV)", "250000", ("3627.4", "3630.0"))
    assert ingest.preview(heavy, source=VERIFIED)["report"]["rejected_by_reason"] == {"out_of_range_current": 1}

    kilo = file("kilo.csv", "电流(kA)", "(mV)", "3.209", ("3627.4", "3630.0"))
    report = ingest.preview(kilo, source=VERIFIED)
    assert report["status"] == "blocked"
    assert report["status_reasons"] == ["unconfirmed_units", "rejected_rows", "no_accepted_rows"]
    assert report["unconfirmed_units"] == {"current": "电流(kA)"}
    assert report["report"]["rejected_by_reason"] == {"unconfirmed_unit_current": 1}
    assert report["report"]["coverage"]["current"] == 0 and ingest.load_frames(kilo) == []

    confirmed = ingest.preview(kilo, source=VERIFIED, units={"current": "A"})
    assert confirmed["status"] == "ready" and confirmed["unconfirmed_units"] == {}
    assert confirmed["units"]["电流(kA)"] == {"field": "current", "unit": "A", "factor": 1.0}
    assert ingest.load_frames(kilo, units={"current": "A"})[0]["current"] == 3.209
    assert ingest.load_frames(kilo, units={"current": "mA"})[0]["current"] == 0.003209
    with pytest.raises(ingest.IngestError, match="不支持单位 kA"):
        ingest.preview(kilo, source=VERIFIED, units={"current": "kA"})
    with pytest.raises(ingest.IngestError, match="没有单位"):
        ingest.preview(kilo, source=VERIFIED, units={"mode": "A"})


def test_fractional_second_timestamps_keep_milliseconds_everywhere(tmp_path):
    early = BASE_ROW.format(current="3.209", cell1="3.6274", cell2="3.6300").replace("08:00:00", "08:00:00.100")
    late = early.replace("08:00:00.100", "08:00:00.800")
    path = _unit_file(tmp_path, "fraction.csv", BASE_HEADER.format(current="电流(A)", cell=""), [early, late])
    frames = ingest.load_frames(path)
    assert [frame["ts"] for frame in frames] == ["2026-12-04T00:00:00.100Z", "2026-12-04T00:00:00.800Z"]
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "ready"
    quality = report["report"]
    assert (quality["first_ts"], quality["last_ts"], quality["duration_seconds"]) == (
        "2026-12-04T00:00:00.100Z", "2026-12-04T00:00:00.800Z", 0.7,
    )
    interval = quality["sample_interval_seconds"]
    assert (interval["min"], interval["median"], interval["max"]) == (0.7, 0.7, 0.7)
    assert interval["histogram"] == {"<=1s": 1, "<=5s": 0, "<=60s": 0, ">60s": 0}

    # Two samples inside the same millisecond are the same key: the second is a duplicate.
    same = _unit_file(
        tmp_path, "same.csv", BASE_HEADER.format(current="电流(A)", cell=""),
        [early, early.replace("08:00:00.100", "08:00:00.1004")],
    )
    quality = ingest.preview(same, source=VERIFIED)["report"]
    assert (quality["accepted"], quality["rejected"]) == (1, 1)
    assert quality["rejected_rows"] == [{"row": 3, "reasons": ["duplicate_key"]}]


def test_single_probe_mapped_by_hand_becomes_the_first_probe(tmp_path):
    path = _write(tmp_path, "时间,电池编号,电量(%),总压(V),电流(A),探头\n2026-12-04T08:00:00+08:00,A01,37.0,47.229,3.209,25\n")
    report = ingest.preview(path, source=VERIFIED, mapping={"temperature": "探头"})
    assert report["status"] == "ready" and report["missing_required"] == []
    assert report["mapping"]["temperature_1"] == "探头" and report["unmapped_columns"] == []
    assert report["report"]["temperature_probes"] == 1
    assert report["report"]["coverage"]["temperature"] == 1.0
    assert ingest.load_frames(path, mapping={"temperature": "探头"})[0]["temperatures"] == [25.0]
    assert ingest.preview(path, source=VERIFIED)["status"] == "blocked"


def test_overriding_one_column_settles_its_conflict(tmp_path):
    header = "时间,电池编号,工况,状态,电量(%),总压(V),电流(A),温度1\n"
    path = _write(tmp_path, header + "2026-12-04T08:00:00+08:00,A01,充电,充电,37.0,47.229,3.209,24.153\n")
    report = ingest.preview(path, source=VERIFIED, mapping={"mode": "状态"})
    assert (report["status"], report["status_reasons"], report["conflicting_columns"]) == ("ready", [], [])
    assert report["mapping"]["mode"] == "状态" and report["unmapped_columns"] == ["工况"]
    with pytest.raises(ingest.IngestError, match="未知的字段"):
        ingest.preview(path, mapping={"firmware": "状态"})


def test_a_record_with_a_quoted_line_break_counts_once(tmp_path):
    text = (
        '时间,电池编号,电量(%),总压(V),电流(A),温度1,备注\n'
        '2026-12-04T08:00:00+08:00,A01,37.0,47.229,3.209,24.153,"第一行\n第二行"\n'
    )
    path = _write(tmp_path, text)
    report = ingest.preview(path, source=VERIFIED)
    assert report["status"] == "ready"
    quality = report["report"]
    assert (quality["rows"], quality["lines"], quality["accepted"], quality["rejected"]) == (1, 3, 1, 0)
    assert quality["coverage"]["soc"] == 1.0 and quality["duplicate_rate"] == 0
    assert ingest.load_frames(path)[0]["source_row"] == 2
    assert [item["source_row"] for item in ingest.spot_check(path)] == [2]


def test_cli_text_mode_prints_the_spot_check(capsys):
    assert ingest.main([str(SAMPLES / "frames_gap_a01_seed20261204.csv"), "--verified", "--spot-check"]) == 0
    out = capsys.readouterr().out
    assert "抽样对账 10 行" in out and out.count("  第 ") == 10
    assert "第 2 行" in out and "soc_pct: 37.0 → 37.0" in out and "temp_2_c 24.417" in out
    capsys.readouterr()
    assert ingest.main([str(SAMPLES / "frames_gap_a01_seed20261204.csv"), "--verified"]) == 0
    assert "抽样对账" not in capsys.readouterr().out
