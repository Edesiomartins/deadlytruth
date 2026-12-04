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

from game.messaging import broadcast
from game.rules import check_win_conditions

async def advance_turn_on_disconnect(room_id: str):
    """
    Acorda o loop de jogo quando o jogador da vez se desconecta.
    """
    logger.info(f"🔌 Acordando loop de jogo após desconexão na sala {room_id}")
    signal_turn(room_id, "disconnect")


async def check_and_process_vote_results(room_id: str):
    """
    Verifica se todos os votos foram coletados e apura o resultado.
    Evita travamentos chamando centralizadamente para bots e humanos.
    """
    room = ROOMS.get(room_id)
    if not room:
        return
        
    accused = get_accused_player(room_id)
    if not accused:
        return
        
    players = room.get("players", [])
    alive_players = [p for p in players if isinstance(p, dict) and p.get("status") != "dead"]
    alive_identifiers = []
    for p in alive_players:
        if isinstance(p, dict):
            pid = p.get("id") or p.get("name")
            if pid:
                alive_identifiers.append(pid)
                
    if all_votes_in(room_id, alive_identifiers):
        culpa, inoc = get_vote_result(room_id)
        killer_id = get_killer_id(room_id)
        
        resultado_msg = f"🗳️ Votação encerrada: {culpa} votaram 'culpado', {inoc} votaram 'inocente'."
        
        # Se maioria votou 'culpado'
        if culpa > inoc:
            if accused == killer_id:
                resultado_msg += f"\n🎉 O assassino era {accused}! Os inocentes venceram!"
                await broadcast(room_id, {
                    "type": "game_end",
                    "winner": "inocentes",
                    "winner_name": "Inocentes",
                    "reason": f"Descobriram que {accused} era o assassino!",
                    "accused": accused,
                    "was_killer": True
                })
                room["game_active"] = False
                clear_room_state(room_id)
            else:
                resultado_msg += f"\n❌ {accused} era inocente e foi eliminado. O jogo continua..."
                
                # Elimina o jogador no estado
                kill_player_state(room_id, accused)
                for p in room.get("players", []):
                    if isinstance(p, dict) and (str(p.get("id")) == str(accused) or str(p.get("name")) == str(accused)):
                        p["status"] = "dead"
                        
                # Avisa a todos sobre a eliminação
                await broadcast(room_id, {
                    "type": "player_death",
                    "victim": accused,
                    "message": f"💀 {accused} foi eliminado pelo tribunal (era inocente)!",
                    "clue": "Nenhuma pista adicional gerada pelo erro do tribunal."
                })
                
                await broadcast(room_id, {
                    "type": "voting_result",
                    "accused_id": str(accused),
                    "guilty_votes": culpa,
                    "innocent_votes": inoc,
                    "abstentions": 0,
                    "was_killer": False,
                    "message": resultado_msg,
                })
                clear_vote(room_id)
                
                # Verifica condições de vitória após eliminação
                win_check = await check_win_conditions(room_id)
                if win_check.get("game_ended"):
                    await broadcast(room_id, {
                        "type": "game_end",
                        "winner": win_check.get("winner"),
                        "winner_name": win_check.get("winner_name"),
                        "reason": win_check.get("reason")
                    })
                    room["game_active"] = False
        else:
            resultado_msg += "\n🔄 A maioria votou 'inocente'. O jogo continua..."
            await broadcast(room_id, {
                "type": "voting_result",
                "accused_id": str(accused),
                "guilty_votes": culpa,
                "innocent_votes": inoc,
                "abstentions": 0,
                "was_killer": False,
                "message": resultado_msg,
            })
            clear_vote(room_id)
            
        add_chat_message(room_id, "Sistema", resultado_msg)
        room.setdefault("chat", []).append({
            "player": "Sistema",
            "text": resultado_msg,
            "timestamp": datetime.now().isoformat()
        })
        
        logger.info(f"🗳️ Votação concluída na sala {room_id}. O orquestrador avança o turno uma vez.")
        signal_turn(room_id, "legacy-vote")


async def process_bot_votes(room_id: str):
    """
    Bots votam automaticamente após 2 segundos de uma votação iniciada.
    Bots votam estrategicamente baseados em memórias/suspeita.
    """
    await asyncio.sleep(2)  # Aguarda 2 segundos
    
    room = ROOMS.get(room_id)
    if not room:
        return
    
    accused = get_accused_player(room_id)
    if not accused:
        return  # Nenhuma votação em andamento
    
    players = room.get("players", [])
    alive_players = [p for p in players if isinstance(p, dict) and p.get("status") != "dead"]
    
    for player in alive_players:
        if isinstance(player, dict):
            is_bot = player.get("isBot", False) or player.get("is_bot", False)
            player_id = str(player.get("id") or player.get("name", ""))
            
            if is_bot and is_alive(room_id, player_id):
                try:
                    bot_is_killer = player.get("is_killer") or player.get("isKiller", False)
                    # Incrementa suspeição no acusado para bots inocentes (pressão social)
                    if not bot_is_killer:
                        update_suspicion_score(room_id, player_id, accused, 0.15)
                    
                    # Decide o voto inteligentemente via select_bot_vote
                    vote = select_bot_vote(
                        room_id=room_id,
                        bot_name=player_id,
                        accused=accused,
                        bot_is_killer=bot_is_killer,
                        alive_players=[p.get("name") for p in alive_players if isinstance(p, dict)]
                    )
                    
                    # Registra o voto
                    submit_vote(room_id, player_id, vote)
                    
                    # Notifica sobre o voto do bot
                    await broadcast(room_id, {
                        "type": "vote_registered",
                        "player_id": str(player_id),
                        "player_name": player.get("name", "Bot"),
                        "vote": vote,
                        "message": f"🤖 {player.get('name', 'Bot')} votou: {vote}"
                    })
                    
                    logger.info(f"Bot {player_id} votou {vote} na votação de {accused}")
                except Exception as e:
                    logger.error(f"Erro ao processar voto do bot {player_id}: {e}")
                    
    # Apura resultados da votação
    await check_and_process_vote_results(room_id)

