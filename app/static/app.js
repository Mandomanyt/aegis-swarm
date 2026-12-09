let initializedSelects = false;
let bannerTimer = null;
let lastState = null;
let selectedTarget = null; // { kind: "node" | "edge", id: string }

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

function humanCapability(cap) {
  return ({
    standard: "Standard Truck",
    offroad_4x4: "4x4 Rescue",
    amphibious: "Amphibious",
  })[cap] || cap;
}

function formatSimMinutes(mins) {
  if (mins < 60) return `+${mins}m`;
  const h = Math.floor(mins / 60);
  const rem = mins % 60;
  return `+${h}h ${rem}m`;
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
    return `${v.callsign} is holding at ${state.nodes[v.current_node]?.name || v.current_node} waiting for a safe route to ${state.nodes[v.pending_goal]?.name || v.pending_goal}.`;
  }
  if (activeVehs.length > 0) {
    const v = activeVehs[0];
    const order = state.orders[v.assigned_order_id];
    const dest = order ? state.nodes[order.target_node]?.name : v.route[v.route.length - 1];
    const bypass = blocked.length ? ` (detouring around ${blocked.length} closed corridor${blocked.length > 1 ? "s" : ""})` : "";
    const qtyLabel = order ? `${order.quantity}x ${order.supply_type}` : "relief supplies";
    return `${v.callsign} is ${v.status === "en_route_to_target" ? "delivering" : "picking up"} ${qtyLabel} for ${dest}${bypass}.`;
  }
  if (blocked.length > 0) {
    return `${blocked.length} road${blocked.length > 1 ? "s are" : " is"} closed by floodwater. Click "1. Dispatch Aid" or any shelter to route around closures.`;
  }
  return `All corridors monitored. Click "1. Dispatch Aid" or click any shelter/road on the map.`;
}

function curvePathAndMid(a, b, edgeId) {
  const x1 = Number(a.x);
  const y1 = Number(a.y);
  const x2 = Number(b.x);
  const y2 = Number(b.y);
  const dx = x2 - x1;
  const dy = y2 - y1;
  const len = Math.hypot(dx, dy) || 1;
  // Deterministic gentle bend so roads feel organic instead of ruler lines
  const sign = (edgeId.charCodeAt(edgeId.length - 1) % 2 === 0) ? 1 : -1;
  const offset = Math.min(20, len * 0.08) * sign;
  const cx = (x1 + x2) / 2 - (dy / len) * offset;
  const cy = (y1 + y2) / 2 + (dx / len) * offset;
  const mx = 0.25 * x1 + 0.5 * cx + 0.25 * x2;
  const my = 0.25 * y1 + 0.5 * cy + 0.25 * y2;
  return { d: `M ${x1} ${y1} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${x2} ${y2}`, mx, my };
}

function renderInspector(state) {
  const box = document.getElementById("mapInspector");
  if (!selectedTarget) {
    box.hidden = true;
    return;
  }
  if (selectedTarget.kind === "node") {
    const n = state.nodes[selectedTarget.id];
    if (!n) { box.hidden = true; return; }
    let details = `${escapeHtml(n.kind.toUpperCase())} · Elevation ${Number(n.elevation_m)}m${n.flood_prone ? " · Flood-prone" : " · High ground"}`;
    let actionsHtml = "";
    if (n.kind === "shelter") {
      actionsHtml = `
        <button type="button" class="btn btn-xs btn-primary" data-insp-dispatch="${escapeHtml(n.id)}" data-supply="medical">Send 80 Medical</button>
        <button type="button" class="btn btn-xs" data-insp-dispatch="${escapeHtml(n.id)}" data-supply="water">Send 80 Water</button>
      `;
    } else if (n.kind === "supplier" && state.suppliers[n.id]) {
      const sup = state.suppliers[n.id];
      const items = Object.entries(sup.inventory)
        .map(([k, v]) => `${escapeHtml(k)}: ${Number(v) - Number(sup.reserved[k] || 0)}`)
        .join(" · ");
      details = items;
    }
    box.innerHTML = `
      <div class="insp-head">
        <span>${escapeHtml(n.name)}</span>
        <button type="button" class="insp-close" id="inspCloseBtn" aria-label="Close inspector">×</button>
      </div>
      <div class="muted">${details}</div>
      ${actionsHtml ? `<div class="insp-actions">${actionsHtml}</div>` : ""}
    `;
    box.hidden = false;
    return;
  }

  const e = state.edges[selectedTarget.id];
  if (!e) { box.hidden = true; return; }
  const aName = state.nodes[e.from_node]?.name || e.from_node;
  const bName = state.nodes[e.to_node]?.name || e.to_node;
  const isBlocked = e.status === "blocked";
  box.innerHTML = `
    <div class="insp-head">
      <span>${escapeHtml(aName)} ↔ ${escapeHtml(bName)}</span>
      <button type="button" class="insp-close" id="inspCloseBtn" aria-label="Close inspector">×</button>
    </div>
    <div class="muted">${Number(e.distance_km)}km · Status: <strong>${escapeHtml(e.status.toUpperCase())}</strong>${e.reason ? " · " + escapeHtml(e.reason) : ""}</div>
    <div class="insp-actions">
      <button type="button" class="btn btn-xs ${isBlocked ? "btn-primary" : "btn-warn"}" data-insp-edge="${escapeHtml(e.id)}" data-block="${isBlocked ? "false" : "true"}">
        ${isBlocked ? "Reopen Corridor" : "Close Corridor"}
      </button>
    </div>
  `;
  box.hidden = false;
}

