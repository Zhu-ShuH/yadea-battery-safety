import csv
import io
import json
from pathlib import Path

import pytest

from battery_demo import engine, sample_export

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
SEED = engine.DEFAULT_SEED


def _rows(kind, scenario):
    name = f"{kind}_{scenario}_a01_seed{SEED}.csv"
    return list(csv.DictReader(io.StringIO(SAMPLES.joinpath(name).read_text(encoding="utf-8"))))


def test_committed_samples_match_the_current_engine():
    assert sample_export.verify(directory=SAMPLES) == []
    assert sample_export.main(["--check", "--out", str(SAMPLES)]) == 0


def test_check_reports_tampered_files(tmp_path):
    for name in SAMPLES.iterdir():
        (tmp_path / name.name).write_bytes(name.read_bytes())
    target = tmp_path / f"windows_anomaly_a01_seed{SEED}.csv"
    target.write_text(target.read_text(encoding="utf-8").replace(",yellow\n", ",none\n"), encoding="utf-8")
    assert sample_export.verify(directory=tmp_path) == [f"changed  {target.name}"]
    assert sample_export.main(["--check", "--out", str(tmp_path)]) == 1


def test_a01_marks_yellow_at_window_five_and_red_at_window_six():
    windows = _rows("windows", "anomaly")
    assert [row["signal"] for row in windows] == ["none"] * 4 + ["yellow"] + ["red"] * 7
    yellow, red = windows[4], windows[5]
    assert (yellow["window_no"], yellow["start_seq"], yellow["end_seq"]) == ("5", "120", "150")
    assert (float(yellow["slope_c_per_min"]), float(yellow["spread_mv"])) == (2.038, 33.75)
    assert (yellow["temperature_streak"], yellow["spread_streak"], yellow["red_streak"]) == ("2", "2", "2")
    assert (red["window_no"], red["start_seq"], red["end_seq"]) == ("6", "150", "180")
    assert (float(red["slope_c_per_min"]), float(red["spread_mv"])) == (3.318, 47.45)
    assert (red["temperature_streak"], red["spread_streak"], red["red_streak"]) == ("3", "3", "3")
    for row in windows:
        assert float(row["slope_limit_c_per_min"]) == 1.23 and float(row["spread_limit_mv"]) == 20.0
        assert row["rule_version"] == engine.DEFAULT_RULE and row["data_status"] == "valid"
        assert row["end_seq"] == str(int(row["start_seq"]) + engine.WINDOW_SECONDS)


def test_window_five_is_the_first_to_cross_both_limits():
    windows = _rows("windows", "anomaly")
    assert all(float(row["slope_c_per_min"]) <= 1.23 for row in windows[:3])
    assert all(float(row["spread_mv"]) <= 20.0 for row in windows[:3])
    assert windows[3]["signal"] == "none" and windows[3]["red_streak"] == "1"


def test_normal_charging_and_spike_have_no_alerts():
    for scenario in ("normal", "spike"):
        windows = _rows("windows", scenario)
        assert all(row["signal"] == "none" for row in windows)
        assert all(row["data_status"] == "valid" for row in windows)
        assert len(_rows("frames", scenario)) == engine.TOTAL_WINDOWS * engine.WINDOW_SECONDS
    normal = _rows("windows", "normal")
    assert [row["mode"] for row in normal] == ["idle"] + ["charge"] * 10 + ["idle"]
    spike = _rows("frames", "spike")
    peak = next(row for row in spike if row["seq"] == "135")
    quiet = next(row for row in spike if row["seq"] == "134")
    assert float(peak["temp_max_c"]) - float(quiet["temp_max_c"]) > 3
    assert float(peak["cell_spread_mv"]) - float(quiet["cell_spread_mv"]) > 40


