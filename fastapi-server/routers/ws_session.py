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

from game.ai_text import _generate_bot_text
from game.legacy_votes import advance_turn_on_disconnect
from game.loop import game_loop
from game.messaging import _player_public_name, broadcast, get_player_by_id, normalize_players, resolve_player_id, send_ws_event, to_public_players
from game.phases import register_vote, start_accusation, start_interrogation_phase, submit_defense, submit_interrogation_result
from game.investigation import perform_investigation
from game.private_clues import share_private_clue
from game.rules import is_player_turn, kill_player

async def client_session_loop(websocket, room_id, room, user_email, user_nickname, player_identifier, official_player_id):
    try:
        while True:
            msg = await websocket.receive_text()
            try:
                data = json.loads(msg)
                msg_type = data.get("type")
                
                if msg_type == "start":
                    logger.info(f"📨 Recebido 'start' de {player_identifier} na sala {room_id}. Iniciando game_loop process.")
                    
                    # ✅ Valida que a sala existe
                    if room_id not in ROOMS:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "Sala não encontrada"
                        })
                        continue
                    
                    # Recebe a lista de jogadores (incluindo bots) do frontend
                    players_data = data.get("players", [])
                    if players_data:
                        previous_players = list(room.get("players") or [])
                        room["players"] = preserve_session_fields(
                            previous_players,
                            normalize_players(players_data),
                        )
                        logger.info(f"🎮 Jogadores recebidos: {len(players_data)} ({sum(1 for p in players_data if p.get('isBot')) } bots)")
                    
                    mode = str(data.get("mode") or "classico")
                    room["mode"] = mode if mode in {"relampago", "classico"} else "classico"
                    room["use_ai_case"] = bool(data.get("use_ai_case")) and room["mode"] != "relampago"
                    if isinstance(data.get("cenario"), str) and data.get("cenario").strip():
                        room["cenario"] = data["cenario"].strip()
                    if isinstance(data.get("nivel"), str) and data.get("nivel").strip():
                        room["nivel"] = data["nivel"].strip()

                    num_atual = len(room.get("players", []))
                    count_error = validate_player_count(num_atual)
                    if count_error:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": count_error,
                        })
                        continue
                    
                    # ✅ CORREÇÃO: Enviar confirmação ANTES de iniciar
                    await send_ws_event(websocket, room_id, {
                        "type": "game_starting",
                        "message": "Jogo iniciando em 2 segundos...",
                        "status": "preparing"
                    })
                    
                    # Notifica todos os jogadores
                    await broadcast(room_id, {
                        "type": "game_starting",
                        "message": f"🎮 {player_identifier} iniciou o jogo! Preparando...",
                        "status": "preparing"
                    })
                    
                    # Aguardar 2 segundos para garantir que frontend recebeu
                    await asyncio.sleep(2)
                    
                    # ✅ AGORA iniciar o jogo
                    try:
                        logger.info(f"🎮 Iniciando game_loop para sala {room_id}")
                        current_task = GAME_TASKS.get(room_id)
                        if current_task and not current_task.done():
                            await send_ws_event(websocket, room_id, {
                                "type": "error",
                                "message": "Uma partida já está iniciando ou em andamento nesta sala.",
                            })
                            continue
                        game_task = asyncio.create_task(game_loop(room_id))
                        GAME_TASKS[room_id] = game_task
                        game_task.add_done_callback(lambda _task, rid=room_id: GAME_TASKS.pop(rid, None))
                        logger.info(f"✅ Task game_loop criada com sucesso para sala {room_id}")
                    except Exception as e:
                        logger.exception(f"❌ Erro crítico ao iniciar game_loop para sala {room_id}: {e}")
                        await broadcast(room_id, {
                            "type": "error",
                            "message": f"Erro interno ao iniciar jogo: {str(e)[:100]}"
                        })
                
                elif msg_type == "kill_player" or msg_type == "kill":
                    # Ação de assassinar um jogador
                    target_id = data.get("target_id") or data.get("target")
                    
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                    
                    # Verifica se é o turno do jogador antes de processar
                    actor_id = official_player_id
                    is_turn, turn_error_msg = is_player_turn(room_id, actor_id)
                    if not is_turn:
                        await send_ws_event(websocket, room_id, {
                            "type": "error", 
                            "message": turn_error_msg
                        })
                        continue
                    
                    result = await kill_player(room_id, actor_id, target_id)
                    
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": result.get("message", "Erro ao executar assassinato")
                        })
                
                elif msg_type == "investigar":
                    place_id = data.get("comodo") or data.get("place_id") or data.get("room")
                    await perform_investigation(
                        room_id, room, official_player_id, player_identifier, str(place_id or ""), websocket,
                    )

                elif msg_type == "compartilhar_pista":
                    clue_text = data.get("text") or data.get("clue")
                    target = data.get("target") or data.get("target_id") or "todos"
                    if not clue_text:
                        await send_ws_event(websocket, room_id, {"type": "error", "message": "Escolha uma pista para compartilhar."})
                        continue
                    result = await share_private_clue(room_id, official_player_id, str(clue_text), str(target))
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})

                elif msg_type == "acusar" or (msg_type == "action" and data.get("action") == "acusar"):
                    # Ação de acusar um suspeito
                    accused_id = resolve_player_id(room, data.get("target") or data.get("target_id") or data.get("accused"))
                    
                    if not accused_id:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "⛔ Você precisa especificar quem está acusando."
                        })
                        continue
                    
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                    
                    actor_id = official_player_id
                    result = await start_accusation(room_id, actor_id, accused_id)
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})
                
                elif msg_type == "voto" or msg_type == "vote":
                    vote = data.get("value") or data.get("vote")
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                    
                    actor_id = official_player_id
                    result = await register_vote(room_id, actor_id, vote)
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})

                elif msg_type == "pass_turn" or msg_type == "passar_vez":
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                        
                    # Verifica se é o turno do jogador
                    actor_id = official_player_id
                    is_turn, turn_error_msg = is_player_turn(room_id, actor_id)
                    if not is_turn:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": turn_error_msg
                        })
                        continue
                        
                    logger.info(f"⏭️ Jogador {player_identifier} passou a vez na sala {room_id}")
                    signal_turn(room_id, "pass")

                elif msg_type == "interrogar":
                    target_id = resolve_player_id(room, data.get("target") or data.get("target_id"))
                    question_text = data.get("question")
                    
                    if not target_id or not question_text:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "⛔ Você precisa especificar quem está interrogando e qual é a pergunta."
                        })
                        continue
                        
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                        
                    actor_id = official_player_id
                    result = await start_interrogation_phase(room_id, actor_id, target_id, question_text)
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})
                        continue

                    add_chat_message(room_id, actor_id, f"🔍 (Interrogando {target_id}) {question_text}")
                    room.setdefault("chat", []).append({
                        "player": _player_public_name(room, actor_id),
                        "text": f"🔍 (Interrogando {target_id}) {question_text}",
                        "timestamp": datetime.now().isoformat()
                    })

                elif msg_type == "resposta_interrogatorio":
                    # Identifica o jogador atual
                    if user_nickname:
                        player_identifier = user_nickname
                    elif user_email:
                        player_identifier = user_email.split("@")[0]
                    else:
                        player_identifier = player_identifier or f"Jogador {len(room.get('players', []))}"
                        
                    actor_id = official_player_id
                    active_interrogation = room.get("active_interrogation")
                    target_id = active_interrogation.get("target_id") if active_interrogation else None
                    
                    # Verifica se este jogador é de fato o alvo do interrogatório ativo
                    if not target_id or str(target_id) != str(actor_id):
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "⛔ Você não é o alvo do interrogatório ativo no momento."
                        })
                        continue
                        
                    response_text = data.get("message") or data.get("text")
                    if not response_text:
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "⛔ A resposta não pode ser vazia."
                        })
                        continue
                        
                    await submit_interrogation_result(room_id, actor_id, response_text)

                elif msg_type == "defesa_acusacao":
                    actor_id = official_player_id
                    defense_text = data.get("message") or data.get("text")
                    if not defense_text:
                        await send_ws_event(websocket, room_id, {"type": "error", "message": "⛔ A defesa não pode ser vazia."})
                        continue
                    result = await submit_defense(room_id, actor_id, defense_text)
                    if not result.get("success"):
                        await send_ws_event(websocket, room_id, {"type": "error", "message": result.get("message")})
                
                elif msg_type == "message" or msg_type == "action":
                    # Processa mensagem de chat ou ação do jogador
                    
                    # Identifica o jogador atual
                    if user_nickname:
                        sender_label = user_nickname
                        player_identifier = user_nickname
                    elif user_email:
                        sender_label = user_email.split("@")[0]
                        player_identifier = user_email.split("@")[0]
                    else:
                        sender_label = player_identifier or f"Jogador {len(room.get('players', []))}"
                        if not player_identifier:
                            player_identifier = sender_label
                    
                    # Verifica se o jogador está morto
                    actor_id = official_player_id
                    actor_player = get_player_by_id(room, actor_id)
                    if not actor_player or actor_player.get("status") != "alive":
                        await send_ws_event(websocket, room_id, {
                            "type": "error",
                            "message": "Você está morto e não pode mais interagir!"
                        })
                        continue
                    
                    message_text = data.get("text") or data.get("content", "Realizou uma ação")
                    
                    # Adiciona ao histórico do chat da sala (sem indicar se é bot ou humano)
                    if room_id in ROOMS:
                        ROOMS[room_id].setdefault("chat", []).append({
                            "player": sender_label,
                            "text": message_text,
                            "timestamp": datetime.now().isoformat()
                        })
                    
                    # Atualiza o game_state com a mensagem (garante que room_id está correto)
                    if room_id and room_id in ROOMS:
                        add_chat_message(room_id, sender_label, message_text)
                    else:
                        logger.warning("room_id inválido ao adicionar mensagem: %s", room_id)
                    
                    # Verifica se o jogador está morto
                    is_dead = bool(actor_player and actor_player.get("status") == "dead")
                    
                    # Broadcast para todos os jogadores (sem indicar se é bot ou humano)
                    await broadcast(room_id, {
                        "type": "player_message",
                        "player": sender_label,
                        "message": message_text,
                        "dead": is_dead
                    })
                    
                    # 🔸 Bot entra em ação após cada mensagem recebida (se houver bots na sala)
                    if room_id in ROOMS:
                        room = ROOMS[room_id]
                        players = room.get("players", [])
                        # Verifica se há bots na sala
                        bots_in_room = [p for p in players if isinstance(p, dict) and (p.get("isBot") or p.get("is_bot"))]
                        
                        if bots_in_room and room.get("game_active", False):
                            # Seleciona um bot aleatório para responder (30% de chance)
                            if random.random() < 0.3:  # 30% de chance de um bot responder
                                responding_bot = random.choice(bots_in_room)
                                bot_name = responding_bot.get("name", "Bot")
                                
                                # Obtém contexto do caso e pistas
                                case_data = room.get("case", {})
                                case_summary = get_case_summary(room_id)
                                if not case_summary:
                                    # Cria resumo do caso se não existir
                                    case_summary = f"{case_data.get('descricao', '')} {case_data.get('historia', '')}"
                                    set_case_summary(room_id, case_summary)
                                
                                clues = get_clues(room_id)
                                chat_history = get_chat_history(room_id)
                                
                                # Prepara contexto completo para o bot
                                context = {
                                    "case_description": case_data.get("descricao", ""),
                                    "case_history": case_data.get("historia", ""),
                                    "case_location": case_data.get("local_corpo", ""),
                                    "case_weapon": case_data.get("arma_crime", ""),
                                    "chat_history": room.get("chat", []),
                                    "evidences": case_data.get("evidencias", []),
                                    "suspects": case_data.get("suspeitos", [])
                                }
                                
                                # Aguarda um tempo aleatório antes de responder (1-3 segundos)
                                await asyncio.sleep(random.uniform(1, 3))
                                
                                # Gera resposta do bot usando OpenRouter
                                try:
                                    room["room_id"] = room_id
                                    bot_reply, ai_meta = await _generate_bot_text(
                                        responding_bot,
                                        room,
                                        question=f"Jogador {sender_label} disse: {message_text}",
                                        context={**context, "room_id": room_id, "phase": room.get("phase", "turn")},
                                        purpose="reply",
                                    )
                                    
                                    # Adiciona ao histórico do chat (sem indicar que é bot)
                                    if room_id in ROOMS:
                                        ROOMS[room_id].setdefault("chat", []).append({
                                            "player": bot_name,
                                            "text": bot_reply,
                                            "timestamp": datetime.now().isoformat()
                                        })
                                    
                                    # Atualiza game_state
                                    add_chat_message(room_id, bot_name, bot_reply)
                                    
                                    # Verifica se o bot está morto
                                    bot_status = get_player_status(room_id, bot_name)
                                    is_bot_dead = bot_status == "dead"
                                    
                                    # Envia resposta do bot como mensagem normal (todos são suspeitos)
                                    await broadcast(room_id, {
                                        "type": "player_message",  # Trata como mensagem normal
                                        "player": bot_name,
                                        "message": bot_reply,
                                        "dead": is_bot_dead,
                                        "ai_source": ai_meta.get("source"),
                                        "ai_model": ai_meta.get("model")
                                    })
                                except Exception as e:
                                    logger.exception("Erro ao gerar resposta do bot %s: %s", bot_name, e)
            except Exception as e:
                # Se for texto puro, encapsula no padrão
                if user_nickname:
                    sender_label = user_nickname
                elif user_email:
                    sender_label = user_email.split("@")[0]
                else:
                    sender_label = player_identifier or f"Suspeito {len(room.get('players', []))}"
                    if not player_identifier:
                        player_identifier = sender_label
                await broadcast(room_id, {
                    "type": "player_message",
                    "player": sender_label,
                    "message": msg,
                    "dead": False,
                })
    except WebSocketDisconnect:
        logger.info(f"🔌 WebSocket desconectado: {player_identifier} da sala {room_id}")
        
        if websocket in CONNECTIONS.get(room_id, []):
            CONNECTIONS[room_id].remove(websocket)
        CONNECTION_PLAYERS.get(room_id, {}).pop(id(websocket), None)
        
        # Marca jogador como "away" em vez de remover completamente
        room = ROOMS.get(room_id)
        if room:
            players = room.get("players", [])
            disconnected_player = None
            
            for p in players:
                if not isinstance(p, dict):
                    continue
                same_email = user_email and str(p.get("email") or "").lower() == str(user_email).lower()
                if same_email or str(p.get("id")) == official_player_id:
                    disconnected_player = p
                    p["is_connected"] = False
                    p["disconnect_time"] = time.time()
                    p["status"] = p.get("status", "alive")
                    break

            # A navegação Lobby -> Game troca de componente e, portanto, de
            # WebSocket. Damos uma pequena janela para a nova conexão assumir
            # antes de anunciar abandono ou consumir o turno do jogador.
            if room.get("game_active") and disconnected_player:
                await asyncio.sleep(1)
                if disconnected_player.get("is_connected"):
                    logger.info("Reconexão de %s concluída durante o handoff", player_identifier)
                    return
            
            # Se for o turno dele, passa para o próximo
            disconnect_notice = None
            current_turn_id = get_current_turn(room_id)
            if disconnected_player and current_turn_id:
                player_id_str = str(disconnected_player.get("id") or disconnected_player.get("name", ""))
                if str(current_turn_id).lower() == player_id_str.lower():
                    logger.info(f"⏭️ Jogador {player_identifier} desconectou durante seu turno. Passando para próximo.")
                    disconnect_notice = f"⚠️ {player_identifier} desconectou. Turno será passado."
                    # Avança para o próximo jogador vivo
                    await advance_turn_on_disconnect(room_id)
            
            # Notifica todos sobre a desconexão via players_update canônico (sem remover)
            disconnect_payload = {
                "type": "players_update",
                "players": to_public_players(room.get("players", [])),
                "disconnected_player": player_identifier,
            }
            if disconnect_notice:
                disconnect_payload["message"] = disconnect_notice
            await broadcast(room_id, disconnect_payload)
        if not CONNECTIONS.get(room_id) and not room.get("game_active"):
            # Limpa apenas lobbies inativos. Durante a troca Lobby -> Game há um
            # pequeno intervalo sem sockets que não pode encerrar a partida.
            del CONNECTIONS[room_id]
            forget_turn_gate(room_id)
            if room_id in CONNECTION_PLAYERS:
                del CONNECTION_PLAYERS[room_id]
            reset_seq(room_id)

