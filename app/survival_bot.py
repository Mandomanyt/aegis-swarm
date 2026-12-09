from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from app.models import RoadStatus, SurvivalGuideResponse, WorldState

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b")
GEMINI_MODEL = "gemini-3.8-flash"
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _get_env_key(var_name: str) -> str:
    key = os.getenv(var_name, "").strip()
    if key:
        return key
    if ENV_PATH.is_file():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == var_name:
                    return v.strip().strip('"').strip("'")
    return ""


def _get_groq_api_key() -> str:
    return _get_env_key("GROQ_API_KEY")


def _get_gemini_api_key() -> str:
    return _get_env_key("GEMINI_API_KEY")


class DistressExtraction(BaseModel):
    blocked_edge_id: str | None = None
    target_shelter_id: str | None = None
    supply_type: str | None = None
    quantity: int | None = None
    priority: str = "high"


def _build_region_snapshot(world: WorldState) -> tuple[str, list[str], list[str]]:
    blocked = [
        f"{world.nodes[e.from_node].name} to {world.nodes[e.to_node].name} ({e.reason or 'Blocked'})"
        for e in world.edges.values()
        if e.status == RoadStatus.BLOCKED
    ]
    degraded = [
        f"{world.nodes[e.from_node].name} to {world.nodes[e.to_node].name} ({e.reason or 'Degraded'})"
        for e in world.edges.values()
        if e.status == RoadStatus.DEGRADED
    ]
    shelters = [
        f"{n.name} (elevation {n.elevation_m}m{', flood-prone' if n.flood_prone else ', safe high ground'})"
        for n in world.nodes.values()
        if n.kind == "shelter"
    ]
    zones = [
        f"{z.name}: {z.rainfall_mmh}mm/h rain, {z.flood_depth_m}m flood"
        for z in world.weather_zones.values()
    ]
    snapshot = (
        f"Scenario: {world.scenario.value} | Active Orders: {world.metrics.active_orders} | "
        f"Delivered: {world.metrics.delivered_orders} | Reroutes: {world.metrics.reroutes_performed}.\n"
        f"Blocked Roads: {'; '.join(blocked) or 'None'}.\n"
        f"Degraded (4x4/Amphibious) Roads: {'; '.join(degraded) or 'None'}.\n"
        f"Shelters: {'; '.join(shelters)}.\n"
        f"Active Weather Zones: {'; '.join(zones)}."
    )
    safe_shelter_names = [
        n.name for n in world.nodes.values() if n.kind == "shelter" and not n.flood_prone
    ] or [n.name for n in world.nodes.values() if n.kind == "shelter"]
    return snapshot, [e.id for e in world.edges.values() if e.status == RoadStatus.BLOCKED], safe_shelter_names


def _deterministic_survival_reply(question: str, world: WorldState, blocked_ids: list[str], safe_shelters: list[str]) -> str:
    q = question.lower()
    blocked_names = [
        f"{world.nodes[world.edges[eid].from_node].name} <-> {world.nodes[world.edges[eid].to_node].name}"
        for eid in blocked_ids
        if eid in world.edges
    ]
    avoid_line = (
        f"Avoid blocked corridors: {', '.join(blocked_names)}."
        if blocked_names
        else "No roads are fully blocked right now, though river crossings may require 4x4/amphibious clearance."
    )
    high_ground = ", ".join(safe_shelters)

    if any(w in q for w in ("water", "drink", "boil", "purify", "hydration")):
        return (
            f"Boil water for at least 1 full minute (or use unscented chlorine bleach: 2 drops per liter, wait 30 min). "
            f"Never drink floodwater. {avoid_line} Request clean water deliveries to {high_ground}."
        )
    if any(w in q for w in ("medical", "first aid", "injury", "bleed", "triage", "fever")):
        return (
            f"Apply direct firm pressure to bleeding wounds with clean cloth, keep injured people dry and elevated above floodwater, "
            f"and disinfect cuts immediately to prevent waterborne infection. Priority high-ground triage: {high_ground}. {avoid_line}"
        )
    if any(w in q for w in ("power", "electric", "wire", "shock", "generator")):
        return (
            f"Stay away from downed power lines and never enter standing water near electrical panels. "
            f"Run generators strictly outdoors at least 6m from shelter openings to avoid carbon monoxide poisoning. {avoid_line}"
        )
    return (
        f"Move immediately to higher elevation ({high_ground}). {avoid_line} "
        f"Do not walk or drive through moving floodwater (15cm can knock you down; 30cm floats vehicles). Keep kits & documents waterproofed."
    )