def test_gap_after_red_keeps_the_alert_and_flags_insufficient_data():
    windows = _rows("windows", "gap")
    assert windows[5]["signal"] == "red" and windows[6]["signal"] == "red"
    gap = windows[7]
    assert (gap["window_no"], gap["valid"], gap["valid_count"], gap["data_status"]) == ("8", "0", "0", "insufficient")
    assert gap["mode"] == "unknown" and gap["first_sample_ts"] == gap["last_sample_ts"] == ""
    assert gap["reason_codes"] == "insufficient_telemetry" and gap["signal"] == "none"
    assert gap["red_streak"] == "0" and gap["slope_c_per_min"] == ""
    after = windows[8]
    assert after["signal"] == "none" and after["red_streak"] == "1"
    # The window signal restarts after the gap; the event risk does not.
    assert [row["signal"] for row in windows] == ["none"] * 4 + ["yellow", "red", "red", "none", "none", "yellow", "red", "red"]
    assert [row["event_risk"] for row in windows] == ["normal"] * 4 + ["yellow"] + ["red"] * 7
    assert [_rows("windows", "anomaly")[i]["event_risk"] for i in range(12)] == ["normal"] * 4 + ["yellow"] + ["red"] * 7
    for scenario in ("normal", "spike"):
        assert {row["event_risk"] for row in _rows("windows", scenario)} == {"normal"}
    assert after["reason_codes"] == "temperature_rise|cell_voltage_spread"
    frames = _rows("frames", "gap")
    assert len(frames) == engine.TOTAL_WINDOWS * engine.WINDOW_SECONDS - engine.WINDOW_SECONDS
    assert not [row for row in frames if 210 <= int(row["seq"]) < 240]
    assert [int(row["seq"]) for row in frames] == sorted(int(row["seq"]) for row in frames)


def test_truth_stays_in_its_own_file():
    truth = json.loads(SAMPLES.joinpath(f"truth_labels_seed{SEED}.json").read_text(encoding="utf-8"))
    for scenario in ("fleet", "anomaly", "gap"):
        assert truth["scenarios"][scenario]["labels"]["A01"] == {
            "onset_seq": 90, "severe_seq": 225,
            "onset_ts": "2026-12-04T01:01:30Z", "severe_ts": "2026-12-04T01:03:45Z",
        }
    assert len(truth["scenarios"]["fleet"]["labels"]) == 6
    case = truth["prediction_regression_case"]
    assert (case["window_end_seq"], case["anchor_seq"], case["label"]) == (120, 225, "positive")
    assert case["evidence_window_indexes"] == [1, 2, 3] and case["evidence_all_valid_charge"] is True
    assert [item["mean_lead_seconds"] for item in truth["offline_evaluation"]] == [75] * 4
    for kind in ("frames", "windows"):
        for row in _rows(kind, "anomaly")[:1]:
            assert not [name for name in row if name.startswith(("onset", "severe", "truth"))]


def test_frontend_handoff_files_carry_no_injection_anchors():
    """Everything except truth_labels is read by the frontend, so it may only hold what the interface shows."""
    text = "".join(
        path.read_text(encoding="utf-8") for path in SAMPLES.iterdir()
        if not path.name.startswith("truth_labels")
    )
    for word in ("injection", "severe", "onset", "offline", "lead_seconds", "delay_seconds"):
        assert word not in text, word
    manifest = json.loads(SAMPLES.joinpath("manifest.json").read_text(encoding="utf-8"))
    assert [item["sim_seconds"] for item in manifest["a01_timeline"]] == [150, 180]
    assert manifest["expected"]["gap"]["risk_by_window"] == ["normal"] * 4 + ["yellow"] + ["red"] * 7
    # The anchors themselves stay in the offline file.
    truth = json.loads(SAMPLES.joinpath(f"truth_labels_seed{SEED}.json").read_text(encoding="utf-8"))
    assert truth["scenarios"]["anomaly"]["labels"]["A01"]["severe_seq"] == 225


