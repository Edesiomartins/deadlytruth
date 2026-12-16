"""Snapshot autoritativo por jogador (F0.4).

O inocente não pode ver `is_killer`, `email` ou `killer_id`.
O assassino recebe apenas o booleano privado `you_are_killer`.
"""

import json

import pytest

from game.snapshot import build_join_sequence, build_snapshot, forbidden_public_keys


def _room():
    return {
        "phase": "voting",
        "current_turn": 0,
        "current_turn_player_id": "2",
        "game_active": True,
        "game_start_time": 1_000.0,
        "game_max_duration": 7_200,
        "turn_deadline": 1_040.0,
        "case": {
            "case_id": "CASE-1",
            "descricao": "Crime na biblioteca.",
            "killer_id": "NAO-DEVE-VAZAR",
        },
        "players": [
            {
                "id": "1",
                "name": "Alice",
                "numeric_id": 1,
                "status": "alive",
                "is_bot": False,
                "is_killer": False,
                "email": "alice@example.com",
            },
            {
                "id": "2",
                "name": "Bruno",
                "numeric_id": 2,
                "status": "alive",
                "is_bot": False,
                "is_killer": True,
                "email": "bruno@example.com",
            },
        ],
        "active_accusation": {
            "accuser_id": "1",
            "accused_id": "2",
            "defense_text": "Não fui eu.",
            "is_killer": True,
        },
        "active_interrogation": None,
    }


def test_snapshot_has_required_fields_and_ignores_turn_index():
    snap = build_snapshot(_room(), "1", my_clues=["Pegada de lama"], now=1_010.0)

    assert snap["type"] == "snapshot"
    assert snap["phase"] == "voting"
    assert snap["current_turn_player_id"] == "2"
    assert snap["current_turn_player_id"] != "0"
    assert snap["case"]["case_id"] == "CASE-1"
    assert snap["my_clues"] == ["Pegada de lama"]
    assert snap["active_accusation"]["accused_id"] == "2"
    assert snap["active_interrogation"] is None
    assert snap["game_active"] is True
    assert snap["deadlines"]["turn_time_remaining"] == 30
    assert snap["deadlines"]["game_time_remaining"] == 7_190
    assert "killer_id" not in snap["case"]
    assert "is_killer" not in snap["active_accusation"]


def test_innocent_snapshot_has_no_killer_identity():
    snap = build_snapshot(_room(), "1", now=1_010.0)

    assert snap["you_are_killer"] is False
    assert forbidden_public_keys(snap) == []
    assert snap["my_clues"] == []


def test_killer_snapshot_exposes_only_private_boolean():
    snap = build_snapshot(_room(), "2", now=1_010.0)

    assert snap["you_are_killer"] is True
    leaked = forbidden_public_keys(snap)
    assert leaked == []
    encoded = json.dumps(snap)
    assert '"is_killer"' not in encoded
    assert "bruno@example.com" not in encoded
    assert "NAO-DEVE-VAZAR" not in encoded


def test_join_sequence_is_hello_then_snapshot_without_second_game_start():
    room = _room()
    hello = {
        "type": "hello",
        "payload": {
            "room_id": "sala",
            "player_id": "1",
            "player_name": "Alice",
        },
    }
    events = build_join_sequence(room, "1", hello=hello, now=1_010.0)

    assert [event["type"] for event in events] == ["hello", "snapshot"]
    assert all(event["type"] != "game_start" for event in events)
    assert events[1]["phase"] == "voting"
    assert events[1]["you_are_killer"] is False


def test_absent_players_stay_absent_instead_of_empty_list():
    room = _room()
    del room["players"]
    snap = build_snapshot(room, "1", now=1_010.0)
    assert "players" not in snap


@pytest.mark.asyncio
async def test_reconnect_sends_personalized_snapshot(monkeypatch):
    import main
    from game.protocol import reset_seq

    room_id = "sala-snapshot"
    reset_seq(room_id)

    class Sock:
        def __init__(self):
            self.sent = []

        async def send_text(self, data: str):
            self.sent.append(json.loads(data))

    innocent = Sock()
    killer = Sock()
    main.ROOMS[room_id] = _room()
    main.ROOMS[room_id]["room_id"] = room_id
    main.CONNECTIONS[room_id] = [innocent, killer]
    main.CONNECTION_PLAYERS[room_id] = {
        id(innocent): {"id": "1", "name": "Alice"},
        id(killer): {"id": "2", "name": "Bruno"},
    }

    try:
        await main.broadcast_game_state(room_id)
    finally:
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        main.CONNECTION_PLAYERS.pop(room_id, None)
        reset_seq(room_id)

    assert [msg["type"] for msg in innocent.sent] == ["snapshot"]
    assert innocent.sent[0]["you_are_killer"] is False
    assert killer.sent[0]["you_are_killer"] is True
    assert forbidden_public_keys(innocent.sent[0]) == []
    assert forbidden_public_keys(killer.sent[0]) == []
