import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);

function createMockElement(id = "") {
  const listeners = {};
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    hidden: false,
    disabled: false,
    className: "",
    dataset: {},
    options: [{ text: "River Monsoon Flood" }],
    selectedIndex: 0,
    scrollTop: 0,
    scrollHeight: 0,
    classList: { add() {}, remove() {}, toggle() {} },
    attributes: {},
    setAttribute(k, v) { this.attributes[k] = v; },
    appendChild() {},
    addEventListener(evt, fn) { listeners[evt] = fn; },
    focus() {},
    closest() { return null; },
  };
}

function setupMockDom() {
  const elements = new Map();
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, createMockElement(id));
    return elements.get(id);
  };
  globalThis.document = {
    getElementById: getEl,
    querySelectorAll: () => [],
    createElement: (tag) => createMockElement(tag),
    addEventListener() {},
  };
  globalThis.L = undefined;
  globalThis.EventSource = undefined;
  return elements;
}

const elements = setupMockDom();
const ui = require("../app/static/app.js");

test("escapeHtml neutralizes XSS injection payloads", () => {
  const escaped = ui.escapeHtml('<img src=x onerror=alert("xss")>`test`');
  assert.ok(!escaped.includes("<"));
  assert.ok(!escaped.includes(">"));
  assert.ok(escaped.includes("&lt;img"));
  assert.ok(escaped.includes("&quot;xss&quot;"));
  assert.ok(escaped.includes("&#96;test&#96;"));
});

test("showBanner renders error state safely via textContent", () => {
  ui.showBanner("Corridor blocked <script>alert(1)</script>", true);
  const banner = elements.get("statusBanner");
  assert.equal(banner.hidden, false);
  assert.equal(banner.className, "status-banner error");
  assert.equal(banner.textContent, "Corridor blocked <script>alert(1)</script>");
});

test("renderState renders orders, messages, and accessible status table with escaped HTML", () => {
  const sampleState = {
    scenario: "flood",
    auto_monitor: true,
    metrics: { tick: 3, active_orders: 1, delivered_orders: 0, active_vehicles: 1, blocked_roads: 1, degraded_roads: 0, reroutes_performed: 1 },
    nodes: {
      "SUP-NORTH": { id: "SUP-NORTH", name: "Gunadala Depot", kind: "supplier", lat: 16.52, lng: 80.66, elevation_m: 38, flood_prone: false },
      "SHL-BASIN": { id: "SHL-BASIN", name: "Krishnalanka Camp", kind: "shelter", lat: 16.49, lng: 80.62, elevation_m: 9, flood_prone: true },
    },
    edges: {
      "E-1": { id: "E-1", from_node: "SUP-NORTH", to_node: "SHL-BASIN", distance_km: 5.2, status: "blocked", reason: "<b>Flood</b>" },
    },
    weather_zones: {},
    suppliers: {
      "SUP-NORTH": { id: "SUP-NORTH", name: "Gunadala Depot", node_id: "SUP-NORTH", inventory: { medical: 100 }, reserved: { medical: 20 } },
    },
    vehicles: {
      "VEH-1": { id: "VEH-1", callsign: "DELTA-VAN", capability: "offroad_4x4", capacity_units: 140, current_node: "SUP-NORTH", lat: 16.52, lng: 80.66, status: "en_route_to_target", fuel_pct: 95, eta_minutes: 12, route: ["SUP-NORTH", "SHL-BASIN"], cargo: { medical: 20 }, route_reason: "Safe detour" },
    },
    orders: {
      "ORD-1": { id: "ORD-1", target_node: "SHL-BASIN", supply_type: "medical", quantity: 20, fulfilled_qty: 0, priority: "critical", status: "in_transit", explanation: "Avoided flood" },
    },
    messages: [
      { id: "M-1", from_agent: "RoutingAgent", to_agent: "FleetMonitorAgent", intent: "DYNAMIC_REROUTE", summary: "<script>alert(1)</script>" },
    ],
  };

  ui.renderState(sampleState);

  const msgsHtml = elements.get("messagesList").innerHTML;
  assert.ok(msgsHtml.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(!msgsHtml.includes("<script>"));

  const tableHtml = elements.get("a11yStatusTable").innerHTML;
  assert.ok(tableHtml.includes("Corridor &amp; Shelter Live Operational Status"));
  assert.ok(tableHtml.includes("&lt;b&gt;Flood&lt;/b&gt;"));
  assert.ok(tableHtml.includes("Krishnalanka Camp"));
  assert.ok(tableHtml.includes("DELTA-VAN"));

  const kpiHtml = elements.get("kpiStrip").innerHTML;
  assert.ok(kpiHtml.includes("Active Orders"));
  assert.ok(kpiHtml.includes("Dynamic Reroutes"));

  const offlineHelp = ui.localOfflineSurvivalReply("How do we purify drinking water?");
  assert.ok(offlineHelp.includes("Boil water"));
});
