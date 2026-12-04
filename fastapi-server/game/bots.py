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

from game.ai_text import _generate_bot_text, _get_bot_ai_memory, _select_local_fallback
from game.messaging import broadcast, get_player_by_id

async def process_bot_turn(room_id: str, current_turn: int, current_player: dict):
    """
    Processa o turno de um bot.
    - Gera resposta usando IA e a registra em sua memória.
    - Envia para todos os jogadores.
    """
    if room_id not in ROOMS:
        return
    
    room = ROOMS[room_id]
    room["room_id"] = room_id
    bot_name = current_player.get("name", "Bot")
    bot_id = str(current_player.get("id") or bot_name)
    
    # Aguarda 2-4 segundos para parecer natural
    await asyncio.sleep(random.uniform(2, 4))
    
    # Prepara o contexto completo para o bot (com todas as pistas acumuladas)
    case_data = room.get("case", {})
    context = {
        "room_id": room_id,
        "case_description": case_data.get("descricao", ""),
        "case_history": case_data.get("historia", ""),
        "case_location": case_data.get("local_corpo", ""),
        "case_weapon": case_data.get("arma_crime", ""),
        "chat_history": room.get("chat", []),
        "evidences": get_all_clues_list(room_id),
        "suspects": case_data.get("suspeitos", [])
    }
    
    # Gera resposta do bot usando OpenRouter
    bot_response, ai_meta = await _generate_bot_text(current_player, room, context=context, purpose="reply")
    
    # Registra declaração do bot para consistência e evitar contradições
    record_bot_statement(room_id, bot_name, bot_response, context="turn_speech")
    
    # Adiciona a mensagem ao chat (sem indicar que é bot)
    message = {
        "player": bot_name,
        "text": bot_response,
        "timestamp": datetime.now().isoformat()
    }
    room.setdefault("chat", []).append(message)
    add_chat_message(room_id, bot_name, bot_response)
    
    # Verifica se o bot está morto
    bot_status = get_player_status(room_id, bot_id)
    is_bot_dead = bot_status == "dead"
    
    # Envia para todos os jogadores conectados (como mensagem normal de suspeito)
    await broadcast(room_id, {
        "type": "player_message",  # Trata como mensagem normal
        "player": bot_name,
        "message": bot_response,
        "dead": is_bot_dead,
        "ai_source": ai_meta.get("source"),
        "ai_model": ai_meta.get("model")
    })


async def process_bot_interrogation_reply(room_id: str, bot_name: str, question: str):
    """Gera resposta de interrogatório para o bot usando a API da IA e limpa o estado de interrogatório."""
    # Pausa dramática para parecer mais natural (1.5 a 3 segundos)
    await asyncio.sleep(random.uniform(1.5, 3.0))
    
    room = ROOMS.get(room_id)
    if not room:
        return
    room["room_id"] = room_id
        
    case_data = room.get("case", {})
    context = {
        "case_description": case_data.get("descricao", ""),
        "case_history": case_data.get("historia", ""),
        "case_location": case_data.get("local_corpo", ""),
        "case_weapon": case_data.get("arma_crime", ""),
        "chat_history": room.get("chat", []),
        "evidences": get_all_clues_list(room_id),
        "suspects": case_data.get("suspeitos", [])
    }
    
    bot_info = get_player_by_id(room, bot_name)
    if not bot_info:
        for p in room.get("players", []):
            if isinstance(p, dict) and p.get("name") == bot_name:
                bot_info = p
                break
            
    bot_is_killer = bot_info.get("is_killer", False) if bot_info else False
    bot_display_name = bot_info.get("name", bot_name) if bot_info else bot_name
    from game.phases import submit_interrogation_result

    try:
        full_reply, ai_meta = await _generate_bot_text(
            bot_info or {"id": bot_name, "name": bot_display_name, "is_killer": bot_is_killer},
            room,
            question=f"Você está sendo interrogado. Pergunta recebida: {question}",
            context={**context, "phase": "interrogation"},
            purpose="interrogation",
        )
        sinais = ""
        
        # Se for o assassino e a IA não gerou sinais nervosos, insere por padrão para dar pistas
        if bot_is_killer and (not sinais or "não" in sinais.lower() or "nenhum" in sinais.lower()):
            sinais = "Desvia o olhar com inquietação e limpa o suor das mãos."
            
        if bot_is_killer and "ação" not in full_reply.lower() and "olhar" not in full_reply.lower():
            full_reply += " *(Desvia o olhar por um instante antes de responder.)*"
            
        # Registra na consistência do bot
        record_bot_statement(room_id, bot_display_name, full_reply, context="interrogation_reply")
        await submit_interrogation_result(room_id, str(bot_info.get("id") if bot_info else bot_name), full_reply, metadata=ai_meta)
        
    except Exception as e:
        logger.error(f"❌ Erro no interrogatório do bot {bot_name}: {e}")
        memory = _get_bot_ai_memory(room_id, bot_display_name)
        fallback_reply = _select_local_fallback(bot_display_name, {**context, "room_id": room_id, "phase": "interrogation"}, memory, is_killer=bot_is_killer)
        await submit_interrogation_result(
            room_id,
            str(bot_info.get("id") if bot_info else bot_name),
            fallback_reply,
            metadata={"source": "local_fallback", "model": None, "reason": str(e)},
        )

