"""Contrato WebSocket v1 do Deadly Truth.

Define o envelope padrão `{ "v": 1, "seq": n, "type": ..., ... }`,
a lista canônica de eventos emitidos pelo servidor, os nomes legados
descontinuados e helpers para construção segura de payloads.
"""

from __future__ import annotations

import time
from typing import Any, Iterable

from game.snapshot import strip_private_fields

PROTOCOL_VERSION: int = 1

CANONICAL_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "hello",
        "snapshot",
        "game_start",
        "turn_start",
        "time_update",
        "time_out",
        "player_message",
        "pista",
        "pista_privada",
        "caso",
        "players_update",
        "you_are_killer",
        "player_death",
        "interrogation_started",
        "interrogation_result",
        "interrogation_timeout",
        "accusation_started",
        "voting_started",
        "vote_registered",
        "voting_result",
        "game_end",
        "error",
        "game_starting",
    }
)

# Eventos legados descontinuados na v1 (não devem mais ser emitidos pelo servidor)
LEGACY_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "turno",
        "turn_change",
        "jogadores",
        "game_state",
        "votacao_iniciada",
        "voto_registrado",
        "resultado_votacao",
        "interrogatorio_iniciado",
        "resposta_interrogatorio",
        "interrogation",
        "bot_message",
        "chat",
        "status",
        "kill_success",
        "kill_error",
        "player_disconnected",
    }
)

PRIVATE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "hello",
        "you_are_killer",
    }
)

_ROOM_SEQUENCES: dict[str, int] = {}


def next_seq(room_id: str | None = None) -> int:
    """Retorna o próximo número sequencial monotônico (iniciando em 1) para a sala."""
    key = str(room_id or "_global")
    current = _ROOM_SEQUENCES.get(key, 0) + 1
    _ROOM_SEQUENCES[key] = current
    return current


def reset_seq(room_id: str | None = None) -> None:
    """Reseta o contador de sequência de uma sala (ou de todas, se room_id=None)."""
    if room_id is None:
        _ROOM_SEQUENCES.clear()
    else:
        _ROOM_SEQUENCES.pop(str(room_id), None)


def is_canonical_event_type(event_type: str | None) -> bool:
    return isinstance(event_type, str) and event_type in CANONICAL_EVENT_TYPES


def is_legacy_event_type(event_type: str | None) -> bool:
    return isinstance(event_type, str) and event_type in LEGACY_EVENT_TYPES


def build_event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    room_id: str | None = None,
    seq: int | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Monta uma mensagem WebSocket no envelope canônico v1.

    Formato de saída:
        {"v": 1, "seq": <int>, "type": <event_type>, ...campos do payload}
    """
    if strict and not is_canonical_event_type(event_type):
        raise ValueError(
            f"Tipo de evento WebSocket não canônico na v{PROTOCOL_VERSION}: {event_type!r}"
        )

    seq_num = seq if isinstance(seq, int) and seq > 0 else next_seq(room_id)
    envelope: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "seq": seq_num,
        "type": event_type,
    }
    if payload:
        for key, value in payload.items():
            if key not in {"v", "seq", "type"}:
                envelope[key] = value
    return envelope


def wrap_event(
    room_id: str | None,
    message: dict[str, Any],
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """Garante que um dicionário de mensagem possua o envelope v1 (`v`, `seq`, `type`).

    Se a mensagem já estiver no envelope v1 válido (com `v == 1` e `seq > 0`),
    preserva o `seq` existente sem incrementá-lo novamente.
    """
    if not isinstance(message, dict):
        raise TypeError("Mensagem WebSocket deve ser um dict.")

    event_type = message.get("type")
    if strict and not is_canonical_event_type(event_type):
        raise ValueError(
            f"Tipo de evento WebSocket não canônico na v{PROTOCOL_VERSION}: {event_type!r}"
        )

    existing_v = message.get("v")
    existing_seq = message.get("seq")
    if existing_v == PROTOCOL_VERSION and isinstance(existing_seq, int) and existing_seq > 0:
        return dict(message)

    return build_event(
        str(event_type),
        message,
        room_id=room_id,
        strict=strict,
    )


def format_public_players_for_game_start(players: Iterable[Any]) -> list[dict[str, Any]]:
    """Formata lista pública (sem `is_killer` nem `email`) para o evento `game_start`."""
    formatted: list[dict[str, Any]] = []
    for index, p in enumerate(players or [], start=1):
        if not isinstance(p, dict):
            continue
        status_value = "dead" if p.get("status") == "dead" else "alive"
        is_bot = bool(p.get("is_bot") or p.get("isBot"))
        name = str(p.get("name") or p.get("nickname") or f"Jogador {index}")
        formatted.append(
            {
                "id": str(p.get("id") or p.get("numeric_id") or index),
                "nickname": name,
                "name": name,
                "numeric_id": p.get("numeric_id", index),
                "status": status_value,
                "is_alive": status_value == "alive",
                "is_bot": is_bot,
                "isBot": is_bot,
                "is_connected": bool(p.get("is_connected", True)),
            }
        )
    return formatted


def build_game_start_payload(
    *,
    case: dict[str, Any],
    players: Iterable[Any],
    current_turn_player_id: str = "",
    phase: str = "intro",
    game_duration_minutes: int = 120,
    late_join: bool = False,
    message: str | None = None,
    timestamp: float | None = None,
) -> dict[str, Any]:
    """Constrói o payload plano unificado de `game_start` (início de partida e late-join)."""
    payload: dict[str, Any] = {
        "type": "game_start",
        "status": "game_started",
        "phase": phase or "intro",
        "case": strip_private_fields(case) if isinstance(case, dict) else {},
        "players": format_public_players_for_game_start(players),
        "current_turn_player_id": str(current_turn_player_id or ""),
        "game_duration_minutes": int(game_duration_minutes),
        "timestamp": float(timestamp if timestamp is not None else time.time()),
        "late_join": bool(late_join),
    }
    if message:
        payload["message"] = message
    return payload
