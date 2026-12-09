from __future__ import annotations

import json
import re
import uuid
from typing import Any

import httpx

from app.models import (
    AgentMessage,
    HazardInjection,
    OrderPriority,
    OrderStatus,
    ReliefOrder,
    ReliefOrderCreate,
    RoadStatus,
    ScenarioType,
    ShipmentLeg,
    SupplyType,
    VehicleStatus,
    WorldState,
)
from app.routing import explain_route, remaining_eta_minutes
from app.seed import create_initial_world
from app.survival_bot import GROQ_API_URL, GROQ_MODELS, _get_groq_api_key
from app.swarm.fleet_agent import FleetMonitorAgent
from app.swarm.routing_agent import RoutingAgent
from app.swarm.supplier_agent import SupplierAgent
from app.swarm.weather_agent import WeatherMonitorAgent

MAX_MESSAGES = 200


def _short_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


class SwarmCoordinator:
    """Orchestrator coordinating Weather, Supplier, Routing, and Fleet specialist agents."""

    def __init__(self, world: WorldState | None = None, seed: int = 42) -> None:
        self.world = world or create_initial_world()
        self.weather_agent = WeatherMonitorAgent(self.emit, seed=seed)
        self.supplier_agent = SupplierAgent()
        self.routing_agent = RoutingAgent(self.emit)
        self.fleet_agent = FleetMonitorAgent(self.emit, self.supplier_agent)
        self.weather_agent.sync_from_world(self.world)

        if not self.world.messages:
            self.emit(
                "CoordinatorAgent",
                "ALL",
                "SWARM_ONLINE",
                "Vijayawada emergency logistics swarm initialized across Weather, Supplier, Routing, and Fleet agents.",
            )
        self._recompute_metrics()

    def emit(
        self,
        from_agent: str,
        to_agent: str,
        intent: str,
        summary: str,
        data: dict[str, Any] | None = None,
    ) -> AgentMessage:
        msg = AgentMessage(
            id=_short_id("MSG"),
            from_agent=from_agent,
            to_agent=to_agent,
            intent=intent,
            summary=summary,
            data=data or {},
        )
        self.world.messages.insert(0, msg)
        if len(self.world.messages) > MAX_MESSAGES:
            del self.world.messages[MAX_MESSAGES:]
        return msg

    def evaluate_weather_impact(self, drift: bool = False) -> list[str]:
        changed = self.weather_agent.evaluate(self.world, drift=drift)
        self._recompute_metrics()
        return changed

    def inject_hazard(self, payload: HazardInjection) -> dict[str, Any]:
        self.weather_agent.apply_injection(self.world, payload)
        self.weather_agent.evaluate(self.world, drift=False)
        reroutes = self.routing_agent.reroute_affected(self.world)
        pending_dispatched = self._retry_pending_orders()
        self._recompute_metrics()
        return {"rerouted_vehicles": reroutes, "requeued_orders": pending_dispatched}

    def submit_order(self, req: ReliefOrderCreate) -> ReliefOrder:
        if req.target_node not in self.world.nodes:
            raise KeyError(f"Unknown target_node: {req.target_node}")

        order = ReliefOrder(
            id=_short_id("ORD"),
            target_node=req.target_node,
            supply_type=req.supply_type,
            quantity=req.quantity,
            priority=req.priority,
            notes=req.notes,
        )
        self.world.orders[order.id] = order

        target_name = self.world.nodes[req.target_node].name
        self.emit(
            "CoordinatorAgent",
            "SupplierAgent",
            "REQUEST_SUPPLIES",
            f"New {req.priority.value} order: {req.quantity}x {req.supply_type.value} → {target_name}",
            {"order_id": order.id, "target_node": req.target_node},
        )
        self._dispatch_order(order)
        self._recompute_metrics()
        return order

    def _dispatch_order(self, order: ReliefOrder) -> None:
        assigned_so_far = sum(leg.quantity for leg in order.legs) + order.fulfilled_qty
        remaining = order.quantity - assigned_so_far
        if remaining <= 0:
            return

        while remaining > 0:
            plan = self.supplier_agent.find_best_assignment(self.world, order.supply_type, order.target_node, remaining)
            if plan is None:
                break

            sup_id, veh_id, r_to_sup, r_to_tgt, qty = plan
            supplier = self.world.suppliers[sup_id]
            vehicle = self.world.vehicles[veh_id]

            self.supplier_agent.reserve(supplier, order.supply_type, qty)
            total_eta = round(r_to_sup.eta_minutes + r_to_tgt.eta_minutes, 1)
            why_route = explain_route(self.world, r_to_tgt, vehicle.capability)

            order.legs.append(
                ShipmentLeg(
                    supplier_id=sup_id,
                    vehicle_id=veh_id,
                    quantity=qty,
                    route_to_supplier=r_to_sup.path,
                    route_to_target=r_to_tgt.path,
                    eta_minutes=total_eta,
                    explanation=why_route,
                )
            )
            if not order.explanation:
                order.explanation = why_route

            vehicle.assigned_order_id = order.id
            vehicle.assigned_supplier_id = sup_id
            vehicle.route_progress = 0.0
            vehicle.route_reason = why_route

            if vehicle.current_node == supplier.node_id:
                self.supplier_agent.load_cargo(vehicle, supplier, order.supply_type, qty)
                vehicle.route = list(r_to_tgt.path)
                vehicle.pending_goal = order.target_node
                vehicle.status = VehicleStatus.EN_ROUTE_TO_TARGET
            else:
                vehicle.route = list(r_to_sup.path)
                vehicle.pending_goal = supplier.node_id
                vehicle.status = VehicleStatus.EN_ROUTE_TO_SUPPLIER

            vehicle.eta_minutes = remaining_eta_minutes(self.world, vehicle.route, 0.0, vehicle.capability)
            route_names = " → ".join(self.world.nodes[n].name for n in r_to_tgt.path)
            self.emit(
                "SupplierAgent",
                "RoutingAgent",
                "STOCK_RESERVED",
                f"Reserved {qty}x {order.supply_type.value} at {supplier.name}.",
                {"supplier_id": sup_id, "quantity": qty},
            )
            self.emit(
                "RoutingAgent",
                "FleetMonitorAgent",
                "DISPATCH_ROUTE",
                f"Dispatched {vehicle.callsign}: {route_names} (ETA {total_eta}m).",
                {"vehicle_id": veh_id, "route": r_to_tgt.path, "eta_minutes": total_eta, "explanation": why_route},
            )
            remaining -= qty

        total_committed = sum(leg.quantity for leg in order.legs) + order.fulfilled_qty
        if total_committed >= order.quantity:
            order.status = OrderStatus.IN_TRANSIT
        elif total_committed > 0:
            order.status = OrderStatus.PARTIAL
            self.emit(
                "CoordinatorAgent",
                "ALL",
                "PARTIAL_DISPATCH",
                f"Partially dispatched ({total_committed}/{order.quantity}); remaining queued for next free unit.",
            )
        else:
            has_stock = self.supplier_agent.has_any_stock(self.world, order.supply_type)
            order.status = OrderStatus.PENDING if has_stock else OrderStatus.BLOCKED
            self.emit(
                "CoordinatorAgent",
                "ALL",
                "DISPATCH_DEFERRED",
                f"Order queued ({order.status.value}): waiting for available vehicle or safe corridor.",
            )

    def step(self, drift_weather: bool = True) -> dict[str, Any]:
        self.world.metrics.tick += 1
        changed_edges = self.weather_agent.evaluate(self.world, drift=drift_weather)
        reroutes = self.routing_agent.reroute_affected(self.world)
        deliveries = self.fleet_agent.advance(self.world)
        dispatched = self._retry_pending_orders()
        self._recompute_metrics()
        return {
            "tick": self.world.metrics.tick,
            "changed_edges": changed_edges,
            "reroutes": reroutes,
            "deliveries": deliveries,
            "dispatched": dispatched,
        }

    def _retry_pending_orders(self) -> list[str]:
        retried: list[str] = []
        priority_rank = {OrderPriority.CRITICAL: 0, OrderPriority.HIGH: 1, OrderPriority.MEDIUM: 2}
        waiting = sorted(
            [o for o in self.world.orders.values() if o.status in (OrderStatus.PENDING, OrderStatus.PARTIAL, OrderStatus.BLOCKED)],
            key=lambda o: (priority_rank[o.priority], o.created_at),
        )
        for order in waiting:
            before = len(order.legs)
            self._dispatch_order(order)
            if len(order.legs) > before:
                retried.append(order.id)
        return retried

    def process_natural_report(self, text: str) -> dict[str, Any]:
        """Parse free-text field reports deterministically into hazards and/or relief orders."""
        # shortcut: deterministic keyword/regex NLU; process_natural_report_async() adds Groq fallback for novel phrasing.
        lower = text.lower()
        actions: dict[str, Any] = {"hazards": [], "orders": []}

        block_words = ("block", "collapse", "washed out", "submerged", "impassable", "cut off", "flooded", "crack")
        if any(w in lower for w in block_words):
            matched_edge_id: str | None = None
            for edge in self.world.edges.values():
                if edge.id.lower() in lower:
                    matched_edge_id = edge.id
                    break
            if matched_edge_id is None:
                if any(k in lower for k in ("riverbend", "prakasam", "barrage", "varadhi", "benz")):
                    matched_edge_id = "E-RIV-CROSS"
                elif any(k in lower for k in ("highland", "flyover", "inner ring")):
                    matched_edge_id = "E-HIGH-CROSS"
                else:
                    for edge in self.world.edges.values():
                        n1_name = self.world.nodes[edge.from_node].name.lower()
                        n2_name = self.world.nodes[edge.to_node].name.lower()
                        if n1_name in lower and n2_name in lower:
                            matched_edge_id = edge.id
                            break

            if matched_edge_id:
                res = self.inject_hazard(
                    HazardInjection(edge_id=matched_edge_id, force_block=True, reason=f"Field report: {text[:80]}")
                )
                actions["hazards"].append({"edge_id": matched_edge_id, **res})

        generic_words = {
            "east", "north", "south", "west", "shelter", "camp", "relief",
            "hub", "depot", "bridge", "high-ground", "ground", "riverbank", "triage",
        }
        target = "SHL-DELTA"
        matched_shelter_name = ""
        if any(k in lower for k in ("pinecrest", "enikepadu", "high-ground", "aiims")):
            target = "SHL-RIDGE"
            matched_shelter_name = self.world.nodes[target].name.lower()
        elif any(k in lower for k in ("krishnalanka", "basin")):
            target = "SHL-BASIN"
            matched_shelter_name = self.world.nodes[target].name.lower()
        elif any(k in lower for k in ("tadepalli", "undavalli", "delta")):
            target = "SHL-DELTA"
            matched_shelter_name = self.world.nodes[target].name.lower()
        else:
            for node in self.world.nodes.values():
                if node.kind != "shelter":
                    continue
                node_name = node.name.lower()
                landmarks = [w for w in node_name.split() if len(w) > 3 and w not in generic_words]
                if node.id.lower() in lower or node_name in lower or any(w in lower for w in landmarks):
                    target = node.id
                    matched_shelter_name = node_name
                    break

        supply_text = lower.replace(matched_shelter_name, " ") if matched_shelter_name else lower
        supply_map = {
            SupplyType.WATER: ("water", "hydration", "drinking"),
            SupplyType.MEDICAL: ("medical", "medicine", "first aid", "insulin", "kit"),
            SupplyType.FOOD: ("food", "ration", "meal", "rice"),
            SupplyType.SHELTER: ("shelter", "tarp", "tent", "blanket"),
            SupplyType.POWER: ("power", "generator", "battery", "solar"),
        }
        supply_intent_words = (
            "need", "needed", "send", "deliver", "delivery", "dispatch", "urgent",
            "shortage", "require", "supply", "supplies", "kit", "kits", "ration",
            "rations", "generator", "tarp", "tarps", "tent", "medicine", "trapped", "stranded",
        )
        has_qty = bool(re.search(r"\b\d{1,4}\b", supply_text))
        has_supply_intent = has_qty or any(w in supply_text for w in supply_intent_words)

        detected_supply = None
        if has_supply_intent:
            for stype, kws in supply_map.items():
                if any(k in supply_text for k in kws):
                    detected_supply = stype
                    break

        if detected_supply:
            qty_match = re.search(r"\b(\d{1,4})\b", supply_text)
            qty = max(10, min(500, int(qty_match.group(1)))) if qty_match else 80
            priority = (
                OrderPriority.CRITICAL
                if any(w in lower for w in ("critical", "urgent", "stranded", "trapped", "immediately", "emergency"))
                else OrderPriority.HIGH
            )
            order = self.submit_order(
                ReliefOrderCreate(
                    target_node=target,
                    supply_type=detected_supply,
                    quantity=qty,
                    priority=priority,
                    notes=f"NL dispatch: {text[:120]}",
                )
            )
            actions["orders"].append(order.id)

        if not actions["hazards"] and not actions["orders"]:
            self.emit("CoordinatorAgent", "ALL", "REPORT_LOGGED", f"Field note logged: {text}")

        return actions

    async def process_natural_report_async(self, text: str) -> dict[str, Any]:
        """Run deterministic extraction first; invoke Groq structured JSON if novel phrasing wasn't matched."""
        actions = self.process_natural_report(text)
        if actions["hazards"] or actions["orders"]:
            return actions

        api_key = _get_groq_api_key()
        if not api_key:
            return actions

        shelters = ", ".join(f"{n.id}={n.name}" for n in self.world.nodes.values() if n.kind == "shelter")
        edges = ", ".join(f"{e.id}={self.world.nodes[e.from_node].name}<->{self.world.nodes[e.to_node].name}" for e in self.world.edges.values())
        prompt = (
            f"Extract emergency actions as strict JSON: "
            f'{{"blocked_edge_id": str|null, "target_shelter_id": str|null, "supply_type": "water"|"medical"|"food"|"shelter"|"power"|null, "quantity": int|null, "priority": "critical"|"high"|"medium"}}. '
            f"Shelters: {shelters}. Roads: {edges}. Return JSON only."
        )
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                for model_id in GROQ_MODELS:
                    resp = await client.post(
                        GROQ_API_URL,
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json={
                            "model": model_id,
                            "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                            "temperature": 0.0,
                            "max_tokens": 250,
                        },
                    )
                    if resp.status_code != 200:
                        continue
                    raw = resp.json().get("choices", [{}])[0].get("message", {}).get("content", "")
                    match = re.search(r"\{[\s\S]*\}", raw)
                    if not match:
                        continue
                    parsed = json.loads(match.group(0))
                    edge_id = parsed.get("blocked_edge_id")
                    if edge_id and edge_id in self.world.edges:
                        res = self.inject_hazard(HazardInjection(edge_id=edge_id, force_block=True, reason=f"AI field parse: {text[:80]}"))
                        actions["hazards"].append({"edge_id": edge_id, **res})
                    shl = parsed.get("target_shelter_id")
                    stype = parsed.get("supply_type")
                    if shl in self.world.nodes and stype in {s.value for s in SupplyType}:
                        qty = max(10, min(500, int(parsed.get("quantity") or 80)))
                        prio = parsed.get("priority") or "high"
                        if prio not in {p.value for p in OrderPriority}:
                            prio = "high"
                        order = self.submit_order(
                            ReliefOrderCreate(
                                target_node=shl,
                                supply_type=SupplyType(stype),
                                quantity=qty,
                                priority=OrderPriority(prio),
                                notes=f"AI NL dispatch: {text[:120]}",
                            )
                        )
                        actions["orders"].append(order.id)
                    break
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            pass
        return actions

    def load_scenario(self, scenario: ScenarioType) -> None:
        self.world = create_initial_world(scenario=scenario)
        self.weather_agent.sync_from_world(self.world)
        label = {
            ScenarioType.FLOOD: "Krishna River Monsoon Flood",
            ScenarioType.CYCLONE: "Coastal Cyclone & Power Outage",
            ScenarioType.EARTHQUAKE: "Seismic Bridge & Overpass Disruption",
        }[scenario]
        self.emit("CoordinatorAgent", "ALL", "SCENARIO_LOADED", f"Activated scenario: {label} (Vijayawada Region).")
        self._recompute_metrics()

    def reset(self) -> None:
        self.load_scenario(self.world.scenario)

    def _recompute_metrics(self) -> None:
        m = self.world.metrics
        m.blocked_roads = sum(1 for e in self.world.edges.values() if e.status == RoadStatus.BLOCKED)
        m.degraded_roads = sum(1 for e in self.world.edges.values() if e.status == RoadStatus.DEGRADED)
        m.active_vehicles = sum(
            1 for v in self.world.vehicles.values()
            if v.status in (VehicleStatus.EN_ROUTE_TO_SUPPLIER, VehicleStatus.EN_ROUTE_TO_TARGET)
        )
        m.delivered_orders = sum(1 for o in self.world.orders.values() if o.status == OrderStatus.DELIVERED)
        m.active_orders = sum(1 for o in self.world.orders.values() if o.status != OrderStatus.DELIVERED)
