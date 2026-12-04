from collections import Counter

import pytest

from battery_demo import engine


@pytest.fixture
def replay_windows(monkeypatch):
    monkeypatch.setattr(engine, "_calibrated_limits", lambda: (1.0, 20.0))

    def replay(definitions):
        def sample_window(_scenario, _seed, _battery_id, window_index):
            slope, spread, count, mode = definitions[window_index]
            return [
                {
                    "seq": window_index * engine.WINDOW_SECONDS + offset,
                    "mode": mode,
                    "temperatures": [22.0, 24.0 + slope * offset / 60],
                    "cell_voltages": [3.60, 3.60 + spread / 1000],
                    "soc": 50.0,
                }
                for offset in range(count)
            ]

        monkeypatch.setattr(engine, "_sample_window", sample_window)
        state = None
        results = []
        for i in range(len(definitions)):
            feature, _, state, signal = engine.evaluate_window(
                "anomaly", engine.DEFAULT_SEED, "A01", i, state
            )
            results.append((feature, state, signal))
        return results

    return replay


@pytest.mark.parametrize(
    ("slope", "spread", "reason"),
    [
        (2.0, 10.0, "temperature_rise"),
        (0.4, 30.0, "cell_voltage_spread"),
    ],
)
def test_yellow_confirms_after_two_windows_of_one_feature(replay_windows, slope, spread, reason):
    results = replay_windows([(slope, spread, 30, "charge")] * 3)
    assert [signal for _, _, signal in results] == [None, "yellow", "yellow"]
    assert results[1][0]["confirmed_reason_codes"] == [reason]
    assert results[2][1]["red_count"] == 0


def test_alternating_features_do_not_create_a_yellow_alert(replay_windows):
    results = replay_windows([(2.0, 10.0, 30, "charge"), (0.4, 30.0, 30, "charge")] * 3)
    assert all(signal is None for _, _, signal in results)
    assert all(not feature["confirmed_reason_codes"] for feature, _, _ in results)


def test_red_requires_three_charge_windows_above_both_limits(replay_windows):
    results = replay_windows([(2.0, 30.0, 24, "charge")] * 3)
    assert [signal for _, _, signal in results] == [None, "yellow", "red"]
    assert [state["red_count"] for _, state, _ in results] == [1, 2, 3]
    for feature, _, _ in results:
        assert feature["valid"] and feature["valid_count"] == 24
        assert feature["red_slope_limit"] == feature["slope_limit"]
        assert feature["red_spread_limit"] == feature["spread_limit"]


@pytest.mark.parametrize(
    ("count", "mode", "valid"),
    [(23, "charge", False), (30, "idle", True)],
)
def test_ineffective_window_resets_all_streaks(replay_windows, count, mode, valid):
    qualifying = (2.0, 30.0, 30, "charge")
    results = replay_windows([qualifying] * 2 + [(2.0, 30.0, count, mode)] + [qualifying] * 3)
    assert [signal for _, _, signal in results] == [None, "yellow", None, None, "yellow", "red"]
    feature, state, _ = results[2]
    assert feature["valid"] is valid
    assert state["temperature_count"] == state["spread_count"] == state["red_count"] == 0
    if not valid:
        assert feature["reason_codes"] == ["insufficient_telemetry"]
        assert feature["slope"] is feature["spread"] is None


def test_values_equal_to_limits_do_not_count_as_crossings(replay_windows):
    results = replay_windows([(1.0, 20.0, 30, "charge")] * 3)
    assert all(signal is None for _, _, signal in results)
    assert all(feature["reason_codes"] == [] for feature, _, _ in results)


def test_window_features_use_hottest_sample_series_and_median_cell_range():
    samples = [
        {
            "seq": i,
            "temperatures": [20.0, 22 + 0.03 * i],
            "cell_voltages": [3.60, 3.62 if i < 20 else 3.78],
            "soc": 50.0 + i / 10,
        }
        for i in range(30)
    ]
    slope, spread, max_temp, soc = engine._measure(samples)
    assert (slope, spread, max_temp, soc) == pytest.approx((1.8, 20.0, 22.87, 52.9))


def _run_pack(scenario, seed, battery_id, rule_version):
    state = None
    results = []
    for index in range(engine.TOTAL_WINDOWS):
        feature, _, state, signal = engine.evaluate_window(
            scenario, seed, battery_id, index, state, rule_version
        )
        results.append((feature, signal))
    return results


@pytest.mark.parametrize("seed", [engine.DEFAULT_SEED, 42])
@pytest.mark.parametrize("rule_version", [engine.DEFAULT_RULE, engine.CANDIDATE_RULE])
def test_simulated_fleet_red_alerts_preserve_batch_counts_and_lead(seed, rule_version):
    labels = engine.truth("fleet", seed)
    detected = set()
    batches = Counter()
    anom_batches = Counter()
    for pack in engine.packs("fleet"):
        battery_id = pack["battery_id"]
        batch = pack["batch"]
        batches[batch] += 1
        observed = _run_pack("fleet", seed, battery_id, rule_version)
        first_red = next((feature for feature, signal in observed if signal == "red"), None)
        if first_red is not None:
            detected.add(battery_id)
            anom_batches[batch] += 1
            assert first_red["end_seq"] < labels[battery_id]["severe_seq"]
    assert detected == set(labels)
    assert (batches["A"], batches["B"]) == (20, 20)
    assert (anom_batches["A"], anom_batches["B"]) == (5, 1)


def test_gap_follows_red_and_normal_and_spike_have_no_alert():
    for scenario in ("normal", "spike"):
        windows = _run_pack(scenario, engine.DEFAULT_SEED, "A01", engine.DEFAULT_RULE)
        assert all(signal is None for _, signal in windows)

    windows = _run_pack("gap", engine.DEFAULT_SEED, "A01", engine.DEFAULT_RULE)
    gap_index = next(i for i, (feature, _) in enumerate(windows) if not feature["valid"])
    first_red = next(i for i, (_, signal) in enumerate(windows) if signal == "red")
    assert first_red < gap_index
    assert windows[gap_index][1] is None
    assert windows[gap_index + 1][1] is None
