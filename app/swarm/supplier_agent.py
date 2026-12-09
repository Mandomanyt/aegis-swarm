from __future__ import annotations

from typing import Any

from app.models import Supplier, SupplyType, Vehicle, VehicleCapability, VehicleStatus, WorldState
from app.routing import find_safe_route


class SupplierAgent:
    """Manages regional depot availability, joint vehicle-supplier scoring, and atomic stock locking."""

    def has_any_stock(self, world: WorldState, supply_type: SupplyType) -> bool:
        return any(s.operational and s.available(supply_type) > 0 for s in world.suppliers.values())

    def find_best_assignment(
        self,
        world: WorldState,
        supply_type: SupplyType,
        target_node: str,
        needed_qty: int,
    ) -> tuple[str, str, Any, Any, int] | None:
        best_score = float("inf")
        best_tuple = None

        idle_vehicles = [
            v for v in world.vehicles.values()
            if v.status in (VehicleStatus.IDLE, VehicleStatus.DELIVERED) and v.fuel_pct >= 15.0
        ]
        if not idle_vehicles:
            return None

        target_route_cache: dict[tuple[str, VehicleCapability], Any] = {}
        for supplier in world.suppliers.values():
            if not supplier.operational:
                continue
            avail = supplier.available(supply_type)
            if avail <= 0:
                continue

            for vehicle in idle_vehicles:
                qty = min(needed_qty, avail, vehicle.capacity_units)
                r_to_sup = find_safe_route(world, vehicle.current_node, supplier.node_id, vehicle.capability)
                if r_to_sup is None:
                    continue
                cache_key = (supplier.node_id, vehicle.capability)
                if cache_key not in target_route_cache:
                    target_route_cache[cache_key] = find_safe_route(
                        world, supplier.node_id, target_node, vehicle.capability
                    )
                r_to_tgt = target_route_cache[cache_key]
                if r_to_tgt is None:
                    continue

                total_time = r_to_sup.eta_minutes + r_to_tgt.eta_minutes
                # Preserve specialized amphibious/4x4 units for flooded corridors when a route is dry
                uses_degraded = r_to_sup.uses_degraded or r_to_tgt.uses_degraded
                reserve_penalty = 0.0
                if not uses_degraded:
                    if vehicle.capability == VehicleCapability.AMPHIBIOUS:
                        reserve_penalty = 6.0
                    elif vehicle.capability == VehicleCapability.OFFROAD_4X4:
                        reserve_penalty = 2.0
                score = total_time + reserve_penalty - (qty * 0.08)
                if score < best_score:
                    best_score = score
                    best_tuple = (supplier.id, vehicle.id, r_to_sup, r_to_tgt, qty)

        return best_tuple

    def reserve(self, supplier: Supplier, item: SupplyType, qty: int) -> None:
        supplier.reserved[item] = supplier.reserved.get(item, 0) + qty

    def load_cargo(self, vehicle: Vehicle, supplier: Supplier, item: SupplyType, qty: int) -> None:
        supplier.inventory[item] = max(0, supplier.inventory.get(item, 0) - qty)
        supplier.reserved[item] = max(0, supplier.reserved.get(item, 0) - qty)
        vehicle.cargo[item] = vehicle.cargo.get(item, 0) + qty
