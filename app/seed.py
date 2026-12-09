from __future__ import annotations

from app.models import (
    GeoNode,
    RoadEdge,
    RoadStatus,
    Supplier,
    SupplyType,
    Vehicle,
    VehicleCapability,
    WeatherZone,
    WorldState,
)


def create_initial_world() -> WorldState:
    """Seed a realistic river-basin disaster region with suppliers, shelters, junctions, and fleet."""
    nodes_list = [
        GeoNode(id="HUB-CENTRAL", name="Central Command Depot", kind="hub", x=160, y=300, elevation_m=32),
        GeoNode(id="SUP-NORTH", name="North Ridge Medical Hub", kind="supplier", x=240, y=105, elevation_m=45),
        GeoNode(id="SUP-WEST", name="West Valley Logistics", kind="supplier", x=110, y=475, elevation_m=28),
        GeoNode(id="SUP-SOUTH", name="South Port Warehouse", kind="supplier", x=470, y=515, elevation_m=14, flood_prone=True),
        GeoNode(id="JCT-HIGHPASS", name="Highland Overpass", kind="junction", x=430, y=120, elevation_m=52),
        GeoNode(id="JCT-RIVER", name="Riverbend Bridge", kind="junction", x=440, y=310, elevation_m=6, flood_prone=True),
        GeoNode(id="JCT-CROSS", name="East Crossroad", kind="junction", x=650, y=280, elevation_m=18),
        GeoNode(id="SHL-BASIN", name="East Basin Shelter", kind="shelter", x=840, y=155, elevation_m=9, flood_prone=True),
        GeoNode(id="SHL-DELTA", name="Delta Relief Camp", kind="shelter", x=865, y=425, elevation_m=5, flood_prone=True),
        GeoNode(id="SHL-RIDGE", name="Pinecrest Triage", kind="shelter", x=680, y=95, elevation_m=48),
    ]
    nodes = {n.id: n for n in nodes_list}

    edges_list = [
        RoadEdge(id="E-HUB-SUPN", from_node="HUB-CENTRAL", to_node="SUP-NORTH", distance_km=14, base_speed_kmh=55),
        RoadEdge(id="E-HUB-SUPW", from_node="HUB-CENTRAL", to_node="SUP-WEST", distance_km=13, base_speed_kmh=55),
        RoadEdge(id="E-HUB-RIV", from_node="HUB-CENTRAL", to_node="JCT-RIVER", distance_km=18, base_speed_kmh=50),
        RoadEdge(id="E-SUPN-HIGH", from_node="SUP-NORTH", to_node="JCT-HIGHPASS", distance_km=15, base_speed_kmh=60),
        RoadEdge(id="E-SUPN-RIV", from_node="SUP-NORTH", to_node="JCT-RIVER", distance_km=20, base_speed_kmh=45),
        RoadEdge(id="E-SUPW-SUPS", from_node="SUP-WEST", to_node="SUP-SOUTH", distance_km=24, base_speed_kmh=50),
        RoadEdge(id="E-SUPW-RIV", from_node="SUP-WEST", to_node="JCT-RIVER", distance_km=22, base_speed_kmh=45),
        RoadEdge(id="E-SUPS-RIV", from_node="SUP-SOUTH", to_node="JCT-RIVER", distance_km=15, base_speed_kmh=45),
        RoadEdge(id="E-SUPS-DELTA", from_node="SUP-SOUTH", to_node="SHL-DELTA", distance_km=29, base_speed_kmh=45),
        RoadEdge(
            id="E-RIV-CROSS",
            from_node="JCT-RIVER",
            to_node="JCT-CROSS",
            distance_km=14,
            base_speed_kmh=55,
            status=RoadStatus.DEGRADED,
            hazard_level=0.55,
            requires_all_weather=True,
            reason="Rising river level over bridge deck",
        ),
        RoadEdge(id="E-HIGH-RIDGE", from_node="JCT-HIGHPASS", to_node="SHL-RIDGE", distance_km=17, base_speed_kmh=55),
        RoadEdge(id="E-HIGH-CROSS", from_node="JCT-HIGHPASS", to_node="JCT-CROSS", distance_km=22, base_speed_kmh=50),
        RoadEdge(id="E-RIDGE-BASIN", from_node="SHL-RIDGE", to_node="SHL-BASIN", distance_km=16, base_speed_kmh=45),
        RoadEdge(id="E-CROSS-BASIN", from_node="JCT-CROSS", to_node="SHL-BASIN", distance_km=16, base_speed_kmh=50),
        RoadEdge(id="E-CROSS-DELTA", from_node="JCT-CROSS", to_node="SHL-DELTA", distance_km=19, base_speed_kmh=45),
    ]
    edges = {e.id: e for e in edges_list}

    weather_zones = {
        "WZ-RIVER": WeatherZone(
            id="WZ-RIVER",
            name="Central River Flash-Flood Cell",
            center_x=475,
            center_y=305,
            radius=130,
            rainfall_mmh=68.0,
            wind_kmh=45.0,
            flood_depth_m=0.65,
            severity=0.6,
        ),
        "WZ-DELTA": WeatherZone(
            id="WZ-DELTA",
            name="Coastal Delta Storm Band",
            center_x=800,
            center_y=415,
            radius=125,
            rainfall_mmh=38.0,
            wind_kmh=58.0,
            flood_depth_m=0.25,
            severity=0.35,
        ),
    }

    suppliers = {
        "SUP-NORTH": Supplier(
            id="SUP-NORTH",
            name="North Ridge Medical Hub",
            node_id="SUP-NORTH",
            inventory={
                SupplyType.MEDICAL: 180,
                SupplyType.WATER: 250,
                SupplyType.FOOD: 120,
                SupplyType.POWER: 30,
            },
        ),
        "SUP-WEST": Supplier(
            id="SUP-WEST",
            name="West Valley Logistics",
            node_id="SUP-WEST",
            inventory={
                SupplyType.WATER: 500,
                SupplyType.FOOD: 420,
                SupplyType.SHELTER: 160,
                SupplyType.POWER: 45,
            },
        ),
        "SUP-SOUTH": Supplier(
            id="SUP-SOUTH",
            name="South Port Warehouse",
            node_id="SUP-SOUTH",
            inventory={
                SupplyType.WATER: 400,
                SupplyType.FOOD: 300,
                SupplyType.MEDICAL: 90,
                SupplyType.SHELTER: 220,
            },
        ),
    }

    def pos(node_id: str) -> tuple[float, float]:
        n = nodes[node_id]
        return n.x, n.y

    vehicles = {
        "VEH-1": Vehicle(
            id="VEH-1",
            callsign="ALPHA-4X4",
            capability=VehicleCapability.OFFROAD_4X4,
            capacity_units=120,
            current_node="HUB-CENTRAL",
            x=pos("HUB-CENTRAL")[0],
            y=pos("HUB-CENTRAL")[1],
        ),
        "VEH-2": Vehicle(
            id="VEH-2",
            callsign="BRAVO-TRUCK",
            capability=VehicleCapability.STANDARD,
            capacity_units=220,
            current_node="SUP-WEST",
            x=pos("SUP-WEST")[0],
            y=pos("SUP-WEST")[1],
        ),
        "VEH-3": Vehicle(
            id="VEH-3",
            callsign="HYDRA-AMPHIB",
            capability=VehicleCapability.AMPHIBIOUS,
            capacity_units=100,
            current_node="SUP-SOUTH",
            x=pos("SUP-SOUTH")[0],
            y=pos("SUP-SOUTH")[1],
        ),
        "VEH-4": Vehicle(
            id="VEH-4",
            callsign="DELTA-VAN",
            capability=VehicleCapability.OFFROAD_4X4,
            capacity_units=140,
            current_node="SUP-NORTH",
            x=pos("SUP-NORTH")[0],
            y=pos("SUP-NORTH")[1],
        ),
    }

    return WorldState(
        nodes=nodes,
        edges=edges,
        weather_zones=weather_zones,
        suppliers=suppliers,
        vehicles=vehicles,
    )
