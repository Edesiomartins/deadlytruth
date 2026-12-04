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
from game.ai_text import ai_generate, generate_case
from game.messaging import broadcast, to_public_players
from game.parsing import (
    CaseData,
    CreateCaseRequest,
    InterrogationRequest,
    extract_json_from_string,
    parse_interrogation_response,
)

@app.get("/")
def root():
    return {"msg": "Servidor Deadly Truth ativo 🦙"}


@app.get("/health")
def health():
    return {"status": "ok", "message": "Servidor rodando"}


def _debug_endpoints_enabled() -> bool:
    """Endpoints de debug só ficam disponíveis fora de produção (ou com DEBUG_ENDPOINTS=true)."""
    if os.getenv("DEBUG_ENDPOINTS", "").lower() == "true":
        return True
    return os.getenv("ENVIRONMENT", "development").lower() != "production"


@app.get("/debug/env")
def debug_env():
    """Endpoint de debug para verificar variáveis de ambiente (desabilitado em produção)"""
    if not _debug_endpoints_enabled():
        raise FastAPIHTTPException(status_code=404, detail="Not Found")
    env_path = Path(__file__).resolve().parents[1] / ".env"
    api_key = os.getenv("OPENROUTER_API_KEY")
    
    return {
        "env_file_exists": env_path.exists(),
        "env_file_path": str(env_path),
        "openrouter_api_key_set": bool(api_key),
        "openrouter_primary_model": os.getenv("OPENROUTER_PRIMARY_MODEL", OPENROUTER_DEFAULT_PRIMARY_MODEL),
        "openrouter_fallback_model": os.getenv("OPENROUTER_FALLBACK_MODEL", OPENROUTER_DEFAULT_FALLBACK_MODEL),
    }


@app.get("/debug/cors")
def debug_cors(request: Request):
    """Endpoint de debug para verificar configuração CORS (desabilitado em produção)"""
    if not _debug_endpoints_enabled():
        raise FastAPIHTTPException(status_code=404, detail="Not Found")
    origin = request.headers.get("origin", "Nenhuma origem enviada")
    return {
        "allowed_origins": allowed_origins,
        "request_origin": origin,
        "origin_allowed": origin in allowed_origins if origin != "Nenhuma origem enviada" else None,
        "allowed_methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        "credentials_allowed": True
    }


@app.get("/room/{room_id}/state")
async def get_room_state(room_id: str):
    """
    Endpoint de recuperação de estado para clientes reconectados.
    Retorna o snapshot do estado da sala persistido no banco.
    """
    try:
        snapshot = get_room_state_snapshot(room_id)
        if not snapshot:
            # Tenta obter da memória
            room = ROOMS.get(room_id)
            if not room:
                return JSONResponse(
                    status_code=404,
                    content={"error": "Sala não encontrada"}
                )
            snapshot = {
                "room_id": room_id,
                "game_active": room.get("game_active", False),
                "current_turn_player_id": room.get("current_turn"),
                "case": room.get("case", {}),
                "players": to_public_players(room.get("players", [])),
                "clues": get_all_clues_list(room_id),
                "recent_chat": room.get("chat", [])[-30:],
            }
        else:
            # Snapshot do banco também precisa ser sanitizado (contém is_killer)
            if isinstance(snapshot, dict) and "players" in snapshot:
                snapshot["players"] = to_public_players(snapshot.get("players", []))
            if isinstance(snapshot, dict):
                snapshot.pop("killer_id", None)
        return JSONResponse(content={"success": True, "state": snapshot})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"error": f"Erro ao recuperar estado: {str(e)[:100]}"}
        )


