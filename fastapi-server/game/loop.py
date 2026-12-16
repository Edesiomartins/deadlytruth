"""Loop da partida. A regra não muda em relação ao trecho que saiu de main.py."""
import asyncio
import json
import logging
import random
import re
import time

from bot_memory import add_clue_to_bot, init_bot_memory, select_bot_kill_target
from game.ai_text import BOT_PERSONALITIES, get_active_ai_provider, is_openrouter_configured
from game.bots import process_bot_turn
from game.cases import mode_rules, opening_case_json, public_case_text, should_use_ai_case, to_public_case
from game.messaging import broadcast, get_alive_players, normalize_players, send_private_to_player, set_phase
from game.parsing import CaseData, extract_json_from_string
from game.payloads import build_turn_start_payload
from game.phases import finish_game, wait_human_turn
from game.protocol import build_game_start_payload
from game.rules import check_win_conditions, kill_player
from game.runtime import ROOMS
from game.state_machine import (
    advance_turn,
    complete_consumed_turn,
    opens_new_round,
    reset_room_for_new_match,
    validate_player_count,
)
from game_state import add_clue, get_current_turn, register_player, set_case_summary, set_current_turn, set_killer_id
from persistence_layer import flush_killer_to_db, flush_turn_to_db
from prompts import CREATE_CASE_TEMPLATE

logger = logging.getLogger(__name__)


