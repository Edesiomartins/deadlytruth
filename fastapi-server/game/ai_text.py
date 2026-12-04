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

from game.messaging import get_alive_players

def is_openrouter_configured() -> bool:
    return bool(os.getenv("OPENROUTER_API_KEY"))


def get_active_ai_provider() -> str:
    return "openrouter"

async def generate_case(prompt_template: str = None):
    """
    Gera um caso de assassinato usando OpenRouter.
    Usa os prompts SYSTEM_GAME_MASTER e CREATE_CASE_TEMPLATE.
    """
    try:
        # Logging detalhado
        logger.info(f"🔄 Iniciando geração de caso...")
        
        # Usa o prompt fornecido ou o template padrão
        user_prompt = prompt_template or CREATE_CASE_TEMPLATE
        
        logger.info(f"🔄 Gerando caso com OpenRouter...")
        result = await call_openrouter(
            [
                {"role": "system", "content": SYSTEM_GAME_MASTER},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.8,
            max_tokens=2000,
            timeout=float(os.getenv("AI_TIMEOUT_SECONDS", "10")),
        )
        if not result:
            return generate_fallback_case()
        logger.info(f"✅ Caso gerado com sucesso: {len(result)} chars")
        
        # ✅ Limpa JSON se necessário (remove markdown backticks)
        result_clean = clean_json_response(result)
        logger.info(f"✅ JSON limpo: {len(result_clean)} chars")
        
        return result_clean
        
    except asyncio.TimeoutError:
        logger.error(f"⏱️ Timeout na API OpenRouter")
        return generate_fallback_case()
    except Exception as e:
        logger.error(f"❌ Erro ao gerar caso: {str(e)}", exc_info=True)
        return generate_fallback_case()


def generate_fallback_case():
    """Gera um caso básico local quando a IA não responde."""
    return json.dumps({
        "case_id": "FALLBACK",
        "descricao": "Um mistério foi revelado... Um assassinato ocorreu e você precisa descobrir o culpado.",
        "historia": "A investigação está em andamento. Reúna pistas e descubra a verdade.",
        "local_corpo": "Local desconhecido",
        "arma_crime": "Desconhecida",
        "suspeitos": [],
        "evidencias": []
    })

def get_openrouter_client():
    """Obtém ou cria o cliente OpenRouter (lazy initialization)"""
    global _openrouter_client
    if _openrouter_client is None:
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            raise ValueError("OPENROUTER_API_KEY não encontrada no .env")
        _openrouter_client = OpenAI(
            api_key=api_key,
            base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
        )
    return _openrouter_client


def ai_generate(prompt: str, system: str = None) -> str:
    """
    Gera resposta usando OpenRouter.
    Para OpenRouter, use OPENROUTER_PRIMARY_MODEL (padrão: qwen/qwen3-next-80b-a3b-instruct:free)
    """
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    
    try:
        model = os.getenv("OPENROUTER_PRIMARY_MODEL", OPENROUTER_DEFAULT_PRIMARY_MODEL)
        logger.info("Usando OpenRouter (modelo: %s)", model)
        client = get_openrouter_client()
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.8,
            max_tokens=2000
        )
        return completion.choices[0].message.content or ""
    except ValueError as e:
        return f"Erro de configuração (openrouter): {str(e)}"
    except Exception as e:
        logger.exception("Erro ao chamar OpenRouter API: %s", e)
        return f"Erro ao gerar resposta com openrouter: {str(e)}"


# ======== Sistema de Bots ========

