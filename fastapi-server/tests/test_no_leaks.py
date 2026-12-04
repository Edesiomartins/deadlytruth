"""Nenhum broadcast revela o assassino antes de game_end (F0.6)."""

import json

import pytest

import main
from game.payloads import build_game_end_payload, build_turn_start_payload
from game.protocol import reset_seq
from game.snapshot import forbidden_public_keys


def test_turn_start_drops_is_killer_even_when_the_caller_knows_it():
    payload = build_turn_start_payload(
        player_id="2",
        player_name="Bruno",
        turn_index=1,
        time_limit=60,
        game_time_remaining=7000,
        game_elapsed_time=20,
        can_end_game=True,
        is_bot=False,
        is_killer=True,
    )

    assert payload["type"] == "turn_start"
    assert payload["player_id"] == "2"
    assert "is_killer" not in payload
    assert forbidden_public_keys(payload) == []


def test_game_end_may_name_the_killer():
    payload = build_game_end_payload(
        winner="inocentes",
        winner_name="Inocentes",
        reason="O assassino foi condenado.",
        killer_id="2",
        killer_name="Bruno",
    )

    assert payload["type"] == "game_end"
    assert payload["killer_id"] == "2"
    assert payload["killer_name"] == "Bruno"


@pytest.mark.asyncio
async def test_broadcasts_hide_secrets_and_you_are_killer_stays_private(monkeypatch):
    room_id = "sala-sem-vazamento"
    reset_seq(room_id)

    class Sock:
        def __init__(self):
            self.sent = []

        async def send_text(self, data: str):
            self.sent.append(json.loads(data))

    innocent = Sock()
    killer = Sock()

    def _noop_create_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(main.asyncio, "create_task", _noop_create_task)
    main.CONNECTIONS[room_id] = [innocent, killer]
    main.CONNECTION_PLAYERS[room_id] = {
        id(innocent): {"id": "1", "name": "Alice"},
        id(killer): {"id": "2", "name": "Bruno"},
    }
    main.ROOMS[room_id] = {
        "room_id": room_id,
        "phase": "turn",
        "game_active": True,
        "current_turn": 0,
        "current_turn_player_id": "1",
        "case": {"case_id": "CASE-1", "descricao": "Caso", "killer_id": "2"},
        "chat": [],
        "votes": {},
        "active_accusation": None,
        "active_interrogation": None,
        "players": [
            {"id": "1", "name": "Alice", "numeric_id": 1, "status": "alive", "is_bot": False, "isBot": False, "is_killer": False, "email": "alice@example.com"},
            {"id": "2", "name": "Bruno", "numeric_id": 2, "status": "alive", "is_bot": False, "isBot": False, "is_killer": True, "email": "bruno@example.com"},
            {"id": "3", "name": "Carla", "numeric_id": 3, "status": "alive", "is_bot": True, "isBot": True, "is_killer": False, "email": "carla@example.com"},
        ],
    }

    try:
        await main.broadcast(room_id, build_turn_start_payload(
            player_id="2",
            player_name="Bruno",
            turn_index=1,
            time_limit=60,
            game_time_remaining=100,
            game_elapsed_time=1,
            can_end_game=False,
            is_bot=False,
            is_killer=True,
        ))
        await main.broadcast_players(room_id)
        await main.broadcast_game_state(room_id)
        await main.start_interrogation_phase(room_id, "1", "3", "Onde você estava?")
        await main.submit_interrogation_result(room_id, "3", "Na biblioteca.")
        main.ROOMS[room_id]["phase"] = "turn"
        main.ROOMS[room_id]["current_turn_player_id"] = "1"
        await main.start_accusation(room_id, "1", "2")
        await main.submit_defense(room_id, "2", "Não fui eu.")
        await main.register_vote(room_id, "1", "inocente")
        await main.register_vote(room_id, "2", "inocente")
        await main.register_vote(room_id, "3", "inocente")
        await main.send_private_to_player(room_id, "2", {
            "type": "you_are_killer",
            "player_id": "2",
            "player_name": "Bruno",
            "message": "Você é o assassino.",
            "secret": True,
        })
        await main.finish_game(room_id, {
            "winner": "inocentes",
            "winner_name": "Inocentes",
            "reason": "Fim de teste.",
            "killer_id": "2",
            "killer_name": "Bruno",
        })
    finally:
        main.CONNECTIONS.pop(room_id, None)
        main.CONNECTION_PLAYERS.pop(room_id, None)
        main.ROOMS.pop(room_id, None)
        reset_seq(room_id)

    assert any(msg["type"] == "you_are_killer" for msg in killer.sent)
    assert all(msg["type"] != "you_are_killer" for msg in innocent.sent)

    for sock in (innocent, killer):
        for msg in sock.sent:
            if msg["type"] == "game_end":
                assert msg.get("killer_id") == "2"
                continue
            assert forbidden_public_keys(msg) == [], msg
            assert msg["type"] != "you_are_killer" or sock is killer
