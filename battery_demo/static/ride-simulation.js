"use strict";

// Isolated frontend fixtures. These values do not represent BMS calibration.
const rideSimulation = (() => {
  const roads = {
    flat: { label: "城市平路", equilibrium: 34, current: 9 },
    traffic: { label: "走走停停", equilibrium: 40, current: 15 },
    climb: { label: "连续上坡", equilibrium: 54, current: 25 },
  };
  const labels = { normal: "暂未触发预警", yellow: "需留意电池温升", red: "高温风险预警" };
  const horizons = [30, 60, 120];

  function create(index = 0) {
    return {
      index, second: 0, road: "flat", temperature: 36 + index * 2.2, soc: 76 - index * 8,
      acceleration: [3, 6, 4, 7, 5, 2, 8].map(count => Math.max(0, count + index - 2)),
    };
  }

  function project(state, seconds) {
    const road = roads[state.road];
    const perRide = state.acceleration.reduce((sum, count) => sum + count, 0) / state.acceleration.length;
    const target = road.equilibrium + perRide * 1.45;
    const current = state.soc > 0 ? road.current + perRide * 0.65 : 0;
    const exhaustion = current ? state.soc * 360 / current : 0;
    const loadedSeconds = Math.min(seconds, exhaustion);
    const loadedTemp = target + (state.temperature - target) * Math.exp(-loadedSeconds / 30);
    return {
      temperature: 28 + (loadedTemp - 28) * Math.exp(-(seconds - loadedSeconds) / 45),
      soc: Math.max(0, state.soc - current * seconds / 360),
      current,
    };
  }

  function read(state, selectedRoad = "auto") {
    const phase = (state.second + state.index * 13) % 90;
    const road = selectedRoad === "auto" ? (phase < 24 ? "flat" : phase < 48 ? "traffic" : "climb") : selectedRoad;
    const sample = { ...state, road };
    const forecasts = horizons.map(seconds => project(sample, seconds));
    const risk = sample.temperature >= 53 ? "red"
      : sample.temperature >= 46 || forecasts.some(point => point.temperature >= 53) ? "yellow" : "normal";
    return { ...sample, current: project(sample, 0).current, forecasts, risk };
  }

  function advance(sample) {
    const { temperature, soc } = project(sample, 1);
    return { ...sample, second: sample.second + 1, temperature, soc };
  }

  return { create, read, advance, roads, labels };
})();
