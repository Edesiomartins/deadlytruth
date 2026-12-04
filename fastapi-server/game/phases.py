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

from game.ai_text import generate_bot_defense, generate_bot_vote
from game.bots import process_bot_interrogation_reply
from game.messaging import _player_public_name, broadcast, get_alive_players, get_player_by_id, set_phase
from game.rules import check_win_conditions

async def advance_to_next_alive_player(room_id: str):
    """Marca o turno como consumido. Quem move o índice é o orquestrador."""
    room = ROOMS.get(room_id)
    if not room:
        return
    room["turn_consumed"] = True
    signal_turn(room_id, "advance")


async def finish_game(room_id: str, result: dict):
    room = ROOMS.get(room_id)
    if not room:
        return
    killer = next((p for p in room.get("players", []) if isinstance(p, dict) and p.get("is_killer")), None)
    payload = build_game_end_payload(
        winner=result.get("winner"),
        winner_name=result.get("winner_name"),
        reason=result.get("reason"),
        killer_id=result.get("killer_id") or (str(killer.get("id")) if killer else ""),
        killer_name=result.get("killer_name") or (killer.get("name") if killer else ""),
    )
    set_phase(room_id, "ended")
    room["game_active"] = False
    await broadcast(room_id, payload)
    flush_game_end_to_db(room_id)
    signal_turn(room_id, "ended")


async def submit_interrogation_result(room_id: str, responder_id: str, response_text: str, timed_out: bool = False, metadata: dict | None = None):
    room = ROOMS.get(room_id)
    if not room or not room.get("active_interrogation"):
        return
    active = room["active_interrogation"]
    if str(active.get("target_id")) != str(responder_id):
        return
    if timed_out:
        await broadcast(room_id, {
            "type": "interrogation_timeout",
            "message": "O interrogado permaneceu em silêncio.",
        })
    target_name = _player_public_name(room, responder_id)
    add_chat_message(room_id, target_name, response_text)
    room.setdefault("chat", []).append({
        "player": target_name,
        "text": response_text,
        "timestamp": datetime.now().isoformat(),
    })
    await broadcast(room_id, {
        "type": "interrogation_result",
        "interrogator_id": active.get("interrogator_id"),
        "target_id": active.get("target_id"),
        "question": active.get("question"),
        "message": response_text,
        "player": target_name,
        "ai_source": (metadata or {}).get("source"),
        "ai_model": (metadata or {}).get("model"),
    })
    room["active_interrogation"] = None
    clear_interrogation(room_id)
    room["turn_consumed"] = True
    set_phase(room_id, "resolution")
    signal_turn(room_id, "interrogation-done")


async def interrogation_timeout_task(room_id: str, target_id: str, started_at: float):
    await asyncio.sleep(45)
    room = ROOMS.get(room_id)
    active = room.get("active_interrogation") if room else None
    if active and str(active.get("target_id")) == str(target_id) and active.get("created_at") == started_at:
        logger.info(f"[INTERROGATION] room={room_id} timeout target={target_id}")
        await submit_interrogation_result(room_id, target_id, "O interrogado permaneceu em silêncio.", timed_out=True)


async def start_interrogation_phase(room_id: str, interrogator_id: str, target_id: str, question: str):
    room = ROOMS.get(room_id)
    if not room:
        return {"success": False, "message": "Sala não encontrada."}
    if room.get("phase") != "turn":
        return {"success": False, "message": "Interrogatório só pode ser iniciado no turno."}
    if str(room.get("current_turn_player_id")) != str(interrogator_id):
        return {"success": False, "message": "Não é sua vez."}
    target = get_player_by_id(room, target_id)
    if not target or target.get("status") != "alive":
        return {"success": False, "message": "Alvo inválido ou morto."}
    started_at = time.time()
    room["active_interrogation"] = {
        "interrogator_id": str(interrogator_id),
        "target_id": str(target_id),
        "question": question,
        "created_at": started_at,
    }
    start_interrogation(room_id, str(interrogator_id), str(target_id), question)
    set_phase(room_id, "interrogation")
    logger.info(f"[INTERROGATION] room={room_id} interrogator={interrogator_id} target={target_id}")
    await broadcast(room_id, {
        "type": "interrogation_started",
        "phase": "interrogation",
        "interrogator_id": str(interrogator_id),
        "target_id": str(target_id),
        "question": question,
        "timeout": 45,
        "message": f"{_player_public_name(room, interrogator_id)} está interrogando {_player_public_name(room, target_id)}.",
    })
    if target.get("is_bot"):
        asyncio.create_task(process_bot_interrogation_reply(room_id, str(target_id), question))
    else:
        asyncio.create_task(interrogation_timeout_task(room_id, str(target_id), started_at))
    return {"success": True}


