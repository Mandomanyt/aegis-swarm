from __future__ import annotations

from typing import Callable

from app.models import OrderStatus, Vehicle, VehicleStatus, WorldState
from app.routing import edge_traversal_minutes, explain_route, find_edge, find_safe_route, remaining_eta_minutes
from app.swarm.supplier_agent import SupplierAgent


class FleetMonitorAgent:
    """Advances vehicle telemetry along multi-waypoint corridors, handles cargo pickup/delivery, and recovers stranded units."""

    SIM_MINUTES_PER_TICK = 4.0

    def __init__(self, emit_fn: Callable, supplier_agent: SupplierAgent) -> None:
        self._emit = emit_fn
        self._supplier_agent = supplier_agent

    def _interpolate(self, world: WorldState, route_a: str, route_b: str, progress: float) -> tuple[float, float]:
        n_a, n_b = world.nodes[route_a], world.nodes[route_b]
        edge = find_edge(world, route_a, route_b)
        if edge and edge.waypoints:
            pts = (
                [(n_a.lat, n_a.lng), *edge.waypoints, (n_b.lat, n_b.lng)]
                if edge.from_node == route_a
                else [(n_a.lat, n_a.lng), *reversed(edge.waypoints), (n_b.lat, n_b.lng)]
            )
            seg_float = progress * (len(pts) - 1)
            idx = min(len(pts) - 2, int(seg_float))
            local_t = seg_float - idx
            return (
                round(pts[idx][0] + (pts[idx + 1][0] - pts[idx][0]) * local_t, 6),
                round(pts[idx][1] + (pts[idx + 1][1] - pts[idx][1]) * local_t, 6),
            )
        return (
            round(n_a.lat + (n_b.lat - n_a.lat) * progress, 6),
            round(n_a.lng + (n_b.lng - n_a.lng) * progress, 6),
        )

    def advance(self, world: WorldState) -> list[str]:
        completed_orders: list[str] = []

        for vehicle in world.vehicles.values():
            if vehicle.status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED):
                vehicle.fuel_pct = min(100.0, round(vehicle.fuel_pct + 5.0, 1))
                vehicle.eta_minutes = 0.0
                continue

            if vehicle.status == VehicleStatus.STRANDED:
                self._try_recover(world, vehicle)
                continue

            if len(vehicle.route) < 2:
                continue

            edge = find_edge(world, vehicle.route[0], vehicle.route[1])
            step_mins = edge_traversal_minutes(edge, vehicle.capability) if edge else None
            if step_mins is None:
                continue

            vehicle.route_progress += self.SIM_MINUTES_PER_TICK / max(1.0, step_mins)
            vehicle.fuel_pct = max(5.0, round(vehicle.fuel_pct - 0.8, 1))

            while vehicle.route_progress >= 1.0 and len(vehicle.route) >= 2:
                excess_time = (vehicle.route_progress - 1.0) * step_mins
                vehicle.route.pop(0)
                vehicle.current_node = vehicle.route[0]
                if len(vehicle.route) < 2:
                    vehicle.route_progress = 0.0
                    break
                next_edge = find_edge(world, vehicle.route[0], vehicle.route[1])
                step_mins = edge_traversal_minutes(next_edge, vehicle.capability) if next_edge else None
                if step_mins is None:
                    vehicle.route_progress = 0.0
                    break
                vehicle.route_progress = excess_time / max(1.0, step_mins)

            if len(vehicle.route) >= 2:
                vehicle.lat, vehicle.lng = self._interpolate(world, vehicle.route[0], vehicle.route[1], vehicle.route_progress)
                vehicle.eta_minutes = remaining_eta_minutes(world, vehicle.route, vehicle.route_progress, vehicle.capability)
            else:
                n_cur = world.nodes[vehicle.current_node]
                vehicle.lat, vehicle.lng = n_cur.lat, n_cur.lng
                vehicle.eta_minutes = 0.0
                self._on_arrival(world, vehicle, completed_orders)

        return completed_orders

    def _try_recover(self, world: WorldState, vehicle: Vehicle) -> None:
        goal = vehicle.pending_goal or (vehicle.route[-1] if vehicle.route else None)
        if not (goal and vehicle.assigned_order_id):
            return
        recovery = find_safe_route(world, vehicle.current_node, goal, vehicle.capability)
        if not recovery:
            return
        vehicle.route = recovery.path
        vehicle.pending_goal = goal
        vehicle.route_progress = 0.0
        vehicle.eta_minutes = recovery.eta_minutes
        vehicle.route_reason = explain_route(world, recovery, vehicle.capability)
        vehicle.status = VehicleStatus.EN_ROUTE_TO_TARGET if vehicle.cargo else VehicleStatus.EN_ROUTE_TO_SUPPLIER
        order = world.orders.get(vehicle.assigned_order_id)
        if order and order.status == OrderStatus.BLOCKED:
            assigned_total = sum(l.quantity for l in order.legs) + order.fulfilled_qty
            order.status = OrderStatus.IN_TRANSIT if assigned_total >= order.quantity else OrderStatus.PARTIAL
            order.explanation = vehicle.route_reason
        route_names = " → ".join(world.nodes[n].name for n in recovery.path)
        self._emit(
            "FleetMonitorAgent",
            "CoordinatorAgent",
            "VEHICLE_RECOVERED",
            f"{vehicle.callsign} resumed safe route → {route_names}.",
        )

    def _on_arrival(self, world: WorldState, vehicle: Vehicle, completed_orders: list[str]) -> None:
        order = world.orders.get(vehicle.assigned_order_id or "")
        if order is None:
            vehicle.status = VehicleStatus.IDLE
            return

        if vehicle.status == VehicleStatus.EN_ROUTE_TO_SUPPLIER:
            supplier = world.suppliers.get(vehicle.assigned_supplier_id or "")
            leg = next((l for l in order.legs if l.vehicle_id == vehicle.id and l.status == "active"), None)
            if supplier and leg:
                self._supplier_agent.load_cargo(vehicle, supplier, order.supply_type, leg.quantity)
                safe_to_target = find_safe_route(world, supplier.node_id, order.target_node, vehicle.capability)
                target_name = world.nodes[order.target_node].name
                if safe_to_target is None:
                    vehicle.status = VehicleStatus.STRANDED
                    vehicle.route = []
                    vehicle.pending_goal = order.target_node
                    vehicle.eta_minutes = 0.0
                    if order.status != OrderStatus.DELIVERED:
                        order.status = OrderStatus.BLOCKED
                    self._emit(
                        "RoutingAgent",
                        "CoordinatorAgent",
                        "DELIVERY_HELD",
                        f"{vehicle.callsign} loaded {leg.quantity}x {order.supply_type.value} at {supplier.name}, holding for safe route to {target_name}.",
                    )
                    return
                vehicle.route = safe_to_target.path
                vehicle.pending_goal = order.target_node
                vehicle.route_progress = 0.0
                vehicle.eta_minutes = safe_to_target.eta_minutes
                vehicle.route_reason = explain_route(world, safe_to_target, vehicle.capability)
                order.explanation = vehicle.route_reason
                vehicle.status = VehicleStatus.EN_ROUTE_TO_TARGET
                self._emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "CARGO_LOADED",
                    f"{vehicle.callsign} loaded {leg.quantity}x {order.supply_type.value} at {supplier.name}, departing for {target_name}.",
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
            vehicle.eta_minutes = 0.0
            vehicle.route_reason = ""
            vehicle.status = VehicleStatus.IDLE

            target_name = world.nodes[order.target_node].name
            if order.fulfilled_qty >= order.quantity:
                order.status = OrderStatus.DELIVERED
                completed_orders.append(order.id)
                self._emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "ORDER_DELIVERED",
                    f"{vehicle.callsign} delivered {delivered_qty}x {order.supply_type.value} to {target_name}. Delivery complete.",
                    {"order_id": order.id, "delivered": order.fulfilled_qty},
                )
            else:
                self._emit(
                    "FleetMonitorAgent",
                    "CoordinatorAgent",
                    "LEG_DELIVERED",
                    f"{vehicle.callsign} delivered {delivered_qty}x {order.supply_type.value} ({order.fulfilled_qty}/{order.quantity}) to {target_name}.",
                    {"order_id": order.id, "delivered": order.fulfilled_qty},
                )
