const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

test("successful overview reconciles an owner request whose response was lost", async () => {
  class Element {
    constructor() { this.handlers = {}; this.children = []; this.dataset = {}; }
    addEventListener(type, listener) { this.handlers[type] = listener; }
    emit(type) { this.handlers[type]({ preventDefault() {} }); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    querySelectorAll() { return []; }
    setAttribute() {}
    focus() {}
  }
  const elements = new Map();
  function byId(id) {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  }
  const document = new Element();
  document.getElementById = byId;
  document.createElement = () => new Element();
  const window = new Element();
  const pack = {battery_id: "A01", severity: "yellow", data_status: "valid", event_id: "EV-UX", ticket_id: null};
  const ticket = {id: "WO-UX", event_id: pack.event_id, battery_id: pack.battery_id, status: "pending",
    updated_at: "2026-12-05T00:00:00Z", history: [{status: "pending"}]};
  const response = data => ({ok: true, json: async () => data});
  let submitted = false;
  let postCount = 0;
  async function fetch(url, options) {
    if (options.method === "POST") {
      postCount++;
      submitted = true;
      throw new Error("Response lost after commit");
    }
    if (submitted) return response({batteries: [{...pack, ticket_id: ticket.id}], tickets: [ticket]});
    return response({batteries: [{...pack}], tickets: []});
  }
  const source = fs.readFileSync(path.join(__dirname, "../battery_demo/static/owner.js"), "utf8");
  vm.runInNewContext(source, {document, window, navigator: {onLine: true}, fetch, AbortController,
    setTimeout: () => 1, clearTimeout() {}});
  const settle = () => new Promise(resolve => setImmediate(resolve));
  byId("owner-key").value = "owner-test";
  byId("owner-form").emit("submit");
  await settle();
  const button = byId("pack-list").children[0].children.find(element => element.dataset.requestEvent);
  byId("account").handlers.click({target: {closest: () => button}});
  await settle();
  assert.equal(byId("pending-panel").hidden, false);
  window.emit("online");
  await settle();
  assert.equal(postCount, 1);
  assert.equal(byId("ticket-list").children[0].dataset.ticketId, ticket.id);
  assert.equal(byId("pending-panel").hidden, true);
  assert.equal(byId("retry-list").children.length, 0);
});
