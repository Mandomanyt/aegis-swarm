let initializedSelects = false;
let bannerTimer = null;
let lastState = null;

let map = null;
let layers = {
  zones: null,
  edges: null,
  convoys: null,
  nodes: null,
  vehicles: null,
};
const zoneCircles = new Map();
const edgeObjects = new Map();
const nodeObjects = new Map();
const vehicleObjects = new Map();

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
    const error = new Error(msg);
    error.isHttp = true;
    error.status = res.status;
    throw error;
  }
  return res.json();
}

function setConnectionStatus(online) {
  const monBtn = document.getElementById("toggleMonitorBtn");
  const monLbl = document.getElementById("monitorLabel");
  if (!monBtn || !monLbl) return;
  if (!online) {
    monLbl.textContent = "OFFLINE";
    monBtn.className = "btn btn-live offline";
  }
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
  const mapCard = document.getElementById("mapPanelCard");
  const workspace = document.getElementById("mainWorkspace");
  const isMapView = tabKey === "swarm";
  if (mapCard) mapCard.hidden = !isMapView;
  if (workspace) workspace.classList.toggle("full-view", !isMapView);
  if (isMapView && map) {
    setTimeout(() => { if (map) map.invalidateSize(); }, 50);
  }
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
    stranded: "Held",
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

let mapFitted = false;

function initLeafletMap(state) {
  if (map || typeof L === "undefined") return;
  map = L.map("leafletMap", { zoomControl: true }).setView([16.504, 80.616], 11);
  L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
    attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
    maxZoom: 18,
  }).addTo(map);

  layers.zones = L.layerGroup().addTo(map);
  layers.edges = L.layerGroup().addTo(map);
  layers.convoys = L.layerGroup().addTo(map);
  layers.nodes = L.layerGroup().addTo(map);
  layers.vehicles = L.layerGroup().addTo(map);

  if (state && !mapFitted) {
    const pts = Object.values(state.nodes).map((n) => [Number(n.lat), Number(n.lng)]);
    if (pts.length) {
      map.fitBounds(pts, { padding: [46, 56] });
      mapFitted = true;
    }
  }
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
    const bypass = blocked.length ? ` (avoiding ${blocked.length} closed road${blocked.length > 1 ? "s" : ""})` : "";
    const qtyLabel = order ? `${order.quantity}x ${order.supply_type}` : "relief supplies";
    return `${v.callsign} is ${v.status === "en_route_to_target" ? "delivering" : "loading"} ${qtyLabel} for ${dest} · ETA ${Number(v.eta_minutes)}m${bypass}.`;
  }
  if (blocked.length > 0) {
    return `${blocked.length} road${blocked.length > 1 ? "s are" : " is"} closed in Vijayawada. Click "1. Dispatch Aid" or any shelter on the map to route around closures.`;
  }
  return `All corridors monitored across Vijayawada. Click "1. Dispatch Aid" or click any shelter/road on the map.`;
}

