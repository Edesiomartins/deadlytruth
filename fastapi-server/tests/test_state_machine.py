"""Máquina de estados: transições, pausa do turno e um único avanço (F0.5)."""

from game.state_machine import (
    advance_turn,
    complete_consumed_turn,
    opens_new_round,
    pause_turn_timer,
    reset_room_for_new_match,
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


def test_kill_budget_resets_when_the_next_seat_skips_index_zero():
    assert opens_new_round(None, 0) is True
    assert opens_new_round(0, 1) is False
    assert opens_new_round(1, 2) is False
    assert opens_new_round(2, 0) is True
    assert opens_new_round(2, 1) is True


def test_round_budget_returns_after_a_pass_that_skips_a_dead_first_player():
    room = {
        "phase": "turn",
        "current_turn": 2,
        "current_turn_player_id": "3",
        "kills_this_round": 1,
        "round_number": 1,
        "players": [
            {"id": "1", "status": "dead"},
            {"id": "2", "status": "alive"},
            {"id": "3", "status": "alive"},
        ],
    }
    previous = room["current_turn"]
    advance_turn(room)
    assert room["current_turn"] == 1
    assert opens_new_round(previous, room["current_turn"]) is True


def test_a_finished_room_can_start_again_from_lobby():
    room = {
        "phase": "ended",
        "kills_this_round": 1,
        "round_number": 3,
        "turn_consumed": True,
        "active_accusation": {"accused_id": "2"},
        "investigated_rooms": {"1": ["biblioteca"]},
        "private_clues": {"1": ["pista antiga"]},
        "players": [
            {"id": "1", "status": "dead", "is_killer": True},
            {"id": "2", "status": "alive", "is_killer": False},
        ],
    }
    assert transition(room, "intro")[0] is False
    assert room["phase"] == "ended"

    reset_room_for_new_match(room)

    assert room["phase"] == "lobby"
    assert room["kills_this_round"] == 0
    assert room["round_number"] == 0
    assert room["active_accusation"] is None
    assert room["investigated_rooms"] == {}
    assert room["private_clues"] == {}
    assert room["players"][0]["status"] == "alive"
    assert room["players"][0]["is_killer"] is False
    assert transition(room, "intro")[0] is True


def test_auto_start_is_disabled_and_player_band_is_three_to_ten():
    assert should_auto_start(12) is False
    assert should_auto_start(6) is False
    assert validate_player_count(2)
    assert validate_player_count(11)
    assert validate_player_count(10) is None
    assert validate_player_count(3) is None
    assert advance_turn({"players": [{"id": "1", "status": "alive"}], "current_turn": 0}) == "1"
