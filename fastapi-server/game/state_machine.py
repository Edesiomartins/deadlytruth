"""Máquina de estados da partida.

Subfases (interrogatório, defesa, votação) pausam o prazo do turno.
O índice do turno só muda em `advance_turn` / `complete_consumed_turn`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

_TURN_GATES: dict[str, asyncio.Event] = {}


def get_turn_gate(room_id: str) -> asyncio.Event:
    gate = _TURN_GATES.get(room_id)
    if gate is None:
        gate = asyncio.Event()
        _TURN_GATES[room_id] = gate
    return gate


def signal_turn(room_id: str, reason: str = "") -> None:
    """Acorda o orquestrador sem avançar o índice do turno."""
    del reason
    get_turn_gate(room_id).set()


def clear_turn_gate(room_id: str) -> None:
    get_turn_gate(room_id).clear()


def forget_turn_gate(room_id: str) -> None:
    _TURN_GATES.pop(room_id, None)

MIN_PLAYERS = 3
MAX_PLAYERS = 10

TRANSITIONS: dict[str, set[str]] = {
    "lobby": {"intro"},
    "intro": {"investigation"},
    "investigation": {"turn"},
    "turn": {"interrogation", "defense", "ended"},
    "interrogation": {"resolution"},
    "defense": {"voting"},
    "voting": {"resolution"},
    "resolution": {"turn", "ended"},
    "ended": set(),
}

PAUSING_PHASES = frozenset({"interrogation", "defense", "voting"})


def should_auto_start(player_count: int) -> bool:
    """A partida só começa pelo comando `start`. Nunca por lotação."""
    del player_count
    return False


def validate_player_count(player_count: int) -> str | None:
    if player_count < MIN_PLAYERS:
        return f"Mínimo de {MIN_PLAYERS} jogadores necessário. Atual: {player_count}"
    if player_count > MAX_PLAYERS:
        return f"Máximo de {MAX_PLAYERS} jogadores. Atual: {player_count}"
    return None


def phase_of(room: dict[str, Any] | None) -> str:
    if not room:
        return "lobby"
    return str(room.get("phase") or "lobby")


def transition(room: dict[str, Any], new_phase: str) -> tuple[bool, str | None]:
    """Aplica a transição ou recusa sem alterar a fase."""
    current = phase_of(room)
    if current == new_phase:
        return True, None
    allowed = TRANSITIONS.get(current, set())
    if new_phase not in allowed:
        message = f"Transição inválida: {current} → {new_phase}"
        logger.error("[GAME_PHASE] %s", message)
        return False, message
    room["phase"] = new_phase
    return True, None


def pause_turn_timer(room: dict[str, Any], now: float) -> None:
    """Guarda o prazo restante e impede que o relógio do turno vença a subfase."""
    deadline = room.get("turn_deadline")
    if isinstance(deadline, (int, float)):
        room["turn_time_remaining"] = max(0, float(deadline) - float(now))
    room["turn_timer_paused"] = True
    room["paused_for_player_id"] = str(room.get("current_turn_player_id") or "")


def turn_wait(room: dict[str, Any], now: float) -> dict[str, Any]:
    """Decide a espera do orquestrador. Subfase não herda o timeout de 60 s."""
    phase = phase_of(room)
    if phase == "ended" or room.get("game_active") is False:
        return {"mode": "ended", "timeout": None}
    if phase in PAUSING_PHASES:
        return {"mode": "subphase", "timeout": None}
    if phase == "resolution" or room.get("turn_consumed"):
        return {"mode": "advance", "timeout": None}
    deadline = room.get("turn_deadline")
    if isinstance(deadline, (int, float)):
        remaining = float(deadline) - float(now)
        if remaining <= 0:
            return {"mode": "timeout", "timeout": 0}
        return {"mode": "turn", "timeout": remaining}
    return {"mode": "turn", "timeout": float(room.get("turn_timeout") or 60)}


def opens_new_round(previous_index: int | None, seat_index: int) -> bool:
    """Uma rodada nova começa no primeiro assento e sempre que a fila volta.

    O retorno não exige que o índice 0 esteja vivo: se esse jogador morreu,
    o próximo vivo tem índice menor que o assento anterior e a rodada fecha
    do mesmo jeito.
    """
    if previous_index is None:
        return True
    return int(seat_index) <= int(previous_index)


def reset_room_for_new_match(room: dict[str, Any]) -> None:
    """Uma partida encerrada não tem transição para fora de `ended`.

    A partida seguinte começa de um lobby limpo, com todo mundo vivo de novo.
    """
    room["phase"] = "lobby"
    room["turn_consumed"] = False
    room["turn_timer_paused"] = False
    room["active_accusation"] = None
    room["active_interrogation"] = None
    room["votes"] = {}
    room["kills_this_round"] = 0
    room["round_number"] = 0
    room["investigated_rooms"] = {}
    room["private_clues"] = {}
    room["clue_log"] = []
    for player in room.get("players") or []:
        if isinstance(player, dict):
            player["status"] = "alive"
            player["is_killer"] = False


def can_investigate(room: dict[str, Any] | None, actor_id: str) -> tuple[bool, str]:
    """Investigar só vale na fase turn, no turno de quem está vivo."""
    room = room or {}
    if phase_of(room) != "turn":
        return False, "Investigar só é possível durante o turno."
    if str(room.get("current_turn_player_id") or "") != str(actor_id):
        return False, "Não é o seu turno."
    actor = next(
        (
            player for player in room.get("players") or []
            if isinstance(player, dict) and str(player.get("id")) == str(actor_id)
        ),
        None,
    )
    if not actor or actor.get("status") != "alive":
        return False, "Só quem está vivo investiga."
    return True, ""


def advance_turn(room: dict[str, Any]) -> str:
    """Avança exatamente um jogador vivo. Não percorre a lista duas vezes."""
    players = [player for player in (room.get("players") or []) if isinstance(player, dict)]
    if not players:
        return ""
    start = int(room.get("current_turn") or 0)
    for step in range(1, len(players) + 1):
        index = (start + step) % len(players)
        candidate = players[index]
        if candidate.get("status") == "alive":
            room["current_turn"] = index
            room["current_turn_player_id"] = str(candidate.get("id"))
            return str(candidate.get("id"))
    return str(room.get("current_turn_player_id") or "")


def complete_consumed_turn(room: dict[str, Any]) -> str:
    """Único avanço depois de um turno consumido. Sai de `resolution` para `turn`."""
    new_id = advance_turn(room)
    if phase_of(room) == "resolution":
        transition(room, "turn")
    room["turn_consumed"] = False
    room["turn_timer_paused"] = False
    return new_id


def simulate_turn_order(players: list[dict[str, Any]], rounds: int) -> list[str]:
    """Ordem de fala de N rodadas, pulando mortos, sem repetir o avanço."""
    room: dict[str, Any] = {
        "phase": "turn",
        "players": [dict(player) for player in players],
        "current_turn": 0,
        "current_turn_player_id": "",
    }
    alive_indexes = [index for index, player in enumerate(room["players"]) if player.get("status") == "alive"]
    if not alive_indexes:
        return []
    room["current_turn"] = alive_indexes[0]
    room["current_turn_player_id"] = str(room["players"][alive_indexes[0]].get("id"))
    order: list[str] = []
    for _ in range(rounds * len(alive_indexes)):
        order.append(str(room["current_turn_player_id"]))
        advance_turn(room)
    return order