function renderState(state) {
  lastState = state;
  initLeafletMap(state);
  populateDropdowns(state);
  const m = state.metrics;

  document.getElementById("scenarioSelect").value = state.scenario || "flood";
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

  const kpiStrip = document.getElementById("kpiStrip");
  if (kpiStrip) {
    const totalVehs = Object.keys(state.vehicles || {}).length || 4;
    kpiStrip.innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Active Orders</div><div class="kpi-val">${Number(m.active_orders)}</div><div class="kpi-sub">${Number(m.delivered_orders)} delivered</div></div>
      <div class="kpi-card"><div class="kpi-label">Fleet En Route</div><div class="kpi-val">${Number(m.active_vehicles)} / ${totalVehs}</div><div class="kpi-sub">Active vehicles</div></div>
      <div class="kpi-card"><div class="kpi-label">Disrupted Roads</div><div class="kpi-val">${Number(m.blocked_roads)} closed</div><div class="kpi-sub">${Number(m.degraded_roads || 0)} caution corridors</div></div>
      <div class="kpi-card"><div class="kpi-label">Dynamic Reroutes</div><div class="kpi-val">${Number(m.reroutes_performed)}</div><div class="kpi-sub">Autonomous detours</div></div>
    `;
  }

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
  const explainEl = document.getElementById("explainText");
  const activeVeh = Object.values(state.vehicles).find((v) => v.route_reason);
  const recentOrder = Object.values(state.orders).slice(-1)[0];
  const whyText = activeVeh?.route_reason || recentOrder?.explanation || "";
  if (whyText) {
    explainEl.textContent = `AI Decision: ${whyText}`;
    explainEl.hidden = false;
  } else {
    explainEl.hidden = true;
  }

  renderLeafletMap(state);
  renderAccessibleTable(state);
  renderAgentCards(state);
  renderMessages(state);
  renderOrders(state);
  renderFleet(state);
  renderSuppliers(state);
  renderRoads(state);
}

function renderAccessibleTable(state) {
  const wrap = document.getElementById("a11yStatusTable");
  if (!wrap) return;
  const roadRows = Object.values(state.edges).map((e) => {
    const aName = state.nodes[e.from_node]?.name || e.from_node;
    const bName = state.nodes[e.to_node]?.name || e.to_node;
    return `<tr><td>${escapeHtml(aName)} ↔ ${escapeHtml(bName)}</td><td>${Number(e.distance_km)} km</td><td><span class="pill ${pillClass(e.status)}">${escapeHtml(e.status)}</span></td><td>${escapeHtml(e.reason || "Normal traffic")}</td></tr>`;
  }).join("");
  const shelterRows = Object.values(state.nodes)
    .filter((n) => n.kind === "shelter")
    .map((n) => `<tr><td>${escapeHtml(n.name)}</td><td>${Number(n.elevation_m)} m</td><td>${n.flood_prone ? "Flood-prone" : "High ground"}</td><td>Shelter</td></tr>`)
    .join("");
  const fleetRows = Object.values(state.vehicles || {}).map((v) => {
    const cargoText = Object.entries(v.cargo || {}).filter(([, q]) => q > 0).map(([k, q]) => `${q}x ${k}`).join(", ") || "Empty";
    const locName = state.nodes[v.current_node]?.name || v.current_node;
    return `<tr><td>${escapeHtml(v.callsign)} (${escapeHtml(v.capability)})</td><td>ETA ${Number(v.eta_minutes || 0).toFixed(0)}m</td><td>${escapeHtml(v.status)}</td><td>${escapeHtml(locName)} · ${escapeHtml(cargoText)}</td></tr>`;
  }).join("");
  wrap.innerHTML = `
    <table class="a11y-table">
      <caption>Corridor &amp; Shelter Live Operational Status (With Fleet)</caption>
      <thead><tr><th scope="col">Location / Unit</th><th scope="col">Metric</th><th scope="col">Status / Risk</th><th scope="col">Notes</th></tr></thead>
      <tbody>${roadRows}${shelterRows}${fleetRows}</tbody>
    </table>`;
}

function edgeCoordinates(state, edge, reverse = false) {
  const a = state.nodes[edge.from_node];
  const b = state.nodes[edge.to_node];
  const pts = [[Number(a.lat), Number(a.lng)], ...(edge.waypoints || []), [Number(b.lat), Number(b.lng)]];
  return reverse ? pts.reverse() : pts;
}

function renderLeafletMap(state) {
  if (!map) return;

  // 1. Storm / Flood Radar Zones (updated in place)
  const seenZones = new Set();
  Object.values(state.weather_zones).forEach((z) => {
    seenZones.add(z.id);
    const fillOp = 0.12 + Number(z.severity) * 0.16;
    const tip = `${escapeHtml(z.name)}: ${Number(z.rainfall_mmh)}mm/h rain, ${Number(z.flood_depth_m)}m flood`;
    let circle = zoneCircles.get(z.id);
    if (!circle) {
      circle = L.circle([Number(z.center_lat), Number(z.center_lng)], {
        radius: Number(z.radius_km) * 1000,
        color: "#7c3aed",
        weight: 1.5,
        dashArray: "6 4",
        fillColor: "#8b5cf6",
        fillOpacity: fillOp,
      }).addTo(layers.zones);
      circle.bindTooltip(tip);
      zoneCircles.set(z.id, circle);
    } else {
      circle.setLatLng([Number(z.center_lat), Number(z.center_lng)]);
      circle.setRadius(Number(z.radius_km) * 1000);
      circle.setStyle({ fillOpacity: fillOp });
      circle.setTooltipContent(tip);
    }
  });
  for (const [zid, circle] of zoneCircles.entries()) {
    if (!seenZones.has(zid)) {
      layers.zones.removeLayer(circle);
      zoneCircles.delete(zid);
    }
  }

  // 2. Road Corridors with Casings & Preserved Popups
  const activePairs = new Set();
  const directedSegments = [];
  Object.values(state.vehicles).forEach((v) => {
    for (let i = 0; i < v.route.length - 1; i++) {
      activePairs.add(`${v.route[i]}|${v.route[i + 1]}`);
      activePairs.add(`${v.route[i + 1]}|${v.route[i]}`);
      directedSegments.push([v.route[i], v.route[i + 1]]);
    }
  });

  Object.values(state.edges).forEach((e) => {
    const a = state.nodes[e.from_node];
    const b = state.nodes[e.to_node];
    const latlngs = edgeCoordinates(state, e);
    const active = activePairs.has(`${e.from_node}|${e.to_node}`);
    let color = "#10b981";
    if (e.status === "degraded") color = "#f59e0b";
    if (e.status === "blocked") color = "#ef4444";

    const isBlocked = e.status === "blocked";
    const sig = `${e.status}|${active}|${e.reason}`;
    const popupHtml = `
      <div class="popup-title">${escapeHtml(a.name)} ↔ ${escapeHtml(b.name)}</div>
      <div class="popup-meta">${Number(e.distance_km)} km · Status: <strong>${escapeHtml(e.status.toUpperCase())}</strong>${e.reason ? `<br>${escapeHtml(e.reason)}` : ""}</div>
      <div class="popup-actions">
        <button type="button" class="btn btn-xs ${isBlocked ? "btn-primary" : "btn-warn"}" data-insp-edge="${escapeHtml(e.id)}" data-block="${isBlocked ? "false" : "true"}">
          ${isBlocked ? "Reopen Corridor" : "Close Corridor"}
        </button>
      </div>
    `;

    let obj = edgeObjects.get(e.id);
    if (!obj) {
      const casing = L.polyline(latlngs, { color: "#ffffff", weight: active ? 8 : 6, opacity: 0.9 }).addTo(layers.edges);
      const roadLine = L.polyline(latlngs, {
        color: active ? "#0284c7" : color,
        weight: active ? 4.5 : 3.2,
        dashArray: isBlocked ? "7 6" : (e.status === "degraded" ? "10 4" : null),
      }).addTo(layers.edges);
      roadLine.bindPopup(popupHtml);
      obj = { casing, roadLine, closure: null, lastSig: "" };
      edgeObjects.set(e.id, obj);
    }

    if (obj.lastSig !== sig) {
      obj.lastSig = sig;
      obj.casing.setStyle({ weight: active ? 8 : 6 });
      obj.roadLine.setStyle({
        color: active ? "#0284c7" : color,
        weight: active ? 4.5 : 3.2,
        dashArray: isBlocked ? "7 6" : (e.status === "degraded" ? "10 4" : null),
      });
      obj.roadLine.setPopupContent(popupHtml);

      if (isBlocked && !obj.closure) {
        const mid = latlngs[Math.floor(latlngs.length / 2)];
        obj.closure = L.marker(mid, {
          icon: L.divIcon({
            className: "",
            html: `<div class="closure-badge" title="Closed: ${escapeHtml(a.name)} ↔ ${escapeHtml(b.name)}">✕</div>`,
            iconSize: [22, 22],
            iconAnchor: [11, 11],
          }),
        }).addTo(layers.edges);
        obj.closure.bindPopup(popupHtml);
      } else if (isBlocked && obj.closure) {
        obj.closure.setPopupContent(popupHtml);
      } else if (!isBlocked && obj.closure) {
        layers.edges.removeLayer(obj.closure);
        obj.closure = null;
      }
    }
  });

  // 3. Active Animated Convoy Paths
  layers.convoys.clearLayers();
  directedSegments.forEach(([u, v]) => {
    const edge = Object.values(state.edges).find(
      (ed) => (ed.from_node === u && ed.to_node === v) || (ed.from_node === v && ed.to_node === u)
    );
    if (!edge) return;
    const pts = edgeCoordinates(state, edge, edge.from_node !== u);
    L.polyline(pts, {
      color: "#38bdf8",
      weight: 4,
      className: "convoy-pulse",
    }).addTo(layers.convoys);
  });

  // 4. GeoNodes (Created once, popups updated in place so open popups stay open!)
  Object.values(state.nodes).forEach((n) => {
    let popupHtml = "";
    let sig = n.kind;
    if (n.kind === "shelter") {
      popupHtml = `
        <div class="popup-title">${escapeHtml(n.name)}</div>
        <div class="popup-meta">Elevation ${Number(n.elevation_m)}m · ${n.flood_prone ? "Flood-prone lowland" : "Safe high ground"}</div>
        <div class="popup-actions">
          <button type="button" class="btn btn-xs btn-primary" data-insp-dispatch="${escapeHtml(n.id)}" data-supply="medical">Send 80 Medical</button>
          <button type="button" class="btn btn-xs" data-insp-dispatch="${escapeHtml(n.id)}" data-supply="water">Send 80 Water</button>
        </div>
      `;
    } else if (n.kind === "supplier" && state.suppliers[n.id]) {
      const sup = state.suppliers[n.id];
      const stockSummary = Object.entries(sup.inventory)
        .map(([k, v]) => `${escapeHtml(k)}: <strong>${Number(v) - Number(sup.reserved[k] || 0)}</strong>`)
        .join(" · ");
      sig = stockSummary;
      popupHtml = `
        <div class="popup-title">${escapeHtml(n.name)}</div>
        <div class="popup-meta">Available Stock:<br>${stockSummary}</div>
      `;
    } else {
      popupHtml = `<div class="popup-title">${escapeHtml(n.name)}</div><div class="popup-meta">${escapeHtml(n.kind.toUpperCase())} · Elev ${Number(n.elevation_m)}m</div>`;
    }

    let obj = nodeObjects.get(n.id);
    if (!obj) {
      let iconInner = "";
      if (n.kind === "shelter") iconInner = `<div class="geo-dot shelter">+</div>`;
      else if (n.kind === "supplier") iconInner = `<div class="geo-dot supplier">≡</div>`;
      else if (n.kind === "hub") iconInner = `<div class="geo-dot hub"><span>★</span></div>`;
      else iconInner = `<div class="geo-dot junction"></div>`;

      const labelClass = n.kind === "junction" ? "geo-label junction-lbl" : "geo-label";
      const marker = L.marker([Number(n.lat), Number(n.lng)], {
        keyboard: true,
        title: n.name,
        alt: `${n.name} (${n.kind})`,
        icon: L.divIcon({
          className: "",
          html: `<div class="geo-marker">${iconInner}<div class="${labelClass}">${escapeHtml(n.name)}</div></div>`,
          iconSize: [0, 0],
        }),
      }).addTo(layers.nodes);
      marker.bindPopup(popupHtml);
      obj = { marker, lastSig: sig };
      nodeObjects.set(n.id, obj);
    } else if (obj.lastSig !== sig) {
      obj.lastSig = sig;
      obj.marker.setPopupContent(popupHtml);
    }
  });

  // 5. Moving / Idle Fleet Badges (Updated in place without rebuilding markers)
  Object.values(state.vehicles).forEach((v) => {
    const cls = v.status === "stranded" ? "stranded" : (v.status === "idle" ? "idle" : "moving");
    const etaSuffix = (v.status === "en_route_to_target" || v.status === "en_route_to_supplier")
      ? ` · ${Number(v.eta_minutes)}m`
      : "";
    const cargoList = Object.entries(v.cargo || {}).map(([k, qty]) => `${Number(qty)} ${escapeHtml(k)}`).join(", ");
    const iconSig = `${cls}|${etaSuffix}`;
    const popupSig = `${v.status}|${v.fuel_pct}|${cargoList}|${v.route_reason}`;
    const popupHtml = `
      <div class="popup-title">${escapeHtml(v.callsign)} (${escapeHtml(humanCapability(v.capability))})</div>
      <div class="popup-meta">Status: ${escapeHtml(humanVehicleStatus(v.status))} · Fuel: ${Number(v.fuel_pct)}%${cargoList ? `<br>Cargo: ${cargoList}` : ""}${v.route_reason ? `<br>${escapeHtml(v.route_reason)}` : ""}</div>
    `;

    let obj = vehicleObjects.get(v.id);
    if (!obj) {
      const marker = L.marker([Number(v.lat), Number(v.lng)], {
        zIndexOffset: 500,
        keyboard: true,
        title: v.callsign,
        icon: L.divIcon({
          className: "",
          html: `<div class="veh-badge ${cls}">🚚 ${escapeHtml(v.callsign)}${escapeHtml(etaSuffix)}</div>`,
          iconSize: [0, 0],
        }),
      }).addTo(layers.vehicles);
      marker.bindPopup(popupHtml);
      vehicleObjects.set(v.id, { marker, iconSig, popupSig });
    } else {
      obj.marker.setLatLng([Number(v.lat), Number(v.lng)]);
      if (obj.iconSig !== iconSig) {
        obj.iconSig = iconSig;
        obj.marker.setIcon(L.divIcon({
          className: "",
          html: `<div class="veh-badge ${cls}">🚚 ${escapeHtml(v.callsign)}${escapeHtml(etaSuffix)}</div>`,
          iconSize: [0, 0],
        }));
      }
      if (obj.popupSig !== popupSig) {
        obj.popupSig = popupSig;
        obj.marker.setPopupContent(popupHtml);
      }
    }
  });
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
        ${o.explanation ? `<div class="why-note">Why: ${escapeHtml(o.explanation)}</div>` : ""}
      </div>`;
  }).join("") : `<div class="muted">No relief orders yet. Click "1. Dispatch Aid" or click any shelter on the map.</div>`;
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
        <div class="muted">At ${escapeHtml(locName)} · Fuel ${fuel}% ${v.eta_minutes ? `· ETA ${Number(v.eta_minutes)}m` : ""} ${routeNames.length ? `· Via ${routeNames.map(escapeHtml).join(" → ")}` : ""}</div>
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
          <div class="muted">${Number(e.distance_km)} km · <span class="pill ${pillClass(e.status)}">${escapeHtml(e.status)}</span></div>
        </div>
        <button type="button" class="btn btn-xs ${isBlocked ? "" : "btn-warn"}" data-road-id="${escapeHtml(e.id)}" data-block="${isBlocked ? "false" : "true"}">
          ${isBlocked ? "Reopen" : "Close"}
        </button>
      </div>`;
  }).join("");
}

let pollTimer = null;

async function refresh() {
  try {
    const state = await api("/api/state");
    renderState(state);
    if (state.serverless && !pollTimer) {
      pollTimer = setInterval(async () => {
        try {
          if (lastState && lastState.auto_monitor) {
            const res = await api("/api/step", "POST");
            renderState(res.state);
          } else {
            const s = await api("/api/state");
            renderState(s);
          }
        } catch (_) {}
      }, 2500);
    }
  } catch (_) {}
}

function startEventStream() {
  if (lastState && lastState.serverless) return;
  if (typeof EventSource === "undefined") {
    if (!pollTimer) pollTimer = setInterval(refresh, 2000);
    return;
  }
  const source = new EventSource("/api/stream");
  source.onmessage = (evt) => {
    try {
      const state = JSON.parse(evt.data);
      renderState(state);
      if (state.serverless) {
        source.close();
        if (!pollTimer) {
          pollTimer = setInterval(async () => {
            try {
              if (lastState && lastState.auto_monitor) {
                const res = await api("/api/step", "POST");
                renderState(res.state);
              }
            } catch (_) {}
          }, 2500);
        }
      }
    } catch (_) {}
  };
  source.onerror = () => {
    if (lastState && lastState.serverless) {
      source.close();
      return;
    }
    setConnectionStatus(false);
    // EventSource retries automatically; keep one fallback poll if closed
    if (source.readyState === EventSource.CLOSED && !pollTimer) {
      pollTimer = setInterval(refresh, 2500);
    }
  };
}

function localOfflineSurvivalReply(question) {
  const q = question.toLowerCase();
  const state = lastState;
  const blocked = state
    ? Object.values(state.edges || {})
        .filter((e) => e.status === "blocked")
        .map((e) => `${state.nodes?.[e.from_node]?.name || e.from_node} <-> ${state.nodes?.[e.to_node]?.name || e.to_node}`)
    : [];
  const safeShelters = state
    ? Object.values(state.nodes || {})
        .filter((n) => n.kind === "shelter" && !n.flood_prone)
        .map((n) => n.name)
    : ["Enikepadu High-Ground Triage"];
  const safeList = safeShelters.length ? safeShelters.join(", ") : "Enikepadu High-Ground Triage";
  const avoidLine = blocked.length
    ? `Avoid closed roads: ${blocked.join(", ")}.`
    : "Watch for standing water along river crossings.";

  if (/(water|drink|boil|purify|neeru|neellu|hydration)/.test(q)) {
    return `Boil water for at least 1 full minute (or use 2 drops unscented bleach per liter, wait 30 min). Never drink floodwater. ${avoidLine} Request water at ${safeList}.`;
  }
  if (/(medical|first aid|injury|bleed|triage|mandulu|fever|cut)/.test(q)) {
    return `Apply firm direct pressure to bleeding wounds with clean cloth, keep injured people warm and above floodwater, and disinfect cuts immediately. Safest triage: ${safeList}. ${avoidLine}`;
  }
  if (/(power|electric|wire|shock|generator|current)/.test(q)) {
    return `Stay away from downed power lines and standing water near electrical panels. Run portable generators strictly outdoors at least 6m from doors/windows. ${avoidLine}`;
  }
  return `Move to high-ground shelter (${safeList}). ${avoidLine} Never walk or drive through moving floodwater (15cm knocks people down; 30cm floats vehicles).`;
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
    let modeLabel = "Offline Safety Engine";
    let badgeText = "Offline Engine";
    if (res.mode === "gemini-3.8-flash") {
      modeLabel = "Gemini AI · Live Telemetry";
      badgeText = "Gemini AI";
    } else if (res.mode === "groq-llm") {
      modeLabel = "Groq AI · Live Telemetry";
      badgeText = "Groq AI";
    }
    document.getElementById("guideModeBadge").textContent = badgeText;
    appendChat("bot", `Survival Guide (${modeLabel})`, res.answer);
  } catch (err) {
    if (err && err.isHttp) {
      appendChat("bot", "Survival Guide", err.message || "Please enter at least 2 characters.");
    } else {
      setConnectionStatus(false);
      document.getElementById("guideModeBadge").textContent = "Offline Backup";
      appendChat("bot", "Survival Guide (Offline Browser Backup)", localOfflineSurvivalReply(q));
    }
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
      reason: block ? "Operator closed corridor" : "Corridor reopened",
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

  document.getElementById("scenarioSelect").addEventListener("change", async (e) => {
    try {
      const res = await api("/api/scenario", "POST", { scenario: e.target.value });
      renderState(res.state);
      showBanner(`Switched scenario to ${e.target.options[e.target.selectedIndex].text}.`);
    } catch (_) {}
  });

  document.getElementById("demoDispatchBtn").addEventListener("click", () =>
    dispatchOrderPayload("SHL-BASIN", "medical", 80, "critical", "Urgent 80x Medical Kits dispatched to Krishnalanka Relief Camp.")
  );

  document.getElementById("demoFloodBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/hazards", "POST", {
        zone_id: "WZ-RIVER",
        rainfall_mmh: 120,
        flood_depth_m: 1.55,
        reason: "Flash flood surge at Prakasam Barrage",
      });
      renderState(res.state);
      showBanner("Flash flood surge triggered! Safe Router re-evaluated active convoys.");
    } catch (_) {}
  });

  const liveWeatherBtn = document.getElementById("liveWeatherBtn");
  if (liveWeatherBtn) {
    liveWeatherBtn.addEventListener("click", async () => {
      try {
        const res = await api("/api/weather/sync", "POST");
        renderState(res.state);
        const w = res.weather || {};
        showBanner(`Live Vijayawada weather (${w.source}): ${w.rainfall_mmh}mm/h rain, ${w.wind_kmh}km/h wind.`);
      } catch (_) {}
    });
  }

  document.getElementById("resetBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/reset", "POST");
      renderState(res.state);
      showBanner("Vijayawada scenario reset.");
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
      if (res.actions && res.actions.needs_clarification) {
        showBanner("Clarification needed: specify a recognized Vijayawada shelter (Enikepadu, Krishnalanka, or Tadepalli).", true);
      } else {
        showBanner("Field report analyzed and acted upon.");
      }
    } catch (_) {}
  });

  // Delegate clicks inside Leaflet popups without inline HTML onclick
  document.getElementById("leafletMap").addEventListener("click", (e) => {
    const dispBtn = e.target.closest("button[data-insp-dispatch]");
    if (dispBtn) {
      if (map) map.closePopup();
      dispatchOrderPayload(dispBtn.dataset.inspDispatch, dispBtn.dataset.supply, 80, "critical");
      return;
    }
    const edgeBtn = e.target.closest("button[data-insp-edge]");
    if (edgeBtn) {
      if (map) map.closePopup();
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

  const sitrepBtn = document.getElementById("sitrepBtn");
  if (sitrepBtn) {
    sitrepBtn.addEventListener("click", async () => {
      try {
        const res = await api("/api/sitrep", "POST");
        showBanner(`AI Sitrep (${res.mode}): ${res.briefing}`);
      } catch (_) {}
    });
  }

  const exportBtn = document.getElementById("exportBtn");
  if (exportBtn) {
    exportBtn.addEventListener("click", async () => {
      try {
        const data = await api("/api/export");
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "aegis-incident-report.json";
        a.click();
        URL.revokeObjectURL(url);
        showBanner("Downloaded after-action incident report (aegis-incident-report.json).");
      } catch (_) {}
    });
  }

  refresh().then(() => startEventStream());
});

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    escapeHtml,
    showBanner,
    buildSituationText,
    renderState,
    renderAccessibleTable,
    localOfflineSurvivalReply,
  };
}
