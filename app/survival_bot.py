from __future__ import annotations

import os
from pathlib import Path

import httpx

from app.models import RoadStatus, SurvivalGuideResponse, WorldState

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b")
ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _get_groq_api_key() -> str:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if key:
        return key
    if ENV_PATH.is_file():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == "GROQ_API_KEY":
                    return v.strip().strip('"').strip("'")
    return ""


def _build_region_snapshot(world: WorldState) -> tuple[str, list[str], list[str]]:
    blocked = [
        f"{e.id} ({world.nodes[e.from_node].name} <-> {world.nodes[e.to_node].name}: {e.reason or 'Blocked'})"
        for e in world.edges.values()
        if e.status == RoadStatus.BLOCKED
    ]
    degraded = [
        f"{e.id} ({world.nodes[e.from_node].name} <-> {world.nodes[e.to_node].name}: {e.reason or 'Degraded'})"
        for e in world.edges.values()
        if e.status == RoadStatus.DEGRADED
    ]
    shelters = [
        f"{n.name} ({n.id}, elevation {n.elevation_m}m{', flood-prone' if n.flood_prone else ', high ground'})"
        for n in world.nodes.values()
        if n.kind == "shelter"
    ]
    zones = [
        f"{z.name}: {z.rainfall_mmh}mm/h rain, {z.flood_depth_m}m flood"
        for z in world.weather_zones.values()
    ]
    snapshot = (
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
            f"Never drink floodwater. {avoid_line} Request clean water deliveries to {high_ground} via Quick Dispatch."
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


async def ask_survival_guide(world: WorldState, question: str) -> SurvivalGuideResponse:
    """Answer citizen/responder survival questions grounded in live regional telemetry."""
    snapshot, blocked_ids, safe_shelters = _build_region_snapshot(world)
    api_key = _get_groq_api_key()

    if api_key:
        system_prompt = (
            "You are AegisSwarm Survival Guide, a calm, concise emergency response & civilian safety assistant. "
            "Give practical, actionable survival advice grounded in the LIVE REGION TELEMETRY below. "
            "Always name specific blocked roads to avoid and safer high-ground shelters when relevant. "
            "Keep answers under 90 words in plain text (no markdown **bold** syntax), concise bullets or 3 short sentences, zero fluff.\n\n"
            f"LIVE REGION TELEMETRY:\n{snapshot}"
        )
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
                                {"role": "user", "content": question},
                            ],
                            "temperature": 0.2,
                            "max_tokens": 600,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        content = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                        if content:
                            return SurvivalGuideResponse(
                                answer=content,
                                mode="groq-llm",
                                blocked_roads=blocked_ids,
                                safe_shelters=safe_shelters,
                            )
        except (httpx.HTTPError, KeyError, ValueError):
            pass

    fallback = _deterministic_survival_reply(question, world, blocked_ids, safe_shelters)
    return SurvivalGuideResponse(
        answer=fallback,
        mode="offline-fallback",
        blocked_roads=blocked_ids,
        safe_shelters=safe_shelters,
    )
