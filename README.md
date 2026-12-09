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
             [Live SVG Command Map + Agent Swarm Feed]
```

### Project Structure

```text
aegis-swarm/
├── app/
│   ├── __init__.py
│   ├── models.py        # Strict Pydantic v2 schemas & trust-boundary validators
│   ├── seed.py          # Vijayawada & Krishna River GPS graph + 3 disaster scenarios
│   ├── routing.py       # Deterministic Dijkstra safe-route, ETA & route explainability
│   ├── agents.py        # Clean re-export of modular 5-agent swarm
│   ├── swarm/           # Dedicated Weather, Supplier, Routing, Fleet & Coordinator agents
│   ├── storage.py       # Zero-config SQLite snapshot persistence
│   ├── survival_bot.py  # Context-aware Survival Guide bot (Groq LLM + offline fallback)
│   ├── main.py          # FastAPI server, SSE /api/stream, rate limiter, strict CSP, REST API
│   └── static/
│       ├── vendor/      # Locally bundled Leaflet 1.9.4 JS & CSS (zero external script CDNs)
│       ├── index.html   # Light-Theme App-Shell tactical UI
│       ├── styles.css   # High-contrast light theme & responsive layout
│       └── app.js       # Interactive Leaflet Vijayawada map, popups, SSE & Help Bot
├── tests/
│   ├── test_swarm.py    # 20 Python unit, API, security, SSE, SQLite WAL, Gemini/Groq & rate-limit tests
│   └── test_ui.mjs      # Node.js native test suite executing app.js DOM rendering & XSS escaping
├── .env.example         # Optional GROQ_API_KEY template (secrets stay out of git)
├── requirements.txt
└── README.md
```

### Key API Endpoints
* `GET /` — Light-Theme Vijayawada Leaflet Command App
* `GET /api/stream` — Real-time Server-Sent Events (SSE) world-state stream
* `GET /api/state` — Full synchronized world state, fleet GPS positions, orders, and agent logs
* `POST /api/scenario` — Switch between `flood`, `cyclone`, and `earthquake` disaster scenarios
* `POST /api/orders` — Dispatch a structured relief order with AI route explanation
* `POST /api/report` — Submit a free-text field distress report (deterministic + Gemini/Groq fallback)
* `POST /api/sitrep` — Generate a live tactical AI situation briefing
* `POST /api/survival-guide` — Query the live-telemetry Survival Guide Help Desk bot
* `POST /api/hazards` — Inject a road block, road clearance, or storm surge (triggers immediate rerouting)
* `POST /api/step` / `POST /api/monitor/toggle` — Step simulation manually or toggle background monitoring
* `GET /api/route-preview` — Preview safest route & ETA by vehicle capability

### Quick Start & Verification

```bash
pip install -r requirements.txt
# Optional: copy .env.example to .env and add GROQ_API_KEY / GEMINI_API_KEY for LLM replies
uvicorn app.main:app --reload --port 8080
```

Open `http://127.0.0.1:8080` in your browser.

Run both automated test suites:

```bash
python -m unittest discover -s tests -v
node --test tests/test_ui.mjs
```

---

## 4. Assumptions Made

1. **Real Regional Coordinates with Simulated Live Telemetry**: Geospatial nodes (`lat`, `lng`) and Haversine road distances (`distance_km`) represent the real Vijayawada & Krishna River basin corridor (`Prakasam Barrage`, `Benz Circle`, `Krishnalanka`, `Tadepalli`, `Gunadala`, `Ibrahimpatnam`, `Mangalagiri`), while vehicle movement and storm intensity evolve across discrete `4-minute` telemetry ticks for reproducible offline testing.
2. **Single-Process Concurrency with Local SQLite Persistence**: Operational state is synchronized via `asyncio.Lock` and persisted locally via stdlib `sqlite3` (`aegis_swarm.db`, gitignored) so missions survive restarts with zero external database setup.
3. **Deterministic Field Report NLU**: `process_natural_report()` uses deterministic keyword/landmark matching (tagged with a `shortcut:` ceiling) so field dispatch parsing works reliably with zero external API keys; an optional LLM structured-output adapter can extend it for multilingual text.
4. **Vehicle Capability & Fuel Rules**: Fleet vehicles are categorized into `standard`, `offroad_4x4`, and `amphibious`, consume `0.8%` fuel per active tick, and replenish `5.0%` fuel per tick while `IDLE` at depots/hubs.
5. **Strict-CSP Self-Hosted Frontend**: Leaflet (`1.9.4`) JS and CSS are bundled locally under `app/static/vendor/` so no third-party scripts or `'unsafe-inline'` directives are required; only Carto/OSM map tiles load via `img-src`.