async def _call_groq_text(system_prompt: str, user_prompt: str, max_tokens: int = 600) -> str | None:
    api_key = _get_groq_api_key()
    if not api_key:
        return None
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            for model_id in GROQ_MODELS:
                resp = await client.post(
                    GROQ_API_URL,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model_id,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.2,
                        "max_tokens": max_tokens,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    content = data.get("choices", [{}])[0].get("message", {}).get("content", "").replace("**", "").strip()
                    if content:
                        return content
    except (httpx.HTTPError, KeyError, ValueError):
        pass
    return None


async def extract_distress_with_ai(world: WorldState, text: str) -> DistressExtraction | None:
    """Extract structured distress actions via Gemini (google.genai) or Groq fallback when API keys exist."""
    shelters = ", ".join(f"{n.id}={n.name}" for n in world.nodes.values() if n.kind == "shelter")
    edges = ", ".join(
        f"{e.id}={world.nodes[e.from_node].name}<->{world.nodes[e.to_node].name}" for e in world.edges.values()
    )
    prompt = (
        "Extract emergency actions as strict JSON matching the schema. "
        f"Valid supply_type: water, medical, food, shelter, power, or null. "
        f"Shelters: {shelters}. Roads: {edges}. Message: {text}"
    )

    gemini_key = _get_gemini_api_key()
    if gemini_key:
        try:
            from google import genai  # type: ignore

            def _call_gemini_extract() -> str | None:
                client = genai.Client(api_key=gemini_key)
                interaction = client.interactions.create(
                    model=GEMINI_MODEL,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": DistressExtraction.model_json_schema(),
                    },
                )
                return interaction.output_text

            out_text = await asyncio.to_thread(_call_gemini_extract)
            if out_text:
                return DistressExtraction.model_validate_json(out_text)
        except Exception:
            pass

    raw = await _call_groq_text(
        "Return strict JSON only matching {blocked_edge_id, target_shelter_id, supply_type, quantity, priority}.",
        prompt,
        max_tokens=250,
    )
    if raw:
        match = re.search(r"\{[\s\S]*\}", raw)
        if match:
            try:
                return DistressExtraction.model_validate(json.loads(match.group(0)))
            except (ValueError, TypeError):
                pass
    return None


async def _call_gemini_text(prompt: str) -> str | None:
    gemini_key = _get_gemini_api_key()
    if not gemini_key:
        return None
    try:
        from google import genai  # type: ignore

        def _invoke() -> str | None:
            client = genai.Client(api_key=gemini_key)
            interaction = client.interactions.create(model=GEMINI_MODEL, input=prompt)
            return interaction.output_text

        text = await asyncio.to_thread(_invoke)
        return text.replace("**", "").strip() if text else None
    except Exception:
        return None


async def ask_survival_guide(world: WorldState, question: str) -> SurvivalGuideResponse:
    """Answer citizen/responder survival questions grounded in live regional telemetry."""
    snapshot, blocked_ids, safe_shelters = _build_region_snapshot(world)
    system_prompt = (
        "You are AegisSwarm Survival Guide, a calm, empathetic emergency response & civilian safety assistant. "
        "Give practical, actionable survival advice grounded in the LIVE REGION TELEMETRY below. "
        "Use plain human place names (never internal codes like SHL-RIDGE or E-HUB-RIV). "
        "Keep answers under 85 words in clean plain text (no markdown **bold** asterisks), concise bullets or 3 short sentences.\n\n"
        f"LIVE REGION TELEMETRY:\n{snapshot}"
    )
    gemini_reply = await _call_gemini_text(f"{system_prompt}\n\nQuestion: {question}")
    if gemini_reply:
        return SurvivalGuideResponse(
            answer=gemini_reply,
            mode="gemini-3.8-flash",
            blocked_roads=blocked_ids,
            safe_shelters=safe_shelters,
        )

    llm_reply = await _call_groq_text(system_prompt, question, max_tokens=600)
    if llm_reply:
        return SurvivalGuideResponse(
            answer=llm_reply,
            mode="groq-llm",
            blocked_roads=blocked_ids,
            safe_shelters=safe_shelters,
        )

    fallback = _deterministic_survival_reply(question, world, blocked_ids, safe_shelters)
    return SurvivalGuideResponse(
        answer=fallback,
        mode="offline-fallback",
        blocked_roads=blocked_ids,
        safe_shelters=safe_shelters,
    )


async def generate_sitrep(world: WorldState) -> dict[str, Any]:
    """Generate a concise operational situation report (Gemini/Groq when configured, deterministic offline fallback)."""
    snapshot, blocked_ids, safe_shelters = _build_region_snapshot(world)
    gemini_sitrep = await _call_gemini_text(
        f"Write a 2-sentence emergency logistics SITREP in plain text for:\n{snapshot}"
    )
    if gemini_sitrep:
        return {"briefing": gemini_sitrep, "mode": "gemini-3.8-flash", "blocked": len(blocked_ids)}

    groq_sitrep = await _call_groq_text(
        "Write a crisp 2-sentence emergency logistics situation report in plain text using human place names only.",
        snapshot,
        max_tokens=180,
    )
    if groq_sitrep:
        return {"briefing": groq_sitrep, "mode": "groq-llm", "blocked": len(blocked_ids)}

    m = world.metrics
    briefing = (
        f"Scenario {world.scenario.value}: {m.active_orders} active and {m.delivered_orders} delivered orders, "
        f"{m.blocked_roads} closed and {m.degraded_roads} degraded corridors, {m.reroutes_performed} dynamic detours. "
        f"Safe high-ground staging: {', '.join(safe_shelters)}."
    )
    return {"briefing": briefing, "mode": "offline-deterministic", "blocked": len(blocked_ids)}