@app.post("/case/new")
async def create_case(req: CreateCaseRequest):
    """Cria um novo caso criminal"""
    import uuid
    room_id = str(uuid.uuid4())[:8]
    
    prompt = CREATE_CASE_TEMPLATE.format(nivel=req.nivel, cenario=req.cenario)
    # Usa a nova função generate_case
    case_json = await generate_case(prompt)
    
    # Salva o resumo do caso no game_state (alinhado com a dinâmica: todos são suspeitos, um é assassino)
    set_case_summary(room_id, case_json)
    
    # Extrai pistas básicas do texto do caso (linhas que contêm "pista:")
    for line in case_json.splitlines():
        if "pista:" in line.lower() or "pista" in line.lower():
            pista_extraida = line.strip()
            if pista_extraida:
                add_clue(room_id, pista_extraida)
    
    # Usar a função melhorada para extrair JSON com validação Pydantic
    case = extract_json_from_string(case_json, validate_with_pydantic=CaseData)
    
    # Garantir que o case_id, nivel e cenario estejam corretos
    if case.get("case_id") == "ERRO" or not case.get("case_id"):
        case["case_id"] = room_id
    if not case.get("nivel"):
        case["nivel"] = req.nivel
    if not case.get("cenario"):
        case["cenario"] = req.cenario
    
    # Atualiza o game_state com o resumo formatado do caso
    case_summary = f"{case.get('descricao', '')} {case.get('historia', '')}"
    set_case_summary(room_id, case_summary)
    
    # Adiciona evidências do caso ao game_state
    evidencias = case.get("evidencias", [])
    for evidencia in evidencias:
        add_clue(room_id, evidencia)
    
    # Inicializar estrutura de jogo
    ROOMS[room_id] = {
        "room_id": room_id,
        "case": case,
        "chat": [],
        "nivel": req.nivel,
        "cenario": req.cenario,
        "players": [],
        "current_turn": 0,  # Índice do jogador atual
        "game_active": False,
        "turn_start_time": None
    }

    return {
        "room_id": room_id,
        "case": case
    }


@app.post("/case/{room_id}/ask")
async def ask_interrogation(room_id: str, req: InterrogationRequest):
    """Faz uma pergunta a um suspeito"""
    room = ROOMS.get(room_id)
    if not room:
        return {"error": "room_not_found"}
    
    # Pequeno resumo do caso para manter contexto curto
    case_summary = json.dumps(room.get("case", {}))[:2000]
    
    prompt = INTERROGATION_TEMPLATE.format(
        case_summary=case_summary,
        suspeito=req.suspeito,
        pergunta=req.pergunta,
        nivel=room.get("nivel", "Iniciante")
    )
    
    answer = await call_openrouter(
        [
            {"role": "system", "content": SYSTEM_GAME_MASTER},
            {"role": "user", "content": prompt}
        ],
        temperature=0.8,
        max_tokens=500,
        timeout=float(os.getenv("AI_TIMEOUT_SECONDS", "10")),
    )
    if not answer:
        answer = ai_generate(prompt, system=SYSTEM_GAME_MASTER)
    
    # Estrutura a resposta corretamente
    structured_answer = parse_interrogation_response(answer)
    
    # Guarda no histórico
    entry = {
        "suspeito": req.suspeito,
        "pergunta": req.pergunta,
        "resposta": structured_answer.get("resposta", answer),
        "sinais_nao_verbais": structured_answer.get("sinais_nao_verbais", ""),
        "inconsistencias": structured_answer.get("inconsistencias", []),
        "pistas_sugeridas": structured_answer.get("pistas_sugeridas", [])
    }
    room["chat"].append(entry)
    
    # Adiciona pistas sugeridas ao game_state
    pistas_sugeridas = structured_answer.get("pistas_sugeridas", [])
    for pista in pistas_sugeridas:
        add_clue(room_id, pista)
    
    # Broadcast via WebSocket para a sala no contrato canônico v1
    await broadcast(room_id, {
        "type": "interrogation_result",
        "target_id": str(req.suspeito),
        "player": str(req.suspeito),
        "question": req.pergunta,
        "message": structured_answer.get("resposta", answer),
        "details": entry,
    })
    
    return entry


# ======== WebSockets (multiplayer por sala) ========