def test_manifest_records_the_markers_and_hashes():
    manifest = json.loads(SAMPLES.joinpath("manifest.json").read_text(encoding="utf-8"))
    assert manifest["source"] == "simulation" and manifest["seed"] == SEED
    expected = manifest["expected"]
    assert (expected["anomaly"]["first_yellow_window_no"], expected["anomaly"]["first_red_window_no"]) == (5, 6)
    assert (expected["normal"]["alerts"], expected["spike"]["alerts"]) == (0, 0)
    assert (expected["gap"]["first_red_window_no"], expected["gap"]["insufficient_window_nos"]) == (6, [8])
    assert [(item["sim_seconds"], item["record"]) for item in manifest["a01_timeline"]] == [
        (150, "window_5_end_yellow"), (180, "window_6_end_red"),
    ]
    assert manifest["sampling"]["temperature_probes"] == 3 and manifest["sampling"]["cell_count"] == 13
    assert "evaluation" not in manifest
    fleet = list(csv.DictReader(io.StringIO(SAMPLES.joinpath(f"fleet_summary_seed{SEED}.csv").read_text(encoding="utf-8"))))
    assert {row["final_risk"] for row in fleet} == {"normal", "red"}
    assert sum(row["final_risk"] == "red" and row["batch"] == "A" for row in fleet) == 5
    assert sum(row["final_risk"] == "red" and row["batch"] == "B" for row in fleet) == 1
    for entry in manifest["files"]:
        data = SAMPLES.parent.parent.joinpath(entry["path"]).read_bytes()
        assert sample_export._digest(data) == entry["sha256"]
        if entry["path"].endswith(".csv"):
            assert entry["rows"] == len(data.decode("utf-8").splitlines()) - 1
    checksums = SAMPLES.joinpath("SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert {line.split(" *")[1] for line in checksums} == {entry["path"] for entry in manifest["files"]}


def test_another_seed_changes_the_data_but_not_the_layout():
    documents, manifest = sample_export.build(seed=20280131)
    reference, _ = sample_export.build()
    name = f"windows_anomaly_a01_seed20280131.csv"
    assert documents[name].splitlines()[0] == reference[f"windows_anomaly_a01_seed{SEED}.csv"].splitlines()[0]
    assert documents[name].splitlines()[1:] != reference[f"windows_anomaly_a01_seed{SEED}.csv"].splitlines()[1:]
    truth = json.loads(documents[f"truth_labels_seed20280131.json"])
    assert [item["detected"] for item in truth["offline_evaluation"]] == [6, 6, 6, 6]
    assert truth["scenarios"]["anomaly"]["labels"]["A01"] != json.loads(
        reference[f"truth_labels_seed{SEED}.json"]
    )["scenarios"]["anomaly"]["labels"]["A01"]


def test_rejects_non_integer_seed():
    with pytest.raises(ValueError):
        sample_export.build(seed=True)


def test_seed_range_is_the_one_the_replay_api_accepts():
    import os
    import tempfile

    from fastapi.testclient import TestClient

    from battery_demo.app import create_app

    boundaries = (0, 2**32 - 1)
    for seed in boundaries:
        documents, manifest = sample_export.build(seed=seed)
        assert manifest["seed"] == seed and f"windows_anomaly_a01_seed{seed}.csv" in documents
    for seed in (-1, 2**32, -(2**31)):
        with pytest.raises(ValueError, match="between 0 and 4294967295"):
            sample_export.build(seed=seed)
        with pytest.raises(ValueError):
            sample_export.verify(seed=seed, directory=SAMPLES)
    for text in ("-1", "4294967296", "abc"):
        with pytest.raises(SystemExit) as stopped:
            sample_export.main(["--seed", text, "--out", os.path.join(tempfile.mkdtemp(), "x")])
        assert stopped.value.code == 2

    with TestClient(create_app(os.path.join(tempfile.mkdtemp(), "replay.sqlite3"), auto_tick=False)) as client:
        for seed in boundaries:
            assert client.post("/api/battery/replays", json={"scenario": "anomaly", "seed": seed}).status_code in (200, 201)
        for seed in (-1, 2**32):
            assert client.post("/api/battery/replays", json={"scenario": "anomaly", "seed": seed}).status_code == 422


def test_event_risk_equals_the_replay_api_severity_in_every_window():
    import os
    import tempfile

    from fastapi.testclient import TestClient

    from battery_demo.app import create_app

    with TestClient(create_app(os.path.join(tempfile.mkdtemp(), "replay.sqlite3"), auto_tick=False)) as client:
        for scenario in ("anomaly", "gap", "normal", "spike"):
            exported = _rows("windows", scenario)
            replay_id = client.post(
                "/api/battery/replays", json={"scenario": scenario, "seed": SEED}
            ).json()["id"]
            for index, row in enumerate(exported):
                client.post(f"/api/battery/replays/{replay_id}/control", json={"action": "step"})
                state = client.get(
                    "/api/battery/state", params={"replay_id": replay_id, "battery_id": "A01"}
                ).json()
                pack = state["packs"][0]
                assert (pack["severity"], pack["data_status"]) == (row["event_risk"], row["data_status"]), (
                    scenario, index + 1, pack, row
                )
                if row["data_status"] == "insufficient":
                    assert (state["counts"]["red"], state["counts"]["open_tickets"]) == (1, 1)
                    assert state["selected"]["latest"]["reason_codes"] == ["insufficient_telemetry"]


def test_export_copes_with_a_rule_that_never_raises_red(monkeypatch):
    # Raise the legal voltage-spread limit so the detector confirms the temperature signal only.
    limits = engine._calibrated_limits()
    monkeypatch.setattr(engine, "_calibrated_limits", lambda: (limits[0], 20000.0))
    documents, manifest = sample_export.build()
    name = f"windows_anomaly_a01_seed{SEED}.csv"
    rows = list(csv.DictReader(io.StringIO(documents[name].decode("utf-8"))))
    assert "red" not in [row["signal"] for row in rows] and "yellow" in [row["signal"] for row in rows]
    assert "red" not in [row["event_risk"] for row in rows]
    assert manifest["expected"]["anomaly"] == {
        "first_yellow_window_no": 5, "first_red_window_no": None,
        "yellow_evidence": manifest["expected"]["anomaly"]["yellow_evidence"], "red_evidence": None,
    }
    assert [item["record"] for item in manifest["a01_timeline"]] == ["window_5_end_yellow"]


def test_check_covers_the_manifest_itself(tmp_path):
    for name in SAMPLES.iterdir():
        (tmp_path / name.name).write_bytes(name.read_bytes())
    assert sample_export.verify(directory=tmp_path) == []
    manifest_path = tmp_path / "manifest.json"
    original = manifest_path.read_text(encoding="utf-8")
    manifest = json.loads(original)

    manifest_path.unlink()
    assert sample_export.verify(directory=tmp_path) == ["missing  manifest.json"]
    assert sample_export.main(["--check", "--out", str(tmp_path)]) == 1

    for edit, field in (
        (lambda document: document.update(seed=1), "seed"),
        (lambda document: document.update(rule_version="battery-rules-v2-candidate"), "rule_version"),
        (lambda document: document["expected"]["anomaly"].update(first_yellow_window_no=4), "expected"),
        (lambda document: document["files"][0].update(sha256="0" * 64), "files"),
        (lambda document: document["generator"].update(engine_sha256="0" * 64), "generator.engine_sha256"),
    ):
        edited = json.loads(original)
        edit(edited)
        manifest_path.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")
        problems = sample_export.verify(directory=tmp_path)
        assert len(problems) == 1 and problems[0].startswith("manifest  ") and problems[0].endswith(field), problems
        assert sample_export.main(["--check", "--out", str(tmp_path)]) == 1

    # The commit is checked on its own: a commit this repository does not know is a problem.
    edited = json.loads(original)
    edited["generator"]["commit"] = "0" * 40
    manifest_path.write_text(json.dumps(edited), encoding="utf-8")
    assert any("生成提交" in problem for problem in sample_export.verify(directory=tmp_path))

    # Wall-clock time and the Python version may differ between two exports of the same data.
    edited = json.loads(original)
    edited["generated_at"] = "2000-01-01T00:00:00+00:00"
    edited["generator"]["python"] = "3.12.0"
    manifest_path.write_text(json.dumps(edited), encoding="utf-8")
    assert sample_export.verify(directory=tmp_path) == []
    assert sample_export.main(["--check", "--seed", str(SEED), "--out", str(tmp_path)]) == 0
