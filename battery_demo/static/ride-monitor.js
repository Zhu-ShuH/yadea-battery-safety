"use strict";

(() => {
  const get = id => document.getElementById(id);
  const panel = get("ride-demo");
  const section = get("mobility-section");
  const account = get("account");
  const overview = get("overview");
  const road = get("ride-demo-road");
  const temperatures = panel.querySelectorAll("[data-ride-temperature]");
  const charges = panel.querySelectorAll("[data-ride-soc]");
  const advice = {
    normal: "保持平稳加速。路况变陡或频繁起步时，留意温度变化。",
    yellow: "减少急加速和持续爬坡。如温度继续升高，请在安全处停车并联系售后。",
    red: "请在安全处停车，停止骑行和充电，联系售后安排检查。",
  };
  let state = rideSimulation.create();
  let timer;

  function render() {
    const sample = rideSimulation.read(state, road.value);
    get("ride-demo-temp").textContent = sample.temperature.toFixed(1) + " °C";
    get("ride-demo-soc").textContent = sample.soc.toFixed(1) + "%";
    get("ride-demo-current").textContent = sample.current.toFixed(1) + " A";
    get("ride-demo-detected").textContent = rideSimulation.roads[sample.road].label;
    const total = sample.acceleration.reduce((sum, count) => sum + count, 0);
    get("ride-demo-history").textContent = `共 ${total} 次 · 平均 ${(total / sample.acceleration.length).toFixed(1)} 次/程`;
    const alert = get("ride-demo-alert");
    if (alert.dataset.risk !== sample.risk) {
      alert.dataset.risk = sample.risk;
      get("ride-demo-risk").textContent = rideSimulation.labels[sample.risk];
      get("ride-demo-advice").textContent = advice[sample.risk];
    }
    sample.forecasts.forEach((point, index) => {
      temperatures[index].textContent = point.temperature.toFixed(1) + " °C";
      charges[index].textContent = point.soc.toFixed(1) + "%";
    });
    return sample;
  }

  const repair = get("ride-demo-repair");
  const map = get("ride-map");
  const world = get("ride-map-world");
  const find = get("ride-demo-find");
  const detail = get("ride-station-detail");
  const car = { x: 320, y: 205 };
  const stations = [
    { name: "青禾维修点", distance: "0.8 km", address: "青禾路 18 号", x: 237, y: 248 },
    { name: "北岸维修点", distance: "1.4 km", address: "北岸路 6 号", x: 191, y: 140 },
    { name: "滨河维修点", distance: "2.1 km", address: "滨河路 32 号", x: 465, y: 184 },
  ];
  let x = 0;
  let y = 0;
  let drag;
  let selected = 0;
  const choices = [];
  const pins = [];

  function pan(nextX, nextY) {
    const minX = Math.min(0, map.clientWidth - world.offsetWidth);
    const minY = Math.min(0, map.clientHeight - world.offsetHeight);
    x = Math.max(minX, Math.min(0, nextX));
    y = Math.max(minY, Math.min(0, nextY));
    world.style.transform = `translate(${x}px, ${y}px)`;
  }

  function center(point) {
    pan(map.clientWidth / 2 - point.x, map.clientHeight / 2 - point.y);
  }

  function select(index, move = true) {
    const station = stations[index];
    selected = index;
    choices.forEach((button, i) => button.setAttribute("aria-pressed", i === index));
    pins.forEach((button, i) => button.setAttribute("aria-pressed", i === index));
    detail.textContent = `${station.name} · 距离 ${station.distance} · 模拟地址 ${station.address}`;
    if (move) center(station);
  }

  stations.forEach((station, index) => {
    const pin = document.createElement("button");
    pin.type = "button";
    pin.className = "ride-map-pin";
    pin.textContent = String(index + 1);
    pin.setAttribute("aria-label", station.name);
    pin.style.left = station.x + "px";
    pin.style.top = station.y + "px";
    pin.addEventListener("click", () => select(index));
    world.append(pin);
    pins.push(pin);

    const choice = document.createElement("button");
    choice.type = "button";
    choice.textContent = `${index + 1}. ${station.name} · ${station.distance}`;
    choice.addEventListener("click", () => select(index));
    get("ride-stations").append(choice);
    choices.push(choice);
  });
  map.addEventListener("pointerdown", event => {
    if (event.button !== 0 || drag || event.target.closest("button")) return;
    drag = { id: event.pointerId, offsetX: event.clientX - x, offsetY: event.clientY - y };
    map.setPointerCapture(event.pointerId);
    map.classList.add("is-dragging");
  });
  map.addEventListener("pointermove", event => {
    if (drag?.id === event.pointerId) pan(event.clientX - drag.offsetX, event.clientY - drag.offsetY);
  });
  map.addEventListener("lostpointercapture", event => {
    if (drag?.id !== event.pointerId) return;
    drag = undefined;
    map.classList.remove("is-dragging");
  });
  map.addEventListener("keydown", event => {
    if (event.target !== map) return;
    const step = { ArrowUp: [0, 32], ArrowDown: [0, -32], ArrowLeft: [32, 0], ArrowRight: [-32, 0] }[event.key];
    if (!step) return;
    event.preventDefault();
    pan(x + step[0], y + step[1]);
  });
  new ResizeObserver(() => {
    if (map.clientWidth) pan(x, y);
  }).observe(map);
  get("ride-map-reset").addEventListener("click", () => center(car));
  find.setAttribute("aria-controls", repair.id);
  find.setAttribute("aria-expanded", "false");
  find.addEventListener("click", () => {
    repair.hidden = !repair.hidden;
    find.setAttribute("aria-expanded", !repair.hidden);
    find.textContent = repair.hidden ? "查看附近维修点" : "收起维修地图";
    if (repair.hidden) return;
    select(selected, false);
    center(car);
    map.focus({ preventScroll: true });
    repair.scrollIntoView({ block: "nearest" });
  });

  function sync() {
    clearInterval(timer);
    if (account.hidden) {
      state = rideSimulation.create();
      road.value = "auto";
      repair.hidden = true;
      selected = 0;
      find.setAttribute("aria-expanded", "false");
      find.textContent = "查看附近维修点";
    }
    if (account.hidden || section.hidden || overview.hidden || document.hidden) return;
    render();
    timer = setInterval(() => {
      state = rideSimulation.advance(rideSimulation.read(state, road.value));
      render();
    }, 1000);
  }

  const observer = new MutationObserver(sync);
  for (const container of [account, overview, section]) {
    observer.observe(container, { attributes: true, attributeFilter: ["hidden"] });
  }
  road.addEventListener("change", render);
  document.addEventListener("visibilitychange", sync);
  sync();
})();