function renderState(state) {
  lastState = state;
  populateDropdowns(state);
  const m = state.metrics;

  document.getElementById("simTimeLabel").textContent = `Sim ${formatSimMinutes(m.tick * 4)} · Click map to inspect`;
  const monBtn = document.getElementById("toggleMonitorBtn");
  document.getElementById("monitorLabel").textContent = state.auto_monitor ? "LIVE" : "PAUSED";
  monBtn.className = state.auto_monitor ? "btn btn-live" : "btn btn-live paused";
  monBtn.setAttribute("aria-pressed", String(Boolean(state.auto_monitor)));

  document.getElementById("miniStats").innerHTML = `
    <span class="stat-pill">Orders: <strong>${Number(m.active_orders)}</strong> active · <strong>${Number(m.delivered_orders)}</strong> done</span>
    <span class="stat-pill">Fleet: <strong>${Number(m.active_vehicles)}</strong> moving</span>
    <span class="stat-pill ${m.blocked_roads ? "warn" : ""}">Closed: <strong>${Number(m.blocked_roads)}</strong></span>
    <span class="stat-pill">Reroutes: <strong>${Number(m.reroutes_performed)}</strong></span>
  `;

  const ordersBadge = document.getElementById("ordersBadge");
  ordersBadge.textContent = String(m.active_orders);
  ordersBadge.hidden = m.active_orders === 0;

  const activeStrip = document.getElementById("activeStrip");
  const activeOrders = Object.values(state.orders).filter((o) => o.status !== "delivered");
  if (activeOrders.length > 0) {
    const top = activeOrders[activeOrders.length - 1];
    const destName = state.nodes[top.target_node]?.name || top.target_node;
    const pct = Math.min(100, Math.round((Number(top.fulfilled_qty) / Math.max(1, Number(top.quantity))) * 100));
    activeStrip.innerHTML = `
      <div><strong>Active Delivery:</strong> ${Number(top.quantity)}x ${escapeHtml(top.supply_type)} → ${escapeHtml(destName)} (${escapeHtml(top.status)})</div>
      <progress class="progress-bar ok" value="${pct}" max="100"></progress>
    `;
    activeStrip.hidden = false;
  } else {
    activeStrip.hidden = true;
  }

  document.getElementById("situationText").textContent = buildSituationText(state);

  renderMap(state);
  renderInspector(state);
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
  const directedRoutes = [];

  Object.values(state.vehicles).forEach((v) => {
    for (let i = 0; i < v.route.length - 1; i++) {
      activePairs.add(`${v.route[i]}|${v.route[i + 1]}`);
      activePairs.add(`${v.route[i + 1]}|${v.route[i]}`);
      directedRoutes.push([v.route[i], v.route[i + 1]]);
    }
  });

  const defs = `
    <defs>
      <pattern id="mapGrid" width="40" height="40" patternUnits="userSpaceOnUse">
        <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#e2e8f0" stroke-width="0.7" opacity="0.65" />
      </pattern>
      <marker id="arrowBlue" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
        <path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="#0284c7" />
      </marker>
    </defs>
  `;

  const terrainLayer = `
    <rect width="960" height="580" fill="#f5f8fc" />
    <rect width="960" height="580" fill="url(#mapGrid)" />
    <ellipse cx="470" cy="110" rx="280" ry="90" fill="#ecfdf5" opacity="0.75" />
    <path d="M 0 365 Q 250 320 450 315 T 960 245" fill="none" stroke="#bae6fd" stroke-width="34" stroke-linecap="round" opacity="0.55" />
    <path d="M 0 365 Q 250 320 450 315 T 960 245" fill="none" stroke="#7dd3fc" stroke-width="18" stroke-linecap="round" opacity="0.65" />
    <text x="80" y="340" fill="#0369a1" font-size="10" font-weight="600" opacity="0.65">CENTRAL RIVER BASIN</text>
    <text x="455" y="55" fill="#047857" font-size="10" font-weight="600" opacity="0.65">HIGHLAND RIDGE (SAFE ELEVATION)</text>
  `;

  const zonesSvg = Object.values(state.weather_zones).map((z) => `
    <g>
      <title>${escapeHtml(z.name)}: ${Number(z.rainfall_mmh)}mm/h rain, ${Number(z.flood_depth_m)}m flood</title>
      <circle cx="${Number(z.center_x)}" cy="${Number(z.center_y)}" r="${Number(z.radius)}"
        fill="rgba(139,92,246,${0.08 + Number(z.severity) * 0.14})"
        stroke="#7c3aed" stroke-width="1.5" stroke-dasharray="6 4" stroke-opacity="0.65" />
      <text x="${Number(z.center_x)}" y="${Number(z.center_y) - Number(z.radius) - 7}" text-anchor="middle"
        fill="#5b21b6" font-size="10.5" font-weight="700" stroke="#f5f8fc" stroke-width="4" paint-order="stroke">
        ${escapeHtml(z.name)} (${Number(z.flood_depth_m)}m)
      </text>
    </g>
  `).join("");

  const edgesSvg = Object.values(state.edges).map((e) => {
    const a = state.nodes[e.from_node];
    const b = state.nodes[e.to_node];
    const active = activePairs.has(`${e.from_node}|${e.to_node}`);
    const { d, mx, my } = curvePathAndMid(a, b, e.id);
    let color = "#10b981";
    if (e.status === "degraded") color = "#f59e0b";
    if (e.status === "blocked") color = "#ef4444";
    const dash = e.status === "blocked" ? 'stroke-dasharray="7 5"' : (e.status === "degraded" ? 'stroke-dasharray="10 4"' : "");
    const closureMark = e.status === "blocked" ? `
      <circle cx="${mx}" cy="${my}" r="9" fill="#fee2e2" stroke="#dc2626" stroke-width="1.8" />
      <path d="M ${mx - 3.5} ${my - 3.5} L ${mx + 3.5} ${my + 3.5} M ${mx + 3.5} ${my - 3.5} L ${mx - 3.5} ${my + 3.5}" stroke="#dc2626" stroke-width="2" stroke-linecap="round" />
    ` : "";
    return `
      <g class="map-clickable" data-edge-id="${escapeHtml(e.id)}" tabindex="0" role="button" aria-label="Corridor ${escapeHtml(a.name)} to ${escapeHtml(b.name)}, ${escapeHtml(e.status)}">
        <title>${escapeHtml(a.name)} ↔ ${escapeHtml(b.name)} (${Number(e.distance_km)}km, ${escapeHtml(e.status)})${e.reason ? " — " + escapeHtml(e.reason) : ""}</title>
        <path d="${d}" fill="none" stroke="transparent" stroke-width="14" />
        <path d="${d}" fill="none" stroke="#ffffff" stroke-width="${active ? 8 : 6}" stroke-linecap="round" opacity="0.9" />
        <path d="${d}" fill="none" stroke="${active ? "#0284c7" : color}" stroke-width="${active ? 3.8 : 2.8}" stroke-linecap="round" ${dash} />
        ${closureMark}
      </g>
    `;
  }).join("");

  const convoyOverlaySvg = directedRoutes.map(([fromId, toId]) => {
    const a = state.nodes[fromId];
    const b = state.nodes[toId];
    const edge = Object.values(state.edges).find(
      (ed) => (ed.from_node === fromId && ed.to_node === toId) || (ed.from_node === toId && ed.to_node === fromId)
    );
    if (!a || !b || !edge) return "";
    const { d } = curvePathAndMid(a, b, edge.id);
    const reverseD = edge.from_node === fromId ? d : curvePathAndMid(b, a, edge.id).d;
    return `<path d="${reverseD}" fill="none" stroke="#38bdf8" stroke-width="3.5" class="convoy-pulse" marker-end="url(#arrowBlue)" />`;
  }).join("");

  const nodesSvg = Object.values(state.nodes).map((n) => {
    let shape = "";
    if (n.kind === "supplier") {
      shape = `
        <rect x="${Number(n.x) - 10}" y="${Number(n.y) - 10}" width="20" height="20" rx="5" fill="#0284c7" stroke="#ffffff" stroke-width="2.2" />
        <path d="M ${Number(n.x) - 4} ${Number(n.y) - 1} h 8 M ${Number(n.x) - 4} ${Number(n.y) + 3} h 8" stroke="#ffffff" stroke-width="1.8" stroke-linecap="round" />
      `;
    } else if (n.kind === "shelter") {
      shape = `
        <circle cx="${Number(n.x)}" cy="${Number(n.y)}" r="12" fill="#e11d48" stroke="#ffffff" stroke-width="2.2" />
        <path d="M ${Number(n.x) - 4.5} ${Number(n.y)} h 9 M ${Number(n.x)} ${Number(n.y) - 4.5} v 9" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" />
      `;
    } else if (n.kind === "hub") {
      shape = `<polygon points="${Number(n.x)},${Number(n.y) - 12} ${Number(n.x) + 12},${Number(n.y)} ${Number(n.x)},${Number(n.y) + 12} ${Number(n.x) - 12},${Number(n.y)}" fill="#6d28d9" stroke="#ffffff" stroke-width="2.2" />`;
    } else {
      shape = `<circle cx="${Number(n.x)}" cy="${Number(n.y)}" r="6.5" fill="#475569" stroke="#ffffff" stroke-width="2" />`;
    }
    const labelY = Number(n.y) + (n.kind === "junction" ? 19 : 25);
    return `
      <g class="map-clickable" data-node-id="${escapeHtml(n.id)}" tabindex="0" role="button" aria-label="${escapeHtml(n.name)} (${escapeHtml(n.kind)})">
        <title>Click to inspect ${escapeHtml(n.name)} (${escapeHtml(n.kind)}, ${Number(n.elevation_m)}m)</title>
        ${shape}
        <text x="${Number(n.x)}" y="${labelY}" text-anchor="middle"
          fill="#0f172a" font-size="11" font-weight="700" stroke="#f5f8fc" stroke-width="4" paint-order="stroke">${escapeHtml(n.name)}</text>
      </g>
    `;
  }).join("");

  const vehiclesSvg = Object.values(state.vehicles).map((v) => {
    const color = v.status === "stranded" ? "#dc2626" : (v.status === "idle" ? "#475569" : "#0284c7");
    const yOffset = v.status === "idle" ? -24 : -18;
    return `
      <g transform="translate(${Number(v.x)}, ${Number(v.y) + yOffset})">
        <title>${escapeHtml(v.callsign)} (${escapeHtml(humanCapability(v.capability))}) · ${escapeHtml(humanVehicleStatus(v.status))}</title>
        <rect x="-44" y="-11" width="88" height="20" rx="10" fill="${color}" stroke="#ffffff" stroke-width="2" />
        <text x="0" y="3" text-anchor="middle" fill="#ffffff" font-size="9.5" font-weight="700">${escapeHtml(v.callsign)}</text>
      </g>
    `;
  }).join("");

  svg.innerHTML = defs + terrainLayer + zonesSvg + edgesSvg + convoyOverlaySvg + nodesSvg + vehiclesSvg;
}

