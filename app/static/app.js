let initializedSelects = false;
let bannerTimer = null;
let lastState = null;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"'`]/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
    "`": "&#96;",
  }[ch]));
}

function showBanner(message, isError = false) {
  const el = document.getElementById("statusBanner");
  el.textContent = message;
  el.className = `status-banner ${isError ? "error" : "info"}`;
  el.hidden = false;
  clearTimeout(bannerTimer);
  bannerTimer = setTimeout(() => { el.hidden = true; }, 4500);
}

async function api(path, method = "GET", body = null) {
  const opts = { method, headers: { "Content-Type": "application/json" } };
  if (body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const msg = err.detail || res.statusText || "Request failed";
    showBanner(msg, true);
    throw new Error(msg);
  }
  return res.json();
}

function switchTab(tabKey) {
  document.querySelectorAll(".tab").forEach((btn) => {
    const active = btn.dataset.tab === tabKey;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-pane").forEach((pane) => {
    const active = pane.id === `pane-${tabKey}`;
    pane.classList.toggle("active", active);
    pane.hidden = !active;
  });
}

function pillClass(status) {
  if (["clear", "delivered", "idle", "operational"].includes(status)) return "pill-ok";
  if (["degraded", "partial", "pending", "en_route_to_supplier"].includes(status)) return "pill-warn";
  if (["blocked", "stranded", "critical"].includes(status)) return "pill-danger";
  return "pill-info";
}

function humanVehicleStatus(status) {
  return ({
    idle: "Ready",
    en_route_to_supplier: "Picking Up",
    en_route_to_target: "Delivering",
    delivered: "Delivered",
    stranded: "Held / Stranded",
  })[status] || status;
}

function populateDropdowns(state) {
  if (initializedSelects) return;
  const targetSel = document.getElementById("targetSelect");
  Object.values(state.nodes)
    .filter((n) => n.kind === "shelter")
    .forEach((n) => {
      const opt = document.createElement("option");
      opt.value = n.id;
      opt.textContent = n.name;
      targetSel.appendChild(opt);
    });
  initializedSelects = true;
}

function buildSituationText(state) {
  const activeVehs = Object.values(state.vehicles).filter((v) => v.route.length >= 2);
  const stranded = Object.values(state.vehicles).filter((v) => v.status === "stranded");
  const blocked = Object.values(state.edges).filter((e) => e.status === "blocked");

  if (stranded.length > 0) {
    const v = stranded[0];
    return `${v.callsign} is holding at ${state.nodes[v.current_node]?.name || v.current_node} waiting for a safe corridor to ${state.nodes[v.pending_goal]?.name || v.pending_goal}.`;
  }
  if (activeVehs.length > 0) {
    const v = activeVehs[0];
    const order = state.orders[v.assigned_order_id];
    const dest = order ? state.nodes[order.target_node]?.name : v.route[v.route.length - 1];
    const bypass = blocked.length ? ` (routing safely around ${blocked.length} blocked corridor${blocked.length > 1 ? "s" : ""})` : "";
    const qtyLabel = order ? `${order.quantity}x ${order.supply_type}` : "relief supplies";
    return `${v.callsign} is ${v.status === "en_route_to_target" ? "delivering" : "heading to load"} ${qtyLabel} for ${dest}${bypass}.`;
  }
  if (blocked.length > 0) {
    return `${blocked.length} corridor${blocked.length > 1 ? "s are" : " is"} blocked by floodwater. Use "1. Dispatch Medical Aid" to watch autonomous detour routing.`;
  }
  return `Regional network monitored. Click "1. Dispatch Medical Aid" or dispatch supplies below.`;
}

function renderState(state) {
  lastState = state;
  populateDropdowns(state);
  const m = state.metrics;

  document.getElementById("tickLabel").textContent = `Tick ${m.tick} · ${m.tick * 4}m elapsed`;
  const monBtn = document.getElementById("toggleMonitorBtn");
  document.getElementById("monitorLabel").textContent = state.auto_monitor ? "LIVE" : "PAUSED";
  monBtn.className = state.auto_monitor ? "btn btn-live" : "btn btn-live paused";
  monBtn.setAttribute("aria-pressed", String(Boolean(state.auto_monitor)));

  document.getElementById("miniStats").innerHTML = `
    <span class="stat-pill">Orders: <strong>${Number(m.active_orders)}</strong> active · <strong>${Number(m.delivered_orders)}</strong> done</span>
    <span class="stat-pill">Fleet: <strong>${Number(m.active_vehicles)}</strong> moving</span>
    <span class="stat-pill ${m.blocked_roads ? "warn" : ""}">Blocked: <strong>${Number(m.blocked_roads)}</strong></span>
    <span class="stat-pill">Reroutes: <strong>${Number(m.reroutes_performed)}</strong></span>
  `;

  document.getElementById("situationText").textContent = buildSituationText(state);

  renderMap(state);
  renderAgentCards(state);
  renderMessages(state);
  renderOrders(state);
  renderFleet(state);
  renderSuppliers(state);
  renderRoads(state);
}