BOT_PERSONALITIES = {
    "Shadow_Hunter": {
        "personality": "Detetive experiente, analítico e direto. Faz perguntas incisivas e observa cada detalhe.",
        "style": "formal e investigativo",
        "traits": ["observador", "lógico", "desconfiado"]
    },
    "Night_Stalker": {
        "personality": "Misterioso e reservado. Fala pouco mas quando fala é profundo. Suspeito em potencial.",
        "style": "enigmático e sussurrado",
        "traits": ["silencioso", "calculista", "misterioso"]
    },
    "Dark_Phoenix": {
        "personality": "Testemunha nervosa que viu algo importante. Hesitante mas honesta.",
        "style": "nervoso e hesitante",
        "traits": ["assustado", "sincero", "detalhista"]
    },
    "Silent_Reaper": {
        "personality": "Figura sombria com passado duvidoso. Respostas curtas e ambíguas.",
        "style": "lacônico e sombrio",
        "traits": ["lacônico", "ameaçador", "enigmático"]
    },
    "Ghost_Whisper": {
        "personality": "Informante que conhece os segredos de todos. Gosta de insinuações.",
        "style": "insinuante e provocativo",
        "traits": ["provocador", "conhecedor", "astuto"]
    },
    "Blood_Moon": {
        "personality": "Intenso e dramático. Vê conspiração em tudo. Extremamente emocional.",
        "style": "dramático e intenso",
        "traits": ["emotivo", "paranóico", "teatral"]
    },
    "Crimson_Blade": {
        "personality": "Mercenário pragmático. Vai direto ao ponto. Não tem paciência para rodeios.",
        "style": "direto e agressivo",
        "traits": ["impaciente", "pragmático", "rude"]
    },
    "Phantom_Eyes": {
        "personality": "Observador silencioso que nota tudo. Calmo e filosófico.",
        "style": "reflexivo e calmo",
        "traits": ["filosófico", "paciente", "sábio"]
    },
    "Raven_Soul": {
        "personality": "Médium espiritual que sente energias. Místico e intuitivo.",
        "style": "místico e etéreo",
        "traits": ["intuitivo", "espiritual", "sensível"]
    },
    "Death_Dealer": {
        "personality": "Ex-criminoso reformado. Conhece o submundo. Cínico mas útil.",
        "style": "cínico e experiente",
        "traits": ["cínico", "experiente", "street-smart"]
    }
}

BOT_PERSONAS = {
    "Shadow_Hunter": {
        "style": "frio, observador, desconfiado",
        "tone": "responde de forma curta, calculada e misteriosa",
        "behavior": "evita se comprometer, mas solta pistas sutis"
    },
    "Night_Stalker": {
        "style": "irônico, provocador e escorregadio",
        "tone": "usa respostas ambíguas e tenta inverter suspeitas",
        "behavior": "questiona os outros jogadores e raramente responde direto"
    },
    "Dark_Phoenix": {
        "style": "emocional, intenso e impulsivo",
        "tone": "fala com urgência e acusa com facilidade",
        "behavior": "reage mal quando é pressionado"
    }
}

DEFAULT_BOT_PERSONA = {
    "style": "cauteloso, desconfiado e atento",
    "tone": "responde com naturalidade e tensão controlada",
    "behavior": "observa contradições e tenta sobreviver sem se expor demais",
}

LOCAL_BOT_FALLBACKS = {
    "defensive": [
        "Não vou aceitar essa acusação sem uma prova concreta.",
        "Você está olhando para a pessoa errada. Pense melhor no que foi dito antes.",
        "Eu respondo, mas não vou servir de distração para o verdadeiro culpado."
    ],
    "suspicious": [
        "Tem algo estranho nessa história. Alguém aqui está omitindo uma parte importante.",
        "Eu reparei numa contradição, mas ainda quero ver quem vai se entregar primeiro.",
        "Essa pergunta parece conveniente demais para ser inocente."
    ],
    "afraid": [
        "Eu não gostei do rumo dessa conversa. Tem alguém tentando manipular todos nós.",
        "Se continuarmos errando, o assassino vai ganhar tempo.",
        "Eu vi algo, mas não sei se devo falar agora."
    ],
    "analytical": [
        "Vamos separar emoção de evidência. A linha do tempo ainda não fecha.",
        "Essa versão tem uma falha: ninguém confirmou esse horário.",
        "Antes de acusar, precisamos comparar quem estava sozinho no momento crítico."
    ],
    "evasive": [
        "Não tenho certeza se essa é a pergunta certa agora.",
        "Prefiro não responder tudo de uma vez. Algumas coisas ainda não fazem sentido.",
        "Você quer uma resposta simples para uma situação que não é simples."
    ]
}

BOT_AI_MEMORY: dict[str, dict[str, dict]] = {}


def clean_json_response(response_text: str) -> str:
    """Remove markdown backticks e limpa JSON"""
    # Remove ```json no início
    response_text = re.sub(r'^```json\s*', '', response_text, flags=re.MULTILINE)
    # Remove ``` no início
    response_text = re.sub(r'^```\s*', '', response_text, flags=re.MULTILINE)
    # Remove ```json no final
    response_text = re.sub(r'\s*```json$', '', response_text, flags=re.MULTILINE)
    # Remove ``` no final
    response_text = re.sub(r'\s*```$', '', response_text, flags=re.MULTILINE)
    return response_text.strip()


def _bot_id(bot) -> str:
    if isinstance(bot, dict):
        return str(bot.get("id") or bot.get("name") or "bot")
    return str(bot)