async def start_accusation(room_id: str, accuser_id: str, accused_id: str):
    room = ROOMS.get(room_id)
    if not room:
        return {"success": False, "message": "Sala não encontrada."}
    if room.get("phase") != "turn":
        return {"success": False, "message": "Acusação só pode ser feita no turno."}
    if str(room.get("current_turn_player_id")) != str(accuser_id):
        return {"success": False, "message": "Não é sua vez."}
    accused = get_player_by_id(room, accused_id)
    if not accused or accused.get("status") != "alive":
        return {"success": False, "message": "Acusado inválido ou morto."}
    if str(accuser_id) == str(accused_id):
        return {"success": False, "message": "Você não pode se acusar."}
    room["active_accusation"] = {
        "accuser_id": str(accuser_id),
        "accused_id": str(accused_id),
        "defense_text": None,
        "created_at": time.time(),
    }
    room["votes"] = {}
    set_phase(room_id, "defense")
    message = f"Jogador {_player_public_name(room, accuser_id)} acusou {_player_public_name(room, accused_id)}. O acusado tem direito a defesa."
    logger.info(f"[ACCUSATION] room={room_id} accuser={accuser_id} accused={accused_id}")
    await broadcast(room_id, {
        "type": "accusation_started",
        "phase": "defense",
        "accuser_id": str(accuser_id),
        "accused_id": str(accused_id),
        "message": message,
        "defense_timeout": 45,
    })
    add_chat_message(room_id, "Sistema", message)
    if accused.get("is_bot"):
        asyncio.create_task(bot_defense_task(room_id, str(accused_id), room["active_accusation"]["created_at"]))
    else:
        asyncio.create_task(defense_timeout_task(room_id, str(accused_id), room["active_accusation"]["created_at"]))
    return {"success": True}


async def bot_defense_task(room_id: str, accused_id: str, created_at: float):
    await asyncio.sleep(random.uniform(1.5, 3.0))
    room = ROOMS.get(room_id)
    if not room or not room.get("active_accusation") or room["active_accusation"].get("created_at") != created_at:
        return
    room["room_id"] = room_id
    accused = get_player_by_id(room, accused_id)
    case_data = room.get("case", {})
    context = {
        "case_description": case_data.get("descricao", ""),
        "case_history": case_data.get("historia", ""),
        "chat_history": room.get("chat", []),
        "evidences": get_all_clues_list(room_id),
        "suspects": case_data.get("suspeitos", []),
    }
    defense = await generate_bot_defense(accused, room.get("active_accusation"), room)
    await submit_defense(room_id, accused_id, defense)


async def defense_timeout_task(room_id: str, accused_id: str, created_at: float):
    await asyncio.sleep(45)
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if active and str(active.get("accused_id")) == str(accused_id) and active.get("created_at") == created_at and active.get("defense_text") is None:
        logger.info(f"[ACCUSATION] room={room_id} defense_timeout accused={accused_id}")
        await submit_defense(room_id, accused_id, "O acusado permaneceu em silêncio.")


async def submit_defense(room_id: str, accused_id: str, defense_text: str):
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if not active or str(active.get("accused_id")) != str(accused_id):
        return {"success": False, "message": "Nenhuma defesa pendente para este jogador."}
    active["defense_text"] = defense_text
    accused_name = _player_public_name(room, accused_id)
    add_chat_message(room_id, accused_name, defense_text)
    room.setdefault("chat", []).append({
        "player": accused_name,
        "text": defense_text,
        "timestamp": datetime.now().isoformat(),
    })
    await start_voting(room_id)
    return {"success": True}


async def start_voting(room_id: str):
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if not active:
        return
    set_phase(room_id, "voting")
    room["votes"] = {}
    eligible_voters = [str(p.get("id")) for p in get_alive_players(room)]
    logger.info(f"[VOTING] room={room_id} accused={active.get('accused_id')} voters={eligible_voters}")
    await broadcast(room_id, {
        "type": "voting_started",
        "phase": "voting",
        "accused_id": active.get("accused_id"),
        "accuser_id": active.get("accuser_id"),
        "defense_text": active.get("defense_text"),
        "eligible_voters": eligible_voters,
        "voting_timeout": 30,
        "message": f"Votação iniciada contra {_player_public_name(room, active.get('accused_id'))}.",
    })
    asyncio.create_task(auto_bot_votes(room_id, active.get("created_at")))
    asyncio.create_task(voting_timeout_task(room_id, active.get("created_at")))


