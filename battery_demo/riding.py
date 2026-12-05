"""Owner-facing synthetic discharge telemetry and energy-budget forecasts."""
import math

CAPACITY_WH = 480.0
# Nominal speed (km/h), pack voltage (V), discharge current magnitude (A).
LOADS = {"city": (20, 48, 5), "climb": (15, 46, 9), "easy": (22, 49, 4)}


def estimate(samples, remaining_wh, capacity_wh=CAPACITY_WH):
    """Use only observed segments. Missing distance still allows a time estimate."""
    usable = samples[-5:]
    if not usable or any(s["hours"] <= 0 or s["wh"] <= 0 for s in usable):
        return None
    hours = sum(s["hours"] for s in usable)
    energy = sum(s["wh"] for s in usable)
    watts = energy / hours
    cap = capacity_wh if capacity_wh and capacity_wh > 0 else CAPACITY_WH
    result = {"watts": watts, "minutes": 60 * remaining_wh / watts, "km": None,
              "low_km": None, "high_km": None, "wh_km": None}
    if all(s.get("km") is not None and s["km"] > 0 for s in usable):
        costs = [s["wh"] / s["km"] for s in usable]
        rate = energy / sum(s["km"] for s in usable)
        result.update(km=remaining_wh / rate, low_km=remaining_wh / max(costs),
                      high_km=remaining_wh / min(costs), wh_km=rate)
    result["projection"] = [{"minute": m, "soc": max(0, remaining_wh - watts * m / 60) * 100 / cap}
                            for m in (0, 10, 20, 30)]
    return result


def start(soc, *, capacity_wh=CAPACITY_WH, soh_pct=None):
    cap = round(float(capacity_wh), 2) if capacity_wh and capacity_wh > 0 else CAPACITY_WH
    return {"wh": cap * soc / 100, "km": 0.0, "minutes": 0.0, "samples": [],
            "capacity_wh": cap, "nominal_capacity_wh": CAPACITY_WH,
            "soh_pct": None if soh_pct is None else round(float(soh_pct), 1),
            "status": "active", "frozen": None, "forecast": None, "version": 0}


def advance(trip, load):
    speed, voltage, current = LOADS[load]
    cap = trip.get("capacity_wh") or CAPACITY_WH
    for _ in range(5):
        phase = math.sin(trip["minutes"] * 1.3)
        amps = current * (1 + 0.07 * phase)
        hours = min(1 / 60, trip["wh"] / (voltage * amps))
        used = voltage * amps * hours
        distance = speed * hours
        trip["samples"].append({"hours": hours, "wh": used, "km": distance, "v": voltage, "a": amps,
                                "speed": speed, "load": load})
        trip["km"] += distance
        trip["minutes"] += hours * 60
        trip["wh"] = max(0, trip["wh"] - used)
        if trip["wh"] < 1e-8:
            trip["wh"] = 0
            trip["status"] = "depleted"
            break
    trip["forecast"] = estimate(trip["samples"], trip["wh"], cap)
    if trip["frozen"] is None and trip["status"] == "active":
        trip["frozen"] = {**trip["forecast"], "start_km": trip["km"], "start_min": trip["minutes"],
                          "start_wh": trip["wh"]}


def public(trip):
    cap = trip.get("capacity_wh") or CAPACITY_WH
    result = {k: v for k, v in trip.items() if k != "samples"}
    result.setdefault("capacity_wh", cap)
    result.setdefault("nominal_capacity_wh", CAPACITY_WH)
    result.setdefault("soh_pct", None)
    result["soc"] = 100 * trip["wh"] / cap
    result["last"] = trip["samples"][-1] if trip["samples"] else None
    frozen = trip["frozen"]
    if frozen and trip["status"] != "active":
        elapsed = trip["minutes"] - frozen["start_min"]
        distance = trip["km"] - frozen["start_km"]
        predicted_wh = max(0, frozen["start_wh"] - elapsed * frozen["watts"] / 60)
        result["comparison"] = {"actual_km_after": distance, "actual_min_after": elapsed,
                                "expected_soc": 100 * predicted_wh / cap,
                                "error_soc_points": result["soc"] - 100 * predicted_wh / cap,
                                "range_error_km": distance - frozen["km"] if trip["status"] == "depleted" else None}
    return result