function renderAgentCards(state) {
  const m = state.metrics;
  const blockedText = m.blocked_roads > 0 ? `${m.blocked_roads} Closed` : (m.degraded_roads > 0 ? `${m.degraded_roads} Flooded` : "All Open");
  const weatherCls = m.blocked_roads > 0 ? "status-danger" : (m.degraded_roads > 0 ? "status-warn" : "status-ok");
  const routingText = m.reroutes_performed > 0 ? `${m.reroutes_performed} Detoured` : "Optimal";
  const fleetText = m.active_vehicles > 0 ? `${m.active_vehicles} Active` : "4 Ready";
  const totalAvail = Object.values(state.suppliers).reduce(
    (sum, s) => sum + Object.entries(s.inventory).reduce((a, [k, val]) => a + (val - (s.reserved[k] || 0)), 0),
    0
  );

  document.getElementById("agentGrid").innerHTML = `
    <div class="agent-card"><div class="agent-name">Weather Monitor</div><div class="agent-status ${weatherCls}">${escapeHtml(blockedText)}</div></div>
    <div class="agent-card"><div class="agent-name">Supplier Stock</div><div class="agent-status status-info">${Number(totalAvail)} Units Ready</div></div>
    <div class="agent-card"><div class="agent-name">Safe Router</div><div class="agent-status status-guide">${escapeHtml(routingText)}</div></div>
    <div class="agent-card"><div class="agent-name">Fleet Monitor</div><div class="agent-status status-ok">${escapeHtml(fleetText)}</div></div>
  `;
}

