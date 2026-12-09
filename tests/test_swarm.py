from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

from app.agents import SwarmCoordinator
from app.main import app, runtime
from app.models import (
    HazardInjection,
    OrderPriority,
    OrderStatus,
    ReliefOrderCreate,
    RoadStatus,
    ScenarioType,
    SupplyType,
    VehicleCapability,
)
from app.routing import find_safe_route
from app.storage import StateStore


class TestSafeRouting(unittest.TestCase):
    def test_standard_truck_avoids_flooded_all_weather_bridge(self) -> None:
        swarm = SwarmCoordinator()
        # E-RIV-CROSS (JCT-RIVER <-> JCT-CROSS) starts DEGRADED with requires_all_weather=True
        std_route = find_safe_route(swarm.world, "JCT-RIVER", "JCT-CROSS", VehicleCapability.STANDARD)
        amp_route = find_safe_route(swarm.world, "JCT-RIVER", "JCT-CROSS", VehicleCapability.AMPHIBIOUS)

        self.assertIsNotNone(std_route)
        self.assertIsNotNone(amp_route)
        assert std_route is not None and amp_route is not None

        # Standard truck must detour around JCT-HIGHPASS instead of crossing E-RIV-CROSS directly
        self.assertGreater(len(std_route.path), 2)
        self.assertEqual(amp_route.path, ["JCT-RIVER", "JCT-CROSS"])

    def test_unreachable_when_all_incident_edges_blocked(self) -> None:
        swarm = SwarmCoordinator()
        for eid in ("E-RIDGE-BASIN", "E-CROSS-BASIN"):
            swarm.world.edges[eid].status = RoadStatus.BLOCKED
        route = find_safe_route(swarm.world, "HUB-CENTRAL", "SHL-BASIN", VehicleCapability.AMPHIBIOUS)
        self.assertIsNone(route)


