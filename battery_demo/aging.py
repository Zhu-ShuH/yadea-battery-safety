"""Score stored diagnostic observations with frozen, offline-fitted regressions."""
import json
import math
from functools import lru_cache
from pathlib import Path
from statistics import fmean

from .aging_sim import RATED_AH, END_SOH

MODEL = Path(__file__).with_name("aging_model.json")
FEATURES = ["fitted_soh_pct", "fade_pp_day", "recent_efc_day", "recent_temp_c", "age_days", "linear_days_to_80"]


def vector(history):
    if len(history) != 6:
        raise ValueError("需要六次容量测量")
    days = [r["day"] for r in history]
    if any(b-a != 30 for a, b in zip(days,days[1:])):
        raise ValueError("容量测量时间不连续")
    values = [100*r["discharge_ah"]/RATED_AH for r in history]
    if not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError("容量测量无效")
    if any(not math.isfinite(r[k]) for r in history for k in ("day", "cycles_per_day", "temperature_c")):
        raise ValueError("容量历史包含缺失数据")
    center = fmean(days)
    mean_value = fmean(values)
    slope = sum((d-center)*(v-mean_value) for d,v in zip(days,values))/sum((d-center)**2 for d in days)
    fitted = mean_value + slope*(days[-1]-center)
    cycles = fmean(r["cycles_per_day"] for r in history[-3:])
    temp = fmean(r["temperature_c"] for r in history[-3:])
    return [fitted, -slope, cycles, temp, days[-1], max(0, fitted-END_SOH)/max(0.008,-slope)]


def scores(model, x):
    return [max(0, min(100, model["soh"]["intercept"] + math.fsum(a*b for a,b in zip(x,model["soh"]["coef"],strict=True)))),
            max(0, model["rul"]["intercept"] + math.fsum(a*b for a,b in zip(x,model["rul"]["coef"],strict=True)))]


@lru_cache(maxsize=1)
def load():
    model=json.loads(MODEL.read_text(encoding="utf-8-sig"))
    if model["features"] != FEATURES:
        raise ValueError("寿命模型与特征版本不一致")
    return model


def forecast(history):
    try:
        model=load()
        x=vector(history)
        soh,days=scores(model,x)
    except (OSError, ValueError, TypeError, KeyError):
        return {"status":"unavailable"}
    return {"status":"available","soh":soh,"days":days,
            "months":days/30.4375,"rated_ah":RATED_AH,"end_soh":END_SOH,
            "days_band":[max(0,days-model["rul"]["radius90"]),days+model["rul"]["radius90"]],
            "soh_band":[max(0,soh-model["soh"]["radius90"]),min(100,soh+model["soh"]["radius90"])],
            "fade_per_month":30*x[1],"cycles_per_day":x[2],"temperature_c":x[3],"history":history}
