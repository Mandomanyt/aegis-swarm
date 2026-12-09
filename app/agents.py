"""Backwards-compatible re-export of the modular 5-agent swarm package."""

from app.swarm import (
    CoordinatorAgent,
    FleetMonitorAgent,
    RoutingAgent,
    SupplierAgent,
    SwarmCoordinator,
    WeatherMonitorAgent,
)

__all__ = [
    "CoordinatorAgent",
    "SwarmCoordinator",
    "WeatherMonitorAgent",
    "SupplierAgent",
    "RoutingAgent",
    "FleetMonitorAgent",
]
