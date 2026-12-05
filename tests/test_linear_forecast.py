"""Regression checks for the exported offline 120-second linear function."""

import json

import pytest

from tools.p1_linear_forecast import MODEL_PATH, predict_observation


def test_frozen_example_score_uses_named_inputs_in_any_order():
    model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    row = json.loads((MODEL_PATH.parent / "预测示例.json").read_text(encoding="utf-8"))
    row["features"] = dict(reversed(row["features"].items()))
    result = predict_observation(model, row)
    assert result["linear_score"] == pytest.approx(0.002877271571808444, abs=1e-12)
    assert result["flagged"] is False
    del row["features"]["current_a"]
    with pytest.raises(ValueError):
        predict_observation(model, row)


@pytest.mark.parametrize("status", ["insufficient_data", "outside_model_scope"])
def test_ineligible_telemetry_returns_no_score(status):
    result = predict_observation({}, {"prediction_status": status})
    assert result == {"status": status, "linear_score": None, "flagged": None}
