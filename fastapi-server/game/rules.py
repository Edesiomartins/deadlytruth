"""Trecho movido de main.py na F0.8. A regra do jogo não muda aqui."""
import asyncio
import json
import logging
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path

import httpx  # pyright: ignore[reportMissingImports]
from dotenv import load_dotenv  # pyright: ignore[reportMissingImports]
from fastapi import FastAPI, HTTPException as FastAPIHTTPException, Request, Response, WebSocket, WebSocketDisconnect, status  # pyright: ignore[reportMissingImports]
from fastapi.exceptions import RequestValidationError  # pyright: ignore[reportMissingImports]
from fastapi.middleware.cors import CORSMiddleware  # pyright: ignore[reportMissingImports]
from fastapi.responses import JSONResponse  # pyright: ignore[reportMissingImports]
from openai import OpenAI  # pyright: ignore[reportMissingImports]
from pydantic import BaseModel  # pyright: ignore[reportMissingImports]
from starlette.exceptions import HTTPException as StarletteHTTPException  # pyright: ignore[reportMissingImports]

from auth_routes import router as auth_router
from auth_utils import decode_access_token
from bot_memory import (
    add_clue_to_bot,
    clear_room_memories,
    init_bot_memory,
    record_bot_statement,
    select_bot_kill_target,
    select_bot_vote,
    should_bot_respond,
    update_suspicion_score,
)
from database import SessionLocal, init_db
from game.payloads import build_game_end_payload, build_turn_start_payload
from game.player_ids import (
    allocate_player_id,
    build_hello_payload,
    find_player_for_session,
    preserve_session_fields,
)
from game.protocol import build_game_start_payload, reset_seq, wrap_event
from game.runtime import CONNECTION_PLAYERS, CONNECTIONS, GAME_TASKS, ROOMS, VALID_PHASES
from game.snapshot import build_join_sequence, build_snapshot, strip_private_fields
from game.state_machine import (
    PAUSING_PHASES,
    advance_turn,
    clear_turn_gate,
    complete_consumed_turn,
    forget_turn_gate,
    get_turn_gate,
    pause_turn_timer,
    signal_turn,
    transition,
    turn_wait,
    validate_player_count,
)
from game.voting_rules import fill_missing_votes
from game_state import (
    add_chat_message,
    add_clue,
    all_votes_in,
    clear_interrogation,
    clear_room_state,
    clear_vote,
    get_accused_player,
    get_all_clues_list,
    get_case_summary,
    get_chat_history,
    get_clues,
    get_current_turn,
    get_killer_id,
    get_player_status,
    get_vote_result,
    is_alive,
    kill_player_state,
    register_player,
    set_case_summary,
    set_current_turn,
    set_killer_id,
    start_interrogation,
    start_vote,
    submit_vote,
)
from models import User
from openrouter_client import (
    OPENROUTER_DEFAULT_FALLBACK_MODEL,
    OPENROUTER_DEFAULT_PRIMARY_MODEL,
    call_openrouter,
)
from persistence_layer import (
    flush_chat_to_db,
    flush_clue_to_db,
    flush_game_end_to_db,
    flush_killer_to_db,
    flush_room_to_db,
    flush_turn_to_db,
    get_room_state_snapshot,
    load_active_rooms,
)
from prompts import CREATE_CASE_TEMPLATE, INTERROGATION_TEMPLATE, SYSTEM_GAME_MASTER
from rate_limiter import check_rate_limit, clear_room_limits

logger = logging.getLogger(__name__)

from game.ai_text import get_openrouter_client
from game.messaging import broadcast, get_alive_players, get_player_by_id, resolve_player_id

