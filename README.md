# AegisSwarm — Autonomous Emergency Response & Supply Chain Logistics Swarm

An AI-powered emergency coordination platform that continuously monitors weather hazards and fleet telemetry, locates available regional supplies, computes safe detour routes around damaged infrastructure, and autonomously coordinates relief deliveries through a collaborative network of specialized agents.

---

## 1. Chosen Vertical

**Autonomous Emergency Response & Supply Chain Logistics Swarm**  
*Domain:* Emergency Management | Supply Chain Logistics | Resource Optimisation | Multi-Agent Collaboration

---

## 2. Approach and Logic

Emergency logistics fails when route planning, inventory allocation, and weather monitoring operate in disconnected silos—leading to trucks dispatched onto flooded bridges, double-booked warehouse stock, and uncoordinated partial deliveries.

AegisSwarm solves this using an **Orchestrator–Worker Multi-Agent Architecture** backed by **deterministic graph and inventory math**:

1. **Collaborative 5-Agent Network** (`app/agents.py`):
   - **`WeatherMonitorAgent`**: Continuously tracks storm cells (`rainfall_mmh`, `flood_depth_m`), computes point-to-segment proximity to every road corridor, transitions roads between `CLEAR`, `DEGRADED`, and `BLOCKED`, enforces all-weather capability gates, and emits proactive `SHELTER_FLOOD_WARNING` alerts for flood-prone shelters.
   - **`SupplierAgent`**: Evaluates regional depot inventories (`water`, `medical`, `food`, `shelter`, `power`), atomically reserves stock (`available = inventory - reserved`) to prevent double-allocation across concurrent requests, and splits large orders into multi-leg shipments when single-vehicle capacity or single-depot stock is insufficient.
   - **`RoutingAgent`**: Computes optimal travel-time paths via deterministic **Dijkstra shortest safe-path** (`app/routing.py`), strictly excluding `BLOCKED` corridors, blocking `standard` trucks from `requires_all_weather` flooded roads, applying capability-weighted weather slowdowns (`amphibious` vs `offroad_4x4` vs `standard`), and dynamically rerouting active convoys mid-transit when roads fail ahead.
   - **`FleetMonitorAgent`**: Tracks live interpolated vehicle coordinates `(x, y)`, fuel levels, depot cargo loading, shelter unloading, and automatic recovery of `STRANDED` units once blocked corridors reopen.
   - **`CoordinatorAgent`**: Prioritizes queued orders (`CRITICAL` > `HIGH` > `MEDIUM`), parses natural-language field distress reports into structured hazard and order events, and logs every inter-agent handoff on a bounded `AgentMessage` audit bus.

2. **Design Philosophy**:
   - **Deterministic Reliability First**: Arithmetic, stock conservation, and pathfinding are executed deterministically in Python (`heapq` + Pydantic v2 strict validation) rather than delegating safety-critical math to stochastic text generation.
   - **Telemetry-Grounded Survival Guide Bot** (`app/survival_bot.py`): Answers civilian and responder evacuation/first-aid/water-safety questions grounded in live blocked roads and high-ground shelter telemetry. Uses Groq (`GROQ_API_KEY` via `.env`, never hardcoded) when configured and automatically falls back to a deterministic offline safety engine if no key is provided.
   - **Security & Accessibility by Design**: Enforces strict HTTP security headers (`Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'` with zero `'unsafe-inline'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`), DOM HTML escaping (`escapeHtml`), Pydantic input bounds, light-mode high-contrast WCAG typography, ARIA tabs & live regions, and non-color road cues.

---

## 3. How the Solution Works

### System Flow

```text
  [Field Distress Text / Operator Order / Background 2s Monitor Tick]
                                  │
                                  ▼
                       ┌────────────────────┐
                       │  CoordinatorAgent  │
                       └─────────┬──────────┘
           ┌─────────────────────┼─────────────────────┐
           ▼                     ▼                     ▼
  ┌──────────────────┐  ┌─────────────────┐  ┌──────────────────┐
  │WeatherMonitorAgent│  │  SupplierAgent  │  │FleetMonitorAgent │
  │ - Storm evolution │  │ - Stock lookup  │  │ - GPS movement   │
  │ - Road hazard map │  │ - Atomic reserve│  │ - Cargo & fuel   │
  └────────┬─────────┘  └────────┬────────┘  └────────┬─────────┘
           │                     │                    │
           └─────────────────────┼────────────────────┘
                                 ▼
                       ┌──────────────────┐
                       │   RoutingAgent   │
                       │ - Safe Dijkstra  │
                       │ - Mid-run reroute│
                       └────────┬─────────┘
                                ▼
             [Live SVG Command Map + Agent Swarm Feed]
```

