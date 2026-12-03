import asyncio
import json
from typing import Any

import pytest

import main
from game.protocol import (
    CANONICAL_EVENT_TYPES,
    LEGACY_EVENT_TYPES,
    PROTOCOL_VERSION,
    build_event,
    build_game_start_payload,
    reset_seq,
    wrap_event,
)


EXPECTED_CANONICAL_TYPES = {
    "hello",
    "snapshot",
    "game_start",
    "turn_start",
    "time_update",
    "time_out",
    "player_message",
    "pista",
    "caso",
    "players_update",
    "you_are_killer",
    "player_death",
    "interrogation_started",
    "interrogation_result",
    "interrogation_timeout",
    "accusation_started",
    "voting_started",
    "vote_registered",
    "voting_result",
    "game_end",
    "error",
    "game_starting",
}


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))


def test_canonical_event_types_complete_and_disjoint_from_legacy() -> None:
    assert EXPECTED_CANONICAL_TYPES == set(CANONICAL_EVENT_TYPES)
    assert CANONICAL_EVENT_TYPES.isdisjoint(LEGACY_EVENT_TYPES)


def test_build_event_envelope_and_monotonic_seq_per_room() -> None:
    reset_seq("sala-a")
    reset_seq("sala-b")

    ev1 = build_event("turn_start", {"player_id": "1", "v": 999, "seq": 999, "type": "turno"}, room_id="sala-a")
    ev2 = build_event("time_update", {"turn_time_remaining": 50}, room_id="sala-a")
    ev_other = build_event("hello", {"payload": {"room_id": "sala-b"}}, room_id="sala-b")

    assert ev1["v"] == PROTOCOL_VERSION == 1
    assert ev1["seq"] == 1
    assert ev1["type"] == "turn_start"
    assert ev1["player_id"] == "1"

    assert ev2["v"] == 1
    assert ev2["seq"] == 2
    assert ev2["type"] == "time_update"

    assert ev_other["v"] == 1
    assert ev_other["seq"] == 1
    assert ev_other["type"] == "hello"


@pytest.mark.parametrize("legacy_type", sorted(LEGACY_EVENT_TYPES))
def test_protocol_rejects_legacy_event_types(legacy_type: str) -> None:
    with pytest.raises(ValueError):
        build_event(legacy_type, {"message": "legado"}, room_id="sala-legacy")
    with pytest.raises(ValueError):
        wrap_event("sala-legacy", {"type": legacy_type})


def test_wrap_event_is_idempotent_for_existing_v1_envelope() -> None:
    reset_seq("sala-idem")
    first = build_event("pista", {"text": "Pegada de lama"}, room_id="sala-idem")
    wrapped = wrap_event("sala-idem", first)
    assert wrapped == first
    assert wrapped["seq"] == 1


def test_game_start_payload_is_unified_for_start_and_late_join() -> None:
    players = [
        {"id": "1", "name": "Alice", "numeric_id": 1, "status": "alive", "is_bot": False, "is_killer": True, "email": "a@example.com"},
        {"id": "2", "name": "Bot1", "numeric_id": 2, "status": "alive", "is_bot": True, "is_killer": False},
    ]
    case = {"case_id": "TEST-1", "descricao": "Crime na biblioteca"}

    start_ev = wrap_event(
        "sala-unificada",
        build_game_start_payload(
            case=case,
            players=players,
            current_turn_player_id="1",
            phase="intro",
            late_join=False,
        ),
    )
    late_ev = wrap_event(
        "sala-unificada",
        build_game_start_payload(
            case=case,
            players=players,
            current_turn_player_id="1",
            phase="turn",
            late_join=True,
            message="Você chegou tarde à cena do crime, mas a investigação continua!",
        ),
    )

    required_top_keys = {
        "v",
        "seq",
        "type",
        "status",
        "phase",
        "case",
        "players",
        "current_turn_player_id",
        "game_duration_minutes",
        "timestamp",
        "late_join",
    }
    assert required_top_keys.issubset(start_ev.keys())
    assert required_top_keys.issubset(late_ev.keys())
    assert "payload" not in start_ev
    assert "payload" not in late_ev
    assert start_ev["late_join"] is False
    assert late_ev["late_join"] is True
    assert late_ev["case"] == case
    assert start_ev["case"] == case

    # Garante que campos privados (is_killer, email) nunca vazem nos jogadores do game_start
    for ev in (start_ev, late_ev):
        for p in ev["players"]:
            assert "is_killer" not in p
            assert "email" not in p


