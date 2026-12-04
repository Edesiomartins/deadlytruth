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

from app_factory import app
from game.messaging import broadcast, send_ws_event, to_public_players
from routers.ws_session import client_session_loop

@app.websocket("/ws/{room_id}")
async def ws_room(websocket: WebSocket, room_id: str):
    token = websocket.query_params.get("token")
    user_email = None
    user_nickname = None
    if token:
        payload = decode_access_token(token)
        if payload:
            user_email = payload.get("sub")
            # Busca nickname do usuário no banco
            from database import SessionLocal
            from models import User
            db = SessionLocal()
            try:
                user = db.query(User).filter(User.email == user_email).first()
                if user and user.nickname:
                    user_nickname = user.nickname
            finally:
                db.close()

    require_auth_ws = os.getenv("REQUIRE_AUTH_WS", "false").lower() == "true"
    if require_auth_ws and not user_email:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    
    if room_id not in CONNECTIONS:
        CONNECTIONS[room_id] = []
    CONNECTIONS[room_id].append(websocket)
    
    # Inicializa estrutura de jogo se necessário
    if room_id not in ROOMS:
        ROOMS[room_id] = {
            "room_id": room_id,
            "case": {},
            "chat": [],
            "nivel": "Iniciante",
            "cenario": "Hotel-Cassino",
            "players": [],
            "current_turn": 0,
            "game_active": False,
            "turn_start_time": None
        }
    
    # Adiciona jogador à lista (limite de 12 jogadores)
    room = ROOMS[room_id]
    
    # Apelido é só exibição. O id oficial é string estável e a reconexão usa o e-mail.
    player_identifier = str(user_nickname or (user_email.split("@")[0] if user_email else f"Jogador {len(room.get('players', [])) + 1}"))
    logger.info(f"🔌 WebSocket conectado para sala {room_id}, player: {player_identifier}")

    existing_player = find_player_for_session(
        room.get("players", []),
        email=user_email,
        nickname=player_identifier,
    )
    if not existing_player:
        new_id = allocate_player_id(room.get("players", []))
        try:
            numeric_id = int(new_id)
        except ValueError:
            numeric_id = len(room.get("players", [])) + 1
        player_data = {
            "id": new_id,
            "name": str(player_identifier),
            "numeric_id": numeric_id,
            "status": "alive",
            "isBot": False,
            "is_bot": False,
            "is_killer": False,
            "is_connected": True,
            "email": user_email,
        }
        room.setdefault("players", []).append(player_data)
        logger.info(f"✅ Jogador {player_identifier} entrou na sala {room_id} com player_id {new_id}")
    else:
        existing_player["is_connected"] = True
        existing_player["disconnect_time"] = None
        if "numeric_id" not in existing_player:
            try:
                existing_player["numeric_id"] = int(existing_player.get("id"))
            except (TypeError, ValueError):
                existing_player["numeric_id"] = len(room.get("players", []))
        player_data = existing_player
        logger.info(f"🔄 Jogador {player_identifier} reconectado na sala {room_id} com player_id {existing_player.get('id')}")

    connected_player = player_data
    official_id = str(connected_player.get("id"))
    official_player_id = official_id
    CONNECTION_PLAYERS.setdefault(room_id, {})[id(websocket)] = {
        "id": official_id,
        "name": str(connected_player.get("name") or player_identifier),
    }
    register_player(room_id, official_id)
    
    # Notifica todos os jogadores sobre a atualização da lista
    await broadcast(room_id, {
        "type": "players_update",
        "players": to_public_players(room.get("players", [])),
        "new_player": player_identifier
    })
    
    # A partida não começa sozinha. A faixa oficial é 3 a 10 e o início é o comando start.
    # Hello e, em seguida, o snapshot da sala. Reconexão não recebe um segundo game_start.
    hello_event = build_hello_payload(
        room_id=room_id,
        player_id=official_id,
        player_name=str(connected_player.get("name") or player_identifier),
        connection_count=len(CONNECTIONS[room_id]),
        total_players=len(room.get("players", [])),
        case=strip_private_fields(room.get("case") if isinstance(room.get("case"), dict) else {}),
        current_turn_player_id=str(room.get("current_turn_player_id") or get_current_turn(room_id) or ""),
        game_active=bool(room.get("game_active", False)),
        players_list=to_public_players(room.get("players", [])),
        turn_index=room.get("current_turn", 0),
    )
    for join_event in build_join_sequence(
        room,
        official_id,
        hello=hello_event,
        my_clues=(room.get("private_clues") or {}).get(official_id, []),
    ):
        await send_ws_event(websocket, room_id, join_event)

    logger.info(f"✅ Hello e snapshot enviados para {player_identifier} (player_id {official_id})")

    if room.get("game_active") and connected_player and connected_player.get("is_killer") and not connected_player.get("is_bot"):
        await send_ws_event(websocket, room_id, {
            "type": "you_are_killer",
            "player_id": str(connected_player.get("id")),
            "player_name": connected_player.get("name", player_identifier),
            "message": "Você é o ASSASSINO. Elimine os inocentes sem ser condenado.",
            "secret": True,
        })
    
    # Envia atualização de jogadores para sincronizar
    await broadcast(room_id, {
        "type": "players_update",
        "players": to_public_players(room.get("players", [])),
        "new_player": player_identifier
    })

    await client_session_loop(
        websocket, room_id, room, user_email, user_nickname, player_identifier, official_player_id,
    )
