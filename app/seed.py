from __future__ import annotations

import math

from app.models import (
    GeoNode,
    RoadEdge,
    RoadStatus,
    ScenarioType,
    Supplier,
    SupplyType,
    Vehicle,
    VehicleCapability,
    WeatherZone,
    WorldState,
)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS-84 coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


def _road_distance_km(nodes: dict[str, GeoNode], u: str, v: str, waypoints: list[tuple[float, float]]) -> float:
    pts = [(nodes[u].lat, nodes[u].lng), *waypoints, (nodes[v].lat, nodes[v].lng)]
    total = sum(haversine_km(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]) for i in range(len(pts) - 1))
    return max(0.5, round(total, 2))


def create_initial_world(scenario: ScenarioType = ScenarioType.FLOOD) -> WorldState:
    """Seed the real Vijayawada & Krishna River disaster corridor with GPS coordinates."""
    nodes_list = [
        GeoNode(id="HUB-CENTRAL", name="Governorpet Command Hub", kind="hub", lat=16.5128, lng=80.6295, elevation_m=21),
        GeoNode(id="SUP-NORTH", name="Gunadala Medical Depot", kind="supplier", lat=16.5262, lng=80.6685, elevation_m=38),
        GeoNode(id="SUP-WEST", name="Ibrahimpatnam Logistics", kind="supplier", lat=16.5640, lng=80.5325, elevation_m=29),
        GeoNode(id="SUP-SOUTH", name="Mangalagiri Warehouse", kind="supplier", lat=16.4360, lng=80.5625, elevation_m=24),
        GeoNode(id="JCT-HIGHPASS", name="Inner Ring NH-16 Flyover", kind="junction", lat=16.5445, lng=80.6310, elevation_m=35),
        GeoNode(id="JCT-RIVER", name="Prakasam Barrage Crossing", kind="junction", lat=16.5055, lng=80.6052, elevation_m=10, flood_prone=True),
        GeoNode(id="JCT-CROSS", name="Benz Circle NH-16", kind="junction", lat=16.4970, lng=80.6540, elevation_m=19),
        GeoNode(id="SHL-BASIN", name="Krishnalanka Relief Camp", kind="shelter", lat=16.4925, lng=80.6275, elevation_m=9, flood_prone=True),
        GeoNode(id="SHL-DELTA", name="Tadepalli Riverbank Shelter", kind="shelter", lat=16.4730, lng=80.6040, elevation_m=11, flood_prone=True),
        GeoNode(id="SHL-RIDGE", name="Enikepadu High-Ground Triage", kind="shelter", lat=16.5240, lng=80.6960, elevation_m=46),
    ]
    nodes = {n.id: n for n in nodes_list}

    def edge(
        eid: str,
        u: str,
        v: str,
        speed: float = 48.0,
        status: RoadStatus = RoadStatus.CLEAR,
        hazard: float = 0.0,
        all_weather: bool = False,
        reason: str = "",
        waypoints: list[tuple[float, float]] | None = None,
    ) -> RoadEdge:
        wps = waypoints or []
        return RoadEdge(
            id=eid,
            from_node=u,
            to_node=v,
            distance_km=_road_distance_km(nodes, u, v, wps),
            base_speed_kmh=speed,
            status=status,
            hazard_level=hazard,
            requires_all_weather=all_weather,
            reason=reason,
            waypoints=wps,
        )

    edges_list = [
        edge("E-HUB-SUPN", "HUB-CENTRAL", "SUP-NORTH", speed=46, waypoints=[(16.5150, 80.6420), (16.5215, 80.6565)]),
        edge("E-HUB-SUPW", "HUB-CENTRAL", "SUP-WEST", speed=54, waypoints=[(16.5220, 80.6060), (16.5440, 80.5690)]),
        edge("E-HUB-RIV", "HUB-CENTRAL", "JCT-RIVER", speed=44, waypoints=[(16.5105, 80.6195), (16.5075, 80.6110)]),
        edge("E-SUPN-HIGH", "SUP-NORTH", "JCT-HIGHPASS", speed=55, waypoints=[(16.5345, 80.6590), (16.5415, 80.6455)]),
        edge("E-SUPN-RIV", "SUP-NORTH", "JCT-RIVER", speed=42, waypoints=[(16.5210, 80.6440), (16.5125, 80.6215)]),
        edge("E-SUPW-SUPS", "SUP-WEST", "SUP-SOUTH", speed=52, waypoints=[(16.5240, 80.5420), (16.4760, 80.5510)]),
        edge("E-SUPW-RIV", "SUP-WEST", "JCT-RIVER", speed=48, waypoints=[(16.5430, 80.5630), (16.5210, 80.5870)]),
        edge("E-SUPS-RIV", "SUP-SOUTH", "JCT-RIVER", speed=46, waypoints=[(16.4620, 80.5780), (16.4890, 80.5940)]),
        edge("E-SUPS-DELTA", "SUP-SOUTH", "SHL-DELTA", speed=45, waypoints=[(16.4495, 80.5765), (16.4625, 80.5910)]),
        edge(
            "E-RIV-CROSS",
            "JCT-RIVER",
            "JCT-CROSS",
            speed=46,
            status=RoadStatus.DEGRADED,
            hazard=0.42,
            all_weather=True,
            reason="Rising Krishna River water across Kanaka Durga Varadhi approach",
            waypoints=[(16.4980, 80.6175), (16.4965, 80.6350)],
        ),
        edge("E-HIGH-RIDGE", "JCT-HIGHPASS", "SHL-RIDGE", speed=58, waypoints=[(16.5430, 80.6550), (16.5355, 80.6790)]),
        edge("E-HIGH-CROSS", "JCT-HIGHPASS", "JCT-CROSS", speed=52, waypoints=[(16.5290, 80.6445), (16.5120, 80.6515)]),
        edge("E-RIDGE-BASIN", "SHL-RIDGE", "SHL-BASIN", speed=48, waypoints=[(16.5105, 80.6745), (16.4975, 80.6515)]),
        edge("E-CROSS-BASIN", "JCT-CROSS", "SHL-BASIN", speed=42, waypoints=[(16.4955, 80.6425), (16.4938, 80.6345)]),
        edge("E-CROSS-DELTA", "JCT-CROSS", "SHL-DELTA", speed=46, waypoints=[(16.4895, 80.6380), (16.4810, 80.6210)]),
    ]
    edges = {e.id: e for e in edges_list}

    if scenario == ScenarioType.CYCLONE:
        weather_zones = {
            "WZ-RIVER": WeatherZone(
                id="WZ-RIVER",
                name="Krishna Gale & Surge Cell",
                center_lat=16.5010,
                center_lng=80.6250,
                radius_km=3.2,
                rainfall_mmh=88.0,
                wind_kmh=92.0,
                flood_depth_m=0.85,
                severity=0.72,
            ),
            "WZ-DELTA": WeatherZone(
                id="WZ-DELTA",
                name="Coastal Cyclone Outer Band",
                center_lat=16.4760,
                center_lng=80.6180,
                radius_km=3.8,
                rainfall_mmh=74.0,
                wind_kmh=84.0,
                flood_depth_m=0.55,
                severity=0.62,
            ),
        }
    elif scenario == ScenarioType.EARTHQUAKE:
        weather_zones = {
            "WZ-RIVER": WeatherZone(
                id="WZ-RIVER",
                name="Barrage Structural Assessment Zone",
                center_lat=16.5055,
                center_lng=80.6052,
                radius_km=2.2,
                rainfall_mmh=12.0,
                wind_kmh=16.0,
                flood_depth_m=0.10,
                severity=0.15,
            ),
        }
        edges["E-RIV-CROSS"].status = RoadStatus.BLOCKED
        edges["E-RIV-CROSS"].hazard_level = 1.0
        edges["E-RIV-CROSS"].reason = "Structural bridge crack after seismic tremor"
        edges["E-HIGH-CROSS"].status = RoadStatus.DEGRADED
        edges["E-HIGH-CROSS"].hazard_level = 0.55
        edges["E-HIGH-CROSS"].requires_all_weather = True
        edges["E-HIGH-CROSS"].reason = "Debris clearance along NH-16 overpass"
    else:
        weather_zones = {
            "WZ-RIVER": WeatherZone(
                id="WZ-RIVER",
                name="Prakasam Barrage Flood Cell",
                center_lat=16.5055,
                center_lng=80.6052,
                radius_km=1.45,
                rainfall_mmh=44.0,
                wind_kmh=34.0,
                flood_depth_m=0.42,
                severity=0.36,
            ),
            "WZ-DELTA": WeatherZone(
                id="WZ-DELTA",
                name="Tadepalli Lowland Storm Band",
                center_lat=16.4730,
                center_lng=80.6040,
                radius_km=1.35,
                rainfall_mmh=30.0,
                wind_kmh=28.0,
                flood_depth_m=0.20,
                severity=0.25,
            ),
        }

    suppliers = {
        "SUP-NORTH": Supplier(
            id="SUP-NORTH",
            name="Gunadala Medical Depot",
            node_id="SUP-NORTH",
            inventory={SupplyType.MEDICAL: 180, SupplyType.WATER: 250, SupplyType.FOOD: 120, SupplyType.POWER: 30},
        ),
        "SUP-WEST": Supplier(
            id="SUP-WEST",
            name="Ibrahimpatnam Logistics",
            node_id="SUP-WEST",
            inventory={SupplyType.WATER: 500, SupplyType.FOOD: 420, SupplyType.SHELTER: 160, SupplyType.POWER: 45},
        ),
        "SUP-SOUTH": Supplier(
            id="SUP-SOUTH",
            name="Mangalagiri Warehouse",
            node_id="SUP-SOUTH",
            inventory={SupplyType.WATER: 400, SupplyType.FOOD: 300, SupplyType.MEDICAL: 90, SupplyType.SHELTER: 220},
        ),
    }

    vehicles = {
        "VEH-1": Vehicle(
            id="VEH-1",
            callsign="ALPHA-4X4",
            capability=VehicleCapability.OFFROAD_4X4,
            capacity_units=120,
            current_node="HUB-CENTRAL",
            lat=nodes["HUB-CENTRAL"].lat,
            lng=nodes["HUB-CENTRAL"].lng,
        ),
        "VEH-2": Vehicle(
            id="VEH-2",
            callsign="BRAVO-TRUCK",
            capability=VehicleCapability.STANDARD,
            capacity_units=220,
            current_node="SUP-WEST",
            lat=nodes["SUP-WEST"].lat,
            lng=nodes["SUP-WEST"].lng,
        ),
        "VEH-3": Vehicle(
            id="VEH-3",
            callsign="HYDRA-AMPHIB",
            capability=VehicleCapability.AMPHIBIOUS,
            capacity_units=100,
            current_node="SUP-SOUTH",
            lat=nodes["SUP-SOUTH"].lat,
            lng=nodes["SUP-SOUTH"].lng,
        ),
        "VEH-4": Vehicle(
            id="VEH-4",
            callsign="DELTA-VAN",
            capability=VehicleCapability.OFFROAD_4X4,
            capacity_units=140,
            current_node="SUP-NORTH",
            lat=nodes["SUP-NORTH"].lat,
            lng=nodes["SUP-NORTH"].lng,
        ),
    }

    return WorldState(
        scenario=scenario,
        nodes=nodes,
        edges=edges,
        weather_zones=weather_zones,
        suppliers=suppliers,
        vehicles=vehicles,
    )
