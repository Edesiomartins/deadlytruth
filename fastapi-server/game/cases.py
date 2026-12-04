"""Casos prontos e regras de duração.

O caminho padrão de abertura não chama a IA. O modo relâmpago nunca chama.
`culpado_id` fica só no caso completo, fora dos broadcasts.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

SCENARIOS: tuple[str, ...] = (
    "Hotel-Cassino",
    "Mansão",
    "Praia",
    "Parque",
    "Teatro",
)

_CASES_DIR = Path(__file__).resolve().parents[2] / "content" / "cases"

RELAMPAGO = "relampago"
CLASSICO = "classico"


def mode_rules(mode: str | None) -> dict[str, Any]:
    """Tempos oficiais. Relâmpago: 30 s por turno, 3 rodadas, 12 minutos."""
    if mode == RELAMPAGO:
        return {
            "mode": RELAMPAGO,
            "turn_timeout": 30,
            "max_rounds": 3,
            "game_max_duration": 12 * 60,
        }
    return {
        "mode": CLASSICO,
        "turn_timeout": 60,
        "max_rounds": None,
        "game_max_duration": 120 * 60,
    }


def should_use_ai_case(room: dict[str, Any] | None) -> bool:
    """A IA de caso só roda no clássico, e só com a flag explícita ligada."""
    room = room or {}
    if room.get("mode") == RELAMPAGO:
        return False
    return bool(room.get("use_ai_case"))


def public_case_text(case: dict[str, Any] | None) -> str:
    """Texto do caso já sem culpado narrativo, segredos e pistas iniciais."""
    return json.dumps(to_public_case(case), ensure_ascii=False, indent=2)


def to_public_case(case: dict[str, Any] | None) -> dict[str, Any]:
    """Tira do caso público o culpado narrativo, segredos e pistas iniciais."""
    if not isinstance(case, dict):
        return {}
    public = {key: value for key, value in case.items() if key not in {"culpado_id", "pistas_iniciais"}}
    players = []
    for profile in public.get("jogadores") or []:
        if isinstance(profile, dict):
            players.append({key: value for key, value in profile.items() if key != "segredo"})
        else:
            players.append(profile)
    public["jogadores"] = players
    return public


@lru_cache(maxsize=1)
def _load_catalog() -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for path in sorted(_CASES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        catalog[str(data.get("cenario"))] = data
    return catalog


def list_prepared_cases() -> list[dict[str, Any]]:
    return [json.loads(json.dumps(case)) for case in _load_catalog().values()]


def select_prepared_case(cenario: str, nivel: str, num_jogadores: int) -> dict[str, Any]:
    """Mesmo cenário, nível e número de jogadores devolvem o mesmo caso."""
    catalog = _load_catalog()
    source = catalog.get(cenario) or catalog.get("Mansão") or next(iter(catalog.values()))
    case = json.loads(json.dumps(source))
    case["cenario"] = cenario if cenario in catalog else case.get("cenario")
    case["nivel"] = nivel or case.get("nivel") or "Iniciante"
    count = max(1, int(num_jogadores))
    clues = [str(clue) for clue in case.get("pistas_iniciais") or []]
    if not clues:
        clues = [str(item) for item in case.get("evidencias") or ["Nenhuma pista inicial."]]
    if len(clues) < count:
        extras = []
        index = 0
        while len(clues) + len(extras) < count:
            extras.append(clues[index % len(clues)])
            index += 1
        clues = clues + extras
    case["pistas_iniciais"] = clues[:count]
    return case


async def opening_case_json(
    room: dict[str, Any] | None,
    *,
    cenario: str,
    nivel: str,
    num_jogadores: int,
    prompt: str,
) -> str:
    """JSON do caso de abertura. Sem IA, salvo flag explícita no modo clássico."""
    if not should_use_ai_case(room):
        case = select_prepared_case(cenario, nivel, num_jogadores)
        return json.dumps(case, ensure_ascii=False)
    from game.ai_text import generate_case

    generated = await generate_case(prompt)
    if not generated:
        case = select_prepared_case(cenario, nivel, num_jogadores)
        return json.dumps(case, ensure_ascii=False)
    return generated