async def auto_bot_votes(room_id: str, accusation_created_at: float):
    await asyncio.sleep(1.5)
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if not active or active.get("created_at") != accusation_created_at or room.get("phase") != "voting":
        return
    accused_id = str(active.get("accused_id"))
    alive = get_alive_players(room)
    for player in alive:
        player_id = str(player.get("id"))
        if not player.get("is_bot") or player_id in room.get("votes", {}):
            continue
        room["room_id"] = room_id
        try:
            vote = await generate_bot_vote(player, active, room)
        except Exception as exc:
            logger.warning(f"[BOT_REPLY] bot={player.get('name', player_id)} source=local_fallback reason=vote_ai_error:{exc}")
            vote = select_bot_vote(
                room_id=room_id,
                bot_name=player.get("name", player_id),
                accused=accused_id,
                bot_is_killer=bool(player.get("is_killer")),
                alive_players=[p.get("name") for p in alive],
            )
        await register_vote(room_id, player_id, vote)


async def voting_timeout_task(room_id: str, accusation_created_at: float):
    await asyncio.sleep(30)
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if not active or active.get("created_at") != accusation_created_at or room.get("phase") != "voting":
        return
    eligible = [str(player.get("id")) for player in get_alive_players(room)]
    filled = fill_missing_votes(eligible, room.get("votes", {}))
    for player_id, vote in filled.items():
        if player_id in room.get("votes", {}):
            continue
        room.setdefault("votes", {})[player_id] = vote
        await broadcast(room_id, {
            "type": "vote_registered",
            "player_id": player_id,
            "vote": vote,
        })
    logger.info(f"[VOTING] room={room_id} timeout")
    await resolve_voting(room_id)


async def register_vote(room_id: str, player_id: str, vote: str):
    room = ROOMS.get(room_id)
    if not room or room.get("phase") != "voting" or not room.get("active_accusation"):
        return {"success": False, "message": "Nenhuma votação em andamento."}
    if vote not in {"culpado", "inocente", "abstencao"}:
        return {"success": False, "message": "Voto inválido."}
    player = get_player_by_id(room, player_id)
    if not player or player.get("status") != "alive":
        return {"success": False, "message": "Jogadores mortos não votam."}
    room.setdefault("votes", {})[str(player_id)] = vote
    logger.info(f"[VOTING] room={room_id} voter={player_id} vote={vote}")
    await broadcast(room_id, {
        "type": "vote_registered",
        "player_id": str(player_id),
        "vote": vote,
    })
    eligible = {str(p.get("id")) for p in get_alive_players(room)}
    if eligible and eligible.issubset(set(room.get("votes", {}).keys())):
        await resolve_voting(room_id)
    return {"success": True}


async def resolve_voting(room_id: str):
    room = ROOMS.get(room_id)
    active = room.get("active_accusation") if room else None
    if not active:
        return
    set_phase(room_id, "resolution")
    votes = room.get("votes", {})
    guilty_votes = sum(1 for v in votes.values() if v == "culpado")
    innocent_votes = sum(1 for v in votes.values() if v == "inocente")
    abstentions = sum(1 for v in votes.values() if v == "abstencao")
    accused_id = str(active.get("accused_id"))
    accused = get_player_by_id(room, accused_id)
    was_killer = bool(accused and accused.get("is_killer"))
    convicted = guilty_votes > (len(get_alive_players(room)) / 2)
    if convicted and was_killer:
        message = f"{_player_public_name(room, accused_id)} era o assassino. Os inocentes venceram."
    elif convicted:
        accused["status"] = "dead"
        kill_player_state(room_id, accused_id)
        message = f"{_player_public_name(room, accused_id)} era inocente e foi eliminado. O jogo continua."
        await broadcast(room_id, {
            "type": "player_death",
            "victim_id": accused_id,
            "victim": accused.get("name", accused_id),
            "message": message,
            "clue": "Nenhuma pista adicional foi revelada pela execução.",
        })
    else:
        message = f"{_player_public_name(room, accused_id)} sobreviveu à votação."

    logger.info(f"[VOTING] room={room_id} result accused={accused_id} guilty={guilty_votes} innocent={innocent_votes} abstentions={abstentions} convicted={convicted}")
    payload = {
        "type": "voting_result",
        "accused_id": accused_id,
        "guilty_votes": guilty_votes,
        "innocent_votes": innocent_votes,
        "abstentions": abstentions,
        "was_killer": was_killer,
        "message": message,
    }
    await broadcast(room_id, payload)
    add_chat_message(room_id, "Sistema", message)

    room["active_accusation"] = None
    room["votes"] = {}
    if convicted and was_killer:
        await finish_game(room_id, {
            "winner": "inocentes",
            "winner_name": "Inocentes",
            "reason": "O assassino foi condenado em votação.",
        })
        return
    win_check = await check_win_conditions(room_id)
    if win_check.get("game_ended"):
        await finish_game(room_id, win_check)
        return
    room["turn_consumed"] = True
    signal_turn(room_id, "voting-done")


