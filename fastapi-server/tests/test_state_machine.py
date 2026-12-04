"""Máquina de estados: transições, pausa do turno e um único avanço (F0.5)."""

from game.state_machine import (
    advance_turn,
    complete_consumed_turn,
    pause_turn_timer,
    should_auto_start,
    transition,
    turn_wait,
    validate_player_count,
)


def test_invalid_transition_does_not_change_phase():
    room = {"phase": "lobby"}

    ok, error = transition(room, "voting")

    assert ok is False
    assert error
    assert room["phase"] == "lobby"


def test_subphase_pauses_turn_timer():
    room = {
        "phase": "turn",
        "turn_deadline": 1_060,
        "current_turn_player_id": "1",
        "game_active": True,
    }

    ok, _error = transition(room, "defense")
    pause_turn_timer(room, now=1_030)

    assert ok is True
    assert room["turn_time_remaining"] == 30
    assert room["turn_timer_paused"] is True
    assert turn_wait(room, now=1_120) == {"mode": "subphase", "timeout": None}


def test_accusation_is_not_cut_by_the_turn_timeout():
    room = {
        "phase": "turn",
        "turn_deadline": 60,
        "current_turn_player_id": "1",
        "game_active": True,
        "players": [
            {"id": "1", "status": "alive"},
            {"id": "2", "status": "alive"},
            {"id": "3", "status": "alive"},
        ],
        "current_turn": 0,
    }
    assert transition(room, "defense")[0] is True
    pause_turn_timer(room, now=10)

    assert turn_wait(room, now=80)["mode"] == "subphase"
    assert transition(room, "voting")[0] is True
    assert turn_wait(room, now=90)["mode"] == "subphase"
    assert transition(room, "resolution")[0] is True
    assert turn_wait(room, now=100)["mode"] == "advance"

    assert complete_consumed_turn(room) == "2"
    assert room["phase"] == "turn"
    assert room["current_turn"] == 1


def test_auto_start_is_disabled_and_player_band_is_three_to_ten():
    assert should_auto_start(12) is False
    assert should_auto_start(6) is False
    assert validate_player_count(2)
    assert validate_player_count(11)
    assert validate_player_count(10) is None
    assert validate_player_count(3) is None
    assert advance_turn({"players": [{"id": "1", "status": "alive"}], "current_turn": 0}) == "1"