class TestSwarmCollaboration(unittest.TestCase):
    def test_multi_leg_split_order_and_full_delivery(self) -> None:
        swarm = SwarmCoordinator()
        # Request 230 units of water (> max single vehicle capacity of 220) -> must split across >= 2 legs
        order = swarm.submit_order(
            ReliefOrderCreate(
                target_node="SHL-DELTA",
                supply_type=SupplyType.WATER,
                quantity=230,
                priority=OrderPriority.CRITICAL,
            )
        )
        self.assertGreaterEqual(len(order.legs), 2)
        self.assertEqual(sum(leg.quantity for leg in order.legs), 230)
        self.assertEqual(order.status, OrderStatus.IN_TRANSIT)

        # Advance ticks with stable weather until delivered
        for _ in range(40):
            swarm.step(drift_weather=False)
            if order.status == OrderStatus.DELIVERED:
                break

        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertEqual(order.fulfilled_qty, 230)

    def test_mid_transit_dynamic_reroute_on_road_collapse(self) -> None:
        swarm = SwarmCoordinator()
        order = swarm.submit_order(
            ReliefOrderCreate(
                target_node="SHL-BASIN",
                supply_type=SupplyType.MEDICAL,
                quantity=80,
                priority=OrderPriority.CRITICAL,
            )
        )
        self.assertEqual(order.status, OrderStatus.IN_TRANSIT)
        veh_id = order.legs[0].vehicle_id
        veh = swarm.world.vehicles[veh_id]
        initial_route = list(veh.route)
        self.assertGreaterEqual(len(initial_route), 2)

        # Block the first edge on the active vehicle's planned route and assert immediate rerouting
        blocked_pair = {initial_route[0], initial_route[1]}
        target_edge = next(
            e for e in swarm.world.edges.values()
            if {e.from_node, e.to_node} == blocked_pair
        )
        res = swarm.inject_hazard(
            HazardInjection(edge_id=target_edge.id, force_block=True, reason="Bridge washout on active corridor")
        )
        self.assertIn(veh_id, res["rerouted_vehicles"])
        self.assertGreaterEqual(swarm.world.metrics.reroutes_performed, 1)
        self.assertNotEqual(veh.route, initial_route)

        # Vehicle must still reach the shelter along the safe detour
        for _ in range(40):
            swarm.step(drift_weather=False)
            if order.status == OrderStatus.DELIVERED:
                break
        self.assertEqual(order.status, OrderStatus.DELIVERED)

        # Also test storm flood surge closing Riverbend Bridge
        swarm.inject_hazard(HazardInjection(zone_id="WZ-RIVER", rainfall_mmh=120.0, flood_depth_m=1.6))
        self.assertEqual(swarm.world.edges["E-RIV-CROSS"].status, RoadStatus.BLOCKED)

    def test_natural_language_distress_report(self) -> None:
        swarm = SwarmCoordinator()
        actions = swarm.process_natural_report(
            "Riverbend bridge flooded! Urgent 90 medical kits needed at Delta Relief Camp"
        )
        self.assertEqual(len(actions["hazards"]), 1)
        self.assertEqual(len(actions["orders"]), 1)
        self.assertEqual(swarm.world.edges["E-RIV-CROSS"].status, RoadStatus.BLOCKED)
        created_order = swarm.world.orders[actions["orders"][0]]
        self.assertEqual(created_order.target_node, "SHL-DELTA")
        self.assertEqual(created_order.supply_type, SupplyType.MEDICAL)
        self.assertEqual(created_order.quantity, 90)
        self.assertEqual(created_order.priority, OrderPriority.CRITICAL)

    def test_nl_shelter_collision_pinecrest(self) -> None:
        swarm = SwarmCoordinator()
        actions = swarm.process_natural_report("Urgent 50 shelter tarps needed at Pinecrest Triage")
        self.assertEqual(len(actions["orders"]), 1)
        order = swarm.world.orders[actions["orders"][0]]
        self.assertEqual(order.target_node, "SHL-RIDGE")
        self.assertEqual(order.supply_type, SupplyType.SHELTER)
        self.assertEqual(order.quantity, 50)

    def test_stranded_recovery_and_no_phantom_route(self) -> None:
        swarm = SwarmCoordinator()
        order = swarm.submit_order(
            ReliefOrderCreate(
                target_node="SHL-BASIN",
                supply_type=SupplyType.MEDICAL,
                quantity=60,
                priority=OrderPriority.CRITICAL,
            )
        )
        veh_id = order.legs[0].vehicle_id
        veh = swarm.world.vehicles[veh_id]

        # Cut off all access to SHL-BASIN -> vehicle must become STRANDED with empty route & valid pending_goal
        swarm.inject_hazard(HazardInjection(edge_id="E-RIDGE-BASIN", force_block=True, reason="Rockslide"))
        swarm.inject_hazard(HazardInjection(edge_id="E-CROSS-BASIN", force_block=True, reason="Flooded"))
        self.assertEqual(veh.status.value, "stranded")
        self.assertEqual(veh.route, [])
        self.assertEqual(veh.pending_goal, "SHL-BASIN")
        self.assertEqual(order.status, OrderStatus.BLOCKED)

        # Reopen E-RIDGE-BASIN -> vehicle recovers automatically and finishes delivery
        swarm.inject_hazard(HazardInjection(edge_id="E-RIDGE-BASIN", force_block=False, reason="Cleared"))
        for _ in range(30):
            swarm.step(drift_weather=False)
            if order.status == OrderStatus.DELIVERED:
                break
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertIsNone(veh.pending_goal)

    def test_proactive_shelter_flood_warning(self) -> None:
        swarm = SwarmCoordinator()
        swarm.inject_hazard(HazardInjection(zone_id="WZ-DELTA", rainfall_mmh=110.0, flood_depth_m=1.3))
        intents = [m.intent for m in swarm.world.messages]
        self.assertIn("SHELTER_FLOOD_WARNING", intents)

    def test_inventory_conservation_across_orders(self) -> None:
        swarm = SwarmCoordinator()
        initial_water = sum(s.inventory.get(SupplyType.WATER, 0) for s in swarm.world.suppliers.values())
        o1 = swarm.submit_order(ReliefOrderCreate(target_node="SHL-DELTA", supply_type=SupplyType.WATER, quantity=200))
        o2 = swarm.submit_order(ReliefOrderCreate(target_node="SHL-BASIN", supply_type=SupplyType.WATER, quantity=180))
        for s in swarm.world.suppliers.values():
            self.assertGreaterEqual(s.available(SupplyType.WATER), 0)
            self.assertGreaterEqual(s.reserved.get(SupplyType.WATER, 0), 0)
        for _ in range(45):
            swarm.step(drift_weather=False)
        remaining_water = sum(s.inventory.get(SupplyType.WATER, 0) for s in swarm.world.suppliers.values())
        self.assertEqual(initial_water - remaining_water, o1.fulfilled_qty + o2.fulfilled_qty)


class TestApiEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        runtime.auto_monitor = False
        runtime.coordinator.reset()
        runtime.store.clear()
        self.client = TestClient(app)

    def tearDown(self) -> None:
        runtime.rate_limiter.max_requests = 120
        runtime.rate_limiter.reset()
        runtime.coordinator.load_scenario(ScenarioType.FLOOD)
        runtime.store.clear()

    def test_end_to_end_api_flow(self) -> None:
        assert self.client.get("/").status_code == 200
        health = self.client.get("/api/health").json()
        self.assertEqual(health["status"], "ok")

        # Preview safe route
        preview = self.client.get(
            "/api/route-preview",
            params={"from_node": "HUB-CENTRAL", "to_node": "SHL-BASIN", "capability": "standard"},
        )
        self.assertEqual(preview.status_code, 200)
        self.assertGreater(preview.json()["eta_minutes"], 0)

        # Create order via API
        order_res = self.client.post(
            "/api/orders",
            json={"target_node": "SHL-RIDGE", "supply_type": "food", "quantity": 60, "priority": "high"},
        )
        self.assertEqual(order_res.status_code, 200)
        self.assertEqual(order_res.json()["order"]["status"], "in_transit")

        # Inject hazard + step
        haz_res = self.client.post(
            "/api/hazards",
            json={"edge_id": "E-RIV-CROSS", "force_block": True, "reason": "Test block"},
        )
        self.assertEqual(haz_res.status_code, 200)

        step_res = self.client.post("/api/step?drift_weather=false")
        self.assertEqual(step_res.status_code, 200)
        self.assertEqual(step_res.json()["step"]["tick"], 1)

        # Validation error check on invalid node
        bad = self.client.post(
            "/api/orders",
            json={"target_node": "NO-SUCH-NODE", "supply_type": "water", "quantity": 10},
        )
        self.assertEqual(bad.status_code, 404)

    def test_security_headers_xss_escaping_and_accessibility_markup(self) -> None:
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertEqual(home.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(home.headers.get("x-frame-options"), "DENY")
        csp = home.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertIn('aria-live="polite"', home.text)
        self.assertIn('role="region"', home.text)
        self.assertIn('role="tablist"', home.text)

        css_res = self.client.get("/static/styles.css")
        js_res = self.client.get("/static/app.js")
        leaf_js = self.client.get("/static/vendor/leaflet.js")
        leaf_css = self.client.get("/static/vendor/leaflet.css")
        self.assertEqual(css_res.status_code, 200)
        self.assertEqual(js_res.status_code, 200)
        self.assertEqual(leaf_js.status_code, 200)
        self.assertEqual(leaf_css.status_code, 200)
        self.assertIn("escapeHtml", js_res.text)

        # Scenario switching + route explainability check
        scen = self.client.post("/api/scenario", json={"scenario": "earthquake"})
        self.assertEqual(scen.status_code, 200)
        self.assertEqual(scen.json()["state"]["scenario"], "earthquake")
        self.assertEqual(scen.json()["state"]["edges"]["E-RIV-CROSS"]["status"], "blocked")

        ord_res = self.client.post(
            "/api/orders",
            json={"target_node": "SHL-BASIN", "supply_type": "medical", "quantity": 60, "priority": "critical"},
        )
        self.assertEqual(ord_res.status_code, 200)
        self.assertTrue(len(ord_res.json()["order"]["explanation"]) > 10)

        # Oversized reason rejected at trust boundary
        too_long = self.client.post(
            "/api/hazards",
            json={"edge_id": "E-RIV-CROSS", "force_block": True, "reason": "x" * 300},
        )
        self.assertEqual(too_long.status_code, 422)

        # XSS payload in NL report is stored safely as plain text for UI escaping
        xss_res = self.client.post(
            "/api/report",
            json={"text": "<img src=x onerror=alert(1)> urgent water needed at Delta"},
        )
        self.assertEqual(xss_res.status_code, 200)

    def test_water_rising_hazard_does_not_create_false_water_order(self) -> None:
        swarm = SwarmCoordinator()
        actions = swarm.process_natural_report("Urgent flood water rising fast near Riverbend bridge!")
        self.assertEqual(len(actions["hazards"]), 1)
        self.assertEqual(len(actions["orders"]), 0)

        power_out = swarm.process_natural_report("Power line down near Prakasam, urgent repair")
        self.assertEqual(len(power_out["orders"]), 0)

    def test_survival_guide_offline_fallback_and_validation(self) -> None:
        self.client.post("/api/hazards", json={"edge_id": "E-RIV-CROSS", "force_block": True})
        with patch("app.survival_bot._get_gemini_api_key", return_value=""), \
             patch("app.survival_bot._get_groq_api_key", return_value=""):
            res = self.client.post(
                "/api/survival-guide",
                json={"question": "How do we purify flood water and reach shelter safely?"},
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["mode"], "offline-fallback")
        self.assertIn("E-RIV-CROSS", data["blocked_roads"])
        self.assertTrue(len(data["safe_shelters"]) >= 1)
        self.assertIn("Boil water", data["answer"])

        bad = self.client.post("/api/survival-guide", json={"question": "a"})
        self.assertEqual(bad.status_code, 422)

    def test_survival_guide_groq_llm_path_strips_markdown(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "choices": [{"message": {"content": "**Safest shelter:** Enikepadu High-Ground Triage."}}]
        }
        fake_client = AsyncMock()
        fake_client.__aenter__.return_value.post = AsyncMock(return_value=fake_resp)

        with patch("app.survival_bot._get_gemini_api_key", return_value=""), \
             patch("app.survival_bot._get_groq_api_key", return_value="test_key"), \
             patch("app.survival_bot.httpx.AsyncClient", return_value=fake_client):
            res = self.client.post("/api/survival-guide", json={"question": "Where is safe?"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["mode"], "groq-llm")
        self.assertNotIn("**", data["answer"])
        self.assertIn("Enikepadu High-Ground Triage", data["answer"])

    def test_survival_guide_gemini_primary_path(self) -> None:
        fake_interaction = MagicMock()
        fake_interaction.output_text = "**Move to** Enikepadu High-Ground Triage."
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = fake_interaction
        fake_genai = types.SimpleNamespace(Client=MagicMock(return_value=fake_client))
        fake_google = types.SimpleNamespace(genai=fake_genai)

        with patch("app.survival_bot._get_gemini_api_key", return_value="gem-test-key"), \
             patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai}):
            res = self.client.post("/api/survival-guide", json={"question": "Where is safe?"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["mode"], "gemini-3.8-flash")
        self.assertNotIn("**", data["answer"])
        self.assertIn("Enikepadu High-Ground Triage", data["answer"])

    def test_sse_stream_returns_valid_event(self) -> None:
        res = self.client.get("/api/stream?once=true")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/event-stream", res.headers.get("content-type", ""))
        line = next(ln for ln in res.text.splitlines() if ln.startswith("data: "))
        payload = json.loads(line[6:])
        self.assertEqual(payload["scenario"], "flood")
        self.assertIn("vehicles", payload)

    def test_sqlite_persistence_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = StateStore(Path(tmpdir) / "test.db")
            swarm = SwarmCoordinator()
            swarm.load_scenario(ScenarioType.CYCLONE)
            swarm.submit_order(ReliefOrderCreate(target_node="SHL-RIDGE", supply_type=SupplyType.POWER, quantity=20))
            store.save(swarm.world)
            loaded = store.load()
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.scenario, ScenarioType.CYCLONE)
            self.assertEqual(len(loaded.orders), 1)

    def test_rate_limiter_and_optional_admin_token_guard(self) -> None:
        runtime.rate_limiter.max_requests = 2
        runtime.rate_limiter.reset()
        r1 = self.client.post("/api/scenario", json={"scenario": "flood"})
        r2 = self.client.post("/api/scenario", json={"scenario": "cyclone"})
        r3 = self.client.post("/api/scenario", json={"scenario": "earthquake"})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r3.status_code, 429)
        self.assertIn("retry-after", r3.headers)

        runtime.rate_limiter.max_requests = 120
        runtime.rate_limiter.reset()
        with patch.dict(os.environ, {"AEGIS_ADMIN_TOKEN": "secret-ops-key"}):
            denied = self.client.post("/api/reset")
            allowed = self.client.post("/api/reset", headers={"X-Admin-Token": "secret-ops-key"})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(allowed.status_code, 200)

    def test_report_async_groq_json_extraction_branch(self) -> None:
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "choices": [{
                "message": {
                    "content": '{"blocked_edge_id": "E-HIGH-CROSS", "target_shelter_id": "SHL-RIDGE", "supply_type": "power", "quantity": 25, "priority": "critical"}'
                }
            }]
        }
        fake_client = AsyncMock()
        fake_client.__aenter__.return_value.post = AsyncMock(return_value=fake_resp)

        with patch("app.survival_bot._get_gemini_api_key", return_value=""), \
             patch("app.survival_bot._get_groq_api_key", return_value="test_key"), \
             patch("app.survival_bot.httpx.AsyncClient", return_value=fake_client):
            res = self.client.post(
                "/api/report",
                json={"text": "Severe gale damaged overpass link; dispatch backup electricity"},
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["actions"]["hazards"][0]["edge_id"], "E-HIGH-CROSS")
        self.assertEqual(len(data["actions"]["orders"]), 1)
        order_id = data["actions"]["orders"][0]
        self.assertEqual(data["state"]["orders"][order_id]["supply_type"], "power")
        self.assertEqual(data["state"]["orders"][order_id]["quantity"], 25)

    def test_sitrep_and_operator_key_on_hazards(self) -> None:
        with patch("app.survival_bot._get_gemini_api_key", return_value=""), \
             patch("app.survival_bot._get_groq_api_key", return_value=""):
            sitrep = self.client.post("/api/sitrep")
        self.assertEqual(sitrep.status_code, 200)
        self.assertEqual(sitrep.json()["mode"], "offline-deterministic")
        self.assertIn("active", sitrep.json()["briefing"])

        with patch.dict(os.environ, {"AEGIS_API_KEY": "op-secret-99"}):
            blocked_res = self.client.post("/api/hazards", json={"edge_id": "E-RIV-CROSS", "force_block": True})
            ok_res = self.client.post(
                "/api/hazards",
                headers={"X-Operator-Key": "op-secret-99"},
                json={"edge_id": "E-RIV-CROSS", "force_block": True},
            )
            self.assertEqual(blocked_res.status_code, 403)
            self.assertEqual(ok_res.status_code, 200)

    def test_google_genai_structured_nlu_hook(self) -> None:
        fake_interaction = MagicMock()
        fake_interaction.output_text = (
            '{"blocked_edge_id": "E-HIGH-CROSS", "target_shelter_id": "SHL-BASIN", '
            '"supply_type": "medical", "quantity": 40, "priority": "critical"}'
        )
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = fake_interaction
        fake_genai = types.SimpleNamespace(Client=MagicMock(return_value=fake_client))
        fake_google = types.SimpleNamespace(genai=fake_genai)

        with patch("app.survival_bot._get_gemini_api_key", return_value="gem-test-key"), \
             patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai}):
            res = self.client.post(
                "/api/report",
                json={"text": "Span damaged along highway corridor; clinic requesting trauma bandages"},
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["actions"]["hazards"][0]["edge_id"], "E-HIGH-CROSS")
        order_id = data["actions"]["orders"][0]
        self.assertEqual(data["state"]["orders"][order_id]["target_node"], "SHL-BASIN")
        self.assertEqual(data["state"]["orders"][order_id]["quantity"], 40)

    def test_unknown_landmark_requests_clarification_instead_of_silent_delta(self) -> None:
        swarm = SwarmCoordinator()
        actions = swarm.process_natural_report("Urgent insulin needed at Vijayawada railway station")
        self.assertEqual(actions["orders"], [])
        self.assertTrue(actions["needs_clarification"])
        self.assertTrue(any(m.intent == "CLARIFICATION_NEEDED" for m in swarm.world.messages))

    def test_dry_route_prefers_standard_truck_over_amphibious_reserve(self) -> None:
        swarm = SwarmCoordinator()
        # Co-locate BRAVO-TRUCK (STANDARD) and HYDRA-AMPHIB (AMPHIBIOUS) at SUP-WEST on a dry route to SHL-RIDGE
        swarm.world.vehicles["VEH-3"].current_node = "SUP-WEST"
        swarm.world.vehicles["VEH-1"].status = swarm.world.vehicles["VEH-4"].status = (
            swarm.world.vehicles["VEH-1"].status.__class__.EN_ROUTE_TO_TARGET
        )
        order = swarm.submit_order(
            ReliefOrderCreate(target_node="SHL-RIDGE", supply_type=SupplyType.WATER, quantity=60)
        )
        self.assertEqual(len(order.legs), 1)
        self.assertEqual(order.legs[0].vehicle_id, "VEH-2")

    def test_sqlite_normalized_orders_table_and_trust_proxy_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = StateStore(Path(tmpdir) / "aegis_test.db")
            swarm = SwarmCoordinator()
            swarm.submit_order(
                ReliefOrderCreate(target_node="SHL-BASIN", supply_type=SupplyType.MEDICAL, quantity=40)
            )
            store.save(swarm.world)
            self.assertEqual(store.count_orders(), 1)
            store.clear()
            self.assertEqual(store.count_orders(), 0)

        with patch.dict(os.environ, {"AEGIS_TRUST_PROXY": "1"}), \
             patch("app.survival_bot._get_gemini_api_key", return_value=""), \
             patch("app.survival_bot._get_groq_api_key", return_value=""):
            runtime.rate_limiter._hits.clear()
            res = self.client.post(
                "/api/sitrep",
                headers={"X-Forwarded-For": "203.0.113.42"},
            )
            self.assertEqual(res.status_code, 200)

    def test_live_weather_sync_and_healthz(self) -> None:
        health = self.client.get("/healthz")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["version"], "2.3.0")
        self.assertIn("orders_persisted", health.json())

        fake_resp = MagicMock()
        fake_resp.raise_for_status.return_value = None
        fake_resp.json.return_value = {"current": {"rain": 72.5, "wind_speed_10m": 54.0}}
        fake_client = AsyncMock()
        fake_client.__aenter__.return_value.get = AsyncMock(return_value=fake_resp)

        with patch("app.swarm.weather_agent.httpx.AsyncClient", return_value=fake_client):
            sync_res = self.client.post("/api/weather/sync")
        self.assertEqual(sync_res.status_code, 200)
        data = sync_res.json()
        self.assertEqual(data["weather"]["source"], "open-meteo-live")
        self.assertEqual(data["weather"]["rainfall_mmh"], 72.5)
        self.assertGreaterEqual(data["state"]["weather_zones"]["WZ-RIVER"]["flood_depth_m"], 1.2)

    def test_tanglish_nlu_dispatch_and_export_report(self) -> None:
        swarm = SwarmCoordinator()
        false_water = swarm.process_natural_report("Prakasam daggara varada neeru perugutondi")
        self.assertEqual(len(false_water["hazards"]), 1)
        self.assertEqual(false_water["orders"], [])

        tanglish_ok = swarm.process_natural_report("Krishnalanka ki 50 neeru packets pampandi")
        self.assertEqual(len(tanglish_ok["orders"]), 1)
        order = swarm.world.orders[tanglish_ok["orders"][0]]
        self.assertEqual(order.target_node, "SHL-BASIN")
        self.assertEqual(order.supply_type, SupplyType.WATER)
        self.assertEqual(order.quantity, 50)

        exp = self.client.get("/api/export")
        self.assertEqual(exp.status_code, 200)
        self.assertIn("aegis-incident-report.json", exp.headers.get("content-disposition", ""))
        self.assertIn("agent_audit_log", exp.json())

    def test_vercel_serverless_mode_and_entrypoint(self) -> None:
        from api.index import app as vercel_app
        from app.storage import default_db_path

        self.assertIs(vercel_app, app)
        with patch.dict(os.environ, {"VERCEL": "1"}):
            self.assertEqual(default_db_path().parent, Path(tempfile.gettempdir()))
            state_res = self.client.get("/api/state")
            self.assertEqual(state_res.status_code, 200)
            self.assertTrue(state_res.json()["serverless"])
            stream_res = self.client.get("/api/stream")
            self.assertEqual(stream_res.status_code, 200)
            self.assertIn("data: ", stream_res.text)


if __name__ == "__main__":
    unittest.main()
