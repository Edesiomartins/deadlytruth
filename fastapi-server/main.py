"""Ponto de entrada do Deadly Truth.

O Procfile sobe com `uvicorn main:app`. A regra do jogo mora nos módulos
de `game/` e `routers/`; este arquivo só reúne o app e os nomes que os
testes importam.
"""

import asyncio
import os

from app_factory import app
from game.ai_text import generate_case
from game.messaging import (
    broadcast,
    broadcast_game_state,
    broadcast_players,
    resolve_player_id,
    send_private_to_player,
)
from game.phases import (
    finish_game,
    register_vote,
    start_accusation,
    start_interrogation_phase,
    submit_defense,
    submit_interrogation_result,
)
from game.rules import check_win_conditions
from game.runtime import CONNECTION_PLAYERS, CONNECTIONS, GAME_TASKS, ROOMS
from openrouter_client import call_openrouter

__all__ = [
    "CONNECTION_PLAYERS",
    "CONNECTIONS",
    "GAME_TASKS",
    "ROOMS",
    "app",
    "asyncio",
    "broadcast",
    "broadcast_game_state",
    "broadcast_players",
    "call_openrouter",
    "check_win_conditions",
    "finish_game",
    "generate_case",
    "register_vote",
    "resolve_player_id",
    "send_private_to_player",
    "start_accusation",
    "start_interrogation_phase",
    "submit_defense",
    "submit_interrogation_result",
]

if __name__ == "__main__":
    import uvicorn  # pyright: ignore[reportMissingImports]

    port = int(os.getenv("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
