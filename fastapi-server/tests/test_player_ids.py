"""player_id oficial é uma string estável (F0.7)."""

import main
from game.player_ids import (
    allocate_player_id,
    build_hello_payload,
    find_player_for_session,
    preserve_session_fields,
)


def test_same_nickname_gets_distinct_ids_and_actions_do_not_cross():
    players = []
    first_id = allocate_player_id(players)
    players.append({"id": first_id, "name": "Alex", "email": "a@example.com", "numeric_id": 1})
    second_id = allocate_player_id(players)
    players.append({"id": second_id, "name": "Alex", "email": "b@example.com", "numeric_id": 2})

    assert first_id != second_id
    assert find_player_for_session(players, email="a@example.com", nickname="Alex")["id"] == first_id
    assert find_player_for_session(players, email="b@example.com", nickname="Alex")["id"] == second_id

    room = {"players": players}
    assert main.resolve_player_id(room, first_id) == first_id
    assert main.resolve_player_id(room, second_id) == second_id
    assert main.resolve_player_id(room, "Alex") not in {first_id, second_id}


def test_reconnect_with_same_email_keeps_player_id():
    players = [{"id": "4", "name": "Antigo", "email": "ada@example.com", "numeric_id": 4}]

    found = find_player_for_session(players, email="ADA@example.com", nickname="Novo apelido")

    assert found is not None
    assert found["id"] == "4"
    assert find_player_for_session(players, email="outra@example.com", nickname="Antigo") is None


def test_start_roster_keeps_email_so_reconnect_finds_the_same_id():
    previous = [{"id": "4", "name": "Ada", "email": "ada@example.com"}]
    incoming = [{"id": "4", "name": "Ada", "status": "alive"}]

    merged = preserve_session_fields(previous, incoming)

    assert merged[0]["email"] == "ada@example.com"
    assert find_player_for_session(merged, email="ada@example.com", nickname="Ada")["id"] == "4"


def test_hello_sends_string_ids_and_not_the_list_index():
    hello = build_hello_payload(
        room_id="sala",
        player_id="7",
        player_name="Ada",
        connection_count=2,
        total_players=3,
        case={"case_id": "C"},
        current_turn_player_id="3",
        game_active=True,
        players_list=[{"id": "7", "name": "Ada"}],
        turn_index=0,
    )

    assert hello["type"] == "hello"
    assert hello["player_id"] == "7"
    assert isinstance(hello["payload"]["player_id"], str)
    assert hello["payload"]["player_name"] == "Ada"
    assert hello["payload"]["current_turn_player_id"] == "3"
    assert "current_turn" not in hello["payload"]
    assert hello["current_turn_player_id"] == "3"
