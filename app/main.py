from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.agents import SwarmCoordinator
from app.models import (
    HazardInjection,
    NaturalReportInput,
    ReliefOrderCreate,
    SurvivalGuideQuery,
    VehicleCapability,
)
from app.routing import find_safe_route
from app.survival_bot import ask_survival_guide

STATIC_DIR = Path(__file__).parent / "static"


class SwarmRuntime:
    """Thread/async-safe runtime wrapper around SwarmCoordinator with continuous background monitoring."""

    def __init__(self, tick_seconds: float = 2.0) -> None:
        self.coordinator = SwarmCoordinator()
        self.lock = asyncio.Lock()
        self.auto_monitor = True
        self.tick_seconds = tick_seconds


runtime = SwarmRuntime()


async def _monitor_loop() -> None:
    while True:
        await asyncio.sleep(runtime.tick_seconds)
        if runtime.auto_monitor:
            async with runtime.lock:
                runtime.coordinator.step(drift_weather=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_monitor_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="AegisSwarm — Emergency Response & Logistics Swarm",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "auto_monitor": runtime.auto_monitor, "tick": runtime.coordinator.world.metrics.tick}


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    async with runtime.lock:
        data = runtime.coordinator.world.model_dump(mode="json")
        data["auto_monitor"] = runtime.auto_monitor
        return data


@app.post("/api/step")
async def step_simulation(drift_weather: bool = True) -> dict[str, Any]:
    async with runtime.lock:
        result = runtime.coordinator.step(drift_weather=drift_weather)
        return {"step": result, "state": runtime.coordinator.world.model_dump(mode="json")}


@app.post("/api/monitor/toggle")
async def toggle_monitor(enabled: bool | None = None) -> dict[str, Any]:
    runtime.auto_monitor = (not runtime.auto_monitor) if enabled is None else enabled
    return {"auto_monitor": runtime.auto_monitor}


@app.post("/api/orders")
async def create_order(req: ReliefOrderCreate) -> dict[str, Any]:
    async with runtime.lock:
        try:
            order = runtime.coordinator.submit_order(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"order": order.model_dump(mode="json"), "state": runtime.coordinator.world.model_dump(mode="json")}


@app.post("/api/hazards")
async def inject_hazard(payload: HazardInjection) -> dict[str, Any]:
    async with runtime.lock:
        try:
            res = runtime.coordinator.inject_hazard(payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"result": res, "state": runtime.coordinator.world.model_dump(mode="json")}


@app.post("/api/report")
async def submit_natural_report(payload: NaturalReportInput) -> dict[str, Any]:
    async with runtime.lock:
        actions = runtime.coordinator.process_natural_report(payload.text)
        return {"actions": actions, "state": runtime.coordinator.world.model_dump(mode="json")}


@app.post("/api/survival-guide")
async def query_survival_guide(payload: SurvivalGuideQuery) -> dict[str, Any]:
    async with runtime.lock:
        world_snapshot = runtime.coordinator.world.model_copy(deep=True)
    res = await ask_survival_guide(world_snapshot, payload.question)
    return res.model_dump(mode="json")


@app.get("/api/route-preview")
async def preview_route(
    from_node: str,
    to_node: str,
    capability: VehicleCapability = VehicleCapability.STANDARD,
) -> dict[str, Any]:
    async with runtime.lock:
        route = find_safe_route(runtime.coordinator.world, from_node, to_node, capability)
        if route is None:
            raise HTTPException(status_code=409, detail="No safe route available for given capability")
        return {
            "path": route.path,
            "eta_minutes": route.eta_minutes,
            "total_distance_km": route.total_distance_km,
            "uses_degraded": route.uses_degraded,
        }


@app.post("/api/reset")
async def reset_world() -> dict[str, Any]:
    async with runtime.lock:
        runtime.coordinator.reset()
        return {"state": runtime.coordinator.world.model_dump(mode="json")}
