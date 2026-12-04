"""Votação humana: fase, voto inválido e apuração (F0.9)."""

import pytest

import main
from game.protocol import reset_seq


def _room():
    return {
        "phase": "voting",
        "game_active": True,
        "current_turn": 0,
        "current_turn_player_id": "1",
        "votes": {},
        "active_accusation": {
            "accuser_id": "1",
            "accused_id": "3",
            "defense_text": "Não fui eu.",
            "created_at": 1,
        },
        "players": [
            {"id": "1", "name": "Ada", "status": "alive", "is_killer": False, "is_bot": False},
            {"id": "2", "name": "Bruno", "status": "alive", "is_killer": True, "is_bot": False},
            {"id": "3", "name": "Carla", "status": "alive", "is_killer": False, "is_bot": False},
        ],
        "chat": [],
    }


@pytest.mark.asyncio
async def test_vote_is_rejected_outside_voting_and_when_invalid():
    room_id = "sala-voto"
    reset_seq(room_id)
    main.ROOMS[room_id] = _room()
    main.ROOMS[room_id]["phase"] = "turn"
    main.CONNECTIONS[room_id] = []
    try:
        idle = await main.register_vote(room_id, "1", "culpado")
        main.ROOMS[room_id]["phase"] = "voting"
        invalid = await main.register_vote(room_id, "1", "talvez")
    finally:
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        reset_seq(room_id)

    assert idle["success"] is False
    assert invalid["success"] is False


@pytest.mark.asyncio
async def test_innocent_majority_does_not_end_the_game():
    room_id = "sala-voto-apurar"
    reset_seq(room_id)
    main.ROOMS[room_id] = _room()
    main.CONNECTIONS[room_id] = []
    try:
        await main.register_vote(room_id, "1", "inocente")
        await main.register_vote(room_id, "2", "inocente")
        result = await main.register_vote(room_id, "3", "inocente")
        room = main.ROOMS[room_id]
        assert room["current_turn"] == 0
        assert room["phase"] == "resolution"
    finally:
        game_active = main.ROOMS.get(room_id, {}).get("game_active")
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        reset_seq(room_id)

    assert result["success"] is True
    assert game_active is True
