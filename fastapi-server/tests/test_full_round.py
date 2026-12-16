"""Três rodadas simuladas e um único avanço por interrogatório (F0.5)."""

import pytest

import main
from game.protocol import reset_seq
from game.state_machine import complete_consumed_turn, simulate_turn_order


def test_three_rounds_with_bots_do_not_skip_players():
    players = [
        {"id": "1", "name": "Bot A", "status": "alive", "is_bot": True},
        {"id": "2", "name": "Bot B", "status": "alive", "is_bot": True},
        {"id": "3", "name": "Ada", "status": "alive", "is_bot": False},
    ]

    order = simulate_turn_order(players, rounds=3)

    assert order == ["1", "2", "3", "1", "2", "3", "1", "2", "3"]


def test_dead_player_is_skipped_once():
    players = [
        {"id": "1", "status": "alive"},
        {"id": "2", "status": "dead"},
        {"id": "3", "status": "alive"},
    ]

    assert simulate_turn_order(players, rounds=2) == ["1", "3", "1", "3"]


@pytest.mark.asyncio
async def test_interrogation_advances_the_turn_once():
    room_id = "sala-um-avanco"
    reset_seq(room_id)
    main.CONNECTIONS[room_id] = []
    main.ROOMS[room_id] = {
        "phase": "interrogation",
        "game_active": True,
        "current_turn": 0,
        "current_turn_player_id": "1",
        "chat": [],
        "active_interrogation": {
            "interrogator_id": "1",
            "target_id": "2",
            "question": "Onde você estava?",
        },
        "players": [
            {"id": "1", "name": "Ada", "status": "alive"},
            {"id": "2", "name": "Bruno", "status": "alive"},
            {"id": "3", "name": "Carla", "status": "alive"},
        ],
    }
    try:
        await main.submit_interrogation_result(room_id, "2", "Na biblioteca.")
        room = main.ROOMS[room_id]
        assert room["current_turn"] == 0
        assert room["current_turn_player_id"] == "1"
        assert room["phase"] == "resolution"
        assert complete_consumed_turn(room) == "2"
        assert room["current_turn"] == 1
        assert room["phase"] == "turn"
    finally:
        main.ROOMS.pop(room_id, None)
        main.CONNECTIONS.pop(room_id, None)
        reset_seq(room_id)
