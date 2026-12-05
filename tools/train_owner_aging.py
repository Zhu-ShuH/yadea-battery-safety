"""Fit on independent simulated batteries and measure held-out accuracy. Run from the repo root."""
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from battery_demo import aging
from battery_demo.aging_sim import AgingCell, END_SOH

OUT = ROOT / "docs/课程报告/机器学习/容量健康与寿命"


def sample(split, i):
    key = f"experiment/{split}/{i}"
    cell = AgingCell(key)
    x = aging.vector(cell.observed_history())
    current = cell.soh
    age = cell.day
    while cell.soh > END_SOH:
        cell.advance()
    return key, x, (current, cell.day-age)


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n",encoding="utf-8")


def main():
    groups={s:[sample(s,i) for i in range(n)] for s,n in (("train",600),("calibration",150),("test",250))}
    def arrays(split):
        _, x, y = zip(*groups[split])
        return np.array(x),np.array(y)
    x,y=arrays("train")
    scaler=StandardScaler().fit(x)
    model={"model_id":"aging-linear-v1","features":aging.FEATURES}
    for j,name in enumerate(("soh","rul")):
        fit=Ridge(alpha=1).fit(scaler.transform(x),y[:,j])
        coef=fit.coef_/scaler.scale_
        model[name]={"intercept":float(fit.intercept_-coef@scaler.mean_),"coef":coef.tolist()}
    def residuals(split):
        inputs,labels=arrays(split)
        return np.array([aging.scores(model,row) for row in inputs])-labels
    calibration=np.sort(abs(residuals("calibration")),axis=0)
    error=residuals("test")
    test_x,test_y=arrays("test")
    report={}
    for j,name in enumerate(("soh","rul")):
        radius=float(calibration[math.ceil((len(calibration)+1)*0.90)-1,j])
        model[name]["radius90"]=radius
        report[name]={"mae":float(np.mean(abs(error[:,j]))),"rmse":float(np.sqrt(np.mean(error[:,j]**2))),
                      "coverage90":float(np.mean(abs(error[:,j])<=radius)),"radius90":radius,
                      "train_mean_baseline_mae":float(np.mean(abs(test_y[:,j]-y[:,j].mean()))),
                      "direct_baseline_mae":float(np.mean(abs(test_y[:,j]-test_x[:,0 if j==0 else 5])))}
    OUT.mkdir(parents=True,exist_ok=True)
    dump(aging.MODEL,model)
    dump(OUT/"留出验证.json",{"model_id":model["model_id"],"model_sha256":hashlib.sha256(aging.MODEL.read_bytes()).hexdigest(),
         "target":"同日潜在容量百分比、延续当前使用分布至首次 SOH ≤ 80% 的实际模拟天数",
         "seed_rule":"sha256('aging-sim-v1/experiment/{split}/{i}'), i 从 0 开始；每个种子一块独立电池",
         "cells":{s:len(rows) for s,rows in groups.items()},"test":report})
    print(report)


if __name__ == "__main__":
    main()
