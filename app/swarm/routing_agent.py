from __future__ import annotations

from typing import Callable

from app.models import OrderStatus, VehicleStatus, WorldState
from app.routing import (
    edge_traversal_minutes,
    explain_route,
    find_edge,
    find_safe_route,
    remaining_eta_minutes,
    route_is_passable,
)


class RoutingAgent:
    """Validates active convoy corridors and computes dynamic hazard-bypassing detours."""

    def __init__(self, emit_fn: Callable) -> None:
        self._emit = emit_fn

    def reroute_affected(self, world: WorldState) -> list[str]:
        rerouted: list[str] = []
        for vehicle in world.vehicles.values():
            if vehicle.status not in (VehicleStatus.EN_ROUTE_TO_SUPPLIER, VehicleStatus.EN_ROUTE_TO_TARGET):
                continue
            if len(vehicle.route) < 2 or route_is_passable(world, vehicle.route, vehicle.capability):
                continue

            goal = vehicle.route[-1]
            immediate_edge = find_edge(world, vehicle.route[0], vehicle.route[1])
            if immediate_edge is None or edge_traversal_minutes(immediate_edge, vehicle.capability) is None:
                anchor = vehicle.route[0]
                vehicle.route_progress = 0.0
                n = world.nodes[anchor]
                vehicle.lat, vehicle.lng = n.lat, n.lng
                vehicle.current_node = anchor
            else:
                anchor = vehicle.route[1]

            new_route = find_safe_route(world, anchor, goal, vehicle.capability)
            if new_route is None:
                vehicle.status = VehicleStatus.STRANDED
                vehicle.pending_goal = goal
                vehicle.route = []
                vehicle.eta_minutes = 0.0
                if vehicle.assigned_order_id and vehicle.assigned_order_id in world.orders:
                    order = world.orders[vehicle.assigned_order_id]
                    has_moving = any(
                        world.vehicles[leg.vehicle_id].status in (
                            VehicleStatus.EN_ROUTE_TO_SUPPLIER,
                            VehicleStatus.EN_ROUTE_TO_TARGET,
                        )
                        for leg in order.legs
                        if leg.status == "active"
                    )
                    if not has_moving and order.status != OrderStatus.DELIVERED:
                        order.status = OrderStatus.BLOCKED
                self._emit(
                    "RoutingAgent",
                    "CoordinatorAgent",
                    "NO_SAFE_ROUTE",
                    f"{vehicle.callsign} holding at {world.nodes[anchor].name}: all corridors to {world.nodes[goal].name} are blocked.",
                    {"vehicle_id": vehicle.id, "goal": goal},
                )
                continue

            vehicle.route = new_route.path if anchor == vehicle.route[0] else [vehicle.route[0]] + new_route.path
            why = explain_route(world, new_route, vehicle.capability)
            vehicle.route_reason = why
            vehicle.eta_minutes = remaining_eta_minutes(world, vehicle.route, vehicle.route_progress, vehicle.capability)
            if vehicle.assigned_order_id and vehicle.assigned_order_id in world.orders:
                world.orders[vehicle.assigned_order_id].explanation = why

            world.metrics.reroutes_performed += 1
            rerouted.append(vehicle.id)
            route_names = " → ".join(world.nodes[n].name for n in vehicle.route)
            self._emit(
                "RoutingAgent",
                "FleetMonitorAgent",
                "DYNAMIC_REROUTE",
                f"Rerouted {vehicle.callsign} around hazard → {route_names} (ETA {new_route.eta_minutes}m).",
                {"vehicle_id": vehicle.id, "new_route": vehicle.route, "explanation": why},
            )
        return rerouted
