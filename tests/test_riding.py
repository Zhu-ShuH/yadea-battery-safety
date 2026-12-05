import pytest

from battery_demo import riding
from battery_demo.store import Store, StoreError


def test_energy_forecast_uses_only_observed_samples_and_handles_missing_distance():
    samples = [{"wh": 12, "hours": 0.05, "km": 1}]
    first = riding.estimate(samples, 480)
    assert (first["km"], first["minutes"]) == (40, 120)
    assert first["projection"][-1]["soc"] == 75
    samples[0]["km"] = None
    second = riding.estimate(samples, 480)
    assert second["km"] is None and second["minutes"] == 120
    assert riding.estimate([], 480) is None


def test_ride_persists_freeze_and_compares_at_depletion(tmp_path):
    path = tmp_path / "ride.db"
    store = Store(path)
    try:
        t = store.ride_action("A01","start","city",None,0)
        first = store.ride_action("A01","advance","city",t["id"],0)
        with pytest.raises(StoreError) as stale:
            store.ride_action("A01","advance","city",t["id"],0)
        assert stale.value.code == 409
        high = store.ride_action("A01","advance","climb",t["id"],1)
        assert high["forecast"]["km"] < first["forecast"]["km"]
        while high["status"] == "active":
            high = store.ride_action("A01","advance","climb",t["id"],high["version"])
        assert high["soc"] == 0 and high["frozen"] == first["frozen"]
        assert high["comparison"]["range_error_km"] < 0
        assert not store.owner_overview(["B01"])["batteries"][0]["rides"]
    finally:
        store.close()
    reopened = Store(path)
    try:
        assert reopened.owner_overview(["A01"])["batteries"][0]["rides"][0] == high
    finally:
        reopened.close()
