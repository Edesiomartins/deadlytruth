"""Payloads públicos do protocolo v1.

`turn_start` e os demais eventos de sala não carregam `is_killer`.
`game_end` é a exceção que pode nomear o assassino.
"""

from __future__ import annotations

from typing import Any


def build_turn_start_payload(
    *,
    player_id: str,
    player_name: str,
    turn_index: int,
    time_limit: int,
    game_time_remaining: int,
    game_elapsed_time: int,
    can_end_game: bool,
    is_bot: bool,
    phase: str = "turn",
    is_killer: bool | None = None,
) -> dict[str, Any]:
    """Monta `turn_start` sem o papel secreto.

    `is_killer` é aceito e descartado de propósito: o chamador do loop
    conhece o papel, mas o broadcast não pode carregá-lo.
    """
    del is_killer
    official_id = str(player_id)
    return {
        "type": "turn_start",
        "phase": phase,
        "turnoAtual": official_id,
        "player": player_name,
        "player_name": player_name,
        "player_id": official_id,
        "player_identifier": official_id,
        "turn_index": turn_index,
        "time_limit": time_limit,
        "game_time_remaining": int(game_time_remaining),
        "game_elapsed_time": int(game_elapsed_time),
        "can_end_game": bool(can_end_game),
        "is_bot": bool(is_bot),
    }


def build_game_end_payload(
    *,
    winner: str | None,
    winner_name: str | None,
    reason: str | None,
    killer_id: str = "",
    killer_name: str = "",
    accused: str | None = None,
    was_killer: bool | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "game_end",
        "winner": winner,
        "winner_name": winner_name,
        "reason": reason,
        "killer_id": str(killer_id or ""),
        "killer_name": killer_name or "",
    }
    if accused is not None:
        payload["accused"] = accused
    if was_killer is not None:
        payload["was_killer"] = was_killer
    return payload
