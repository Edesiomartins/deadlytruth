"""Pistas privadas não vazam para os outros jogadores (1.2)."""

import json

import pytest

import main
from game.private_clues import assign_private_clues, deliver_private_clues, share_private_clue
from game.protocol import reset_seq
from game.snapshot import build_snapshot


def test_clue_index_stays_with_that_player_only():
    players = [{"id": "1", "name": "Ada"}, {"id": "2", "name": "Bruno"}]
    assigned = assign_private_clues(players, ["pista da Ada", "pista do Bruno"])

    assert assigned["1"] == ["pista da Ada"]
    assert assigned["2"] == ["pista do Bruno"]
    assert "pista da Ada" not in assigned["2"]


@pytest.mark.asyncio
async def test_player_a_clue_is_absent_from_payloads_sent_to_b():
    room_id = "sala-pistas"
    reset_seq(room_id)

    class Sock:
        def __init__(self):
            self.sent = []

        async def send_text(self, data: str):
            self.sent.append(json.loads(data))

    ada = Sock()
    bruno = Sock()
    main.ROOMS[room_id] = {
        "phase": "turn",
        "current_turn_player_id": "1",
        "case_source": {"pistas_iniciais": ["pista da Ada", "pista do Bruno"]},
        "players": [
            {"id": "1", "name": "Ada", "status": "alive", "is_bot": False},
            {"id": "2", "name": "Bruno", "status": "alive", "is_bot": False},
        ],
    }
    main.CONNECTIONS[room_id] = [ada, bruno]
    main.CONNECTION_PLAYERS[room_id] = {
        id(ada): {"id": "1", "name": "Ada"},
        id(bruno): {"id": "2", "name": "Bruno"},
    }
    try:
        await deliver_private_clues(room_id)
        blob_b = json.dumps(bruno.sent, ensure_ascii=False)
        blob_a = json.dumps(ada.sent, ensure_ascii=False)
    finally:
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        main.CONNECTION_PLAYERS.pop(room_id, None)
        reset_seq(room_id)

    assert "pista da Ada" not in blob_b
    assert "pista do Bruno" not in blob_a
    assert ada.sent[0]["type"] == "pista_privada"
    assert ada.sent[0]["text"] == "pista da Ada"


@pytest.mark.asyncio
async def test_sharing_with_one_player_reaches_only_that_player():
    room_id = "sala-share"
    reset_seq(room_id)

    class Sock:
        def __init__(self):
            self.sent = []

        async def send_text(self, data: str):
            self.sent.append(json.loads(data))

    ada = Sock()
    bruno = Sock()
    carla = Sock()
    main.ROOMS[room_id] = {
        "phase": "turn",
        "current_turn_player_id": "1",
        "private_clues": {"1": ["segredo da Ada"], "2": [], "3": []},
        "players": [
            {"id": "1", "name": "Ada", "status": "alive", "is_bot": False},
            {"id": "2", "name": "Bruno", "status": "alive", "is_bot": False},
            {"id": "3", "name": "Carla", "status": "alive", "is_bot": False},
        ],
        "chat": [],
    }
    main.CONNECTIONS[room_id] = [ada, bruno, carla]
    main.CONNECTION_PLAYERS[room_id] = {
        id(ada): {"id": "1", "name": "Ada"},
        id(bruno): {"id": "2", "name": "Bruno"},
        id(carla): {"id": "3", "name": "Carla"},
    }
    try:
        result = await share_private_clue(room_id, "1", "segredo da Ada", "2")
        snapshot = build_snapshot(main.ROOMS[room_id], "2", my_clues=main.ROOMS[room_id]["private_clues"]["2"])
    finally:
        bruno_blob = json.dumps(bruno.sent, ensure_ascii=False)
        carla_blob = json.dumps(carla.sent, ensure_ascii=False)
        ada_blob = json.dumps(ada.sent, ensure_ascii=False)
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        main.CONNECTION_PLAYERS.pop(room_id, None)
        reset_seq(room_id)

    assert result["success"] is True
    assert "segredo da Ada" in bruno_blob
    assert "segredo da Ada" not in carla_blob
    assert "segredo da Ada" not in ada_blob
    assert snapshot["my_clues"] == ["segredo da Ada"]