@pytest.mark.asyncio
async def test_server_broadcasts_use_only_canonical_v1_events(monkeypatch: pytest.MonkeyPatch) -> None:
    room_id = "sala-teste-protocolo"
    reset_seq(room_id)
    fake_ws = FakeWebSocket()

    # Evita agendar tasks reais de timeout/bots em background durante este teste unitário
    def _noop_create_task(coro):
        coro.close()
        return None

    monkeypatch.setattr(main.asyncio, "create_task", _noop_create_task)

    main.CONNECTIONS[room_id] = [fake_ws]
    main.GAME_EVENTS[room_id] = {
        "player_action_event": asyncio.Event(),
        "current_player": 0,
    }
    main.ROOMS[room_id] = {
        "room_id": room_id,
        "phase": "turn",
        "game_active": True,
        "current_turn": 0,
        "current_turn_player_id": "1",
        "case": {"case_id": "CASE-1", "descricao": "Caso teste"},
        "chat": [],
        "votes": {},
        "active_accusation": None,
        "active_interrogation": None,
        "players": [
            {"id": "1", "name": "Alice", "numeric_id": 1, "status": "alive", "is_bot": False, "isBot": False, "is_killer": False, "is_connected": True, "email": "alice@example.com"},
            {"id": "2", "name": "Bruno", "numeric_id": 2, "status": "alive", "is_bot": False, "isBot": False, "is_killer": True, "is_connected": True, "email": "bruno@example.com"},
            {"id": "3", "name": "Carla", "numeric_id": 3, "status": "alive", "is_bot": False, "isBot": False, "is_killer": False, "is_connected": True, "email": "carla@example.com"},
        ],
    }

    try:
        await main.broadcast_players(room_id)
        await main.broadcast_game_state(room_id)

        interrogation_res = await main.start_interrogation_phase(room_id, "1", "2", "Onde você estava?")
        assert interrogation_res["success"] is True
        await main.submit_interrogation_result(room_id, "2", "Eu estava no corredor.")

        # Reposiciona turno para "1" para testar acusação -> defesa -> votação -> resultado
        main.ROOMS[room_id]["current_turn_player_id"] = "1"
        main.ROOMS[room_id]["phase"] = "turn"

        acc_res = await main.start_accusation(room_id, "1", "3")
        assert acc_res["success"] is True

        def_res = await main.submit_defense(room_id, "3", "Sou inocente!")
        assert def_res["success"] is True

        await main.register_vote(room_id, "1", "inocente")
        await main.register_vote(room_id, "2", "inocente")
        await main.register_vote(room_id, "3", "inocente")

        emitted = fake_ws.sent
        assert len(emitted) >= 9

        emitted_types = [msg["type"] for msg in emitted]
        assert "players_update" in emitted_types
        assert "snapshot" in emitted_types
        assert "interrogation_started" in emitted_types
        assert "interrogation_result" in emitted_types
        assert "accusation_started" in emitted_types
        assert "voting_started" in emitted_types
        assert "vote_registered" in emitted_types
        assert "voting_result" in emitted_types

        # Nenhum evento legado pode aparecer e todos devem ter envelope v1 com seq crescente
        last_seq = 0
        for msg in emitted:
            assert msg.get("v") == PROTOCOL_VERSION == 1
            assert isinstance(msg.get("seq"), int) and msg["seq"] > last_seq
            last_seq = msg["seq"]
            assert msg["type"] in CANONICAL_EVENT_TYPES
            assert msg["type"] not in LEGACY_EVENT_TYPES

            if msg["type"] in {"players_update", "snapshot"}:
                for p in msg.get("players", []):
                    assert "is_killer" not in p
                    assert "email" not in p
    finally:
        main.CONNECTIONS.pop(room_id, None)
        main.ROOMS.pop(room_id, None)
        main.GAME_EVENTS.pop(room_id, None)
        reset_seq(room_id)
