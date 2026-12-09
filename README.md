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
   - **`WeatherMonitorAgent`**: Continuously tracks storm cells (`rainfall_mmh`, `flood_depth_m`) across real Vijayawada & Krishna River GPS coordinates (`haversine_km`), transitions roads between `CLEAR`, `DEGRADED`, and `BLOCKED`, enforces all-weather capability gates, and emits proactive `SHELTER_FLOOD_WARNING` alerts for flood-prone shelters.
   - **`SupplierAgent`**: Evaluates regional depot inventories (`Gunadala Medical Depot`, `Ibrahimpatnam Logistics`, `Mangalagiri Warehouse`), atomically reserves stock (`available = inventory - reserved`) to prevent double-allocation, and splits large orders into multi-leg shipments when single-vehicle capacity or single-depot stock is insufficient.
   - **`RoutingAgent`**: Computes optimal travel-time paths via deterministic **Dijkstra shortest safe-path** (`app/routing.py`), generates human-readable **AI Route Explanations** ("why this detour was chosen"), strictly excludes `BLOCKED` corridors, blocks `standard` trucks from `requires_all_weather` flooded roads, and dynamically reroutes active convoys mid-transit when roads fail ahead.
   - **`FleetMonitorAgent`**: Interpolates live vehicle GPS coordinates along multi-waypoint road polylines, tracks remaining ETA & fuel, and recovers `STRANDED` units once blocked corridors reopen.
   - **`CoordinatorAgent`**: Prioritizes queued orders (`CRITICAL` > `HIGH` > `MEDIUM`), supports 3 disaster scenarios (`flood`, `cyclone`, `earthquake`), parses natural-language field distress reports, and logs every inter-agent handoff on a bounded `AgentMessage` bus.

2. **Design Philosophy**:
   - **Deterministic Reliability + Real-Time Sync**: Arithmetic, stock conservation, and pathfinding run deterministically in Python (`heapq` + Pydantic v2), persisted locally with zero-config `sqlite3` (`app/storage.py`) and pushed live over Server-Sent Events (`/api/stream`).
   - **Telemetry-Grounded Survival Guide & AI Sitrep** (`app/survival_bot.py`): Answers civilian and responder evacuation/first-aid/water-safety questions and generates live tactical situation briefings (`POST /api/sitrep`) grounded in live blocked roads and high-ground shelters. Uses **Gemini (`gemini-3.8-flash` via `google.genai`)** or **Groq (`GROQ_API_KEY` via `.env`, never hardcoded)** when configured, and falls back seamlessly to a deterministic offline engine when no key is set.
   - **Security & Accessibility by Design**: Locally vendored `leaflet.js`/`leaflet.css` with strict CSP (`script-src 'self'; style-src 'self'`, zero `'unsafe-inline'`), sliding-window rate limiting (`429`), optional `AEGIS_API_KEY` operator auth, DOM HTML escaping (`escapeHtml`), high-contrast light cartographic UI, collapsible Accessible Corridor & Shelter Status Table, ARIA tabs/live regions, and interactive map popups.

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
             [Live Vijayawada Leaflet Map + Accessible Status Table + Swarm Feed]