function renderMap(state) {
  const svg = document.getElementById("mapSvg");
  const activePairs = new Set();
  Object.values(state.vehicles).forEach((v) => {
    for (let i = 0; i < v.route.length - 1; i++) {
      activePairs.add(`${v.route[i]}|${v.route[i + 1]}`);
      activePairs.add(`${v.route[i + 1]}|${v.route[i]}`);
    }
  });

  // Subtle light cartographic contour lines & river
  const bgLayer = `
    <path d="M 0 365 Q 250 320 450 315 T 960 245" fill="none" stroke="#dbeafe" stroke-width="26" stroke-linecap="round" opacity="0.7" />
    <path d="M 0 140 Q 280 90 540 165 T 960 110" fill="none" stroke="#e2e8f0" stroke-width="1.2" opacity="0.7" />
    <path d="M 40 500 Q 320 430 610 495 T 950 450" fill="none" stroke="#e2e8f0" stroke-width="1.2" opacity="0.7" />
  `;

  const zonesSvg = Object.values(state.weather_zones).map((z) => `
    <g>
      <title>${escapeHtml(z.name)}: ${Number(z.rainfall_mmh)}mm/h rain, ${Number(z.flood_depth_m)}m flood</title>
      <circle cx="${Number(z.center_x)}" cy="${Number(z.center_y)}" r="${Number(z.radius)}"
        fill="rgba(139,92,246,${0.09 + Number(z.severity) * 0.14})"
        stroke="#7c3aed" stroke-width="1.5" stroke-dasharray="6 4" stroke-opacity="0.65" />
      <text x="${Number(z.center_x)}" y="${Number(z.center_y) - Number(z.radius) - 6}" text-anchor="middle"
        fill="#5b21b6" font-size="10.5" font-weight="700" stroke="#f8fafc" stroke-width="3.5" paint-order="stroke">
        ${escapeHtml(z.name)} (${Number(z.flood_depth_m)}m)
      </text>
    </g>
  `).join("");

  const edgesSvg = Object.values(state.edges).map((e) => {
    const a = state.nodes[e.from_node];
    const b = state.nodes[e.to_node];
    const active = activePairs.has(`${e.from_node}|${e.to_node}`);
    let color = "#10b981";
    if (e.status === "degraded") color = "#f59e0b";
    if (e.status === "blocked") color = "#ef4444";
    const dash = e.status === "blocked" ? 'stroke-dasharray="7 5"' : (e.status === "degraded" ? 'stroke-dasharray="10 4"' : "");
    const mx = (Number(a.x) + Number(b.x)) / 2;
    const my = (Number(a.y) + Number(b.y)) / 2;
    const badge = e.status === "blocked" ? "[X] Blocked" : (active ? `${Number(e.distance_km)}km` : "");
    return `
      <g>
        <title>${escapeHtml(e.id)}: ${escapeHtml(e.status)}${e.reason ? " - " + escapeHtml(e.reason) : ""}</title>
        ${active ? `<line x1="${Number(a.x)}" y1="${Number(a.y)}" x2="${Number(b.x)}" y2="${Number(b.y)}"
          stroke="#0284c7" stroke-width="7" stroke-opacity="0.28" class="convoy-pulse" />` : ""}
        <line x1="${Number(a.x)}" y1="${Number(a.y)}" x2="${Number(b.x)}" y2="${Number(b.y)}"
          stroke="${active ? "#0284c7" : color}" stroke-width="${active ? 3.5 : 2.5}" ${dash} />
        ${badge ? `<text x="${mx}" y="${my - 6}" text-anchor="middle"
          fill="${e.status === "blocked" ? "#b91c1c" : "#0369a1"}" font-size="10" font-weight="700"
          stroke="#f8fafc" stroke-width="4" paint-order="stroke">${escapeHtml(badge)}</text>` : ""}
      </g>
    `;
  }).join("");

  const nodesSvg = Object.values(state.nodes).map((n) => {
    let shape = "";
    if (n.kind === "supplier") {
      shape = `<rect x="${Number(n.x) - 9}" y="${Number(n.y) - 9}" width="18" height="18" rx="4" fill="#0284c7" stroke="#ffffff" stroke-width="2" />`;
    } else if (n.kind === "shelter") {
      shape = `
        <circle cx="${Number(n.x)}" cy="${Number(n.y)}" r="11" fill="#e11d48" stroke="#ffffff" stroke-width="2" />
        <path d="M ${Number(n.x) - 4} ${Number(n.y)} h 8 M ${Number(n.x)} ${Number(n.y) - 4} v 8" stroke="#ffffff" stroke-width="2" stroke-linecap="round" />
      `;
    } else if (n.kind === "hub") {
      shape = `<polygon points="${Number(n.x)},${Number(n.y) - 11} ${Number(n.x) + 11},${Number(n.y)} ${Number(n.x)},${Number(n.y) + 11} ${Number(n.x) - 11},${Number(n.y)}" fill="#6d28d9" stroke="#ffffff" stroke-width="2" />`;
    } else {
      shape = `<circle cx="${Number(n.x)}" cy="${Number(n.y)}" r="6" fill="#64748b" stroke="#ffffff" stroke-width="2" />`;
    }
    return `
      <g>
        <title>${escapeHtml(n.name)} (${escapeHtml(n.kind)}, elev ${Number(n.elevation_m)}m)</title>
        ${shape}
        <text x="${Number(n.x)}" y="${Number(n.y) + 23}" text-anchor="middle"
          fill="#0f172a" font-size="11" font-weight="700" stroke="#f8fafc" stroke-width="3.5" paint-order="stroke">${escapeHtml(n.name)}</text>
      </g>
    `;
  }).join("");

  const vehiclesSvg = Object.values(state.vehicles).map((v) => {
    const color = v.status === "stranded" ? "#dc2626" : (v.status === "idle" ? "#475569" : "#0284c7");
    const yOffset = v.status === "idle" ? -20 : 0;
    return `
      <g transform="translate(${Number(v.x)}, ${Number(v.y) + yOffset})">
        <title>${escapeHtml(v.callsign)} (${escapeHtml(v.capability)}) · ${escapeHtml(humanVehicleStatus(v.status))}</title>
        <rect x="-44" y="-11" width="88" height="20" rx="10" fill="${color}" stroke="#ffffff" stroke-width="2" />
        <text x="0" y="3" text-anchor="middle" fill="#ffffff" font-size="9.5" font-weight="700">${escapeHtml(v.callsign)}</text>
      </g>
    `;
  }).join("");

  svg.innerHTML = bgLayer + zonesSvg + edgesSvg + nodesSvg + vehiclesSvg;
}

