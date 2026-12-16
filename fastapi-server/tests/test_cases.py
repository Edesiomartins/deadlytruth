"""Casos prontos e modo relâmpago, sem chamada de IA (1.1)."""

import json

import pytest

from game.cases import (
    SCENARIOS,
    list_prepared_cases,
    mode_rules,
    opening_case_json,
    public_case_text,
    select_prepared_case,
    should_use_ai_case,
    to_public_case,
)
from game.parsing import CaseData


def test_five_scenarios_match_the_case_schema():
    cases = list_prepared_cases()
    assert {case["cenario"] for case in cases} == set(SCENARIOS)
    assert len(cases) == 5
    for case in cases:
        validated = CaseData(**case)
        assert validated.case_id
        assert validated.local_corpo
        assert validated.arma_crime
        assert len(validated.pistas_iniciais) >= 3
        assert validated.culpado_id >= 1


def test_selection_is_deterministic_for_scenario_level_and_player_count():
    first = select_prepared_case("Praia", "Avançado", 4)
    second = select_prepared_case("Praia", "Avançado", 4)
    other = select_prepared_case("Teatro", "Avançado", 4)

    assert first == second
    assert first["cenario"] == "Praia"
    assert first["nivel"] == "Avançado"
    assert len(first["pistas_iniciais"]) == 4
    assert other["cenario"] == "Teatro"
    assert other["case_id"] != first["case_id"]
    assert len(select_prepared_case("Mansão", "Iniciante", 8)["pistas_iniciais"]) == 8


def test_public_case_hides_the_narrative_culprit_and_private_clues():
    public = to_public_case(select_prepared_case("Hotel-Cassino", "Iniciante", 5))

    assert "culpado_id" not in public
    assert "pistas_iniciais" not in public
    assert all("segredo" not in profile for profile in public["jogadores"])


def test_public_case_text_does_not_carry_private_clues_into_shared_lines():
    case = select_prepared_case("Praia", "Iniciante", 4)
    text = public_case_text(case)
    shared = "\n".join(line for line in text.splitlines() if "pista" in line.lower())

    assert case["pistas_iniciais"][0] not in text
    assert case["jogadores"][0]["segredo"] not in text
    assert "culpado_id" not in text
    assert case["pistas_iniciais"][0] not in shared


def test_relampago_lasts_twelve_minutes_and_classic_keeps_the_old_ceiling():
    flash = mode_rules("relampago")
    classic = mode_rules("classico")

    assert flash["game_max_duration"] == 12 * 60
    assert flash["turn_timeout"] == 30
    assert flash["max_rounds"] == 3
    assert classic["game_max_duration"] == 120 * 60
    assert classic["turn_timeout"] == 60
    assert classic["max_rounds"] is None


def test_ai_case_flag_is_ignored_in_relampago():
    assert should_use_ai_case({"mode": "relampago", "use_ai_case": True}) is False
    assert should_use_ai_case({"mode": "classico", "use_ai_case": False}) is False
    assert should_use_ai_case({"mode": "classico", "use_ai_case": True}) is True


@pytest.mark.asyncio
async def test_relampago_opening_does_not_call_the_ai(monkeypatch: pytest.MonkeyPatch):
    async def fail_if_called(prompt_template=None):
        raise AssertionError(f"IA chamada com {prompt_template!r}")

    monkeypatch.setattr("game.ai_text.generate_case", fail_if_called)

    raw = await opening_case_json(
        {"mode": "relampago", "use_ai_case": True},
        cenario="Parque",
        nivel="Intermediário",
        num_jogadores=5,
        prompt="não usar",
    )
    case = json.loads(raw)

    assert case["cenario"] == "Parque"
    assert case["nivel"] == "Intermediário"
    assert len(case["pistas_iniciais"]) == 5
