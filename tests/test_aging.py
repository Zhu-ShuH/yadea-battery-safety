import math

from battery_demo import aging
from battery_demo.aging_sim import AgingCell
from battery_demo.store import Store


def test_history_only_inference_and_missing_measurements():
    cell = AgingCell("test-only/1")
    history = cell.observed_history()
    before = aging.forecast(history)
    assert before["status"] == "available" and 0 < before["soh"] <= 100
    assert 0 <= before["days_band"][0] <= before["days"] <= before["days_band"][1]
    for _ in range(250):
        cell.advance()
    assert aging.forecast(history) == before
    assert aging.forecast(history[1:])["status"] == "unavailable"
    history[-1]["temperature_c"] = math.nan
    assert aging.forecast(history)["status"] == "unavailable"


def test_existing_replay_backfill_is_per_battery_and_preserves_measurements(tmp_path):
    path = tmp_path / "existing.db"
    store = Store(path)
    try:
        a, b = store.owner_overview(["A01","B01"])["batteries"]
        assert len(a["aging"]["history"]) == 6 and a["aging"]["history"] != b["aging"]["history"]
        with store.db:
            store.db.execute("DROP TABLE aging_history")
    finally:
        store.close()
    restored = Store(path)
    try:
        assert restored.owner_overview(["A01"])["batteries"][0]["aging"] == a["aging"]
    finally:
        restored.close()