function renderAgentCards(state) {
  const m = state.metrics;
  const blockedText = m.blocked_roads > 0 ? `${m.blocked_roads} Blocked` : (m.degraded_roads > 0 ? `${m.degraded_roads} Degraded` : "Clear");
  const weatherCls = m.blocked_roads > 0 ? "status-danger" : (m.degraded_roads > 0 ? "status-warn" : "status-ok");
  const routingText = m.reroutes_performed > 0 ? `${m.reroutes_performed} Rerouted` : "Optimal";
  const fleetText = m.active_vehicles > 0 ? `${m.active_vehicles} En Route` : "4 Ready";
  const totalAvail = Object.values(state.suppliers).reduce(
    (sum, s) => sum + Object.entries(s.inventory).reduce((a, [k, val]) => a + (val - (s.reserved[k] || 0)), 0),
    0
  );

  document.getElementById("agentGrid").innerHTML = `
    <div class="agent-card"><div class="agent-name">Weather Agent</div><div class="agent-status ${weatherCls}">${escapeHtml(blockedText)}</div></div>
    <div class="agent-card"><div class="agent-name">Supplier Agent</div><div class="agent-status status-info">${Number(totalAvail)} Units Ready</div></div>
    <div class="agent-card"><div class="agent-name">Routing Agent</div><div class="agent-status status-guide">${escapeHtml(routingText)}</div></div>
    <div class="agent-card"><div class="agent-name">Fleet Agent</div><div class="agent-status status-ok">${escapeHtml(fleetText)}</div></div>
  `;
}