def _bot_name(bot) -> str:
    if isinstance(bot, dict):
        return str(bot.get("name") or bot.get("id") or "Bot")
    return str(bot)


def _get_bot_persona(bot_name: str) -> dict:
    return BOT_PERSONAS.get(bot_name, DEFAULT_BOT_PERSONA)


def _get_bot_ai_memory(room_id: str, bot_name: str) -> dict:
    room_memory = BOT_AI_MEMORY.setdefault(room_id, {})
    return room_memory.setdefault(bot_name, {
        "last_replies": [],
        "suspicions": {},
        "known_clues": [],
        "contradictions": [],
    })


def _remember_bot_reply(room_id: str, bot_name: str, reply: str):
    memory = _get_bot_ai_memory(room_id, bot_name)
    memory["last_replies"].append(reply)
    memory["last_replies"] = memory["last_replies"][-6:]


def _build_bot_context(room: dict, extra_context: dict | None = None) -> dict:
    room_id = room.get("room_id", "")
    case_data = room.get("case", {}) or {}
    context = {
        "case_description": case_data.get("descricao", ""),
        "case_history": case_data.get("historia", ""),
        "case_location": case_data.get("local_corpo", ""),
        "case_weapon": case_data.get("arma_crime", ""),
        "chat_history": room.get("chat", []),
        "evidences": get_all_clues_list(room_id) if room_id else case_data.get("evidencias", []),
        "suspects": case_data.get("suspeitos", []),
        "phase": room.get("phase", "turn"),
        "active_accusation": room.get("active_accusation"),
    }
    if extra_context:
        context.update(extra_context)
    return context


def _select_local_fallback(bot_name: str, context: dict, memory: dict, is_killer: bool = False, accused: bool = False) -> str:
    phase = context.get("phase", "turn")
    if accused or phase == "defense":
        categories = ["defensive", "evasive", "suspicious"]
    elif bot_name == "Shadow_Hunter":
        categories = ["analytical", "suspicious", "evasive"]
    elif bot_name == "Night_Stalker":
        categories = ["evasive", "suspicious", "defensive"]
    elif bot_name == "Dark_Phoenix":
        categories = ["afraid", "defensive", "suspicious"]
    elif is_killer:
        categories = ["evasive", "defensive", "suspicious"]
    else:
        categories = ["analytical", "suspicious", "afraid", "evasive"]

    last_replies = set(memory.get("last_replies", []))
    candidates = []
    for category in categories:
        candidates.extend(LOCAL_BOT_FALLBACKS.get(category, []))
    available = [reply for reply in candidates if reply not in last_replies] or candidates
    reply = random.choice(available)
    _remember_bot_reply(context.get("room_id", ""), bot_name, reply)
    return reply


def _clean_bot_reply(reply: str, last_replies: list[str]) -> str:
    cleaned = clean_json_response(reply or "")
    cleaned = re.sub(r"^(Resposta|Bot|Suspeito)\s*:\s*", "", cleaned, flags=re.IGNORECASE).strip()
    if cleaned in last_replies:
        cleaned = f"{cleaned} Há um detalhe nessa linha do tempo que ainda me incomoda."
    return cleaned[:900]


