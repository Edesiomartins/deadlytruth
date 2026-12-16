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

async def send_ws_event(websocket: WebSocket, room_id: str, message: dict):
    """Envia uma mensagem WebSocket privada no envelope canônico v1 (`v`, `seq`, `type`)."""
    envelope = wrap_event(room_id, message)
    await websocket.send_text(json.dumps(envelope))


async def broadcast(room_id: str, message: dict):
    """Envia mensagem no envelope canônico v1 para todos os WebSockets conectados na sala."""
    envelope = wrap_event(room_id, message)
    serialized = json.dumps(envelope)
    for ws in CONNECTIONS.get(room_id, []):
        try:
            await ws.send_text(serialized)
        except Exception as e:
            logger.warning("Falha ao enviar para WebSocket: %s", e)


# ======== Sanitização de dados (anticheat) ========
# Campos que NUNCA podem ser enviados em broadcast: revelam o assassino
# ou expõem dados pessoais (email) de outros jogadores.
_PRIVATE_PLAYER_FIELDS = {"is_killer", "email", "killer_id"}


def to_public_player(player) -> dict:
    """Retorna versão pública de um jogador, sem campos sensíveis (is_killer, email)."""
    if not isinstance(player, dict):
        return {"id": str(player), "name": str(player)}
    return {k: v for k, v in player.items() if k not in _PRIVATE_PLAYER_FIELDS}


def to_public_players(players) -> list:
    """Sanitiza uma lista de jogadores para broadcast."""
    return [to_public_player(p) for p in (players or [])]


async def broadcast_players(room_id: str):
    """Envia lista atualizada de jogadores para todos os conectados na sala"""
    room = ROOMS.get(room_id)
    if not room:
        return
    
    # Pega a lista de jogadores da sala e do game_state
    players_list = room.get("players", [])
    
    # Formata a lista para enviar
    formatted_players = []
    for p in players_list:
        if isinstance(p, dict):
            player_id = p.get("id") or p.get("name") or "Jogador"
            player_status = get_player_status(room_id, player_id)
            formatted_players.append({
                "id": str(player_id),
                "name": p.get("name") or player_id,
                "nickname": p.get("name") or player_id,
                "numeric_id": p.get("numeric_id"),
                "status": player_status if player_status != "unknown" else p.get("status", "alive"),
                "is_alive": (player_status if player_status != "unknown" else p.get("status", "alive")) == "alive",
                "isBot": p.get("isBot") or p.get("is_bot", False),
                "is_bot": p.get("isBot") or p.get("is_bot", False),
                "is_connected": p.get("is_connected", True),
            })
    
    # Envia para todos no evento canônico players_update
    await broadcast(room_id, {
        "type": "players_update",
        "players": formatted_players
    })


def normalize_players(players):
    """Normaliza jogadores em uma estrutura única e usa id string como identificador oficial."""
    normalized = []
    seen_ids = set()
    for index, raw in enumerate(players or [], start=1):
        if isinstance(raw, dict):
            numeric_id = raw.get("numeric_id") or raw.get("id") or index
            try:
                numeric_id = int(numeric_id)
            except (TypeError, ValueError):
                numeric_id = index
            player_id = str(raw.get("id") or numeric_id)
            if not player_id.strip():
                player_id = str(index)
            if player_id in seen_ids:
                player_id = str(index)
            name = str(raw.get("name") or raw.get("nickname") or f"Jogador {numeric_id}")
            status_value = raw.get("status", "alive")
            status_value = "dead" if status_value == "dead" else "alive"
            is_bot = bool(raw.get("is_bot") or raw.get("isBot"))
            is_connected = bool(raw.get("is_connected", not is_bot))
        else:
            numeric_id = index
            player_id = str(index)
            name = str(raw or f"Jogador {index}")
            status_value = "alive"
            is_bot = False
            is_connected = True

        seen_ids.add(player_id)
        normalized.append({
            "id": player_id,
            "name": name,
            "numeric_id": numeric_id,
            "status": status_value,
            "is_bot": is_bot,
            "isBot": is_bot,
            "is_killer": bool(raw.get("is_killer", False)) if isinstance(raw, dict) else False,
            "is_connected": is_connected,
            "email": raw.get("email") if isinstance(raw, dict) else None,
        })
    return normalized


def get_alive_players(room):
    return [p for p in room.get("players", []) if isinstance(p, dict) and p.get("status") == "alive"]


def get_player_by_id(room, player_id):
    player_id = str(player_id)
    return next((p for p in room.get("players", []) if str(p.get("id")) == player_id), None)


def resolve_player_id(room, identifier):
    """Resolve o id oficial. Apelido ambíguo não escolhe outro jogador."""
    if identifier is None:
        return ""
    ident = str(identifier)
    players = [p for p in room.get("players", []) if isinstance(p, dict)]
    by_id = [p for p in players if str(p.get("id")) == ident]
    if len(by_id) == 1:
        return str(by_id[0].get("id"))
    by_alias = [
        p for p in players
        if ident in {str(p.get("name")), str(p.get("numeric_id"))}
    ]
    if len(by_alias) == 1:
        return str(by_alias[0].get("id"))
    return ident


def set_phase(room_id, phase):
    """Muda a fase só se a transição for válida. Subfase pausa o timer e acorda o orquestrador."""
    room = ROOMS.get(room_id)
    if not room:
        return False
    if phase not in VALID_PHASES:
        logger.error("[GAME_PHASE] room=%s fase desconhecida: %s", room_id, phase)
        return False
    ok, error = transition(room, phase)
    if not ok:
        logger.error("[GAME_PHASE] room=%s %s", room_id, error)
        return False
    if phase in PAUSING_PHASES:
        pause_turn_timer(room, time.time())
        signal_turn(room_id, phase)
    logger.info(f"[GAME_PHASE] room={room_id} phase={phase}")
    return True


async def broadcast_game_state(room_id):
    """Envia um snapshot personalizado para cada conexão (sem segredos de terceiros)."""
    room = ROOMS.get(room_id)
    if not room:
        return
    from game.private_clues import clues_for_player
    mapping = CONNECTION_PLAYERS.get(room_id, {})
    for ws in list(CONNECTIONS.get(room_id, [])):
        conn = mapping.get(id(ws), {})
        player_id = str(conn.get("id") or "")
        snapshot = build_snapshot(room, player_id, my_clues=clues_for_player(room, player_id))
        try:
            await ws.send_text(json.dumps(wrap_event(room_id, snapshot)))
        except Exception:
            logger.warning("Falha ao enviar snapshot para a sala %s", room_id)


async def send_private_to_player(room_id, player_id, message):
    """Entrega mensagem privada a humanos conectados cujo nome/id mapeia para player_id."""
    room = ROOMS.get(room_id)
    if not room:
        return
    target = get_player_by_id(room, player_id)
    target_names = {str(player_id)}
    if target:
        target_names.add(str(target.get("name")))
    envelope = wrap_event(room_id, message)
    serialized = json.dumps(envelope)
    for ws in CONNECTIONS.get(room_id, []):
        conn = CONNECTION_PLAYERS.get(room_id, {}).get(id(ws), {})
        if str(conn.get("id")) in target_names or str(conn.get("name")) in target_names:
            try:
                await ws.send_text(serialized)
            except Exception:
                pass


def _player_public_name(room, player_id):
    player = get_player_by_id(room, player_id)
    return player.get("name", str(player_id)) if player else str(player_id)


async def send_private_message(room_id: str, player_id: str, message: dict):
    """Envia mensagem só ao socket do jogador. Não faz broadcast."""
    await send_private_to_player(room_id, player_id, message)

