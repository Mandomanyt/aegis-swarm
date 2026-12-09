from __future__ import annotations

import math
import random
import re
import uuid
from typing import Any

from app.models import (
    AgentMessage,
    HazardInjection,
    OrderPriority,
    OrderStatus,
    ReliefOrder,
    ReliefOrderCreate,
    RoadEdge,
    RoadStatus,
    ShipmentLeg,
    SupplyType,
    Vehicle,
    VehicleCapability,
    VehicleStatus,
    WeatherZone,
    WorldState,
)
from app.routing import edge_traversal_minutes, find_edge, find_safe_route, route_is_passable
from app.seed import create_initial_world

SIM_MINUTES_PER_TICK = 4.0
MAX_MESSAGES = 200


def _short_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"


def _point_to_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class SwarmCoordinator:
    """Orchestrates the 5 specialized emergency logistics agents over a shared WorldState."""

    def __init__(self, world: WorldState | None = None, seed: int = 42) -> None:
        self.world = world or create_initial_world()
        self._rng = random.Random(seed)
        self._manual_blocks: set[str] = set()
        self._warned_shelters: set[str] = set()
        self.emit(
            "CoordinatorAgent",
            "ALL",
            "SWARM_ONLINE",
            "Emergency logistics swarm initialized with Weather, Supplier, Routing, and Fleet agents.",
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

    # ------------------------------------------------------------------
    # WeatherMonitorAgent
    # ------------------------------------------------------------------
    def evaluate_weather_impact(self, drift: bool = False) -> list[str]:
        """WeatherMonitorAgent: monitor zones, evolve storm intensity, and flag affected edges."""
        changed_edges: list[str] = []

        if drift:
            for zone in self.world.weather_zones.values():
                delta_rain = self._rng.uniform(-6.0, 8.0)
                zone.rainfall_mmh = round(max(0.0, min(140.0, zone.rainfall_mmh + delta_rain)), 1)
                # Flood depth rises with heavy rain (>45 mm/h) and drains slowly below that.
                delta_flood = (zone.rainfall_mmh - 45.0) * 0.004
                zone.flood_depth_m = round(max(0.0, min(2.2, zone.flood_depth_m + delta_flood)), 2)
                zone.severity = round(min(1.0, max(zone.rainfall_mmh / 120.0, zone.flood_depth_m / 1.5)), 2)

        for edge in self.world.edges.values():
            if edge.id in self._manual_blocks:
                continue
            n1 = self.world.nodes[edge.from_node]
            n2 = self.world.nodes[edge.to_node]

            worst_severity = 0.0
            worst_flood = 0.0
            worst_zone: WeatherZone | None = None
            for zone in self.world.weather_zones.values():
                dist = _point_to_segment_distance(zone.center_x, zone.center_y, n1.x, n1.y, n2.x, n2.y)
                if dist <= zone.radius:
                    proximity = 1.0 - (dist / zone.radius) * 0.45
                    eff_sev = min(1.0, zone.severity * proximity)
                    if eff_sev > worst_severity:
                        worst_severity = eff_sev
                        worst_flood = zone.flood_depth_m * proximity
                        worst_zone = zone

            prev_status = edge.status
            if worst_flood >= 1.15:
                edge.status = RoadStatus.BLOCKED
                edge.hazard_level = round(max(0.9, worst_severity), 2)
                edge.requires_all_weather = True
                edge.reason = f"Floodwater {worst_flood:.2f}m ({worst_zone.name if worst_zone else 'storm'})"
            elif worst_severity >= 0.32 or worst_flood >= 0.25:
                edge.status = RoadStatus.DEGRADED
                edge.hazard_level = round(worst_severity, 2)
                edge.requires_all_weather = worst_flood >= 0.40
                edge.reason = (
                    f"Severe storm & standing water ({worst_flood:.2f}m)"
                    if edge.requires_all_weather
                    else f"Heavy rain slowdown ({worst_zone.name if worst_zone else 'storm'})"
                )
            else:
                edge.status = RoadStatus.CLEAR
                edge.hazard_level = round(worst_severity, 2)
                edge.requires_all_weather = False
                edge.reason = ""

            if edge.status != prev_status:
                changed_edges.append(edge.id)
                self.emit(
                    "WeatherMonitorAgent",
                    "RoutingAgent",
                    "ROAD_STATUS_CHANGED",
                    f"{edge.id} ({edge.from_node}↔{edge.to_node}) changed {prev_status.value} -> {edge.status.value}: {edge.reason or 'Cleared'}",
                    {"edge_id": edge.id, "status": edge.status.value},
                )

        # Proactive shelter flood-risk monitoring
        for node in self.world.nodes.values():
            if node.kind != "shelter" or not node.flood_prone:
                continue
            local_flood = 0.0
            trigger_zone = ""
            for zone in self.world.weather_zones.values():
                dist = math.hypot(zone.center_x - node.x, zone.center_y - node.y)
                if dist <= zone.radius:
                    eff_flood = zone.flood_depth_m * (1.0 - (dist / zone.radius) * 0.45)
                    if eff_flood > local_flood:
                        local_flood = eff_flood
                        trigger_zone = zone.name
            if local_flood >= 0.80 and node.id not in self._warned_shelters:
                self._warned_shelters.add(node.id)
                self.emit(
                    "WeatherMonitorAgent",
                    "CoordinatorAgent",
                    "SHELTER_FLOOD_WARNING",
                    f"Flood surge risk at {node.name} ({node.id}): {local_flood:.2f}m from {trigger_zone}. Prioritize high-clearance/amphibious dispatch.",
                    {"node_id": node.id, "flood_depth_m": round(local_flood, 2)},
                )
            elif local_flood < 0.55:
                self._warned_shelters.discard(node.id)

        self._recompute_metrics()
        return changed_edges

    def inject_hazard(self, payload: HazardInjection) -> dict[str, Any]:
        """Apply a manual road disruption or storm surge, then immediately trigger rerouting."""
        if payload.edge_id:
            edge = self.world.edges.get(payload.edge_id)
            if edge is None:
                raise KeyError(f"Unknown edge_id: {payload.edge_id}")
            if payload.force_block is True:
                self._manual_blocks.add(edge.id)
                edge.status = RoadStatus.BLOCKED
                edge.hazard_level = 1.0
                edge.requires_all_weather = True
                edge.reason = payload.reason
            elif payload.force_block is False:
                self._manual_blocks.discard(edge.id)
                edge.status = RoadStatus.CLEAR
                edge.hazard_level = 0.0
                edge.requires_all_weather = False
                edge.reason = ""
            else:
                edge.status = RoadStatus.DEGRADED
                edge.hazard_level = 0.7
                edge.requires_all_weather = True
                edge.reason = payload.reason

            self.emit(
                "WeatherMonitorAgent",
                "CoordinatorAgent",
                "HAZARD_ALERT",
                f"Manual hazard update on {edge.id}: {edge.status.value} ({edge.reason or 'Cleared'})",
                {"edge_id": edge.id, "status": edge.status.value},
            )

        if payload.zone_id:
            zone = self.world.weather_zones.get(payload.zone_id)
            if zone is None:
                raise KeyError(f"Unknown zone_id: {payload.zone_id}")
            if payload.rainfall_mmh is not None:
                zone.rainfall_mmh = payload.rainfall_mmh
            if payload.flood_depth_m is not None:
                zone.flood_depth_m = payload.flood_depth_m
            zone.severity = round(min(1.0, max(zone.rainfall_mmh / 120.0, zone.flood_depth_m / 1.5)), 2)
            self.emit(
                "WeatherMonitorAgent",
                "RoutingAgent",
                "STORM_ESCALATION",
                f"{zone.name} updated: rain {zone.rainfall_mmh}mm/h, flood {zone.flood_depth_m}m.",
                {"zone_id": zone.id, "severity": zone.severity},
            )

        self.evaluate_weather_impact(drift=False)
        reroutes = self._reroute_affected_vehicles()
        pending_dispatched = self._retry_pending_orders()
        self._recompute_metrics()
        return {"rerouted_vehicles": reroutes, "requeued_orders": pending_dispatched}

    # ------------------------------------------------------------------
    # SupplierAgent + RoutingAgent + CoordinatorAgent
    # ------------------------------------------------------------------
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

        self.emit(
            "CoordinatorAgent",
            "SupplierAgent",
            "REQUEST_SUPPLIES",
            f"New {req.priority.value} order {order.id}: {req.quantity}x {req.supply_type.value} -> {req.target_node}",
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

        # Candidate matching: choose (supplier, vehicle, route_to_sup, route_to_target, qty)
        while remaining > 0:
            best_plan = self._find_best_assignment(order.supply_type, order.target_node, remaining)
            if best_plan is None:
                break

            sup_id, veh_id, r_to_sup, r_to_tgt, qty = best_plan
            supplier = self.world.suppliers[sup_id]
            vehicle = self.world.vehicles[veh_id]

            # Atomic stock reservation
            supplier.reserved[order.supply_type] = supplier.reserved.get(order.supply_type, 0) + qty
            total_eta = round(r_to_sup.eta_minutes + r_to_tgt.eta_minutes, 1)

            leg = ShipmentLeg(
                supplier_id=sup_id,
                vehicle_id=veh_id,
                quantity=qty,
                route_to_supplier=r_to_sup.path,
                route_to_target=r_to_tgt.path,
                eta_minutes=total_eta,
            )
            order.legs.append(leg)

            vehicle.assigned_order_id = order.id
            vehicle.assigned_supplier_id = sup_id
            vehicle.route_progress = 0.0

            if vehicle.current_node == supplier.node_id:
                # Immediate pickup at supplier depot
                self._load_cargo_at_supplier(vehicle, supplier, order.supply_type, qty)
                vehicle.route = list(r_to_tgt.path)
                vehicle.pending_goal = order.target_node
                vehicle.status = VehicleStatus.EN_ROUTE_TO_TARGET
            else:
                vehicle.route = list(r_to_sup.path)
                vehicle.pending_goal = supplier.node_id
                vehicle.status = VehicleStatus.EN_ROUTE_TO_SUPPLIER

            self.emit(
                "SupplierAgent",
                "RoutingAgent",
                "STOCK_RESERVED",
                f"Reserved {qty}x {order.supply_type.value} at {supplier.name} for {order.id}.",
                {"supplier_id": sup_id, "quantity": qty},
            )
            self.emit(
                "RoutingAgent",
                "FleetMonitorAgent",
                "DISPATCH_ROUTE",
                f"Assigned {vehicle.callsign} ({vehicle.capability.value}) via {' -> '.join(r_to_tgt.path)} (ETA {total_eta}m).",
                {"vehicle_id": veh_id, "route": r_to_tgt.path, "eta_minutes": total_eta},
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
                f"Order {order.id} partially dispatched ({total_committed}/{order.quantity}); remaining awaiting fleet/stock.",
            )
        else:
            order.status = OrderStatus.BLOCKED if not self._has_any_stock(order.supply_type) else OrderStatus.PENDING
            self.emit(
                "CoordinatorAgent",
                "ALL",
                "DISPATCH_DEFERRED",
                f"Order {order.id} queued ({order.status.value}): no available vehicle+safe route right now.",
            )

    def _has_any_stock(self, supply_type: SupplyType) -> bool:
        return any(s.operational and s.available(supply_type) > 0 for s in self.world.suppliers.values())

    def _find_best_assignment(
        self,
        supply_type: SupplyType,
        target_node: str,
        needed_qty: int,
    ) -> tuple[str, str, Any, Any, int] | None:
        best_score = float("inf")
        best_tuple = None

        idle_vehicles = [
            v for v in self.world.vehicles.values()
            if v.status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED) and v.fuel_pct >= 15.0
        ]
        if not idle_vehicles:
            return None

        target_route_cache: dict[tuple[str, VehicleCapability], Any] = {}
        for supplier in self.world.suppliers.values():
            if not supplier.operational:
                continue
            avail = supplier.available(supply_type)
            if avail <= 0:
                continue

            for vehicle in idle_vehicles:
                qty = min(needed_qty, avail, vehicle.capacity_units)
                r_to_sup = find_safe_route(self.world, vehicle.current_node, supplier.node_id, vehicle.capability)
                if r_to_sup is None:
                    continue
                cache_key = (supplier.node_id, vehicle.capability)
                if cache_key not in target_route_cache:
                    target_route_cache[cache_key] = find_safe_route(
                        self.world, supplier.node_id, target_node, vehicle.capability
                    )
                r_to_tgt = target_route_cache[cache_key]
                if r_to_tgt is None:
                    continue

                total_time = r_to_sup.eta_minutes + r_to_tgt.eta_minutes
                # Prefer assignments fulfilling more quantity per trip while minimizing ETA
                score = total_time - (qty * 0.08)
                if score < best_score:
                    best_score = score
                    best_tuple = (supplier.id, vehicle.id, r_to_sup, r_to_tgt, qty)

        return best_tuple

    def _load_cargo_at_supplier(self, vehicle: Vehicle, supplier: Supplier, item: SupplyType, qty: int) -> None:
        supplier.inventory[item] = max(0, supplier.inventory.get(item, 0) - qty)
        supplier.reserved[item] = max(0, supplier.reserved.get(item, 0) - qty)
        vehicle.cargo[item] = vehicle.cargo.get(item, 0) + qty

    # ------------------------------------------------------------------
    # FleetMonitorAgent + Dynamic Rerouting
    # ------------------------------------------------------------------
    def step(self, drift_weather: bool = True) -> dict[str, Any]:
        """Advance the autonomous swarm by one monitoring + coordination cycle."""
        self.world.metrics.tick += 1
        changed_edges = self.evaluate_weather_impact(drift=drift_weather)
        reroutes = self._reroute_affected_vehicles()
        deliveries = self._advance_fleet()
        dispatched = self._retry_pending_orders()
        self._recompute_metrics()
        return {
            "tick": self.world.metrics.tick,
            "changed_edges": changed_edges,
            "reroutes": reroutes,
            "deliveries": deliveries,
            "dispatched": dispatched,
        }

    def _reroute_affected_vehicles(self) -> list[str]:
        rerouted: list[str] = []
        for vehicle in self.world.vehicles.values():
            if vehicle.status not in (VehicleStatus.EN_ROUTE_TO_SUPPLIER, VehicleStatus.EN_ROUTE_TO_TARGET):
                continue
            if len(vehicle.route) < 2 or route_is_passable(self.world, vehicle.route, vehicle.capability):
                continue

            goal = vehicle.route[-1]
            # If the immediate edge being traversed just closed, fall back to route[0]; else reroute from route[1]
            immediate_edge = find_edge(self.world, vehicle.route[0], vehicle.route[1])
            if immediate_edge is None or edge_traversal_minutes(immediate_edge, vehicle.capability) is None:
                anchor = vehicle.route[0]
                vehicle.route_progress = 0.0
                n = self.world.nodes[anchor]
                vehicle.x, vehicle.y = n.x, n.y
                vehicle.current_node = anchor
            else:
                anchor = vehicle.route[1]

            new_route = find_safe_route(self.world, anchor, goal, vehicle.capability)
            if new_route is None:
                vehicle.status = VehicleStatus.STRANDED
                vehicle.pending_goal = goal
                vehicle.route = []
                if vehicle.assigned_order_id and vehicle.assigned_order_id in self.world.orders:
                    order = self.world.orders[vehicle.assigned_order_id]
                    has_moving_leg = any(
                        self.world.vehicles[leg.vehicle_id].status in (
                            VehicleStatus.EN_ROUTE_TO_SUPPLIER,
                            VehicleStatus.EN_ROUTE_TO_TARGET,
                        )
                        for leg in order.legs
                        if leg.status == "active"
                    )
                    if not has_moving_leg and order.status != OrderStatus.DELIVERED:
                        order.status = OrderStatus.BLOCKED
                self.emit(
                    "RoutingAgent",
                    "CoordinatorAgent",
                    "NO_SAFE_ROUTE",
                    f"{vehicle.callsign} stranded at {anchor}: all paths to {goal} are blocked.",
                    {"vehicle_id": vehicle.id, "goal": goal},
                )
                continue

            if anchor == vehicle.route[0]:
                vehicle.route = new_route.path
            else:
                vehicle.route = [vehicle.route[0]] + new_route.path

            self.world.metrics.reroutes_performed += 1
            rerouted.append(vehicle.id)
            self.emit(
                "RoutingAgent",
                "FleetMonitorAgent",
                "DYNAMIC_REROUTE",
                f"Rerouted {vehicle.callsign} around hazard -> {' -> '.join(vehicle.route)} (new ETA {new_route.eta_minutes}m).",
                {"vehicle_id": vehicle.id, "new_route": vehicle.route},
            )
        return rerouted

    def _advance_fleet(self) -> list[str]:
        completed_orders: list[str] = []

        for vehicle in self.world.vehicles.values():
            if vehicle.status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED):
                vehicle.fuel_pct = min(100.0, round(vehicle.fuel_pct + 5.0, 1))
                continue

            if vehicle.status == VehicleStatus.STRANDED:
                # Attempt self-recovery if a road reopened
                goal = vehicle.pending_goal or (vehicle.route[-1] if vehicle.route else None)
                if goal and vehicle.assigned_order_id:
                    recovery = find_safe_route(self.world, vehicle.current_node, goal, vehicle.capability)
                    if recovery:
                        vehicle.route = recovery.path
                        vehicle.pending_goal = goal
                        vehicle.route_progress = 0.0
                        vehicle.status = (
                            VehicleStatus.EN_ROUTE_TO_TARGET if vehicle.cargo else VehicleStatus.EN_ROUTE_TO_SUPPLIER
                        )
                        order = self.world.orders.get(vehicle.assigned_order_id)
                        if order and order.status == OrderStatus.BLOCKED:
                            assigned_total = sum(l.quantity for l in order.legs) + order.fulfilled_qty
                            order.status = OrderStatus.IN_TRANSIT if assigned_total >= order.quantity else OrderStatus.PARTIAL
                        self.emit(
                            "FleetMonitorAgent",
                            "CoordinatorAgent",
                            "VEHICLE_RECOVERED",
                            f"{vehicle.callsign} resumed route -> {' -> '.join(recovery.path)}.",
                        )
                continue

            if len(vehicle.route) < 2:
                continue

            a, b = vehicle.route[0], vehicle.route[1]
            edge = find_edge(self.world, a, b)
            step_mins = edge_traversal_minutes(edge, vehicle.capability) if edge else None
            if step_mins is None:
                continue

            delta_progress = SIM_MINUTES_PER_TICK / max(1.0, step_mins)
            vehicle.route_progress += delta_progress
            vehicle.fuel_pct = max(5.0, round(vehicle.fuel_pct - 0.8, 1))

            while vehicle.route_progress >= 1.0 and len(vehicle.route) >= 2:
                excess_time = (vehicle.route_progress - 1.0) * step_mins
                arrived = vehicle.route.pop(0)
                _ = arrived
                vehicle.current_node = vehicle.route[0]
                if len(vehicle.route) < 2:
                    vehicle.route_progress = 0.0
                    break
                next_edge = find_edge(self.world, vehicle.route[0], vehicle.route[1])
                step_mins = edge_traversal_minutes(next_edge, vehicle.capability) if next_edge else None
                if step_mins is None:
                    vehicle.route_progress = 0.0
                    break
                vehicle.route_progress = excess_time / max(1.0, step_mins)

            # Update interpolated GPS position
            if len(vehicle.route) >= 2:
                n_a = self.world.nodes[vehicle.route[0]]
                n_b = self.world.nodes[vehicle.route[1]]
                vehicle.x = round(n_a.x + (n_b.x - n_a.x) * vehicle.route_progress, 1)
                vehicle.y = round(n_a.y + (n_b.y - n_a.y) * vehicle.route_progress, 1)
            else:
                n_cur = self.world.nodes[vehicle.current_node]
                vehicle.x, vehicle.y = n_cur.x, n_cur.y
                self._handle_waypoint_arrival(vehicle, completed_orders)

        return completed_orders

    def _handle_waypoint_arrival(self, vehicle: Vehicle, completed_orders: list[str]) -> None:
        order = self.world.orders.get(vehicle.assigned_order_id or "")
        if order is None:
            vehicle.status = VehicleStatus.IDLE
            return

        if vehicle.status == VehicleStatus.EN_ROUTE_TO_SUPPLIER:
            supplier = self.world.suppliers.get(vehicle.assigned_supplier_id or "")
            leg = next((l for l in order.legs if l.vehicle_id == vehicle.id and l.status == "active"), None)
            if supplier and leg:
                self._load_cargo_at_supplier(vehicle, supplier, order.supply_type, leg.quantity)
                safe_to_target = find_safe_route(self.world, supplier.node_id, order.target_node, vehicle.capability)
                if safe_to_target is None:
                    vehicle.status = VehicleStatus.STRANDED
                    vehicle.route = []
                    vehicle.pending_goal = order.target_node
                    if order.status != OrderStatus.DELIVERED:
                        order.status = OrderStatus.BLOCKED
                    self.emit(
                        "RoutingAgent",
                        "CoordinatorAgent",
                        "DELIVERY_HELD",
                        f"{vehicle.callsign} loaded {leg.quantity}x {order.supply_type.value} at {supplier.name}, holding for safe route to {order.target_node}.",
                    )
                    return
                vehicle.route = safe_to_target.path
                vehicle.pending_goal = order.target_node
                vehicle.route_progress = 0.0
                vehicle.status = VehicleStatus.EN_ROUTE_TO_TARGET
                self.emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "CARGO_LOADED",
                    f"{vehicle.callsign} loaded {leg.quantity}x {order.supply_type.value} at {supplier.name}, departing for {order.target_node}.",
                )
        elif vehicle.status == VehicleStatus.EN_ROUTE_TO_TARGET:
            delivered_qty = vehicle.cargo.pop(order.supply_type, 0)
            order.fulfilled_qty += delivered_qty
            for leg in order.legs:
                if leg.vehicle_id == vehicle.id and leg.status == "active":
                    leg.status = "delivered"
                    break

            vehicle.assigned_order_id = None
            vehicle.assigned_supplier_id = None
            vehicle.pending_goal = None
            vehicle.route = []
            vehicle.route_progress = 0.0
            vehicle.status = VehicleStatus.IDLE

            if order.fulfilled_qty >= order.quantity:
                order.status = OrderStatus.DELIVERED
                completed_orders.append(order.id)
                self.emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "ORDER_DELIVERED",
                    f"{vehicle.callsign} delivered {delivered_qty}x {order.supply_type.value} to {order.target_node}. Order {order.id} COMPLETE.",
                    {"order_id": order.id, "delivered": order.fulfilled_qty},
                )
            else:
                self.emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "LEG_DELIVERED",
                    f"{vehicle.callsign} delivered {delivered_qty}x {order.supply_type.value} ({order.fulfilled_qty}/{order.quantity}) to {order.target_node}.",
                    {"order_id": order.id, "delivered": order.fulfilled_qty},
                )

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

    # ------------------------------------------------------------------
    # Natural-Language Distress Parser (deterministic, zero external API)
    # ------------------------------------------------------------------
    def process_natural_report(self, text: str) -> dict[str, Any]:
        """Parse free-text field reports into structured hazards and/or relief orders."""
        # shortcut: deterministic keyword/regex NLU; swap in Gemini structured output if multi-lingual nuance needed.
        lower = text.lower()
        actions: dict[str, Any] = {"hazards": [], "orders": []}

        # 1. Detect road/bridge disruption mentions
        block_words = ("block", "collapse", "washed out", "submerged", "impassable", "cut off", "flooded")
        if any(w in lower for w in block_words):
            matched_edge_id: str | None = None
            for edge in self.world.edges.values():
                if edge.id.lower() in lower:
                    matched_edge_id = edge.id
                    break
            if matched_edge_id is None:
                if "riverbend" in lower:
                    matched_edge_id = "E-RIV-CROSS"
                elif "highland" in lower:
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

        # 2. Detect shelter target first (excluding generic facility words) and supply request
        generic_words = {"east", "north", "south", "west", "shelter", "camp", "relief", "hub", "depot", "bridge"}
        target = "SHL-DELTA"
        matched_shelter_name = ""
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
            self.emit(
                "CoordinatorAgent",
                "ALL",
                "REPORT_LOGGED",
                f"Field note logged (no actionable route/supply pattern matched): {text}",
            )

        return actions

    def reset(self) -> None:
        self.world = create_initial_world()
        self._manual_blocks.clear()
        self._warned_shelters.clear()
        self.emit("CoordinatorAgent", "ALL", "SIMULATION_RESET", "Scenario reset to initial regional state.")
        self._recompute_metrics()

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
