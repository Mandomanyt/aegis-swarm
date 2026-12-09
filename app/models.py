from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, NonNegativeFloat, PositiveFloat, PositiveInt


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SupplyType(str, Enum):
    WATER = "water"
    MEDICAL = "medical"
    FOOD = "food"
    SHELTER = "shelter"
    POWER = "power"


class RoadStatus(str, Enum):
    CLEAR = "clear"
    DEGRADED = "degraded"  # Passable with weather speed penalty (or 4x4/amphibious only if severe)
    BLOCKED = "blocked"    # Impassable for all vehicles


class VehicleCapability(str, Enum):
    STANDARD = "standard"      # Cannot traverse flood-risk degraded roads above threshold
    OFFROAD_4X4 = "offroad_4x4"
    AMPHIBIOUS = "amphibious"  # Can traverse flooded degraded roads at reduced speed


class VehicleStatus(str, Enum):
    IDLE = "idle"
    EN_ROUTE_TO_SUPPLIER = "en_route_to_supplier"
    EN_ROUTE_TO_TARGET = "en_route_to_target"
    DELIVERED = "delivered"
    STRANDED = "stranded"


class OrderPriority(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"


class OrderStatus(str, Enum):
    PENDING = "pending"
    DISPATCHED = "dispatched"
    PARTIAL = "partial"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    BLOCKED = "blocked"


class GeoNode(BaseModel):
    id: str
    name: str
    kind: str  # "hub", "supplier", "shelter", "junction"
    x: float = Field(ge=0, le=1000)
    y: float = Field(ge=0, le=600)
    elevation_m: float = 10.0
    flood_prone: bool = False


class RoadEdge(BaseModel):
    id: str
    from_node: str
    to_node: str
    distance_km: PositiveFloat
    base_speed_kmh: PositiveFloat = 50.0
    status: RoadStatus = RoadStatus.CLEAR
    hazard_level: float = Field(default=0.0, ge=0.0, le=1.0)
    requires_all_weather: bool = False
    reason: str = ""


class WeatherZone(BaseModel):
    id: str
    name: str
    center_x: float
    center_y: float
    radius: PositiveFloat
    rainfall_mmh: NonNegativeFloat = 0.0
    wind_kmh: NonNegativeFloat = 10.0
    flood_depth_m: NonNegativeFloat = 0.0
    severity: float = Field(default=0.0, ge=0.0, le=1.0)


class Supplier(BaseModel):
    id: str
    name: str
    node_id: str
    inventory: dict[SupplyType, int] = Field(default_factory=dict)
    reserved: dict[SupplyType, int] = Field(default_factory=dict)
    operational: bool = True

    def available(self, item: SupplyType) -> int:
        return max(0, self.inventory.get(item, 0) - self.reserved.get(item, 0))


class Vehicle(BaseModel):
    id: str
    callsign: str
    capability: VehicleCapability
    capacity_units: PositiveInt
    current_node: str
    x: float
    y: float
    status: VehicleStatus = VehicleStatus.IDLE
    fuel_pct: float = Field(default=100.0, ge=0.0, le=100.0)
    assigned_order_id: str | None = None
    assigned_supplier_id: str | None = None
    pending_goal: str | None = None
    cargo: dict[SupplyType, int] = Field(default_factory=dict)
    route: list[str] = Field(default_factory=list)
    route_progress: float = Field(default=0.0, ge=0.0, le=1.0)  # Progress along route[0] -> route[1]


class ReliefOrderCreate(BaseModel):
    target_node: str = Field(min_length=2, max_length=64)
    supply_type: SupplyType
    quantity: PositiveInt = Field(le=5000)
    priority: OrderPriority = OrderPriority.HIGH
    notes: str = Field(default="", max_length=250)


class NaturalReportInput(BaseModel):
    text: str = Field(min_length=4, max_length=500)


class SurvivalGuideQuery(BaseModel):
    question: str = Field(min_length=2, max_length=400)


class SurvivalGuideResponse(BaseModel):
    answer: str
    mode: str
    blocked_roads: list[str] = Field(default_factory=list)
    safe_shelters: list[str] = Field(default_factory=list)


class HazardInjection(BaseModel):
    edge_id: str | None = Field(default=None, max_length=64)
    zone_id: str | None = Field(default=None, max_length=64)
    rainfall_mmh: NonNegativeFloat | None = Field(default=None, le=500.0)
    flood_depth_m: NonNegativeFloat | None = Field(default=None, le=20.0)
    force_block: bool | None = None
    reason: str = Field(default="Severe weather update", max_length=250)


class ShipmentLeg(BaseModel):
    supplier_id: str
    vehicle_id: str
    quantity: PositiveInt
    route_to_supplier: list[str]
    route_to_target: list[str]
    eta_minutes: float
    status: str = "active"


class ReliefOrder(BaseModel):
    id: str
    target_node: str
    supply_type: SupplyType
    quantity: PositiveInt
    fulfilled_qty: int = 0
    priority: OrderPriority
    status: OrderStatus = OrderStatus.PENDING
    notes: str = ""
    legs: list[ShipmentLeg] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class AgentMessage(BaseModel):
    id: str
    timestamp: datetime = Field(default_factory=utc_now)
    from_agent: str
    to_agent: str
    intent: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)


class SwarmMetrics(BaseModel):
    tick: int = 0
    active_orders: int = 0
    delivered_orders: int = 0
    blocked_roads: int = 0
    degraded_roads: int = 0
    active_vehicles: int = 0
    reroutes_performed: int = 0


class WorldState(BaseModel):
    nodes: dict[str, GeoNode]
    edges: dict[str, RoadEdge]
    weather_zones: dict[str, WeatherZone]
    suppliers: dict[str, Supplier]
    vehicles: dict[str, Vehicle]
    orders: dict[str, ReliefOrder] = Field(default_factory=dict)
    messages: list[AgentMessage] = Field(default_factory=list)
    metrics: SwarmMetrics = Field(default_factory=SwarmMetrics)
