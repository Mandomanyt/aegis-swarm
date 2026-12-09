from __future__ import annotations

import random
from typing import Any, Callable

import httpx

from app.models import HazardInjection, RoadStatus, WeatherZone, WorldState
from app.seed import haversine_km


async def fetch_vijayawada_weather() -> dict[str, Any]:
    """Fetch live precipitation and wind speed for Vijayawada via Open-Meteo with deterministic fallback."""
    url = (
        "https://api.open-meteo.com/v1/forecast"
        "?latitude=16.5062&longitude=80.6480&current=precipitation,rain,wind_speed_10m"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            current = resp.json().get("current") or {}
            rain = float(current.get("rain") if current.get("rain") is not None else current.get("precipitation", 0.0))
            wind = float(current.get("wind_speed_10m", 12.0))
            return {
                "source": "open-meteo-live",
                "rainfall_mmh": round(max(0.0, min(150.0, rain)), 1),
                "wind_kmh": round(max(0.0, min(200.0, wind)), 1),
            }
    except Exception:
        return {
            "source": "offline-deterministic",
            "rainfall_mmh": 48.0,
            "wind_kmh": 36.0,
        }


def point_to_segment_km(plat: float, plng: float, alat: float, alng: float, blat: float, blng: float) -> float:
    dx, dy = blat - alat, blng - alng
    if dx == 0 and dy == 0:
        return haversine_km(plat, plng, alat, alng)
    t = max(0.0, min(1.0, ((plat - alat) * dx + (plng - alng) * dy) / (dx * dx + dy * dy)))
    return haversine_km(plat, plng, alat + t * dx, alng + t * dy)


class WeatherMonitorAgent:
    """Monitors storm cells, updates road hazard states, and raises proactive shelter flood alerts."""

    def __init__(self, emit_fn: Callable, seed: int = 42) -> None:
        self._emit = emit_fn
        self._rng = random.Random(seed)
        self.manual_blocks: set[str] = set()
        self.warned_shelters: set[str] = set()

    def sync_from_world(self, world: WorldState) -> None:
        self.manual_blocks = {e.id for e in world.edges.values() if e.status == RoadStatus.BLOCKED}
        self.warned_shelters.clear()

    def evaluate(self, world: WorldState, drift: bool = False) -> list[str]:
        changed_edges: list[str] = []

        if drift:
            for zone in world.weather_zones.values():
                delta_rain = self._rng.uniform(-5.0, 4.0)
                zone.rainfall_mmh = round(max(0.0, min(140.0, zone.rainfall_mmh + delta_rain)), 1)
                delta_flood = (zone.rainfall_mmh - 45.0) * 0.004
                zone.flood_depth_m = round(max(0.0, min(2.2, zone.flood_depth_m + delta_flood)), 2)
                zone.severity = round(min(1.0, max(zone.rainfall_mmh / 120.0, zone.flood_depth_m / 1.5)), 2)

        for edge in world.edges.values():
            if edge.id in self.manual_blocks:
                continue
            n1, n2 = world.nodes[edge.from_node], world.nodes[edge.to_node]
            worst_sev, worst_flood, worst_zone = 0.0, 0.0, None

            for zone in world.weather_zones.values():
                dist_km = point_to_segment_km(zone.center_lat, zone.center_lng, n1.lat, n1.lng, n2.lat, n2.lng)
                if dist_km <= zone.radius_km:
                    proximity = 1.0 - (dist_km / zone.radius_km) * 0.45
                    eff_sev = min(1.0, zone.severity * proximity)
                    if eff_sev > worst_sev:
                        worst_sev = eff_sev
                        worst_flood = zone.flood_depth_m * proximity
                        worst_zone = zone

            prev_status = edge.status
            if worst_flood >= 1.15:
                edge.status = RoadStatus.BLOCKED
                edge.hazard_level = round(max(0.9, worst_sev), 2)
                edge.requires_all_weather = True
                edge.reason = f"Floodwater {worst_flood:.2f}m ({worst_zone.name if worst_zone else 'storm'})"
            elif worst_sev >= 0.32 or worst_flood >= 0.25:
                edge.status = RoadStatus.DEGRADED
                edge.hazard_level = round(worst_sev, 2)
                edge.requires_all_weather = worst_flood >= 0.35
                edge.reason = (
                    f"Standing water ({worst_flood:.2f}m) — 4x4/Amphibious only"
                    if edge.requires_all_weather
                    else f"Heavy storm slowdown ({worst_zone.name if worst_zone else 'storm'})"
                )
            else:
                edge.status = RoadStatus.CLEAR
                edge.hazard_level = round(worst_sev, 2)
                edge.requires_all_weather = False
                edge.reason = ""

            if edge.status != prev_status:
                changed_edges.append(edge.id)
                self._emit(
                    "WeatherMonitorAgent",
                    "RoutingAgent",
                    "ROAD_STATUS_CHANGED",
                    f"{n1.name} ↔ {n2.name} changed {prev_status.value} → {edge.status.value}: {edge.reason or 'Cleared'}",
                    {"edge_id": edge.id, "status": edge.status.value},
                )

        self._check_shelter_floods(world)
        return changed_edges

    def _check_shelter_floods(self, world: WorldState) -> None:
        for node in world.nodes.values():
            if node.kind != "shelter" or not node.flood_prone:
                continue
            local_flood, trigger_zone = 0.0, ""
            for zone in world.weather_zones.values():
                dist_km = haversine_km(zone.center_lat, zone.center_lng, node.lat, node.lng)
                if dist_km <= zone.radius_km:
                    eff_flood = zone.flood_depth_m * (1.0 - (dist_km / zone.radius_km) * 0.45)
                    if eff_flood > local_flood:
                        local_flood = eff_flood
                        trigger_zone = zone.name
            if local_flood >= 0.80 and node.id not in self.warned_shelters:
                self.warned_shelters.add(node.id)
                self._emit(
                    "WeatherMonitorAgent",
                    "CoordinatorAgent",
                    "SHELTER_FLOOD_WARNING",
                    f"Flood surge risk at {node.name}: {local_flood:.2f}m from {trigger_zone}. Prioritize high-clearance dispatch.",
                    {"node_id": node.id, "flood_depth_m": round(local_flood, 2)},
                )
            elif local_flood < 0.55:
                self.warned_shelters.discard(node.id)

    def apply_injection(self, world: WorldState, payload: HazardInjection) -> None:
        if payload.edge_id:
            edge = world.edges.get(payload.edge_id)
            if edge is None:
                raise KeyError(f"Unknown edge_id: {payload.edge_id}")
            n1, n2 = world.nodes[edge.from_node].name, world.nodes[edge.to_node].name
            if payload.force_block is True:
                self.manual_blocks.add(edge.id)
                edge.status = RoadStatus.BLOCKED
                edge.hazard_level = 1.0
                edge.requires_all_weather = True
                edge.reason = payload.reason
            elif payload.force_block is False:
                self.manual_blocks.discard(edge.id)
                edge.status = RoadStatus.CLEAR
                edge.hazard_level = 0.0
                edge.requires_all_weather = False
                edge.reason = ""
            else:
                edge.status = RoadStatus.DEGRADED
                edge.hazard_level = 0.7
                edge.requires_all_weather = True
                edge.reason = payload.reason

            self._emit(
                "WeatherMonitorAgent",
                "CoordinatorAgent",
                "HAZARD_ALERT",
                f"Corridor {n1} ↔ {n2}: {edge.status.value} ({edge.reason or 'Cleared'})",
                {"edge_id": edge.id, "status": edge.status.value},
            )

        if payload.zone_id:
            zone = world.weather_zones.get(payload.zone_id)
            if zone is None:
                raise KeyError(f"Unknown zone_id: {payload.zone_id}")
            if payload.rainfall_mmh is not None:
                zone.rainfall_mmh = payload.rainfall_mmh
            if payload.flood_depth_m is not None:
                zone.flood_depth_m = payload.flood_depth_m
            zone.severity = round(min(1.0, max(zone.rainfall_mmh / 120.0, zone.flood_depth_m / 1.5)), 2)
            self._emit(
                "WeatherMonitorAgent",
                "RoutingAgent",
                "STORM_ESCALATION",
                f"{zone.name} updated: rain {zone.rainfall_mmh}mm/h, flood {zone.flood_depth_m}m.",
                {"zone_id": zone.id, "severity": zone.severity},
            )

    def sync_live_weather(
        self,
        world: WorldState,
        rainfall_mmh: float,
        wind_kmh: float,
        source: str = "open-meteo-live",
    ) -> list[str]:
        """Apply live observed Vijayawada rainfall/wind to weather cells and re-evaluate road statuses."""
        for zone in world.weather_zones.values():
            zone.rainfall_mmh = round(max(0.0, min(150.0, rainfall_mmh)), 1)
            zone.wind_kmh = round(max(0.0, min(200.0, wind_kmh)), 1)
            derived_depth = round(min(2.2, zone.rainfall_mmh * 0.018), 2)
            zone.flood_depth_m = max(0.0, derived_depth)
            zone.severity = round(min(1.0, max(zone.rainfall_mmh / 120.0, zone.flood_depth_m / 1.5)), 2)

        changed = self.evaluate(world, drift=False)
        self._emit(
            "WeatherMonitorAgent",
            "CoordinatorAgent",
            "LIVE_WEATHER_SYNC",
            f"Telemetry ({source}): {rainfall_mmh:.1f}mm/h rain, {wind_kmh:.1f}km/h wind · {len(changed)} road update(s).",
            {"source": source, "rainfall_mmh": rainfall_mmh, "wind_kmh": wind_kmh},
        )
        return changed