def generate_clue_from_murder(victim_name: str, victim_info: dict, case_context: dict) -> str:
    """
    Gera uma pista após um assassinato usando OpenRouter.
    Analisa a morte e gera uma pista contextual.
    """
    try:
        prompt = f"""Você é o Mestre do Jogo 'Deadly Truth'. Um assassinato acabou de ocorrer.

VÍTIMA: {victim_name}
CONTEXTO DO CASO: {case_context.get('descricao', '')} {case_context.get('historia', '')}
LOCAL DO CRIME: {case_context.get('local_corpo', '')}
ARMA DO CRIME: {case_context.get('arma_crime', '')}

Gere UMA pista forense ou investigativa que foi encontrada no corpo ou na cena do crime.
A pista deve ser útil para os investigadores, mas não deve revelar diretamente o assassino.
Seja criativo e misterioso.

Formato: "Pista encontrada: [descrição da pista]"

Exemplo: "Pista encontrada: Fragmentos de tecido vermelho foram encontrados perto do corpo, sugerindo uma luta."

Responda APENAS com a pista, sem explicações adicionais:"""
        
        client = get_openrouter_client()
        model = os.getenv("OPENROUTER_PRIMARY_MODEL", OPENROUTER_DEFAULT_PRIMARY_MODEL)
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_GAME_MASTER},
                {"role": "user", "content": prompt}
            ],
            temperature=0.8,
            max_tokens=500
        )
        
        clue = response.choices[0].message.content.strip()
        # Limpa a resposta
        clue = clue.replace("Pista encontrada:", "").strip()
        if not clue.startswith("Pista encontrada:"):
            clue = f"Pista encontrada: {clue}"
        
        return clue
    except Exception as e:
        logger.exception("Erro ao gerar pista do assassinato: %s", e)
        return f"Pista encontrada: Vestígios de luta foram encontrados na cena do crime."


async def check_win_conditions(room_id: str) -> dict:
    """
    Verifica condições de vitória do jogo.
    Retorna: {"game_ended": bool, "winner": str, "reason": str}
    """
    room = ROOMS.get(room_id)
    if not room:
        return {"game_ended": False}
    
    players = room.get("players", [])
    alive_players = get_alive_players(room)
    alive_killers = [p for p in alive_players if p.get("is_killer")]
    alive_innocents = [p for p in alive_players if not p.get("is_killer")]
    killer = next((p for p in players if isinstance(p, dict) and p.get("is_killer")), None)

    logger.info(
        f"[WIN_CHECK] room={room_id} alive={len(alive_players)} killers={len(alive_killers)} innocents={len(alive_innocents)}"
    )

    if not killer:
        return {"game_ended": False}

    if len(alive_killers) == 0:
        return {
            "game_ended": True,
            "winner": "inocentes",
            "winner_name": "Inocentes",
            "reason": "O assassino foi eliminado.",
            "killer_id": str(killer.get("id")),
            "killer_name": killer.get("name", "Assassino"),
        }

    if len(alive_innocents) == 0:
        return {
            "game_ended": True,
            "winner": "assassino",
            "winner_name": killer.get("name", "Assassino"),
            "reason": "Todos os inocentes foram eliminados.",
            "killer_id": str(killer.get("id")),
            "killer_name": killer.get("name", "Assassino"),
        }

    if len(alive_killers) >= len(alive_innocents):
        return {
            "game_ended": True,
            "winner": "assassino",
            "winner_name": killer.get("name", "Assassino"),
            "reason": "O número de assassinos vivos alcançou o número de inocentes.",
            "killer_id": str(killer.get("id")),
            "killer_name": killer.get("name", "Assassino"),
        }

    return {"game_ended": False}


def is_player_turn(room_id: str, player_identifier: str) -> tuple[bool, str]:
    """
    Verifica se é o turno do jogador.
    Retorna (True, "") se for o turno, (False, mensagem_erro) caso contrário.
    ✅ CORREÇÃO: Validação robusta com IDs normalizados e nunca vazios.
    """
    room = ROOMS.get(room_id)
    if not room:
        return (False, "Sala não encontrada.")
    player_identifier = resolve_player_id(room, player_identifier)
    current_turn_id = room.get("current_turn_player_id") or get_current_turn(room_id)
    if not current_turn_id:
        logger.warning(f"⚠️ current_turn_id está vazio para sala {room_id}")
        return (True, "")  # Se não há turno definido, permite
    
    # ✅ CORREÇÃO: Normalizar para string e validar que não estão vazios
    p_id = str(player_identifier).strip() if player_identifier else ""
    c_id = str(current_turn_id).strip() if current_turn_id else ""
    
    # Validar que não estão vazios
    if not p_id or not c_id:
        logger.warning(f"⚠️ IDs vazios: player_id={p_id}, current_turn={c_id}")
        return (False, f"⛔ Erro: IDs de turno inválidos. (Você: {p_id}, Turno atual: {c_id})")
    
    # Normaliza identificadores para comparação (case-insensitive)
    current_turn_normalized = c_id.lower()
    player_identifier_normalized = p_id.lower()
    
    # Compara diretamente
    if current_turn_normalized == player_identifier_normalized:
        logger.info(f"✅ Validação de turno: {p_id} == {c_id} ? True")
        return (True, "")
    
    logger.info(f"❌ Validação de turno: {p_id} == {c_id} ? False")
    return (False, f"⛔ Não é sua vez. Aguarde o próximo turno. (Turno atual: {c_id}, Você: {p_id})")


