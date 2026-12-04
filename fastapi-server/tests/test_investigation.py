"""Investigar um cômodo usa tabela fixa e a seed da sala (1.3)."""

import pytest

from game.investigation import apply_investigation, draw_clue, load_scenario, places_for_snapshot, room_seed
from game.state_machine import can_investigate


def test_each_scenario_has_at_least_five_rooms():
    names = ["Hotel-Cassino", "Mansão", "Praia", "Parque", "Teatro"]
    assert len(names) == 5
    for name in names:
        places = load_scenario(name)["comodos"]
        assert len(places) >= 5
        for place in places:
            kinds = {clue["kind"] for clue in place["pistas"]}
            assert {"verdadeira", "falsa", "ruido"} <= kinds


def test_same_seed_draws_the_same_clue_and_does_not_call_ai(monkeypatch: pytest.MonkeyPatch):
    async def fail_if_called(*_args, **_kwargs):
        raise AssertionError("IA não entra na investigação")

    monkeypatch.setattr("game.ai_text.generate_case", fail_if_called)
    seed = room_seed("sala-geral")
    first = draw_clue("Teatro", "palco", seed, 1)
    second = draw_clue("Teatro", "palco", seed, 1)
    assert first == second
    assert first["text"]


def test_second_visit_in_the_same_round_gives_no_new_clue():
    room = {
        "room_id": "sala-geral",
        "phase": "turn",
        "cenario": "Mansão",
        "current_turn_player_id": "1",
        "round_number": 1,
        "seed": 99,
        "players": [{"id": "1", "name": "Ada", "status": "alive"}],
    }
    first = apply_investigation(room, "1", "biblioteca")
    second = apply_investigation(room, "1", "biblioteca")

    assert first["success"] is True
    assert first["clue"]
    assert second["success"] is True
    assert second["clue"] is None
    assert second["repeated"] is True
    assert room["private_clues"]["1"] == [first["clue"]]


def test_new_round_clears_room_availability():
    room = {
        "cenario": "Mansão",
        "round_number": 1,
        "investigated_rooms": {"1": ["biblioteca", "salao", "quarto", "jardim", "porao"]},
    }
    marked = places_for_snapshot(room)
    assert all(place["investigated"] for place in marked)

    room["round_number"] = 2
    fresh = places_for_snapshot(room)
    assert fresh
    assert all(place["investigated"] is False for place in fresh)


def test_investigation_requires_turn_phase_and_a_living_actor():
    room = {
        "phase": "defense",
        "current_turn_player_id": "1",
        "players": [{"id": "1", "status": "alive"}],
    }
    assert can_investigate(room, "1")[0] is False
    room["phase"] = "turn"
    room["players"][0]["status"] = "dead"
    assert can_investigate(room, "1")[0] is False
    room["players"][0]["status"] = "alive"
    assert apply_investigation(room, "2", "salao")["success"] is False
