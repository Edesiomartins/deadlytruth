"""Investigação de cômodos a partir de uma tabela fixa, sem IA."""

from __future__ import annotations

import json
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any

from game.messaging import broadcast, send_ws_event
from game.state_machine import can_investigate, signal_turn

_ROOMS_DIR = Path(__file__).resolve().parents[2] / "content" / "rooms"
_FILES = {
    "Hotel-Cassino": "hotel-cassino.json",
    "Mansão": "mansao.json",
    "Praia": "praia.json",
    "Parque": "parque.json",
    "Teatro": "teatro.json",
}


@lru_cache(maxsize=None)
def load_scenario(cenario: str) -> dict[str, Any]:
    filename = _FILES.get(cenario)
    if not filename:
        return {"cenario": cenario, "comodos": []}
    return json.loads((_ROOMS_DIR / filename).read_text(encoding="utf-8"))


def room_seed(room_id: str) -> int:
    return zlib.crc32(str(room_id).encode("utf-8")) & 0xFFFFFFFF


def draw_clue(cenario: str, place_id: str, seed: int, round_number: int) -> dict[str, str] | None:
    places = load_scenario(cenario).get("comodos") or []
    place = next((item for item in places if item.get("id") == place_id), None)
    options = [item for item in (place or {}).get("pistas") or [] if isinstance(item, dict) and item.get("text")]
    if not options:
        return None
    index = (int(seed) + int(round_number) + zlib.crc32(place_id.encode("utf-8"))) % len(options)
    chosen = options[index]
    return {"text": str(chosen["text"]), "kind": str(chosen.get("kind") or "ruido")}


def places_for_snapshot(room: dict[str, Any] | None) -> list[dict[str, Any]]:
    room = room or {}
    scenario = load_scenario(str(room.get("cenario") or ""))
    round_key = str(room.get("round_number") or 1)
    done = set((room.get("investigated_rooms") or {}).get(round_key, []))
    return [
        {
            "id": place.get("id"),
            "nome": place.get("nome"),
            "investigated": place.get("id") in done,
        }
        for place in scenario.get("comodos") or []
    ]


def apply_investigation(room: dict[str, Any], actor_id: str, place_id: str) -> dict[str, Any]:
    allowed, reason = can_investigate(room, actor_id)
    if not allowed:
        return {"success": False, "message": reason, "consumes_turn": False}
    scenario_name = str(room.get("cenario") or "")
    places = load_scenario(scenario_name).get("comodos") or []
    place = next((item for item in places if item.get("id") == place_id), None)
    if not place:
        return {"success": False, "message": "Cômodo desconhecido neste cenário.", "consumes_turn": False}

    round_key = str(room.get("round_number") or 1)
    done = room.setdefault("investigated_rooms", {}).setdefault(round_key, [])
    if place_id in done:
        return {
            "success": True,
            "clue": None,
            "repeated": True,
            "consumes_turn": True,
            "place_name": place.get("nome"),
            "comodos": places_for_snapshot(room),
        }

    done.append(place_id)
    seed = int(room.get("seed") if room.get("seed") is not None else room_seed(str(room.get("room_id") or scenario_name)))
    drawn = draw_clue(scenario_name, place_id, seed, int(round_key))
    text = drawn["text"] if drawn else None
    if text:
        bucket = room.setdefault("private_clues", {}).setdefault(str(actor_id), [])
        if text not in bucket:
            bucket.append(text)
    return {
        "success": True,
        "clue": text,
        "repeated": False,
        "consumes_turn": True,
        "place_name": place.get("nome"),
        "comodos": places_for_snapshot(room),
    }


async def perform_investigation(room_id: str, room: dict[str, Any], actor_id: str, actor_name: str, place_id: str, websocket) -> None:
    """Aplica a busca, avisa a sala sem revelar a pista e consome o turno."""
    result = apply_investigation(room, actor_id, place_id)
    if not result.get("success"):
        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})
        return
    if result.get("clue"):
        await send_ws_event(websocket, room_id, {
            "type": "pista_privada",
            "text": result["clue"],
            "owner_id": actor_id,
            "comodo": place_id,
        })
    await broadcast(room_id, {
        "type": "player_message",
        "player": "SISTEMA",
        "message": f"{actor_name} investigou {result.get('place_name') or place_id}.",
        "dead": False,
        "comodos": result.get("comodos") or [],
    })
    if result.get("consumes_turn"):
        signal_turn(room_id, "investigar")