async def _generate_bot_text(bot, room, question=None, context=None, purpose="reply", accusation=None):
    room_id = room.get("room_id", "")
    bot_name = _bot_name(bot)
    persona = _get_bot_persona(bot_name)
    bot_is_killer = bool(bot.get("is_killer")) if isinstance(bot, dict) else False
    memory = _get_bot_ai_memory(room_id, bot_name)
    merged_context = _build_bot_context(room, context)
    merged_context["room_id"] = room_id
    chat_history = merged_context.get("chat_history", [])[-8:]
    recent_chat = "\n".join(f"{m.get('player', '?')}: {m.get('text', '')}" for m in chat_history) or "Sem debate recente."
    evidences = merged_context.get("evidences", [])[-8:]
    evidence_text = "\n".join(f"- {item}" for item in evidences) or "Nenhuma pista concreta revelada."
    last_replies = memory.get("last_replies", [])
    accusation_text = json.dumps(accusation or merged_context.get("active_accusation") or {}, ensure_ascii=False)

    system_prompt = f"""Você interpreta {bot_name}, um jogador de investigação criminal em Deadly Truth.
Estilo: {persona['style']}.
Tom: {persona['tone']}.
Comportamento: {persona['behavior']}.
Regras obrigatórias:
- responda em português brasileiro;
- use no máximo 2 a 4 frases;
- nunca repita a última frase nem frases genéricas;
- mantenha a personalidade do bot;
- inclua pista, contradição, suspeita ou reação emocional quando fizer sentido;
- não revele diretamente se você é o assassino;
- se você for assassino, defenda-se e manipule suspeitas sutilmente;
- se for inocente, colabore, mas pode desconfiar, errar ou se contradizer."""

    user_prompt = f"""Fase do jogo: {merged_context.get('phase')}.
Você é assassino? {"sim" if bot_is_killer else "não"}.
Finalidade da fala: {purpose}.
Pergunta/situação: {question or "fale no seu turno sem ser genérico"}.
Acusação ativa: {accusation_text}.
Pistas conhecidas:
{evidence_text}
Debate recente:
{recent_chat}
Últimas respostas suas que NÃO podem ser repetidas:
{json.dumps(last_replies[-4:], ensure_ascii=False)}

Responda apenas com a fala final de {bot_name}."""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    text = await call_openrouter(messages, temperature=0.85, max_tokens=220, timeout=float(os.getenv("AI_TIMEOUT_SECONDS", "10")))
    meta = getattr(call_openrouter, "last_result", {}) or {}
    if text:
        reply = _clean_bot_reply(text, last_replies)
        _remember_bot_reply(room_id, bot_name, reply)
        logger.info(f"[BOT_REPLY] bot={bot_name} source={meta.get('source')} model={meta.get('model')}")
        return reply, meta

    fallback_reply = _select_local_fallback(
        bot_name,
        merged_context,
        memory,
        is_killer=bot_is_killer,
        accused=purpose == "defense",
    )
    meta = getattr(call_openrouter, "last_result", {}) or {"source": "local_fallback", "model": None}
    logger.info(f"[BOT_REPLY] bot={bot_name} source=local_fallback reason={meta.get('error') or 'openrouter_failed'}")
    return fallback_reply, {"source": "local_fallback", "model": None, "reason": meta.get("error")}


async def generate_bot_reply(bot, room, question=None, context=None):
    reply, _meta = await _generate_bot_text(bot, room, question=question, context=context, purpose="reply")
    return reply


async def generate_bot_defense(bot, accusation, room):
    reply, _meta = await _generate_bot_text(
        bot,
        room,
        question="Você foi acusado de ser o assassino. Apresente uma defesa curta, tensa e coerente.",
        context={"phase": "defense"},
        purpose="defense",
        accusation=accusation,
    )
    return reply


async def generate_bot_vote(bot, accusation, room):
    reply, meta = await _generate_bot_text(
        bot,
        room,
        question="Vote apenas com uma palavra: culpado, inocente ou abstencao. Considere sua personalidade e suspeitas.",
        context={"phase": "voting"},
        purpose="vote",
        accusation=accusation,
    )
    lowered = (reply or "").lower()
    if "culpado" in lowered:
        return "culpado"
    if "absten" in lowered:
        return "abstencao"
    if "inocente" in lowered:
        return "inocente"
    accused = str((accusation or {}).get("accused_id", ""))
    alive = get_alive_players(room)
    return select_bot_vote(
        room_id=room.get("room_id", ""),
        bot_name=_bot_name(bot),
        accused=accused,
        bot_is_killer=bool(bot.get("is_killer")) if isinstance(bot, dict) else False,
        alive_players=[p.get("name") for p in alive],
    )


async def generate_case_with_ai(theme=None):
    prompt = CREATE_CASE_TEMPLATE
    if theme:
        prompt = f"{CREATE_CASE_TEMPLATE}\n\nTema solicitado: {theme}"
    messages = [
        {"role": "system", "content": SYSTEM_GAME_MASTER},
        {"role": "user", "content": prompt},
    ]
    text = await call_openrouter(messages, temperature=0.8, max_tokens=2000, timeout=float(os.getenv("AI_TIMEOUT_SECONDS", "10")))
    return text or generate_fallback_case()


async def bot_generate_response(bot_name: str, context: dict, question: str = None) -> str:
    """Compatibilidade: usa o novo motor OpenRouter dos bots com fallback local."""
    room = {
        "room_id": context.get("room_id", ""),
        "case": {
            "descricao": context.get("case_description", ""),
            "historia": context.get("case_history", ""),
            "local_corpo": context.get("case_location", ""),
            "arma_crime": context.get("case_weapon", ""),
            "evidencias": context.get("evidences", []),
            "suspeitos": context.get("suspects", []),
        },
        "chat": context.get("chat_history", []),
        "phase": context.get("phase", "turn"),
        "players": context.get("players", []),
    }
    return await generate_bot_reply({"name": bot_name, "id": bot_name}, room, question=question, context=context)