async def game_loop(room_id: str):
    """Loop principal do jogo - gera o caso pelo provedor de IA ativo e gerencia os turnos."""
    logger.info(f"\n{'='*60}")
    logger.info(f"🎮 game_loop INICIADO para sala {room_id}")
    logger.info(f"{'='*60}\n")
    
    room = ROOMS.get(room_id)
    if not room:
        logger.error(f"❌ Sala {room_id} não encontrada no game_loop")
        return
    
    participantes = normalize_players(room.get("players", []))
    room["players"] = participantes
    num_jogadores = len(participantes)
    logger.info(f"👥 Número de participantes: {num_jogadores}")
    
    count_error = validate_player_count(num_jogadores)
    if count_error:
        logger.error("❌ %s", count_error)
        room["game_active"] = False
        await broadcast(room_id, {
            "type": "error",
            "message": count_error,
        })
        return
    
    reset_room_for_new_match(room)
    room["game_active"] = True
    room["active_accusation"] = None
    room["active_interrogation"] = None
    room["votes"] = {}
    set_phase(room_id, "intro")
    logger.info(f"✅ Jogo ativado para sala {room_id}\n")
    
    for p in participantes:
        p["is_killer"] = False
        register_player(room_id, str(p["id"]))
        if p.get("is_bot"):
            init_bot_memory(room_id, p.get("name"), personality=BOT_PERSONALITIES.get(p.get("name"), {}).get("personality", "neutral"))
            logger.info(f"🧠 Memória do Bot {p.get('name')} inicializada na sala {room_id}")

    logger.info(f"🎲 Escolhendo assassino entre {len(participantes)} participantes")
    killer = random.choice(participantes)
    killer["is_killer"] = True
    killer_id = str(killer["id"])
    killer_name = killer.get("name", "Assassino")
    logger.info(f"🔪 Assassino escolhido internamente: {killer.get('name')} ID={killer.get('id')}")
    room["killer_id"] = killer_id
    set_killer_id(room_id, killer_id)
    flush_killer_to_db(room_id, killer_id)
    logger.info(f"[GAME_PHASE] room={room_id} killer_chosen id={killer_id} name={killer_name}")
    if not killer.get("is_bot"):
        await send_private_to_player(room_id, killer_id, {
            "type": "you_are_killer",
            "player_id": killer_id,
            "player_name": killer_name,
            "message": "Você é o ASSASSINO. Elimine os inocentes sem ser condenado.",
            "secret": True,
        })
    
    # Inicializa contador de mortes da rodada
    room["kills_this_round"] = 0
    
    await broadcast(
        room_id,
        {
            "type": "game_starting",
            "status": "generating_case",
            "message": "O Mestre está tecendo a história...",
        },
    )
    
    # Gerar o caso com randomização
    cenarios = ["Hotel-Cassino", "Mansão", "Praia", "Parque", "Teatro"]
    niveis = ["Iniciante", "Intermediário", "Avançado"]
    
    # Randomiza cenário e nível para cada jogo
    cenario_escolhido = room.get("cenario") or random.choice(cenarios)
    nivel_escolhido = room.get("nivel") or random.choice(niveis)
    
    # Adiciona um ID único para cada caso
    import uuid
    case_id_unique = f"CASE-{uuid.uuid4().hex[:8].upper()}"
    
    logger.info("Gerando caso: %s - %s (ID: %s)", cenario_escolhido, nivel_escolhido, case_id_unique)
    
    prompt_dinamico = CREATE_CASE_TEMPLATE.format(
        cenario=cenario_escolhido,
        nivel=nivel_escolhido,
        num_jogadores=num_jogadores
    )
    
    active_provider = get_active_ai_provider()
    rules = mode_rules(room.get("mode"))
    room["mode"] = rules["mode"]
    room["turn_timeout"] = rules["turn_timeout"]
    room["max_rounds"] = rules["max_rounds"]
    use_ai_case = should_use_ai_case(room)
    logger.info(
        "Caso de abertura: room=%s mode=%s ai=%s cenario=%s nivel=%s jogadores=%s",
        room_id, rules["mode"], use_ai_case, cenario_escolhido, nivel_escolhido, num_jogadores,
    )

    try:
        case_json = await opening_case_json(
            room,
            cenario=cenario_escolhido,
            nivel=nivel_escolhido,
            num_jogadores=num_jogadores,
            prompt=prompt_dinamico if use_ai_case else "",
        )
        
        if not case_json:
            raise ValueError("generate_case retornou None ou vazio")
        
        logger.info(f"✅ Resposta do MOTOR MESTRE recebida (tamanho: {len(case_json)} caracteres)")
        logger.debug(f"   Primeiros 300 chars: {case_json[:300]}...")
        
        # ✅ CORREÇÃO: Parsear a string JSON para um objeto Python ANTES de usar
        if isinstance(case_json, str):
            try:
                # Tenta extrair JSON de markdown se necessário
                json_str = case_json
                if '```json' in json_str:
                    match = re.search(r'```json\s*(.*?)\s*```', json_str, re.DOTALL)
                    if match:
                        json_str = match.group(1).strip()
                        logger.info("📝 JSON extraído de bloco markdown")
                
                # Limpar zeros à esquerda de números inteiros para evitar erros de sintaxe JSON
                json_str = re.sub(r'([:\s,\[])0+(\d+)', r'\1\2', json_str)
                
                # Parseia para dict Python
                case_data = json.loads(json_str)
                logger.info(f"✅ Caso parseado de string JSON para objeto Python (tipo: {type(case_data)})")
            except json.JSONDecodeError as e:
                logger.error(f"❌ Erro ao parsear JSON do caso: {e}")
                logger.error(f"   Conteúdo recebido: {case_json[:500]}")
                # Usa extract_json_from_string como fallback
                case_data = extract_json_from_string(case_json, validate_with_pydantic=CaseData)
        elif isinstance(case_json, dict):
            # Já é um dict, usa diretamente
            case_data = case_json
            logger.info("✅ Caso já é um objeto Python (dict)")
        else:
            logger.warning(f"⚠️ Tipo inesperado de case_json: {type(case_json)}")
            case_data = extract_json_from_string(str(case_json), validate_with_pydantic=CaseData)
        
    except Exception as e:
        logger.exception("Erro ao chamar generate_case (Motor Mestre): %s", e)
        
        logger.warning(
            f"⚠️ Falha ao gerar caso com provedor ativo={active_provider}. "
            f"OpenRouter configurado={'sim' if is_openrouter_configured() else 'não'}"
        )
        
        # Usa um caso de fallback
        case_json = json.dumps({
            "case_id": case_id_unique,
            "descricao": "Um mistério foi revelado... Um assassinato ocorreu e você precisa descobrir o culpado.",
            "historia": "A investigação está em andamento. Reúna pistas e descubra a verdade.",
            "local_corpo": cenario_escolhido,
            "arma_crime": "Desconhecida",
            "suspeitos": [],
            "evidencias": []
        })
        logger.warning(f"⚠️ Usando caso de fallback (MOTOR MESTRE não funcionou) para sala {room_id}")
        # ✅ CORREÇÃO: Parsear o fallback também para dict
        case_data = json.loads(case_json)
    
    # ✅ CORREÇÃO: Garantir que case_data seja sempre um dict Python ANTES de usar
    if not isinstance(case_data, dict):
        logger.error(f"❌ case_data não é dict após parse, tipo: {type(case_data)}")
        if isinstance(case_data, str):
            try:
                case_data = json.loads(case_data)
            except:
                case_data = extract_json_from_string(case_data, validate_with_pydantic=CaseData)
        else:
            case_data = extract_json_from_string(str(case_data), validate_with_pydantic=CaseData)
    
    logger.info(f"✅ Caso parseado e validado para sala {room_id} (tipo: {type(case_data)}, case_id: {case_data.get('case_id', 'N/A')})")
    
    # Salva o resumo do caso no game_state (alinhado com a dinâmica: todos são suspeitos, um é assassino)
    case_summary_text = public_case_text(case_data) if isinstance(case_data, dict) else str(case_data)
    set_case_summary(room_id, case_summary_text)

    # Só o caso público entra na lista compartilhada. O JSON completo contém
    # pistas_iniciais, segredos e culpado_id.
    case_text = public_case_text(case_data) if isinstance(case_data, dict) else str(case_data)
    for line in case_text.splitlines():
        if "pista:" in line.lower() or "pista" in line.lower():
            pista_extraida = line.strip()
            if pista_extraida:
                add_clue(room_id, pista_extraida)
    
    # Inicializa variável para pistas extraídas
    frases_importantes = []
    
    try:
        # ✅ CORREÇÃO: case_data já é um dict Python, não precisa parsear novamente
        # case_data = extract_json_from_string(case_json, validate_with_pydantic=CaseData)  # REMOVIDO
        
        # 🔍 Extrai pistas automáticas a partir do caso gerado
        historia = case_data.get("historia", "")
        descricao = case_data.get("descricao", "")
        
        # Gera pistas automáticas a partir de palavras-chave
        texto_completo = f"{historia} {descricao}".lower()
        
        for linha in (historia + " " + descricao).split("."):
            linha_lower = linha.lower().strip()
            if any(palavra in linha_lower for palavra in ["encontrado", "pista", "objeto", "vestígio", "sangue", "arma", "pegada", "impressão", "documento", "carta", "nota", "marca", "cicatriz", "tatuagem", "anél", "relógio", "foto", "vídeo"]):
                if len(linha_lower) > 10:  # Ignora frases muito curtas
                    pista_extraida = linha.strip()
                    if pista_extraida and pista_extraida not in frases_importantes:
                        frases_importantes.append(pista_extraida)
                        add_clue(room_id, pista_extraida)
        
        logger.info("%s pistas extraídas automaticamente do caso", len(frases_importantes))
        
        # Garante que case_data seja um dict
        if not isinstance(case_data, dict):
            logger.warning("case_data não é dict; convertendo tipo=%s", type(case_data))
            if isinstance(case_data, str):
                try:
                    case_data = json.loads(case_data)
                except:
                    case_data = {"descricao": case_data[:500]}
        
        # Garante que o case_id seja único
        if not case_data.get("case_id") or case_data.get("case_id") == "ERRO":
            case_data["case_id"] = case_id_unique
        case_data["nivel"] = nivel_escolhido
        case_data["cenario"] = cenario_escolhido
        
        # Garante que todos os campos necessários existam
        if "descricao" not in case_data:
            case_data["descricao"] = case_data.get("descricao", "Um mistério foi revelado...")
        if "historia" not in case_data:
            case_data["historia"] = case_data.get("historia", "")
        if "local_corpo" not in case_data:
            case_data["local_corpo"] = case_data.get("local_corpo", "")
        if "arma_crime" not in case_data:
            case_data["arma_crime"] = case_data.get("arma_crime", "")
        if "suspeitos" not in case_data:
            case_data["suspeitos"] = case_data.get("suspeitos", [])
        if "evidencias" not in case_data:
            case_data["evidencias"] = case_data.get("evidencias", [])
            
        logger.info("Caso gerado com sucesso: %s - %s...", case_data.get("case_id"), case_data.get("descricao", "")[:100])
        
    except Exception as e:
        logger.exception("Erro ao processar caso: %s; resposta=%s", e, case_json[:500])
        # Cria um caso de fallback
        case_data = {
            "case_id": case_id_unique,
            "nivel": nivel_escolhido,
            "cenario": cenario_escolhido,
            "descricao": "Um mistério foi revelado... Um assassinato ocorreu e você precisa descobrir o culpado.",
            "historia": case_json[:1000] if len(case_json) > 0 else "História do caso em análise...",
            "local_corpo": cenario_escolhido,
            "arma_crime": "Desconhecida",
            "suspeitos": [],
            "evidencias": []
        }
    
    # SALVAR NA SALA (Importante para quem entrar depois)
    room["case_source"] = case_data
    room["case"] = to_public_case(case_data) 

    # Atualiza o game_state com o resumo formatado do caso
    case_summary = f"{case_data.get('descricao', '')} {case_data.get('historia', '')}"
    set_case_summary(room_id, case_summary)
    
    # Envia mensagem tipo "caso" com o caso processado (já como objeto JSON)
    # IMPORTANTE: Envia como string JSON para o handler "caso" no frontend
    await broadcast(room_id, {
        "type": "caso",
        "text": json.dumps(room.get("case") or to_public_case(case_data))
    })
    
    # Log para debug
    logger.info("Mensagem 'caso' enviada")
    
    # Adiciona evidências iniciais ao game_state, propaga para bots e envia como pistas
    evidencias = case_data.get("evidencias", [])
    for evidencia in evidencias:
        add_clue(room_id, evidencia)
        for p in participantes:
            if isinstance(p, dict) and (p.get("is_bot") or p.get("isBot")):
                add_clue_to_bot(room_id, p.get("name"), evidencia)
        # Envia pista inicial como mensagem tipo "pista"
        await broadcast(room_id, {
            "type": "pista",
            "text": evidencia
        })
    
    from game.private_clues import deliver_private_clues
    await deliver_private_clues(room_id)

    # Envia pistas extraídas automaticamente e propaga para bots
    for pista in frases_importantes:
        for p in participantes:
            if isinstance(p, dict) and (p.get("is_bot") or p.get("isBot")):
                add_clue_to_bot(room_id, p.get("name"), pista)
        await broadcast(room_id, {
            "type": "pista",
            "text": pista
        })

    # Validação final: garante que case_data seja um dict válido antes de enviar
    if not isinstance(case_data, dict):
        logger.warning("case_data não é dict antes de enviar, tipo=%s", type(case_data))
        if isinstance(case_data, str):
            try:
                case_data = json.loads(case_data)
                logger.info("case_data convertido de string para dict")
            except Exception as e:
                logger.warning("Erro ao converter case_data: %s", e)
                case_data = {"descricao": case_data[:500]}
        else:
            case_data = {
                "case_id": case_id_unique,
                "descricao": str(case_data)[:500] if case_data else "Um mistério foi revelado...",
                "historia": "",
                "local_corpo": cenario_escolhido,
                "arma_crime": "",
                "suspeitos": [],
                "evidencias": []
            }
    
    logger.info("Enviando caso para jogadores: case_id=%s tipo=%s", case_data.get("case_id"), type(case_data))

    # ✅ CORREÇÃO: Garantir que case_data seja um dict Python antes de enviar
    if not isinstance(case_data, dict):
        logger.error(f"❌ case_data não é dict antes de game_start, tipo: {type(case_data)}")
        if isinstance(case_data, str):
            try:
                case_data = json.loads(case_data)
            except:
                case_data = {"descricao": case_data[:500]}
        else:
            case_data = {"descricao": str(case_data)[:500]}
    
    # ✅ Enviar game_start no formato plano unificado (v1)
    game_start_payload = build_game_start_payload(
        case=room["case"],
        players=participantes,
        current_turn_player_id=str(get_current_turn(room_id) or ""),
        phase="intro",
        game_duration_minutes=max(1, int(rules["game_max_duration"] // 60)),
        late_join=False,
    )
    game_start_payload["mode"] = rules["mode"]
    game_start_payload["turn_timeout"] = rules["turn_timeout"]
    from game.investigation import places_for_snapshot
    game_start_payload["comodos"] = places_for_snapshot(room)
    
    logger.info(f"📤 Enviando game_start para {len(participantes)} jogadores em {room_id}")
    await broadcast(room_id, game_start_payload)
    
    logger.info(f"✅ Mensagem 'game_start' enviada com sucesso (case_id: {case_data.get('case_id', 'N/A')})")
    set_phase(room_id, "investigation")

    # 2. Inicia a sequência de turnos com controle de tempo
    game_start_time = time.time()
    game_min_duration = 0
    game_max_duration = rules["game_max_duration"]
    turn_timeout = rules["turn_timeout"]
    
    room["game_start_time"] = game_start_time
    room["game_min_duration"] = game_min_duration
    room["game_max_duration"] = game_max_duration
    room["current_turn"] = 0
    room["round_number"] = 0
    last_played_index = None
    
    while room.get("game_active", False):
        # Verifica tempo total do jogo
        elapsed_time = time.time() - game_start_time
        
        # Se passou do tempo máximo, força fim do jogo
        if elapsed_time >= game_max_duration:
            await broadcast(room_id, {
                "type": "game_end",
                "winner": "tempo_esgotado",
                "winner_name": "Tempo máximo atingido",
                "reason": f"O jogo atingiu o tempo máximo de {int(game_max_duration // 60)} minutos."
            })
            room["game_active"] = False
            break
        
        participantes = room.get("players", participantes)
        alive_players = get_alive_players(room)
        if not alive_players:
            break
            
        # Pega o jogador da vez pelo índice central
        idx = room.get("current_turn", 0)
        if idx >= len(participantes):
            idx = 0
            room["current_turn"] = 0
            
        player_data = participantes[idx]
        
        # Pula mortos com um único avanço, até o próximo vivo.
        if isinstance(player_data, dict) and player_data.get("status") == "dead":
            advance_turn(room)
            set_current_turn(room_id, str(room.get("current_turn_player_id") or ""))
            continue
            
        # Nova rodada também quando o índice 0 está morto e a fila volta antes dele.
        round_started = opens_new_round(last_played_index, idx)
        if round_started:
            next_round = int(room.get("round_number") or 0) + 1
            max_rounds = room.get("max_rounds")
            if max_rounds and next_round > int(max_rounds):
                await broadcast(room_id, {
                    "type": "game_end",
                    "winner": "rodadas",
                    "winner_name": "Limite de rodadas",
                    "reason": f"A partida relâmpago terminou após {max_rounds} rodadas.",
                })
                room["game_active"] = False
                break
            room["round_number"] = next_round
            room["kills_this_round"] = 0
        last_played_index = idx

        # Verifica se é um bot
        is_bot = player_data.get("isBot", False) if isinstance(player_data, dict) else False
        player_name = player_data.get("name", f"Jogador {idx+1}") if isinstance(player_data, dict) else str(player_data)
        is_killer = player_data.get("is_killer", False) if isinstance(player_data, dict) else False
        
        player_identifier = str(player_data.get("id")) if isinstance(player_data, dict) else str(idx + 1)
        player_id = player_identifier

        # Atualiza o turno atual no game_state (sempre como string)
        room["current_turn_player_id"] = player_identifier
        room["turn_deadline"] = time.time() + turn_timeout
        set_current_turn(room_id, player_identifier)
        flush_turn_to_db(room_id, player_identifier)
        set_phase(room_id, "turn")
        
        # Verifica se já passou o tempo mínimo
        can_end_game = elapsed_time >= game_min_duration
        game_time_remaining = max(0, game_max_duration - elapsed_time)
        
        if not player_identifier:
            player_identifier = str(player_id) if player_id else player_name
            logger.warning(f"⚠️ player_identifier estava vazio, definido para {player_identifier}")
            
        # Envia início de turno. O papel secreto não entra no broadcast.
        turn_payload = build_turn_start_payload(
            player_id=str(player_id),
            player_name=player_name,
            turn_index=idx,
            time_limit=turn_timeout,
            game_time_remaining=int(game_time_remaining),
            game_elapsed_time=int(elapsed_time),
            can_end_game=can_end_game,
            is_bot=is_bot,
            is_killer=is_killer,
        )
        if round_started:
            from game.investigation import places_for_snapshot
            turn_payload["comodos"] = places_for_snapshot(room)
        
        logger.info(f"📤 Enviando turn_start: turnoAtual={turn_payload['turnoAtual']}, player={player_name}")
        logger.info(f"[TURN] room={room_id} player_id={player_identifier} name={player_name}")
        await broadcast(room_id, turn_payload)
        
        # Se for bot:
        if is_bot:
            if is_killer:
                # Bot assassino decide se mata (30% de chance se houver alvos)
                alive_targets = [p for p in participantes if isinstance(p, dict) and
                                p.get("status") == "alive" and not p.get("is_killer")]
                if alive_targets and random.random() < 0.3:
                    # Uses strategy from bot memory
                    target = select_bot_kill_target(room_id, player_name, alive_targets)
                    if target:
                        target_id = target.get("id") if isinstance(target, dict) else str(target)
                        result = await kill_player(room_id, player_identifier, target_id)
                        if result.get("success"):
                            await asyncio.sleep(2)  # Pausa dramática
                            
            if room.get("game_active", False):
                await process_bot_turn(room_id, idx, player_data)
        else:
            outcome = await wait_human_turn(
                room_id,
                player_name=player_name,
                turn_index=idx,
                game_start_time=game_start_time,
                game_max_duration=game_max_duration,
                game_min_duration=game_min_duration,
            )
            if outcome == "ended" or not room.get("game_active", False):
                break
            if not player_data.get("is_connected", True):
                logger.info(f"⏭️ Turno de {player_name} encerrado devido à desconexão.")

        if not room.get("game_active", False):
            break

        win_check = await check_win_conditions(room_id)
        if win_check.get("game_ended"):
            await finish_game(room_id, win_check)
            break

        # Um único avanço, aqui e em mais nenhum lugar do turno.
        next_id = complete_consumed_turn(room)
        set_current_turn(room_id, next_id)
        logger.info(f"[TURN] room={room_id} advance_once next={next_id}")

    room["game_active"] = False