function renderMessages(state) {
  document.getElementById("msgCount").textContent = `${Number(state.messages.length)} events`;
  document.getElementById("messagesList").innerHTML = state.messages.map((m) => `
    <div class="list-item">
      <div class="item-top">
        <span>${escapeHtml(m.from_agent)} → ${escapeHtml(m.to_agent)}</span>
        <span class="pill pill-info">${escapeHtml(m.intent)}</span>
      </div>
      <div class="muted">${escapeHtml(m.summary)}</div>
    </div>`).join("");
}

function renderOrders(state) {
  const orders = Object.values(state.orders).reverse();
  document.getElementById("ordersList").innerHTML = orders.length ? orders.map((o) => {
    const pct = Math.min(100, Math.round((Number(o.fulfilled_qty) / Math.max(1, Number(o.quantity))) * 100));
    const destName = state.nodes[o.target_node]?.name || o.target_node;
    return `
      <div class="list-item">
        <div class="item-top">
          <span>${escapeHtml(o.quantity)}x ${escapeHtml(o.supply_type)} → ${escapeHtml(destName)}</span>
          <span class="pill ${pillClass(o.status)}">${escapeHtml(o.status)}</span>
        </div>
        <progress class="progress-bar ${o.status === "delivered" ? "ok" : ""}" value="${pct}" max="100"></progress>
        <div class="muted">${escapeHtml(o.id)} · ${Number(o.fulfilled_qty)}/${Number(o.quantity)} delivered (${pct}%) · Priority: ${escapeHtml(o.priority)}</div>
      </div>`;
  }).join("") : `<div class="muted">No relief orders yet. Click "1. Dispatch Medical Aid" above to start.</div>`;
}

function renderFleet(state) {
  document.getElementById("fleetList").innerHTML = Object.values(state.vehicles).map((v) => {
    const locName = state.nodes[v.current_node]?.name || v.current_node;
    const fuel = Math.min(100, Math.max(0, Number(v.fuel_pct)));
    return `
      <div class="list-item">
        <div class="item-top">
          <span>${escapeHtml(v.callsign)} <span class="muted">(${escapeHtml(v.capability)} · cap ${Number(v.capacity_units)})</span></span>
          <span class="pill ${pillClass(v.status)}">${escapeHtml(humanVehicleStatus(v.status))}</span>
        </div>
        <progress class="progress-bar ${fuel < 30 ? "warn" : "ok"}" value="${fuel}" max="100"></progress>
        <div class="muted">At ${escapeHtml(locName)} · Fuel ${fuel}% ${v.route.length ? `· Route: ${v.route.map(escapeHtml).join(" → ")}` : ""}</div>
      </div>`;
  }).join("");
}

function renderSuppliers(state) {
  document.getElementById("suppliersList").innerHTML = Object.values(state.suppliers).map((s) => {
    const bars = Object.entries(s.inventory).map(([k, total]) => {
      const avail = Math.max(0, Number(total) - Number(s.reserved[k] || 0));
      const pct = Math.round((avail / Math.max(1, Number(total))) * 100);
      return `
        <div class="stock-row">
          <span class="muted">${escapeHtml(k)}</span>
          <progress class="progress-bar ${pct < 35 ? "warn" : ""}" value="${pct}" max="100"></progress>
          <span class="stock-val">${avail}/${Number(total)}</span>
        </div>`;
    }).join("");
    return `
      <div class="list-item">
        <div class="item-top"><span>${escapeHtml(s.name)}</span><span class="pill pill-info">${escapeHtml(s.node_id)}</span></div>
        ${bars}
      </div>`;
  }).join("");
}

function renderRoads(state) {
  document.getElementById("roadsList").innerHTML = Object.values(state.edges).map((e) => {
    const aName = state.nodes[e.from_node]?.name || e.from_node;
    const bName = state.nodes[e.to_node]?.name || e.to_node;
    const isBlocked = e.status === "blocked";
    return `
      <div class="list-item road-row">
        <div>
          <div class="road-title">${escapeHtml(aName)} ↔ ${escapeHtml(bName)}</div>
          <div class="muted">${escapeHtml(e.id)} · ${Number(e.distance_km)}km · <span class="pill ${pillClass(e.status)}">${escapeHtml(e.status)}</span></div>
        </div>
        <button type="button" class="btn btn-xs ${isBlocked ? "" : "btn-warn"}" data-road-id="${escapeHtml(e.id)}" data-block="${isBlocked ? "false" : "true"}">
          ${isBlocked ? "Reopen" : "Block"}
        </button>
      </div>`;
  }).join("");
}