```

### Project Structure

```text
aegis-swarm/
├── .github/workflows/
│   └── ci.yml           # Automated Python unittest + Node.js UI test workflow
├── app/
│   ├── __init__.py
│   ├── models.py        # Strict Pydantic v2 schemas & trust-boundary validators
│   ├── seed.py          # Vijayawada & Krishna River GPS graph + 3 disaster scenarios
│   ├── routing.py       # Deterministic Dijkstra safe-route, ETA & route explainability
│   ├── agents.py        # Clean re-export of modular 5-agent swarm
│   ├── swarm/           # Dedicated Weather (+ Open-Meteo sync), Supplier, Routing, Fleet & Coordinator agents
│   ├── storage.py       # Zero-config SQLite WAL persistence (snapshots, orders, agent_messages)
│   ├── survival_bot.py  # Gemini 3.8 Flash + Groq LLM + offline fallback for Survival Guide, NLU & Sitrep
│   ├── main.py          # FastAPI server, SSE /api/stream, /healthz, rate limiter, strict CSP, REST API
│   └── static/
│       ├── vendor/      # Locally bundled Leaflet 1.9.4 JS & CSS (zero external script CDNs)
│       ├── index.html   # Multi-view Command Dashboard UI (Map, Orders & Fleet, Depots & Network, Help Desk)
│       ├── styles.css   # High-contrast dashboard theme, focus-visible rings & responsive layout
│       └── app.js       # Interactive Leaflet Vijayawada map, offline Survival Guide backup, SSE & Help Bot
├── tests/
│   ├── test_swarm.py    # 26 Python unit, API, live-weather, Gemini/Groq, Tanglish NLU, export, security & SSE tests
│   └── test_ui.mjs      # Node.js native test suite executing app.js DOM rendering & XSS escaping
├── .env.example         # Optional env vars template (GEMINI_API_KEY, GROQ_API_KEY, AEGIS_API_KEY)
├── requirements.txt
└── README.md
```

### Key API Endpoints
* `GET /` — Light-Theme Vijayawada Leaflet Command App
* `GET /api/health` / `GET /healthz` — Service readiness, tick counter, scenario, and persisted order count
* `GET /api/stream` — Real-time Server-Sent Events (SSE) world-state stream
* `GET /api/state` — Full synchronized world state, fleet GPS positions, orders, and agent logs
* `POST /api/scenario` — Switch between `flood`, `cyclone`, and `earthquake` disaster scenarios
* `POST /api/weather/sync` — Sync live Vijayawada rainfall and wind via Open-Meteo (with deterministic fallback)
* `POST /api/orders` — Dispatch a structured relief order with AI route explanation
* `POST /api/report` — Submit a free-text field distress report (English/Tanglish deterministic + non-blocking Gemini/Groq fallback; requests clarification on unknown landmarks)
* `GET /api/export` — Download structured JSON after-action incident report
* `POST /api/sitrep` — Generate a live tactical AI situation briefing
* `POST /api/survival-guide` — Query the live-telemetry Survival Guide Help Desk bot
* `POST /api/hazards` — Inject a road block, road clearance, or storm surge (triggers immediate rerouting)
* `POST /api/step` / `POST /api/monitor/toggle` — Step simulation manually or toggle background monitoring
* `GET /api/route-preview` — Preview safest route & ETA by vehicle capability

### Quick Start & Cloud Run Deployment

```bash
pip install -r requirements.txt
# Optional: copy .env.example to .env and add GEMINI_API_KEY / GROQ_API_KEY for LLM replies
uvicorn app.main:app --reload --port 8080
```

Deploy directly to **Google Cloud Run** using the included `Dockerfile`:

```bash
gcloud run deploy aegis-swarm --source . --region asia-south1 --allow-unauthenticated --set-env-vars GEMINI_API_KEY=YOUR_KEY
```

### Google Services Integration
* **Google Gemini (`google-genai`, `gemini-3.8-flash`)**: Powers structured JSON distress extraction (`POST /api/report`), live tactical situation reports (`POST /api/sitrep`), and the citizen Survival Guide (`POST /api/survival-guide`) with deterministic offline fallback.
* **Google Cloud Run**: Containerized with `Dockerfile` + `.dockerignore` (`PORT` & `AEGIS_TRUST_PROXY=1` preconfigured) for zero-ops autoscaling HTTPS deployment.
* **Antigravity**: Multi-agent implementation, verification, and browser testing workflow.

Open `http://127.0.0.1:8080` in your browser.

Run both automated test suites:

```bash
python -m unittest discover -s tests -v
node --test tests/test_ui.mjs
```

---

## 4. Assumptions Made

1. **Real Regional Coordinates with Live & Simulated Telemetry**: Geospatial nodes (`lat`, `lng`), curved dual-waypoint corridors, and Haversine distances represent Vijayawada & the Krishna River basin (`Prakasam Barrage`, `Benz Circle`, `Krishnalanka`, `Tadepalli`, `Gunadala`, `Ibrahimpatnam`, `Mangalagiri`), with both deterministic 4-minute ticks and optional live Open-Meteo rainfall/wind ingestion (`/api/weather/sync`).
2. **Single-Process Concurrency with SQLite WAL Persistence**: World state is protected by `asyncio.Lock` (released during external LLM/weather I/O) and stored in stdlib `sqlite3` WAL mode (`snapshots`, normalized `orders`, and `agent_messages` tables inside gitignored `aegis_swarm.db`).
3. **Hybrid Deterministic + AI Field Report NLU**: `process_natural_report()` runs deterministic keyword/landmark matching first (never silently defaulting unknown landmarks—emitting `CLARIFICATION_NEEDED`), with non-blocking `Gemini 3.8 Flash` (`google.genai`) and `Groq` fallback.
4. **Vehicle Capability & Reserve Policy**: Fleet units (`standard`, `offroad_4x4`, `amphibious`) consume `0.8%` fuel per active tick, recharge `5.0%` while `IDLE`, and preserve specialized `amphibious`/`offroad_4x4` units for flooded corridors when `standard` trucks can run dry routes.
5. **Strict-CSP Self-Hosted Frontend**: Leaflet (`1.9.4`) JS and CSS are bundled locally under `app/static/vendor/` so no third-party scripts or `'unsafe-inline'` directives are required; only Esri World Street Map tiles load via `img-src`.
