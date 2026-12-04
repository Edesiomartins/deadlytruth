"""Snapshot autoritativo e por jogador (protocolo WebSocket v1).

O snapshot descreve a sala para um destinatário específico. Segredos
(`is_killer`, `email`, `killer_id`) nunca entram no payload. O único
sinal de papel é o booleano `you_are_killer`, verdadeiro só para o assassino.
"""

from __future__ import annotations

import time
from typing import Any

FORBIDDEN_PUBLIC_KEYS = frozenset({"is_killer", "email", "killer_id"})


def forbidden_public_keys(value: Any) -> list[str]:
    """Lista chaves sensíveis encontradas em qualquer nível do valor."""
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key in FORBIDDEN_PUBLIC_KEYS:
                    found.append(str(key))
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)

    _walk(value)
    return found


def strip_private_fields(value: Any) -> Any:
    """Cópia pública: remove `is_killer`, `email` e `killer_id` em qualquer nível."""
    return _strip_private(value)


def _strip_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_private(child)
            for key, child in value.items()
            if key not in FORBIDDEN_PUBLIC_KEYS
        }
    if isinstance(value, list):
        return [_strip_private(child) for child in value]
    return value


def _deadlines(room: dict[str, Any], now: float) -> dict[str, int | None]:
    turn_deadline = room.get("turn_deadline")
    game_start = room.get("game_start_time")
    game_max = room.get("game_max_duration")
    turn_remaining = None
    game_remaining = None
    if isinstance(turn_deadline, (int, float)):
        turn_remaining = max(0, int(turn_deadline - now))
    if isinstance(game_start, (int, float)) and isinstance(game_max, (int, float)):
        game_remaining = max(0, int(game_start + game_max - now))
    return {
        "turn_time_remaining": turn_remaining,
        "game_time_remaining": game_remaining,
        "phase_deadline": room.get("phase_deadline"),
    }


def build_snapshot(
    room: dict[str, Any] | None,
    player_id: str,
    *,
    my_clues: list[Any] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Monta o snapshot da sala visto por `player_id`.

    `current_turn_player_id` é o id oficial do jogador da vez.
    O índice `current_turn` nunca é enviado como se fosse esse id.
    Se `players` não existir na sala, o campo é omitido (o cliente não zera a lista).
    """
    room = room or {}
    moment = time.time() if now is None else float(now)
    recipient = str(player_id or "")
    players = room.get("players") if "players" in room else None
    recipient_player = None
    if isinstance(players, list):
        recipient_player = next(
            (
                player
                for player in players
                if isinstance(player, dict) and str(player.get("id")) == recipient
            ),
            None,
        )
    you_are_killer = bool(
        isinstance(recipient_player, dict) and recipient_player.get("is_killer")
    )

    snapshot: dict[str, Any] = {
        "type": "snapshot",
        "phase": room.get("phase") or "lobby",
        "current_turn_player_id": str(room.get("current_turn_player_id") or ""),
        "deadlines": _deadlines(room, moment),
        "case": _strip_private(room.get("case") if isinstance(room.get("case"), dict) else {}),
        "my_clues": list(my_clues or []),
        "active_accusation": _strip_private(room.get("active_accusation")),
        "active_interrogation": _strip_private(room.get("active_interrogation")),
        "you_are_killer": you_are_killer,
        "game_active": bool(room.get("game_active")),
    }
    if isinstance(players, list):
        snapshot["players"] = _strip_private(players)
    from game.investigation import places_for_snapshot
    places = places_for_snapshot(room)
    if places:
        snapshot["comodos"] = places
    return snapshot


def build_join_sequence(
    room: dict[str, Any] | None,
    player_id: str,
    *,
    hello: dict[str, Any],
    my_clues: list[Any] | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Entrada e reconexão: `hello` e, em seguida, um único snapshot.

    Não inclui `game_start`. O início da partida continua sendo o `game_start`
    plano do loop; quem entra no meio restaura o estado pelo snapshot.
    """
    snapshot = build_snapshot(room, player_id, my_clues=my_clues, now=now)
    return [dict(hello), snapshot]