async function refresh() {
  try {
    const state = await api("/api/state");
    renderState(state);
  } catch (_) {}
}

function appendChat(role, meta, text) {
  const feed = document.getElementById("guideChat");
  const div = document.createElement("div");
  div.className = `chat-msg ${role}`;
  const metaDiv = document.createElement("div");
  metaDiv.className = "chat-meta";
  metaDiv.textContent = meta;
  const bodyDiv = document.createElement("div");
  bodyDiv.textContent = text;
  div.appendChild(metaDiv);
  div.appendChild(bodyDiv);
  feed.appendChild(div);
  feed.scrollTop = feed.scrollHeight;
}

async function askSurvivalGuide(questionText) {
  const q = questionText.trim();
  if (!q) return;
  switchTab("guide");
  appendChat("user", "You", q);
  const btn = document.getElementById("guideSubmitBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/survival-guide", "POST", { question: q });
    const modeLabel = res.mode === "groq-llm" ? "Groq AI · Live Telemetry" : "Offline Safety Engine";
    document.getElementById("guideModeBadge").textContent = res.mode === "groq-llm" ? "Groq AI" : "Offline Engine";
    appendChat("bot", `Survival Guide (${modeLabel})`, res.answer);
  } catch (_) {
    appendChat("bot", "Survival Guide", "Unable to reach server right now. Move to high ground and avoid floodwater.");
  } finally {
    btn.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("openGuideBtn").addEventListener("click", () => switchTab("guide"));

  document.getElementById("demoDispatchBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/orders", "POST", {
        target_node: "SHL-BASIN",
        supply_type: "medical",
        quantity: 80,
        priority: "critical",
        notes: "Guided urgent medical relief demo",
      });
      renderState(res.state);
      showBanner(`Dispatched 80x Medical Kits to East Basin Shelter (${res.order.id}).`);
    } catch (_) {}
  });

  document.getElementById("demoFloodBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/hazards", "POST", {
        zone_id: "WZ-RIVER",
        rainfall_mmh: 118,
        flood_depth_m: 1.5,
        reason: "Flash flood surge at Central River",
      });
      renderState(res.state);
      showBanner("Flash flood surge triggered! RoutingAgent re-evaluated active convoys.");
    } catch (_) {}
  });

  document.getElementById("resetBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/reset", "POST");
      renderState(res.state);
      showBanner("Regional scenario reset.");
    } catch (_) {}
  });

  document.getElementById("toggleMonitorBtn").addEventListener("click", async () => {
    try {
      await api("/api/monitor/toggle", "POST");
      await refresh();
    } catch (_) {}
  });

  document.getElementById("stepBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/step", "POST");
      renderState(res.state);
    } catch (_) {}
  });

  document.getElementById("quickOrderForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/orders", "POST", {
        target_node: document.getElementById("targetSelect").value,
        supply_type: document.getElementById("supplySelect").value,
        quantity: parseInt(document.getElementById("qtyInput").value, 10) || 80,
        priority: document.getElementById("prioritySelect").value,
      });
      renderState(res.state);
      showBanner(`Order ${res.order.id} dispatched (${res.order.status}).`);
    } catch (_) {}
  });

  document.getElementById("nlForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("nlInput");
    if (!input.value.trim()) return;
    try {
      const res = await api("/api/report", "POST", { text: input.value.trim() });
      input.value = "";
      renderState(res.state);
      showBanner("Field report parsed by CoordinatorAgent.");
    } catch (_) {}
  });

  document.getElementById("roadsList").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-road-id]");
    if (!btn) return;
    const edgeId = btn.dataset.roadId;
    const block = btn.dataset.block === "true";
    try {
      const res = await api("/api/hazards", "POST", {
        edge_id: edgeId,
        force_block: block,
        reason: block ? "Operator closed road corridor" : "Road reopened",
      });
      renderState(res.state);
      showBanner(`${edgeId} ${block ? "blocked" : "reopened"} — routes updated.`);
    } catch (_) {}
  });

  document.querySelectorAll(".quick-chip").forEach((chip) => {
    chip.addEventListener("click", () => askSurvivalGuide(chip.dataset.prompt || ""));
  });

  document.getElementById("guideForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = document.getElementById("guideInput");
    const q = input.value;
    input.value = "";
    askSurvivalGuide(q);
  });

  refresh();
  setInterval(refresh, 2000);
});
