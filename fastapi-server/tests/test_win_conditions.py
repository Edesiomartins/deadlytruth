"""Condições de vitória já existentes (F0.9)."""

import pytest

import main


def _room(players):
    return {"players": players}


@pytest.mark.asyncio
async def test_game_continues_while_innocents_outnumber_the_killer():
    room_id = "sala-win-continua"
    main.ROOMS[room_id] = _room([
        {"id": "1", "name": "Ada", "status": "alive", "is_killer": False},
        {"id": "2", "name": "Bruno", "status": "alive", "is_killer": True},
        {"id": "3", "name": "Carla", "status": "alive", "is_killer": False},
    ])
    try:
        result = await main.check_win_conditions(room_id)
    finally:
        main.ROOMS.pop(room_id, None)

    assert result == {"game_ended": False}


@pytest.mark.asyncio
async def test_innocents_win_when_the_killer_is_dead():
    room_id = "sala-win-inocentes"
    main.ROOMS[room_id] = _room([
        {"id": "1", "name": "Ada", "status": "alive", "is_killer": False},
        {"id": "2", "name": "Bruno", "status": "dead", "is_killer": True},
        {"id": "3", "name": "Carla", "status": "alive", "is_killer": False},
    ])
    try:
        result = await main.check_win_conditions(room_id)
    finally:
        main.ROOMS.pop(room_id, None)

    assert result["game_ended"] is True
    assert result["winner"] == "inocentes"
    assert result["killer_id"] == "2"


@pytest.mark.asyncio
async def test_killer_wins_when_alive_killers_reach_alive_innocents():
    room_id = "sala-win-assassino"
    main.ROOMS[room_id] = _room([
        {"id": "1", "name": "Ada", "status": "dead", "is_killer": False},
        {"id": "2", "name": "Bruno", "status": "alive", "is_killer": True},
        {"id": "3", "name": "Carla", "status": "alive", "is_killer": False},
    ])
    try:
        result = await main.check_win_conditions(room_id)
    finally:
        main.ROOMS.pop(room_id, None)

    assert result["game_ended"] is True
    assert result["winner"] == "assassino"
    assert result["killer_id"] == "2"