function renderMessages(state) {
  document.getElementById("msgCount").textContent = `${Number(state.messages.length)} updates`;
  document.getElementById("messagesList").innerHTML = state.messages.map((m) => `
    <div class="list-item">
      <div class="item-top">
        <span>${escapeHtml(m.from_agent.replace("Agent", ""))} → ${escapeHtml(m.to_agent === "ALL" ? "Swarm" : m.to_agent.replace("Agent", ""))}</span>
        <span class="pill pill-info">${escapeHtml(m.intent.replaceAll("_", " "))}</span>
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
        <div class="muted">${Number(o.fulfilled_qty)}/${Number(o.quantity)} delivered (${pct}%) · Priority: ${escapeHtml(o.priority)}</div>
      </div>`;
  }).join("") : `<div class="muted">No relief orders yet. Click "1. Dispatch Aid" or click a shelter on the map.</div>`;
}

function renderFleet(state) {
  document.getElementById("fleetList").innerHTML = Object.values(state.vehicles).map((v) => {
    const locName = state.nodes[v.current_node]?.name || v.current_node;
    const fuel = Math.min(100, Math.max(0, Number(v.fuel_pct)));
    const routeNames = v.route.map((nid) => state.nodes[nid]?.name || nid);
    return `
      <div class="list-item">
        <div class="item-top">
          <span>${escapeHtml(v.callsign)} <span class="muted">(${escapeHtml(humanCapability(v.capability))} · cap ${Number(v.capacity_units)})</span></span>
          <span class="pill ${pillClass(v.status)}">${escapeHtml(humanVehicleStatus(v.status))}</span>
        </div>
        <progress class="progress-bar ${fuel < 30 ? "warn" : "ok"}" value="${fuel}" max="100"></progress>
        <div class="muted">At ${escapeHtml(locName)} · Fuel ${fuel}% ${routeNames.length ? `· Via ${routeNames.map(escapeHtml).join(" → ")}` : ""}</div>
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
        <div class="item-top"><span>${escapeHtml(s.name)}</span><span class="pill pill-ok">Operational</span></div>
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
          <div class="muted">${Number(e.distance_km)}km · <span class="pill ${pillClass(e.status)}">${escapeHtml(e.status)}</span></div>
        </div>
        <button type="button" class="btn btn-xs ${isBlocked ? "" : "btn-warn"}" data-road-id="${escapeHtml(e.id)}" data-block="${isBlocked ? "false" : "true"}">
          ${isBlocked ? "Reopen" : "Close"}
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

async function dispatchOrderPayload(targetNode, supplyType, quantity, priority, bannerMsg) {
  try {
    const res = await api("/api/orders", "POST", {
      target_node: targetNode,
      supply_type: supplyType,
      quantity,
      priority,
    });
    renderState(res.state);
    showBanner(bannerMsg || `Dispatched ${quantity}x ${supplyType} (${res.order.status}).`);
  } catch (_) {}
}

async function toggleEdgePayload(edgeId, block) {
  try {
    const res = await api("/api/hazards", "POST", {
      edge_id: edgeId,
      force_block: block,
      reason: block ? "Operator closed road corridor" : "Road reopened",
    });
    renderState(res.state);
    showBanner(`Corridor ${block ? "closed" : "reopened"} — active convoys re-evaluated.`);
  } catch (_) {}
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("modeFormBtn").addEventListener("click", () => {
    document.getElementById("modeFormBtn").classList.add("active");
    document.getElementById("modeTextBtn").classList.remove("active");
    document.getElementById("quickOrderForm").hidden = false;
    document.getElementById("nlForm").hidden = true;
  });

  document.getElementById("modeTextBtn").addEventListener("click", () => {
    document.getElementById("modeTextBtn").classList.add("active");
    document.getElementById("modeFormBtn").classList.remove("active");
    document.getElementById("quickOrderForm").hidden = true;
    document.getElementById("nlForm").hidden = false;
    document.getElementById("nlInput").focus();
  });

  document.getElementById("demoDispatchBtn").addEventListener("click", () =>
    dispatchOrderPayload("SHL-BASIN", "medical", 80, "critical", "Urgent 80x Medical Kits dispatched to East Basin Shelter.")
  );

  document.getElementById("demoFloodBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/hazards", "POST", {
        zone_id: "WZ-RIVER",
        rainfall_mmh: 120,
        flood_depth_m: 1.55,
        reason: "Flash flood surge at Central River",
      });
      renderState(res.state);
      showBanner("Flash flood surge triggered! Safe Router re-evaluated active convoys.");
    } catch (_) {}
  });

  document.getElementById("resetBtn").addEventListener("click", async () => {
    try {
      selectedTarget = null;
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

  document.getElementById("quickOrderForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const target = document.getElementById("targetSelect").value;
    const supply = document.getElementById("supplySelect").value;
    const qty = parseInt(document.getElementById("qtyInput").value, 10) || 80;
    const priority = document.getElementById("prioritySelect").value;
    dispatchOrderPayload(target, supply, qty, priority);
  });

  document.getElementById("nlForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("nlInput");
    if (!input.value.trim()) return;
    try {
      const res = await api("/api/report", "POST", { text: input.value.trim() });
      input.value = "";
      renderState(res.state);
      showBanner("Field report analyzed and acted upon.");
    } catch (_) {}
  });

  // Map click & keyboard inspect
  const handleMapSelect = (el) => {
    const nodeEl = el.closest("[data-node-id]");
    if (nodeEl && lastState) {
      selectedTarget = { kind: "node", id: nodeEl.dataset.nodeId };
      renderInspector(lastState);
      return;
    }
    const edgeEl = el.closest("[data-edge-id]");
    if (edgeEl && lastState) {
      selectedTarget = { kind: "edge", id: edgeEl.dataset.edgeId };
      renderInspector(lastState);
    }
  };
  document.getElementById("mapSvg").addEventListener("click", (e) => handleMapSelect(e.target));
  document.getElementById("mapSvg").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      handleMapSelect(e.target);
    }
  });

  document.getElementById("mapInspector").addEventListener("click", (e) => {
    if (e.target.id === "inspCloseBtn") {
      selectedTarget = null;
      if (lastState) renderInspector(lastState);
      return;
    }
    const dispBtn = e.target.closest("button[data-insp-dispatch]");
    if (dispBtn) {
      dispatchOrderPayload(dispBtn.dataset.inspDispatch, dispBtn.dataset.supply, 80, "critical");
      return;
    }
    const edgeBtn = e.target.closest("button[data-insp-edge]");
    if (edgeBtn) {
      toggleEdgePayload(edgeBtn.dataset.inspEdge, edgeBtn.dataset.block === "true");
    }
  });

  document.getElementById("roadsList").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-road-id]");
    if (!btn) return;
    toggleEdgePayload(btn.dataset.roadId, btn.dataset.block === "true");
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
