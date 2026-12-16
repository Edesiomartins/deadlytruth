"""Identificador oficial do jogador.

O id é uma string estável (`"1"`, `"2"`, ...). O apelido é só exibição.
Reconexão usa o e-mail autenticado. Apelidos iguais não compartilham id.
"""

from __future__ import annotations

from typing import Any


def allocate_player_id(players: list[Any] | None) -> str:
    """Próximo id string ainda não usado na sala."""
    used = {
        str(player.get("id"))
        for player in (players or [])
        if isinstance(player, dict) and player.get("id") is not None
    }
    number = 1
    while str(number) in used:
        number += 1
    return str(number)


def find_player_for_session(
    players: list[Any] | None,
    *,
    email: str | None,
    nickname: str | None,
) -> dict[str, Any] | None:
    """Localiza o jogador da conexão sem confundir apelidos iguais.

    Com e-mail, só casa o e-mail. Sem e-mail, só reaproveita um registro
    anônimo quando o apelido aparece uma única vez.
    """
    roster = [player for player in (players or []) if isinstance(player, dict)]
    if email:
        wanted = email.strip().lower()
        for player in roster:
            current = str(player.get("email") or "").strip().lower()
            if current and current == wanted:
                return player
        return None

    same_name = [
        player
        for player in roster
        if str(player.get("name") or "") == str(nickname or "") and not player.get("email")
    ]
    if len(same_name) == 1:
        return same_name[0]
    return None


def preserve_session_fields(previous: list[Any] | None, incoming: list[Any]) -> list[Any]:
    """Mantém o e-mail da sessão quando o lobby reenvia a lista sem esse campo."""
    previous_by_id = {
        str(player.get("id")): player
        for player in (previous or [])
        if isinstance(player, dict) and player.get("id") is not None
    }
    for player in incoming:
        if not isinstance(player, dict):
            continue
        old = previous_by_id.get(str(player.get("id")))
        if old and old.get("email") and not player.get("email"):
            player["email"] = old["email"]
    return incoming


def build_hello_payload(
    *,
    room_id: str,
    player_id: str,
    player_name: str,
    connection_count: int,
    total_players: int,
    case: dict[str, Any] | None,
    current_turn_player_id: str,
    game_active: bool,
    players_list: list[Any],
    turn_index: int | None = None,
) -> dict[str, Any]:
    """Handshake com `player_id` string e `current_turn_player_id`.

    `turn_index` existe só para o chamador antigo não confundir o índice
    da lista com o id. Ele não entra no payload.
    """
    del turn_index
    official_id = str(player_id)
    turn_player = str(current_turn_player_id or "")
    return {
        "type": "hello",
        "player_id": official_id,
        "player_name": player_name,
        "current_turn_player_id": turn_player,
        "payload": {
            "room_id": room_id,
            "player_id": official_id,
            "player_name": player_name,
            "players": connection_count,
            "total_players": total_players,
            "case": case if isinstance(case, dict) else {},
            "current_turn_player_id": turn_player,
            "game_active": bool(game_active),
        },
        "players_list": players_list,
    }