async def kill_player(room_id: str, killer_id: str, target_id: str) -> dict:
    """
    Assassina um jogador. Valida se quem chamou é o assassino e se é seu turno.
    Usa game_state para controle centralizado.
    
    Returns: {"success": bool, "message": str, "clue": str}
    """
    room = ROOMS.get(room_id)
    if not room:
        return {"success": False, "message": "Sala não encontrada"}
    killer_id = resolve_player_id(room, killer_id)
    target_id = resolve_player_id(room, target_id)
    
    # 🔒 Verifica se é o assassino usando game_state
    killer_id_from_state = get_killer_id(room_id)
    if killer_id_from_state and killer_id != killer_id_from_state:
        # Tenta encontrar pelo nome também
        players = room.get("players", [])
        killer_found = False
        for p in players:
            if isinstance(p, dict) and p.get("is_killer") and (p.get("name") == killer_id or p.get("id") == killer_id):
                killer_found = True
                break
        if not killer_found:
            return {"success": False, "message": "Apenas o assassino pode matar"}
    
    # ⏳ Verifica turno usando game_state
    current_turn_id = get_current_turn(room_id)
    if current_turn_id and killer_id != current_turn_id:
        # Verifica também pelo nome
        players = room.get("players", [])
        current_player = None
        for p in players:
            if isinstance(p, dict):
                player_name = p.get("name", "")
                if player_name == current_turn_id or p.get("id") == current_turn_id:
                    current_player = p
                    break
        
        if current_player and current_player.get("name") != killer_id:
            return {"success": False, "message": "Não é o seu turno"}
    
    # ☠️ Verifica se o alvo está vivo usando game_state
    if not is_alive(room_id, target_id):
        return {"success": False, "message": "Este jogador já está morto"}
    
    players = room.get("players", [])
    target = get_player_by_id(room, target_id)
    
    if not target:
        return {"success": False, "message": "Alvo não encontrado"}
    
    if target.get("is_killer"):
        return {"success": False, "message": "O assassino não pode se matar"}
    
    # Verifica limite de mortes por rodada (1 morte por rodada)
    kills_this_round = room.get("kills_this_round", 0)
    if kills_this_round >= 1:
        return {"success": False, "message": "Limite de 1 morte por rodada atingido"}
    
    # 💀 Mata o jogador (atualiza tanto no room quanto no game_state)
    target["status"] = "dead"
    kill_player_state(room_id, target_id)  # Atualiza game_state
    room["kills_this_round"] = kills_this_round + 1
    
    # Gera pista após a morte
    case_data = room.get("case", {})
    clue = generate_clue_from_murder(
        target.get("name", "Jogador"),
        target,
        case_data
    )
    
    # Adiciona pista ao game_state e propaga para a memória dos bots
    add_clue(room_id, clue)
    for p in players:
        if isinstance(p, dict) and (p.get("is_bot") or p.get("isBot")):
            add_clue_to_bot(room_id, p.get("name"), clue)
    
    # Anuncia a morte publicamente
    death_message = f"💀 {target.get('name', 'Jogador')} foi encontrado morto!"
    
    await broadcast(room_id, {
        "type": "player_death",
        "victim_id": str(target_id),
        "victim": target.get("name", "Jogador"),
        "message": death_message,
        "clue": clue
    })
    
    # Envia pista como mensagem separada tipo "pista"
    await broadcast(room_id, {
        "type": "pista",
        "text": clue
    })
    
    # Adiciona mensagem ao chat
    room.setdefault("chat", []).append({
        "player": "Sistema",
        "text": death_message,
        "timestamp": datetime.now().isoformat()
    })
    
    add_chat_message(room_id, "Sistema", death_message)
    add_chat_message(room_id, "Sistema", clue)
    
    # Sistema de análise de comportamento (opcional)
    # analyze_bot_behavior(room_id, killer_id, target_id)
    
    # Verifica condições de vitória
    win_check = await check_win_conditions(room_id)
    if win_check.get("game_ended"):
        from game.phases import finish_game
        await finish_game(room_id, win_check)
    
    return {
        "success": True,
        "message": death_message,
        "clue": clue,
        "victim": target.get("name", "Jogador")
    }

