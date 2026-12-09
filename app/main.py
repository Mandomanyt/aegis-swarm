from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agents import SwarmCoordinator
from app.models import (
    HazardInjection,
    NaturalReportInput,
    ReliefOrderCreate,
    ScenarioSelect,
    SurvivalGuideQuery,
    VehicleCapability,
)
from app.routing import find_safe_route
from app.storage import StateStore
from app.survival_bot import ask_survival_guide

STATIC_DIR = Path(__file__).parent / "static"


class SwarmRuntime:
    """Async-safe runtime wrapper with continuous monitoring, SQLite persistence, and SSE versioning."""

    def __init__(self, tick_seconds: float = 2.0) -> None:
        self.store = StateStore()
        saved = self.store.load()
        self.coordinator = SwarmCoordinator(world=saved) if saved else SwarmCoordinator()
        self.lock = asyncio.Lock()
        self.auto_monitor = True
        self.tick_seconds = tick_seconds
        self.version = 0

    def snapshot(self) -> dict[str, Any]:
        data = self.coordinator.world.model_dump(mode="json")
        data["auto_monitor"] = self.auto_monitor
        data["version"] = self.version
        return data

    def persist(self, force: bool = True) -> None:
        self.version += 1
        if force or self.coordinator.world.metrics.tick % 5 == 0:
            self.store.save(self.coordinator.world)


runtime = SwarmRuntime()


async def _monitor_loop() -> None:
    while True:
        await asyncio.sleep(runtime.tick_seconds)
        if runtime.auto_monitor:
            async with runtime.lock:
                runtime.coordinator.step(drift_weather=True)
                runtime.persist(force=False)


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
    title="AegisSwarm — Vijayawada Emergency Response & Logistics Swarm",
    version="2.0.0",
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
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: https://server.arcgisonline.com https://*.arcgisonline.com; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    return response


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "auto_monitor": runtime.auto_monitor,
        "tick": runtime.coordinator.world.metrics.tick,
        "scenario": runtime.coordinator.world.scenario.value,
    }


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    async with runtime.lock:
        return runtime.snapshot()


@app.get("/api/stream")
async def stream_state(request: Request) -> StreamingResponse:
    """Server-Sent Events stream pushing real-time world state updates."""
    async def event_generator():
        last_sent = -1
        while True:
            if await request.is_disconnected():
                break
            async with runtime.lock:
                ver = runtime.version
                payload = runtime.snapshot() if ver != last_sent else None
            if payload is not None:
                last_sent = ver
                yield f"data: {json.dumps(payload)}\n\n"
            await asyncio.sleep(0.8)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/step")
async def step_simulation(drift_weather: bool = True) -> dict[str, Any]:
    async with runtime.lock:
        result = runtime.coordinator.step(drift_weather=drift_weather)
        runtime.persist(force=True)
        return {"step": result, "state": runtime.snapshot()}


@app.post("/api/monitor/toggle")
async def toggle_monitor(enabled: bool | None = None) -> dict[str, Any]:
    runtime.auto_monitor = (not runtime.auto_monitor) if enabled is None else enabled
    runtime.version += 1
    return {"auto_monitor": runtime.auto_monitor}


@app.post("/api/orders")
async def create_order(req: ReliefOrderCreate) -> dict[str, Any]:
    async with runtime.lock:
        try:
            order = runtime.coordinator.submit_order(req)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        runtime.persist(force=True)
        return {"order": order.model_dump(mode="json"), "state": runtime.snapshot()}


@app.post("/api/hazards")
async def inject_hazard(payload: HazardInjection) -> dict[str, Any]:
    async with runtime.lock:
        try:
            res = runtime.coordinator.inject_hazard(payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        runtime.persist(force=True)
        return {"result": res, "state": runtime.snapshot()}


@app.post("/api/scenario")
async def select_scenario(payload: ScenarioSelect) -> dict[str, Any]:
    async with runtime.lock:
        runtime.coordinator.load_scenario(payload.scenario)
        runtime.persist(force=True)
        return {"state": runtime.snapshot()}


@app.post("/api/report")
async def submit_natural_report(payload: NaturalReportInput) -> dict[str, Any]:
    async with runtime.lock:
        actions = runtime.coordinator.process_natural_report(payload.text)
        runtime.persist(force=True)
        return {"actions": actions, "state": runtime.snapshot()}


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
        runtime.persist(force=True)
        return {"state": runtime.snapshot()}
