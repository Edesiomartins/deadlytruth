"""Pistas iniciais privadas e o ato de compartilhá-las.

A pista do jogador A não entra em broadcast. Compartilhar com uma pessoa
só entrega o texto a essa pessoa. Compartilhar com todos vira pista pública.
"""

from __future__ import annotations

from typing import Any

from bot_memory import add_clue_to_bot
from game.messaging import broadcast, get_player_by_id, send_private_to_player
from game.rules import is_player_turn
from game.runtime import ROOMS
from game_state import add_chat_message


def assign_private_clues(players: list[Any], clues: list[Any]) -> dict[str, list[str]]:
    """A pista de índice N fica só com o jogador de índice N."""
    assigned: dict[str, list[str]] = {}
    for index, player in enumerate(players or []):
        if not isinstance(player, dict):
            continue
        player_id = str(player.get("id") or "")
        if not player_id:
            continue
        if index < len(clues or []):
            assigned[player_id] = [str(clues[index])]
        else:
            assigned.setdefault(player_id, [])
    return assigned


def clues_for_player(room: dict[str, Any] | None, player_id: str) -> list[str]:
    private = (room or {}).get("private_clues") or {}
    return list(private.get(str(player_id), []))


async def deliver_private_clues(room_id: str) -> dict[str, list[str]]:
    room = ROOMS.get(room_id) or {}
    source = room.get("case_source") if isinstance(room.get("case_source"), dict) else {}
    assigned = assign_private_clues(room.get("players") or [], source.get("pistas_iniciais") or [])
    room["private_clues"] = assigned
    for player in room.get("players") or []:
        if not isinstance(player, dict):
            continue
        player_id = str(player.get("id") or "")
        for clue in assigned.get(player_id, []):
            if player.get("is_bot") or player.get("isBot"):
                add_clue_to_bot(room_id, str(player.get("name") or player_id), clue)
                continue
            await send_private_to_player(room_id, player_id, {
                "type": "pista_privada",
                "text": clue,
                "owner_id": player_id,
            })
    return assigned


async def share_private_clue(room_id: str, actor_id: str, clue: str, target: str) -> dict[str, Any]:
    """Só no próprio turno, fase `turn`. Alvo individual não vaza o texto."""
    room = ROOMS.get(room_id)
    if not room:
        return {"success": False, "message": "Sala não encontrada."}
    if room.get("phase") != "turn":
        return {"success": False, "message": "Pistas privadas só podem ser compartilhadas no seu turno."}
    allowed, reason = is_player_turn(room_id, actor_id)
    if not allowed:
        return {"success": False, "message": reason or "Não é o seu turno."}
    owned = clues_for_player(room, actor_id)
    if clue not in owned:
        return {"success": False, "message": "Essa pista não é sua."}

    destination = "todos" if str(target).lower() == "todos" else str(target)
    entry = {"actor_id": str(actor_id), "target": destination, "text": clue if destination == "todos" else None}
    room.setdefault("clue_log", []).append(entry)
    actor = get_player_by_id(room, actor_id)
    actor_name = actor.get("name", actor_id) if actor else str(actor_id)

    if destination == "todos":
        add_chat_message(room_id, actor_name, f"Compartilhou uma pista: {clue}")
        await broadcast(room_id, {
            "type": "pista",
            "text": clue,
            "shared_by": str(actor_id),
        })
        for player in room.get("players") or []:
            if not isinstance(player, dict):
                continue
            bucket = room.setdefault("private_clues", {}).setdefault(str(player.get("id")), [])
            if clue not in bucket:
                bucket.append(clue)
        return {"success": True, "target": "todos"}

    target_player = get_player_by_id(room, destination)
    if not target_player:
        return {"success": False, "message": "Jogador alvo não encontrado."}
    target_name = target_player.get("name", destination)
    add_chat_message(room_id, "Sistema", f"{actor_name} compartilhou uma pista em particular com {target_name}.")
    bucket = room.setdefault("private_clues", {}).setdefault(str(destination), [])
    if clue not in bucket:
        bucket.append(clue)
    if target_player.get("is_bot") or target_player.get("isBot"):
        add_clue_to_bot(room_id, str(target_name), clue)
    else:
        await send_private_to_player(room_id, destination, {
            "type": "pista_privada",
            "text": clue,
            "owner_id": str(actor_id),
            "from_player_id": str(actor_id),
        })
    await broadcast(room_id, {
        "type": "player_message",
        "player": "SISTEMA",
        "message": f"{actor_name} compartilhou uma pista em particular com {target_name}.",
        "dead": False,
    })
    return {"success": True, "target": str(destination)}
