from __future__ import annotations

import asyncio
import hmac
import json
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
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
from app.survival_bot import ask_survival_guide, extract_distress_with_ai, generate_sitrep
from app.swarm.weather_agent import fetch_vijayawada_weather

STATIC_DIR = Path(__file__).parent / "static"
RATE_LIMITED_PATHS = {
    "/api/orders",
    "/api/hazards",
    "/api/report",
    "/api/survival-guide",
    "/api/sitrep",
    "/api/weather/sync",
    "/api/scenario",
    "/api/reset",
}


class SlidingWindowRateLimiter:
    """In-memory per-IP sliding-window rate limiter protecting write and LLM endpoints."""

    def __init__(self, max_requests: int = 120, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_ip: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._hits[client_ip]
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_requests:
            return False
        bucket.append(now)
        # Periodically prune stale inactive IP buckets to keep memory bounded
        if len(self._hits) > 256:
            stale = [ip for ip, b in self._hits.items() if not b or b[-1] < cutoff]
            for ip in stale:
                del self._hits[ip]
        return True

    def reset(self) -> None:
        self._hits.clear()


class SwarmRuntime:
    """Async-safe runtime wrapper with continuous monitoring, SQLite persistence, and SSE event signaling."""

    def __init__(self, tick_seconds: float = 2.0) -> None:
        self.store = StateStore()
        saved = self.store.load()
        self.coordinator = SwarmCoordinator(world=saved) if saved else SwarmCoordinator()
        self.lock = asyncio.Lock()
        self.auto_monitor = True
        self.tick_seconds = tick_seconds
        self.version = 0
        self.changed_event: asyncio.Event | None = None
        self.rate_limiter = SlidingWindowRateLimiter()

    def snapshot(self) -> dict[str, Any]:
        data = self.coordinator.world.model_dump(mode="json")
        data["auto_monitor"] = self.auto_monitor
        data["version"] = self.version
        data["serverless"] = _is_serverless()
        return data

    def persist(self, force: bool = True) -> None:
        self.version += 1
        if force or self.coordinator.world.metrics.tick % 5 == 0:
            self.store.save(self.coordinator.world)
        if self.changed_event is not None:
            self.changed_event.set()


runtime = SwarmRuntime()


def _is_serverless() -> bool:
    return bool(os.getenv("VERCEL"))


async def _monitor_loop() -> None:
    while True:
        await asyncio.sleep(runtime.tick_seconds)
        if runtime.auto_monitor:
            async with runtime.lock:
                runtime.coordinator.step(drift_weather=True)
                runtime.persist(force=False)


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime.changed_event = asyncio.Event()
    task = None if _is_serverless() else asyncio.create_task(_monitor_loop())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        runtime.changed_event = None


app = FastAPI(
    title="AegisSwarm — Vijayawada Emergency Response & Logistics Swarm",
    version="2.3.0",
    lifespan=lifespan,
)


def _get_client_ip(request: Request) -> str:
    if _is_serverless() or os.getenv("AEGIS_TRUST_PROXY", "").strip() == "1":
        forwarded = request.headers.get("X-Forwarded-For", "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip() or "unknown"
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    if request.method == "POST" and request.url.path in RATE_LIMITED_PATHS:
        client_ip = _get_client_ip(request)
        if not runtime.rate_limiter.allow(client_ip):
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please wait briefly before retrying."},
                headers={"Retry-After": str(int(runtime.rate_limiter.window_seconds))},
            )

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
@app.get("/healthz")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": app.version,
        "auto_monitor": runtime.auto_monitor,
        "tick": runtime.coordinator.world.metrics.tick,
        "scenario": runtime.coordinator.world.scenario.value,
        "orders_persisted": runtime.store.count_orders(),
    }


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    async with runtime.lock:
        return runtime.snapshot()


@app.get("/api/stream")
async def stream_state(request: Request, once: bool = False) -> StreamingResponse:
    """Event-driven Server-Sent Events stream pushing world state updates."""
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
                if once or _is_serverless():
                    break
            ev = runtime.changed_event
            if ev is not None:
                ev.clear()
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(ev.wait(), timeout=2.5)
            else:
                await asyncio.sleep(0.5)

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
    if runtime.changed_event is not None:
        runtime.changed_event.set()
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


def _verify_operator_key(request: Request) -> None:
    expected = os.getenv("AEGIS_API_KEY", "").strip() or os.getenv("AEGIS_ADMIN_TOKEN", "").strip()
    if not expected:
        return
    provided = request.headers.get("X-Operator-Key") or request.headers.get("X-Admin-Token") or ""
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing operator key")


@app.post("/api/hazards")
async def inject_hazard(payload: HazardInjection, request: Request) -> dict[str, Any]:
    _verify_operator_key(request)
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
    world_snapshot = None
    async with runtime.lock:
        actions = runtime.coordinator.process_natural_report(payload.text)
        if not actions["hazards"] and not actions["orders"]:
            world_snapshot = runtime.coordinator.world.model_copy(deep=True)
        else:
            runtime.persist(force=True)
            return {"actions": actions, "state": runtime.snapshot()}

    parsed = await extract_distress_with_ai(world_snapshot, payload.text)
    async with runtime.lock:
        actions = runtime.coordinator.apply_ai_extraction(parsed, payload.text, actions)
        runtime.persist(force=True)
        return {"actions": actions, "state": runtime.snapshot()}


@app.post("/api/survival-guide")
async def query_survival_guide(payload: SurvivalGuideQuery) -> dict[str, Any]:
    async with runtime.lock:
        world_snapshot = runtime.coordinator.world.model_copy(deep=True)
    res = await ask_survival_guide(world_snapshot, payload.question)
    return res.model_dump(mode="json")


@app.post("/api/sitrep")
async def create_sitrep() -> dict[str, Any]:
    async with runtime.lock:
        world_snapshot = runtime.coordinator.world.model_copy(deep=True)
    return await generate_sitrep(world_snapshot)


@app.post("/api/weather/sync")
async def sync_live_weather_endpoint() -> dict[str, Any]:
    weather_data = await fetch_vijayawada_weather()
    async with runtime.lock:
        updates = runtime.coordinator.apply_live_weather(
            rainfall_mmh=weather_data["rainfall_mmh"],
            wind_kmh=weather_data["wind_kmh"],
            source=weather_data["source"],
        )
        runtime.persist(force=True)
        return {"weather": weather_data, **updates, "state": runtime.snapshot()}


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


@app.get("/api/export")
async def export_incident_report() -> JSONResponse:
    """Download a structured JSON after-action operational report."""
    async with runtime.lock:
        snap = runtime.snapshot()
        payload = {
            "exported_at_tick": snap["metrics"]["tick"],
            "scenario": snap["scenario"],
            "metrics": snap["metrics"],
            "orders": list(snap["orders"].values()),
            "blocked_corridors": [
                e for e in snap["edges"].values() if e["status"] in ("blocked", "degraded")
            ],
            "fleet": list(snap["vehicles"].values()),
            "agent_audit_log": snap["messages"],
        }
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": 'attachment; filename="aegis-incident-report.json"'},
    )


@app.post("/api/reset")
async def reset_world(request: Request) -> dict[str, Any]:
    _verify_operator_key(request)
    async with runtime.lock:
        runtime.coordinator.reset()
        runtime.persist(force=True)
        return {"state": runtime.snapshot()}