### Project Structure

```text
aegis-swarm/
├── app/
│   ├── __init__.py
│   ├── models.py        # Strict Pydantic v2 schemas & trust-boundary validators
│   ├── seed.py          # Regional disaster graph (10 nodes, 15 roads, 3 suppliers, 4 vehicles)
│   ├── routing.py       # Deterministic Dijkstra safe-route & passability engine
│   ├── agents.py        # 5-agent SwarmCoordinator + NL distress parser
│   ├── survival_bot.py  # Context-aware Survival Guide bot (Groq LLM + offline fallback)
│   ├── main.py          # FastAPI server, asyncio monitor loop, strict CSP headers, REST API
│   └── static/
│       ├── index.html   # Light-Theme App-Shell tactical UI
│       ├── styles.css   # High-contrast light theme & responsive layout
│       └── app.js       # XSS-safe SVG map renderer, tabs & Survival Guide chat
├── tests/
│   └── test_swarm.py    # 13 unit, integration, security, and regression tests
├── .env.example         # Optional GROQ_API_KEY template (secrets stay out of git)
├── requirements.txt
└── README.md
```

### Key API Endpoints
* `GET /` — Light-Theme Tactical Command App
* `GET /api/state` — Full synchronized world state, fleet positions, orders, and inter-agent messages
* `POST /api/orders` — Dispatch a structured relief order
* `POST /api/report` — Submit a free-text field distress report for NLU parsing and autonomous dispatch
* `POST /api/survival-guide` — Query the live-telemetry Survival Guide Help Desk bot
* `POST /api/hazards` — Inject a road block, road clearance, or storm surge (triggers immediate rerouting)
* `POST /api/step` / `POST /api/monitor/toggle` — Step simulation manually or toggle background monitoring
* `GET /api/route-preview` — Preview safest route & ETA by vehicle capability

### Quick Start & Verification

```bash
pip install -r requirements.txt
# Optional: copy .env.example to .env and add GROQ_API_KEY for LLM-powered Survival Guide replies
uvicorn app.main:app --reload --port 8080
```

Open `http://127.0.0.1:8080` in your browser.

Run the automated test suite:

```bash
python -m unittest discover -s tests -v
```

---

## 4. Assumptions Made

1. **Simulated Geospatial & Telemetry Layer**: The platform models a representative regional river-basin disaster network (10 nodes, 15 road corridors, Euclidean `(x, y)` coordinates mapped to corridor `distance_km`) with discrete `4-minute` simulation ticks instead of live external GPS/NOAA APIs, enabling reproducible offline evaluation and rapid chaos testing.
2. **In-Memory Concurrency Model**: Operational state is held in memory and synchronized via `asyncio.Lock` inside FastAPI's lifespan loop for sub-millisecond coordination; production multi-instance deployment would swap in PostgreSQL/Redis backing without changing agent interfaces.
3. **Deterministic Field Report NLU**: `process_natural_report()` uses deterministic keyword/landmark matching (tagged with a `shortcut:` ceiling) so field dispatch parsing works reliably with zero external API keys; an external LLM structured-output adapter can be plugged in for multilingual or ambiguous free text.
4. **Vehicle Capability & Fuel Rules**: Fleet vehicles are categorized into `standard`, `offroad_4x4`, and `amphibious`, consume `0.8%` fuel per active tick, and replenish `5.0%` fuel per tick while `IDLE` at depots/hubs.
5. **Self-Contained Frontend**: The dashboard uses a single dependency-free HTML/SVG/JS file served directly by FastAPI, requiring no Node build toolchain and using explicit DOM escaping (`escapeHtml`) across all rendered fields.