async def start_game_safe(room_id: str):
    """
    Inicia o jogo com tratamento robusto de erros.
    Versão segura que valida estado antes de iniciar.
    """
    room = ROOMS.get(room_id)
    if not room:
        logger.warning(f"⚠️ Sala {room_id} não encontrada em start_game_safe")
        return
    
    if room.get("game_active"):
        logger.warning(f"⚠️ Jogo em {room_id} já está ativo")
        return
    
    try:
        logger.info(f"🎮 Iniciando jogo seguro em {room_id}")
        
        # Marca como ativo ANTES de gerar caso
        room["game_active"] = True
        
        # Chama game_loop que já tem toda a lógica
        from game.loop import game_loop
        await game_loop(room_id)
        
        logger.info(f"✅ Jogo iniciado com sucesso em {room_id}")
        
    except Exception as e:
        logger.exception(f"❌ Erro ao iniciar jogo seguro em {room_id}: {e}")
        room["game_active"] = False
        await broadcast(room_id, {
            "type": "error",
            "message": f"Erro ao iniciar jogo: {str(e)[:100]}"
        })


async def wait_human_turn(room_id, player_name, turn_index, game_start_time, game_max_duration, game_min_duration):
    """Espera o humano. Subfases pausam o prazo; o timeout de 60 s não as interrompe."""
    room = ROOMS[room_id]
    clear_turn_gate(room_id)
    gate = get_turn_gate(room_id)

    async def send_time_updates():
        while room.get("game_active", False) and room.get("phase") == "turn":
            await asyncio.sleep(10)
            if room.get("phase") != "turn" or not room.get("game_active", False):
                break
            remaining_turn = max(0, int((room.get("turn_deadline") or time.time()) - time.time()))
            elapsed_game = time.time() - game_start_time
            remaining_game = max(0, game_max_duration - elapsed_game)
            await broadcast(room_id, {
                "type": "time_update",
                "turn_time_remaining": remaining_turn,
                "game_time_remaining": int(remaining_game),
                "game_elapsed_time": int(elapsed_game),
                "can_end_game": elapsed_game >= game_min_duration,
                "phase": room.get("phase"),
            })

    time_update_task = asyncio.create_task(send_time_updates())
    outcome = "passed"
    try:
        while room.get("game_active", False) and room.get("phase") != "ended":
            decision = turn_wait(room, time.time())
            if decision["mode"] == "ended":
                outcome = "ended"
                break
            if decision["mode"] == "advance":
                outcome = "consumed"
                break
            if decision["mode"] == "timeout":
                outcome = "timeout"
                break
            timeout = None if decision["mode"] == "subphase" else decision["timeout"]
            try:
                if timeout is None:
                    await gate.wait()
                else:
                    await asyncio.wait_for(gate.wait(), timeout=max(float(timeout), 0.01))
            except asyncio.TimeoutError:
                if room.get("phase") == "turn":
                    outcome = "timeout"
                    break
                continue
            clear_turn_gate(room_id)
            if room.get("phase") in PAUSING_PHASES:
                continue
            if room.get("phase") == "resolution" or room.get("turn_consumed"):
                outcome = "consumed"
                break
            if room.get("phase") == "ended" or not room.get("game_active", False):
                outcome = "ended"
                break
            outcome = "passed"
            break
    finally:
        time_update_task.cancel()
        try:
            await time_update_task
        except asyncio.CancelledError:
            pass

    if outcome == "timeout":
        message = f"⏰ {player_name} não agiu a tempo. Turno passado automaticamente."
        await broadcast(room_id, {
            "type": "time_out",
            "player": player_name,
            "turn_index": turn_index,
            "message": message,
        })
        add_chat_message(room_id, "Sistema", message)
    return outcome

