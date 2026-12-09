from __future__ import annotations

import heapq
from dataclasses import dataclass

from app.models import RoadEdge, RoadStatus, VehicleCapability, WorldState


@dataclass(frozen=True)
class RouteResult:
    path: list[str]
    eta_minutes: float
    total_distance_km: float
    uses_degraded: bool


def find_edge(world: WorldState, a: str, b: str) -> RoadEdge | None:
    for edge in world.edges.values():
        if (edge.from_node == a and edge.to_node == b) or (edge.from_node == b and edge.to_node == a):
            return edge
    return None


def edge_traversal_minutes(edge: RoadEdge, capability: VehicleCapability) -> float | None:
    """Return travel time in minutes for a vehicle on an edge, or None if impassable."""
    if edge.status == RoadStatus.BLOCKED:
        return None
    if edge.requires_all_weather and capability == VehicleCapability.STANDARD:
        return None

    penalty_scale = 0.25 if capability == VehicleCapability.AMPHIBIOUS else 0.60
    speed_factor = max(0.20, 1.0 - penalty_scale * edge.hazard_level)
    effective_speed = edge.base_speed_kmh * speed_factor
    return (edge.distance_km / effective_speed) * 60.0


def find_safe_route(
    world: WorldState,
    start_node: str,
    goal_node: str,
    capability: VehicleCapability = VehicleCapability.STANDARD,
) -> RouteResult | None:
    """Deterministic Dijkstra shortest safe travel-time path respecting hazards & vehicle class."""
    if start_node not in world.nodes or goal_node not in world.nodes:
        return None
    if start_node == goal_node:
        return RouteResult(path=[start_node], eta_minutes=0.0, total_distance_km=0.0, uses_degraded=False)

    adj: dict[str, list[tuple[str, RoadEdge]]] = {nid: [] for nid in world.nodes}
    for edge in world.edges.values():
        adj[edge.from_node].append((edge.to_node, edge))
        adj[edge.to_node].append((edge.from_node, edge))

    best_time: dict[str, float] = {start_node: 0.0}
    prev: dict[str, tuple[str, RoadEdge]] = {}
    heap: list[tuple[float, str]] = [(0.0, start_node)]

    while heap:
        cur_time, node = heapq.heappop(heap)
        if cur_time > best_time.get(node, float("inf")):
            continue
        if node == goal_node:
            break

        for neighbor, edge in adj[node]:
            step_mins = edge_traversal_minutes(edge, capability)
            if step_mins is None:
                continue
            cand_time = cur_time + step_mins
            if cand_time < best_time.get(neighbor, float("inf")):
                best_time[neighbor] = cand_time
                prev[neighbor] = (node, edge)
                heapq.heappush(heap, (cand_time, neighbor))

    if goal_node not in best_time:
        return None

    path: list[str] = []
    total_km = 0.0
    uses_degraded = False
    cur = goal_node
    while cur != start_node:
        path.append(cur)
        parent, edge = prev[cur]
        total_km += edge.distance_km
        if edge.status == RoadStatus.DEGRADED:
            uses_degraded = True
        cur = parent
    path.append(start_node)
    path.reverse()

    return RouteResult(
        path=path,
        eta_minutes=round(best_time[goal_node], 1),
        total_distance_km=round(total_km, 2),
        uses_degraded=uses_degraded,
    )


def route_is_passable(world: WorldState, route: list[str], capability: VehicleCapability) -> bool:
    """Verify every remaining segment in an active route is still passable."""
    for a, b in zip(route, route[1:]):
        edge = find_edge(world, a, b)
        if edge is None or edge_traversal_minutes(edge, capability) is None:
            return False
    return True


def remaining_eta_minutes(world: WorldState, route: list[str], progress: float, capability: VehicleCapability) -> float:
    """Compute remaining travel ETA in minutes along an active route."""
    if len(route) < 2:
        return 0.0
    total = 0.0
    for idx, (a, b) in enumerate(zip(route, route[1:])):
        edge = find_edge(world, a, b)
        mins = edge_traversal_minutes(edge, capability) if edge else None
        if mins is None:
            continue
        total += mins * (1.0 - progress) if idx == 0 else mins
    return round(total, 1)


def explain_route(world: WorldState, chosen: RouteResult, capability: VehicleCapability) -> str:
    """Explain in plain English why this route was chosen and which hazards were avoided."""
    names = [world.nodes[nid].name for nid in chosen.path]
    blocked_names = [
        f"{world.nodes[e.from_node].name} ↔ {world.nodes[e.to_node].name}"
        for e in world.edges.values()
        if e.status == RoadStatus.BLOCKED
    ]
    avoided = f" Bypassed {len(blocked_names)} closed corridor(s) ({blocked_names[0]})." if blocked_names else ""
    hazard_note = " Uses 4x4/amphibious clearance on flooded segment." if chosen.uses_degraded else ""
    return f"Chosen {' -> '.join(names)} ({chosen.total_distance_km} km, ~{chosen.eta_minutes}m).{avoided}{hazard_note}".strip()
