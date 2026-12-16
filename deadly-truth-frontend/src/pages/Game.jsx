import { useState, useEffect, useEffectEvent, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { useGameSocket } from "../context/GameSocketContext";

/* Os cases são blocos mutuamente exclusivos do protocolo WebSocket. */
/* eslint-disable no-case-declarations */

export default function Game() {
    const { roomId } = useGameSocket();
    return <GameRoom key={roomId} />;
}

function GameRoom() {
    const navigate = useNavigate();
    const { connected, status, send, subscribe } = useGameSocket();
    
    // ✅ ESTADO DO JOGO
    const [myPlayerId, setMyPlayerId] = useState(null);  // player_id oficial (string estável)
    const [myPlayerName, setMyPlayerName] = useState(null);  // Nome do jogador
    const [currentTurnPlayerId, setCurrentTurnPlayerId] = useState(null);
    const [players, setPlayers] = useState([]);
    const [caso, setCaso] = useState(null);
    const [pistas, setPistas] = useState([]);
    const [myClues, setMyClues] = useState([]);
    const [shareTarget, setShareTarget] = useState("todos");
    const [comodos, setComodos] = useState([]);
    const [messages, setMessages] = useState([]);
    const [messageInput, setMessageInput] = useState("");
    const [gameState, setGameState] = useState("lobby");
    const [systemMessage, setSystemMessage] = useState("");
    const [currentPlayerName, setCurrentPlayerName] = useState(null);
    const [turnTimeRemaining, setTurnTimeRemaining] = useState(60);
    const [gameTimeRemaining, setGameTimeRemaining] = useState(7200);
    const [gameElapsedTime, setGameElapsedTime] = useState(0);
    
    // ✅ NOVOS ESTADOS PARA O SISTEMA DE ASSASSINATO
    const [isKiller, setIsKiller] = useState(false);
    const [selectedTarget, setSelectedTarget] = useState(null);
    const [showKillModal, setShowKillModal] = useState(false);
    
    // ✅ NOVOS ESTADOS PARA O SISTEMA DE VOTACAO E ACUSACAO
    const [votingActive, setVotingActive] = useState(false);
    const [accusedPlayerName, setAccusedPlayerName] = useState("");
    const [accuserPlayerName, setAccuserPlayerName] = useState("");
    const [hasVoted, setHasVoted] = useState(false);
    const [endgameData, setEndgameData] = useState(null);
    const [activeAccusation, setActiveAccusation] = useState(null);
    const [defenseInput, setDefenseInput] = useState("");
    
    // ✅ NOVOS ESTADOS PARA O SISTEMA DE INTERROGATORIO
    const [showInterrogateModal, setShowInterrogateModal] = useState(false);
    const [interrogatedTarget, setInterrogatedTarget] = useState(null);
    const [questionInput, setQuestionInput] = useState("");
    const [activeInterrogation, setActiveInterrogation] = useState(null); // { interrogator, target, question }
    const [interrogationResponseInput, setInterrogationResponseInput] = useState("");
    
    const messagesEndRef = useRef(null);
    const turnTimerRef = useRef(null);
    const messageIdRef = useRef(0);

    const normalizePlayer = (player) => ({
        ...player,
        id: String(player?.id ?? player?.numeric_id ?? player?.name ?? ""),
        numeric_id: player?.numeric_id,
        name: player?.name || player?.nickname || String(player?.id ?? ""),
        nickname: player?.nickname || player?.name || String(player?.id ?? ""),
        status: player?.status === "dead" ? "dead" : "alive",
        is_bot: Boolean(player?.is_bot || player?.isBot),
        isBot: Boolean(player?.is_bot || player?.isBot),
    });

    const normalizePlayers = (list) => Array.isArray(list) ? list.map(normalizePlayer) : [];

    const scrollToBottom = () => {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    };

    useEffect(() => {
        return () => {
            if (turnTimerRef.current) {
                clearInterval(turnTimerRef.current);
            }
        };
    }, []);

    useEffect(() => {
        scrollToBottom();
    }, [messages]);

    // ✅ HANDLER DE MENSAGENS WEBSOCKET (Contrato v1 — apenas nomes canônicos)
    const handleWebSocketMessage = useEffectEvent((message) => {
        if (!message || typeof message !== "object" || typeof message.type !== "string") {
            return;
        }
        const messageId = ++messageIdRef.current;
        switch (message.type) {
            case "hello":
                console.log("👋 Conectado à sala", message);
                const officialId = message.player_id ?? message.payload?.player_id;
                if (officialId !== undefined && officialId !== null && officialId !== "") {
                    setMyPlayerId(String(officialId));
                }
                // ✅ Salvar também o nome do jogador
                if (message.payload?.player_name) {
                    setMyPlayerName(message.payload.player_name);
                    console.log("✅ Seu nome:", message.payload.player_name);
                }
                // Inicializa lista de jogadores se disponível
                if (message.players_list && Array.isArray(message.players_list)) {
                    setPlayers(normalizePlayers(message.players_list));
                } else if (message.payload?.players && Array.isArray(message.payload.players)) {
                    setPlayers(normalizePlayers(message.payload.players));
                }
                // Handler para caso recebido via hello
                if (message.case || message.payload?.case) {
                    setCaso(message.case || message.payload.case);
                }
                const helloTurnId = message.current_turn_player_id || message.payload?.current_turn_player_id;
                if (helloTurnId) {
                    setCurrentTurnPlayerId(String(helloTurnId));
                }
                break;

            case "game_starting":
                console.log("⏳ Preparando partida:", message.message);
                if (message.status === "generating_case") {
                    setPistas([]);
                }
                if (message.message) {
                    setSystemMessage(message.message);
                }
                break;
            
            case "game_start":
                console.log("🎮 Jogo iniciado!");
                setEndgameData(null);
                if (message.case) {
                    setCaso(message.case);
                }
                if (Array.isArray(message.players)) {
                    setPlayers(normalizePlayers(message.players));
                }
                setGameState(message.phase || "intro");
                
                // ✅ Definir current_turn_player_id
                const currentTurnId = String(message.current_turn_player_id || "");
                if (currentTurnId) {
                    setCurrentTurnPlayerId(currentTurnId);
                    setCurrentPlayerName(
                        normalizePlayers(message.players).find((player) => player.id === currentTurnId)?.name ?? null
                    );
                    console.log("🎯 Turno atual:", currentTurnId);
                } else {
                    console.warn("⚠️ current_turn_player_id está vazio!");
                }
                
                setSystemMessage(message.message || "🎭 O MESTRE ANUNCIA: O mistério começou!");
                if (Array.isArray(message.comodos)) {
                    setComodos(message.comodos);
                }
                break;
            
            case "turn_start":
                console.log("🎯 Novo turno:", message.player_name);
                {
                const nextPhase = message.phase || "turn";
                const subphase = nextPhase === "defense" || nextPhase === "voting" || nextPhase === "interrogation";
                setGameState(nextPhase);
                if (!subphase) {
                    setActiveAccusation(null);
                    setVotingActive(false);
                }
                if (Array.isArray(message.comodos)) {
                    setComodos(message.comodos);
                }
                }
                
                // ✅ CRÍTICO: Usar player_id, não turnoAtual
                const newTurnoId = String(message.player_id || message.turnoAtual || message.player_identifier || "");
                if (newTurnoId) {
                    setCurrentTurnPlayerId(newTurnoId);
                    console.log("🎯 Turno ID:", newTurnoId);
                    console.log("✅ Seu turno?", myPlayerId === newTurnoId);
                } else {
                    console.warn("⚠️ player_id do turn_start está vazio!");
                }
                
                setCurrentPlayerName(message.player_name || message.player || "Jogador");
                
                if (message.time_limit) {
                    setTurnTimeRemaining(message.time_limit);
                }
                if (message.game_time_remaining !== undefined) {
                    setGameTimeRemaining(message.game_time_remaining);
                }
                if (message.game_elapsed_time !== undefined) {
                    setGameElapsedTime(message.game_elapsed_time);
                }
                
                // Inicia contador do turno
                if (turnTimerRef.current) {
                    clearInterval(turnTimerRef.current);
                }
                turnTimerRef.current = setInterval(() => {
                    setTurnTimeRemaining(prev => {
                        const newTime = Math.max(0, prev - 1);
                        if (newTime === 0) {
                            clearInterval(turnTimerRef.current);
                        }
                        return newTime;
                    });
                }, 1000);
                
                setSystemMessage(`🎯 Turno de ${message.player_name || message.player || "Jogador"}`);
                break;
            
            case "time_out":
                if (message.message) {
                    setSystemMessage(message.message);
                    setMessages(prev => [...prev, {
                        id: Date.now() + Math.random(),
                        player: "SISTEMA",
                        text: message.message,
                        dead: false,
                        system: true,
                        time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                    }]);
                }
                break;

            case "player_message":
                if (Array.isArray(message.comodos)) {
                    setComodos(message.comodos);
                }
                console.log("💬 Mensagem:", message.player || message.player_id, message.message || message.content);
                setMessages(prev => [...prev, {
                    id: messageId,
                    player: message.player || message.player_id || "Jogador",
                    text: message.message || message.content || "",
                    dead: message.dead || false,
                    aiSource: message.ai_source,
                    aiModel: message.ai_model,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                break;
            
            case "pista_privada":
                if (message.text) {
                    setMyClues((prev) => prev.includes(message.text) ? prev : [...prev, message.text]);
                }
                break;

            case "pista":
                console.log("🔍 Pista:", message.text);
                setPistas(prev => [...prev, message.text]);
                setMessages(prev => [...prev, {
                    id: messageId,
                    player: "🧠 MESTRE",
                    text: message.text,
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                break;
            
            case "caso":
                console.log("📋 Caso recebido via mensagem tipo 'caso'");
                try {
                    let jsonStr = message.text;
                    // Tenta extrair JSON de markdown se necessário
                    if (typeof jsonStr === "string" && jsonStr.includes('```json')) {
                        const match = jsonStr.match(/```json\s*([\s\S]*?)\s*```/);
                        if (match) jsonStr = match[1];
                    }
                    const parsed = typeof jsonStr === "string" ? JSON.parse(jsonStr) : jsonStr;
                    if (parsed && typeof parsed === "object") {
                        setCaso(parsed);
                        setSystemMessage("🎭 O MESTRE ANUNCIA: O mistério começou!");
                    }
                } catch (error) {
                    console.error("❌ Erro ao parsear caso:", error);
                }
                break;
            
            case "you_are_killer":
                console.log("🔪 Você é o assassino!");
                setIsKiller(true); // ✅ ATUALIZA ESTADO isKiller
                setSystemMessage("🔪 VOCÊ É O ASSASSINO! Mate seus inimigos sem ser descoberto.");
                break;
            
            case "player_death": // ✅ TRATAR MORTE DE JOGADOR
                console.log("💀 Jogador morto:", message.victim_name || message.victim);
                const victimName = message.victim_name || message.victim || "Jogador";
                setMessages(prev => [...prev, {
                    id: messageId,
                    player: "SISTEMA",
                    text: `💀 ${victimName} foi encontrado morto!`,
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                // Atualizar o estado dos jogadores para refletir a morte
                setPlayers(prev => prev.map(p => 
                    String(p.id) === String(message.victim_id) || p.name === victimName || p.nickname === victimName
                        ? { ...p, is_alive: false, status: "dead" } 
                        : p
                ));
                // Adiciona pista se houver
                if (message.clue) {
                    setPistas(prev => [...prev, message.clue]);
                }
                break;
            
            case "players_update":
                console.log("👥 Jogadores atualizados:", message.players);
                if (Array.isArray(message.players)) {
                    setPlayers(normalizePlayers(message.players));
                }
                if (message.message) {
                    setSystemMessage(message.message);
                }
                break;
            
            case "time_update":
                if (message.phase === "defense" || message.phase === "voting" || message.phase === "interrogation") {
                    setGameState(message.phase);
                }
                if (message.turn_time_remaining !== undefined) {
                    setTurnTimeRemaining(message.turn_time_remaining);
                }
                if (message.game_time_remaining !== undefined) {
                    setGameTimeRemaining(message.game_time_remaining);
                }
                if (message.game_elapsed_time !== undefined) {
                    setGameElapsedTime(message.game_elapsed_time);
                }
                break;

            case "snapshot": {
                // Campo ausente não apaga o que a tela já mostrou (lista, caso, pistas).
                if (message.phase) {
                    setGameState(message.phase);
                }
                if (message.phase === "voting") {
                    setVotingActive(true);
                } else if (message.phase === "defense" || message.phase === "turn" || message.phase === "ended") {
                    setVotingActive(message.phase === "voting");
                }
                if (message.current_turn_player_id !== undefined && message.current_turn_player_id !== null && message.current_turn_player_id !== "") {
                    const turnId = String(message.current_turn_player_id);
                    setCurrentTurnPlayerId(turnId);
                    if (Array.isArray(message.players)) {
                        const current = normalizePlayers(message.players).find((player) => player.id === turnId);
                        if (current?.name) setCurrentPlayerName(current.name);
                    }
                }
                if (Array.isArray(message.players)) {
                    setPlayers(normalizePlayers(message.players));
                }
                if (message.case && typeof message.case === "object") {
                    setCaso(message.case);
                }
                if (Array.isArray(message.my_clues)) {
                    setMyClues(message.my_clues);
                }
                if (Array.isArray(message.comodos)) {
                    setComodos(message.comodos);
                }
                if (typeof message.you_are_killer === "boolean") {
                    setIsKiller(message.you_are_killer);
                }
                if (message.deadlines && typeof message.deadlines === "object") {
                    if (message.deadlines.turn_time_remaining != null) {
                        setTurnTimeRemaining(message.deadlines.turn_time_remaining);
                    }
                    if (message.deadlines.game_time_remaining != null) {
                        setGameTimeRemaining(message.deadlines.game_time_remaining);
                    }
                }
                if (message.active_accusation) {
                    setActiveAccusation(message.active_accusation);
                    setAccusedPlayerName(String(message.active_accusation.accused_id ?? ""));
                    setAccuserPlayerName(String(message.active_accusation.accuser_id ?? ""));
                } else if (message.active_accusation === null) {
                    setActiveAccusation(null);
                    setAccusedPlayerName("");
                    setAccuserPlayerName("");
                }
                if (message.active_interrogation) {
                    setActiveInterrogation({
                        interrogator: message.active_interrogation.interrogator_id,
                        target: message.active_interrogation.target_id,
                        question: message.active_interrogation.question,
                    });
                } else if (message.active_interrogation === null) {
                    setActiveInterrogation(null);
                }
                break;
            }

            case "interrogation_started":
                if (turnTimerRef.current) {
                    clearInterval(turnTimerRef.current);
                    turnTimerRef.current = null;
                }
                setGameState("interrogation");
                setActiveInterrogation({
                    interrogator: message.interrogator_id,
                    target: message.target_id,
                    question: message.question
                });
                setSystemMessage(message.message || `Interrogatório iniciado contra ${message.target_id}.`);
                break;

            case "interrogation_timeout":
                setMessages(prev => [...prev, {
                    id: Date.now() + Math.random(),
                    player: "SISTEMA",
                    text: message.message || "O interrogado permaneceu em silêncio.",
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                break;

            case "interrogation_result":
                setGameState("turn");
                setActiveInterrogation(null);
                setMessages(prev => [...prev, {
                    id: Date.now() + Math.random(),
                    player: "SISTEMA",
                    text: `🔍 Resposta de ${message.player || message.target_id}: "${message.message}"`,
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                setSystemMessage(`Interrogatório de ${message.player || message.target_id} concluído.`);
                break;

            case "accusation_started":
                if (turnTimerRef.current) {
                    clearInterval(turnTimerRef.current);
                    turnTimerRef.current = null;
                }
                setGameState("defense");
                setVotingActive(false);
                setHasVoted(false);
                setActiveAccusation({
                    accuser_id: message.accuser_id,
                    accused_id: message.accused_id,
                    defense_text: null
                });
                setAccusedPlayerName(String(message.accused_id));
                setAccuserPlayerName(String(message.accuser_id));
                setSystemMessage(message.message || `Acusação iniciada contra ${message.accused_id}.`);
                break;

            case "voting_started":
                if (turnTimerRef.current) {
                    clearInterval(turnTimerRef.current);
                    turnTimerRef.current = null;
                }
                setGameState("voting");
                setVotingActive(true);
                setHasVoted(false);
                setActiveAccusation({
                    accuser_id: message.accuser_id,
                    accused_id: message.accused_id,
                    defense_text: message.defense_text
                });
                setAccusedPlayerName(String(message.accused_id));
                setAccuserPlayerName(String(message.accuser_id));
                if (message.message) {
                    setSystemMessage(message.message);
                }
                setMessages(prev => [...prev, {
                    id: Date.now() + Math.random(),
                    player: "SISTEMA",
                    text: `⚖️ Defesa: ${message.defense_text || "Sem defesa."}`,
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                break;

            case "vote_registered":
                console.log("✅ Voto registrado:", message.player_id, message.vote);
                if (String(message.player_id) === String(myPlayerId) || !message.player_id) {
                    setHasVoted(true);
                    setSystemMessage(message.message || `Seu voto (${message.vote || ""}) foi registrado!`);
                } else if (message.message || message.player_name) {
                    setMessages(prev => [...prev, {
                        id: Date.now() + Math.random(),
                        player: "SISTEMA",
                        text: message.message || `🗳️ ${message.player_name} votou.`,
                        dead: false,
                        system: true,
                        time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                    }]);
                }
                break;

            case "voting_result":
                setGameState("resolution");
                setVotingActive(false);
                setAccusedPlayerName("");
                setAccuserPlayerName("");
                setActiveAccusation(null);
                setHasVoted(false);
                setSystemMessage(message.message);
                setMessages(prev => [...prev, {
                    id: Date.now() + Math.random(),
                    player: "SISTEMA",
                    text: `${message.message} (${message.guilty_votes ?? 0} culpado, ${message.innocent_votes ?? 0} inocente, ${message.abstentions ?? 0} abstenções)`,
                    dead: false,
                    system: true,
                    time: new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' })
                }]);
                break;

            case "game_end":
                console.log("🏆 Fim de jogo:", message.winner_name, message.reason);
                setIsKiller(false);
                setGameState("ended");
                setVotingActive(false);
                setEndgameData({
                    winner: message.winner,
                    winner_name: message.winner_name,
                    reason: message.reason,
                    killer_id: message.killer_id,
                    killer_name: message.killer_name
                });
                setSystemMessage(`🏆 Fim de Jogo! Vencedor: ${message.winner_name || message.winner}. ${message.reason || ""}`);
                break;
            
            case "error":
                console.error("❌ Erro:", message.message || message.msg);
                setSystemMessage(`❌ Erro: ${message.message || message.msg || "Ocorreu um erro"}`);
                break;
            
            default:
                // Ignora eventos fora do contrato v1 e campos desconhecidos
                break;
        }
    });

    useEffect(() => {
        return subscribe("game", (message) => {
            try {
                handleWebSocketMessage(message);
            } catch (error) {
                console.error("Erro ao processar mensagem WebSocket:", error);
            }
        });
    }, [subscribe]);
    
    const isMyTurn = Boolean(myPlayerId && currentTurnPlayerId && String(myPlayerId) === String(currentTurnPlayerId));
    const playerStatus = players.find((p) => String(p.id) === String(myPlayerId))?.status || "alive";
    const alivePlayersForKill = players.filter((p) => p.status === "alive" && p.id !== myPlayerId);
    const actionsLocked = gameState === "ended" || Boolean(endgameData);

    const sendCommand = (command) => {
        if (send(command)) return true;
        setSystemMessage("❌ Não conectado ao servidor");
        return false;
    };
    
    console.log("🔍 DEBUG:", {
        myPlayerId,
        myPlayerName,
        currentTurnPlayerId,
        currentPlayerName,
        isMyTurn,
        comparison: `${myPlayerId}/${myPlayerName} === ${currentTurnPlayerId}/${currentPlayerName}`
    });
    
    // ✅ ENVIAR MENSAGEM
    const handleSendMessage = () => {
        console.log("📤 Tentando enviar mensagem");
        console.log("   playerStatus:", playerStatus);
        
        if (actionsLocked || playerStatus === "dead") {
            console.warn("💀 Você está morto!");
            setSystemMessage("💀 Você está morto e não pode mais falar no chat!");
            return;
        }
        
        if (!messageInput.trim()) {
            setSystemMessage("📝 Digite uma mensagem");
            return;
        }
        
        if (!sendCommand({
            type: "message",
            text: messageInput,
            player_id: myPlayerId
        })) return;
        
        setMessageInput("");
        console.log("✅ Mensagem enviada");
    };

    // ✅ PASSAR A VEZ
    const handlePassTurn = () => {
        if (!isMyTurn || gameState !== "turn" || actionsLocked) return;
        if (!sendCommand({ type: "pass_turn" })) return;
        setSystemMessage("⏭️ Você passou a vez!");
    };

    // ✅ INICIAR INTERROGATÓRIO (CLICK NO BOTÃO)
    const handleInterrogateClick = (targetId) => {
        if (!isMyTurn || gameState !== "turn" || actionsLocked) {
            setSystemMessage("❌ Esta ação só fica disponível no seu turno.");
            return;
        }
        setInterrogatedTarget(targetId);
        setQuestionInput("");
        setShowInterrogateModal(true);
    };

    // ✅ ENVIAR PERGUNTA DO INTERROGATÓRIO
    const submitInterrogation = () => {
        if (!interrogatedTarget || !questionInput.trim()) {
            setSystemMessage("⚠️ Digite uma pergunta válida.");
            return;
        }
        
        if (!sendCommand({
            type: "interrogar",
            target: interrogatedTarget,
            question: questionInput.trim()
        })) return;
        
        setShowInterrogateModal(false);
        setInterrogatedTarget(null);
        setQuestionInput("");
        setSystemMessage("🔍 Pergunta enviada!");
    };

    // ✅ ENVIAR RESPOSTA AO INTERROGATÓRIO (QUANDO INTERROGADO)
    const submitInterrogationResponse = () => {
        if (!interrogationResponseInput.trim()) {
            setSystemMessage("⚠️ A resposta não pode ser vazia.");
            return;
        }
        
        if (!sendCommand({
            type: "resposta_interrogatorio",
            message: interrogationResponseInput.trim()
        })) return;
        
        setInterrogationResponseInput("");
        setSystemMessage("✅ Sua defesa foi enviada!");
    };

    const handleLeave = () => {
        navigate("/lobby");
    };

    // ✅ FUNÇÃO PARA INICIAR PROCESSO DE MATAR
    const handleKill = (targetId) => {
        console.log("🔪 Tentando matar:", targetId);
        
        if (!isKiller) {
            setSystemMessage("❌ Você não é o assassino!");
            return;
        }
        
        if (!isMyTurn || gameState !== "turn" || actionsLocked) {
            setSystemMessage("❌ Esta ação só fica disponível no seu turno.");
            return;
        }
        
        setSelectedTarget(targetId);
        setShowKillModal(true); // Abre o modal de confirmação
    };

    // ✅ FUNÇÃO PARA CONFIRMAR A MORTE
    const confirmKill = () => {
        console.log("🔪 Confirmando morte de:", selectedTarget);
        
        if (!sendCommand({
            type: "kill",
            target_id: selectedTarget,
            player_id: myPlayerId // O assassino
        })) return;
        
        setShowKillModal(false); // Fecha o modal
        setSelectedTarget(null);
        setSystemMessage("🔪 Você matou um jogador!");
    };

    // ✅ FUNÇÃO PARA REALIZAR UMA ACUSAÇÃO
    const handleAccuse = (targetId) => {
        console.log("⚖️ Tentando acusar:", targetId);
        
        if (!isMyTurn || gameState !== "turn" || actionsLocked) {
            setSystemMessage("❌ Esta ação só fica disponível no seu turno.");
            return;
        }
        
        if (!sendCommand({
            type: "acusar",
            target: targetId
        })) return;
        
        setSystemMessage(`⚖️ Você acusou ${targetId}!`);
    };

    // ✅ FUNÇÃO PARA VOTAR
    const handleVote = (voteValue) => {
        console.log("🗳️ Enviando voto:", voteValue);
        
        if (hasVoted) {
            setSystemMessage("⚠️ Você já votou nesta rodada!");
            return;
        }
        
        if (!sendCommand({
            type: "voto",
            vote: voteValue // "culpado" ou "inocente"
        })) return;
        
        setHasVoted(true);
        setSystemMessage(`🗳️ Você votou: ${voteValue}`);
    };

    const submitAccusationDefense = () => {
        if (!defenseInput.trim()) {
            setSystemMessage("⚠️ A defesa não pode ser vazia.");
            return;
        }
        if (!sendCommand({
            type: "defesa_acusacao",
            message: defenseInput.trim()
        })) return;
        setDefenseInput("");
        setSystemMessage("✅ Defesa enviada.");
    };

    if (!myPlayerId && (status === "connecting" || status === "reconnecting")) {
        return (
            <div className="min-h-screen bg-charcoalBlack flex items-center justify-center">
                <div className="text-center">
                    <div className="animate-spin h-16 w-16 border-4 border-accentRed border-t-transparent rounded-full mx-auto mb-4"></div>
                    <p className="text-accentRed font-cinzel text-xl">Conectando ao jogo...</p>
                </div>
            </div>
        );
    }
    
    // ✅ RENDERIZAR
    return (
        <div className="min-h-screen bg-charcoalBlack relative overflow-hidden">
            {/* Background Effect */}
            <div className="absolute inset-0 bg-gradient-to-br from-primaryRed/20 via-charcoalBlack to-accentRed/10"></div>
            
            {/* Animated Grid */}
            <div className="absolute inset-0 opacity-10">
                <div className="absolute inset-0" style={{
                    backgroundImage: `linear-gradient(rgba(220, 20, 60, 0.1) 1px, transparent 1px),
                                   linear-gradient(90deg, rgba(220, 20, 60, 0.1) 1px, transparent 1px)`,
                    backgroundSize: '50px 50px'
                }}></div>
            </div>

            {/* Header */}
            <div className="relative z-10 border-b border-accentRed/30 backdrop-blur-xl bg-darkGray/60">
                <div className="px-6 py-4">
                    <div className="flex items-center justify-between">
                        <div className="flex-1">
                            <h1 className="text-xl font-bold text-white tracking-wide font-cinzel">
                                {caso?.case_id || "DEADLY TRUTH"}
                            </h1>
                            <div className="flex items-center gap-3 mt-1 flex-wrap">
                                <p className="text-xs text-accentRed/70 tracking-wider font-roboto">
                                    {connected ? "🔴 Ao vivo" : "⚫ Desconectado"}
                                </p>
                                {currentPlayerName && (
                                    <>
                                        <span className="text-xs text-mediumGray">•</span>
                                        <div className="flex items-center gap-2">
                                            <div className="w-2 h-2 rounded-full bg-accentRed animate-pulse"></div>
                                            <p className="text-xs text-accentRed font-medium font-roboto">
                                                Vez de: <span className="text-white">{currentPlayerName}</span>
                                            </p>
                                            {turnTimeRemaining > 0 && (
                                                <span className={`text-xs font-bold font-roboto ${
                                                    turnTimeRemaining <= 10 ? 'text-red-400 animate-pulse' : 
                                                    turnTimeRemaining <= 30 ? 'text-yellow-400' : 'text-green-400'
                                                }`}>
                                                    ⏱️ {Math.floor(turnTimeRemaining / 60)}:{(turnTimeRemaining % 60).toString().padStart(2, '0')}
                                                </span>
                                            )}
                                        </div>
                                    </>
                                )}
                                <span className="text-xs text-mediumGray">•</span>
                                <span className="text-xs text-offWhite/70 font-roboto">
                                    Fase: <span className="text-accentRed font-semibold">{gameState}</span>
                                </span>
                                <span className="text-xs text-mediumGray">•</span>
                                <div className="flex items-center gap-2">
                                    <p className="text-xs text-offWhite/70 font-roboto">
                                        🕐 {Math.floor(gameElapsedTime / 60)}:{(gameElapsedTime % 60).toString().padStart(2, '0')} / {Math.floor(gameTimeRemaining / 60)}:{(gameTimeRemaining % 60).toString().padStart(2, '0')} restante
                                    </p>
                                </div>
                            </div>
                        </div>
                        
                        <div className="flex items-center gap-2">
                            {isMyTurn && gameState === "turn" && !actionsLocked && (
                                <button 
                                    onClick={handlePassTurn}
                                    className="px-4 py-2 bg-green-600/20 hover:bg-green-600/30 border border-green-600/40 rounded-lg text-green-400 text-sm font-semibold tracking-wide transition-all font-roboto flex items-center gap-2 shadow-md hover:scale-[1.02]"
                                >
                                    Passar Vez ⏭️
                                </button>
                            )}
                            <button 
                                onClick={handleLeave}
                                className="px-4 py-2 bg-primaryRed/20 hover:bg-accentRed/30 border border-accentRed/30 rounded-lg text-accentRed text-sm font-medium tracking-wide transition-all font-roboto"
                            >
                                Sair da Partida
                            </button>
                        </div>
                    </div>
                </div>
            </div>

            {/* Main Content */}
            <div className="relative z-10 h-[calc(100vh-73px)] flex">
                {/* Left Panel - Case Info */}
                <div className="w-96 border-r border-accentRed/30 backdrop-blur-xl bg-darkGray/40 flex flex-col overflow-y-auto">
                    <div className="px-4 py-3 border-b border-accentRed/30">
                        <h2 className="text-xs tracking-widest text-accentRed/70 uppercase font-light font-roboto">
                            O Caso
                        </h2>
                    </div>
                    
                    {/* Exibe caso recebido via mensagem tipo "caso" */}
                    {caso && (
                        <div className="p-4 space-y-3 border-b border-accentRed/30">
                            <h2 className="text-lg font-bold text-accentRed font-cinzel">🗂️ Caso #{caso.case_id}</h2>
                            <div className="space-y-2 text-sm font-roboto">
                                <p><strong className="text-white">Nível:</strong> <span className="text-offWhite/80">{caso.nivel}</span></p>
                                <p><strong className="text-white">Cenário:</strong> <span className="text-offWhite/80">{caso.cenario}</span></p>
                                {caso.descricao && (
                                    <div>
                                        <p className="text-white font-semibold mb-1">Descrição:</p>
                                        <p className="text-offWhite/80 leading-relaxed">{caso.descricao}</p>
                                    </div>
                                )}
                                {caso.historia && (
                                    <div>
                                        <p className="text-white font-semibold mb-1">História:</p>
                                        <p className="text-offWhite/80 leading-relaxed">{caso.historia}</p>
                                    </div>
                                )}
                                {caso.suspeitos && caso.suspeitos.length > 0 && (
                                    <p><strong className="text-white">Suspeitos:</strong> <span className="text-offWhite/80">{caso.suspeitos.join(", ")}</span></p>
                                )}
                            </div>
                        </div>
                    )}
                    
                    {comodos.length > 0 && (
                        <div className="p-4 border-b border-accentRed/30">
                            <h3 className="text-sm font-bold text-accentRed/70 uppercase tracking-wider font-roboto mb-3">
                                Cômodos
                            </h3>
                            <div className="flex flex-wrap gap-2">
                                {comodos.map((place) => (
                                    <button
                                        key={place.id}
                                        type="button"
                                        disabled={!isMyTurn || gameState !== "turn" || actionsLocked || place.investigated}
                                        onClick={() => sendCommand({ type: "investigar", comodo: place.id })}
                                        className={`px-2 py-1 rounded border text-xs font-roboto ${place.investigated ? "border-white/20 text-white/40 line-through" : "border-accentRed/40 text-accentRed"} disabled:opacity-50`}
                                    >
                                        {place.nome}
                                    </button>
                                ))}
                            </div>
                            {!(isMyTurn && gameState === "turn") && (
                                <p className="mt-2 text-[10px] text-offWhite/50 font-roboto">Investigar só no seu turno e consome a vez.</p>
                            )}
                        </div>
                    )}

                    <div className="p-4 border-b border-accentRed/30">
                        <h3 className="text-sm font-bold text-accentRed/70 uppercase tracking-wider font-roboto mb-3">
                            Minhas pistas
                        </h3>
                        {myClues.length === 0 ? (
                            <p className="text-xs text-offWhite/60 font-roboto">Nenhuma pista privada ainda.</p>
                        ) : (
                            <ul className="space-y-3">
                                {myClues.map((clue) => (
                                    <li key={clue} className="text-xs text-offWhite/80 font-roboto">
                                        <p>{clue}</p>
                                        {isMyTurn && gameState === "turn" && !actionsLocked && (
                                            <div className="mt-2 flex gap-2">
                                                <select
                                                    value={shareTarget}
                                                    onChange={(event) => setShareTarget(event.target.value)}
                                                    className="flex-1 bg-darkGray/80 border border-accentRed/30 rounded px-2 py-1 text-xs text-white"
                                                >
                                                    <option value="todos">Todos</option>
                                                    {players.filter((player) => String(player.id) !== String(myPlayerId) && player.status !== "dead").map((player) => (
                                                        <option key={player.id} value={player.id}>{player.name}</option>
                                                    ))}
                                                </select>
                                                <button
                                                    type="button"
                                                    onClick={() => sendCommand({ type: "compartilhar_pista", text: clue, target: shareTarget })}
                                                    className="px-2 py-1 rounded bg-primaryRed/60 text-white"
                                                >
                                                    Compartilhar
                                                </button>
                                            </div>
                                        )}
                                    </li>
                                ))}
                            </ul>
                        )}
                        {!(isMyTurn && gameState === "turn") && myClues.length > 0 && (
                            <p className="mt-2 text-[10px] text-offWhite/50 font-roboto">Compartilhar só no seu turno.</p>
                        )}
                    </div>

                    {/* Exibe pistas descobertas */}
                    {pistas.length > 0 && (
                        <div className="p-4 border-b border-accentRed/30">
                            <h3 className="text-sm font-bold text-accentRed/70 uppercase tracking-wider font-roboto mb-3">
                                🧩 Pistas Descobertas
                            </h3>
                            <ul className="space-y-2 max-h-64 overflow-y-auto">
                                {pistas.map((pista, index) => (
                                    <li key={index} className="text-xs text-offWhite/80 font-roboto flex items-start gap-2">
                                        <span className="text-accentRed mt-1">•</span>
                                        <span>{pista}</span>
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}
                    
                    {!caso && (
                        <div className="p-4 text-center text-lightGray/50">
                            <p className="font-roboto">Aguardando o mestre gerar o caso...</p>
                        </div>
                    )}
                    
                    {/* Lista de Jogadores */}
                    <div className="mt-auto border-t border-accentRed/30 p-4">
                        {(() => {
                            const alivePlayers = Array.isArray(players)
                                ? players.filter(p => p.status === "alive" || !p.status)
                                : [];
                            
                            const deadPlayers = Array.isArray(players)
                                ? players.filter(p => p.status === "dead")
                                : [];
                            
                            return (
                                <>
                                    {alivePlayers.length > 0 && (
                                        <div className="mb-4">
                                            <h3 className="text-xs font-bold text-accentRed/70 uppercase tracking-wider font-roboto mb-2">
                                                🎮 Jogadores
                                            </h3>
                                            <ul className="space-y-1">
                                                {alivePlayers.map((p, idx) => (
                                                    <li key={idx} className={`text-xs text-offWhite/80 font-roboto flex items-center gap-2 py-1 border-b border-white/5 ${
                                                        (p.id === currentTurnPlayerId || p.name === currentTurnPlayerId) ? 'text-accentRed font-bold' : ''
                                                    }`}>
                                                        <div className={`w-2 h-2 rounded-full ${
                                                            (p.id === currentTurnPlayerId || p.name === currentTurnPlayerId) ? 'bg-accentRed animate-pulse' : 'bg-green-500'
                                                        }`}></div>
                                                        <span>{p.nickname || p.name || p.id || `Jogador ${idx + 1}`}</span>
                                                        {(p.id === currentTurnPlayerId || p.name === currentTurnPlayerId) && <span>🎯</span>}
                                                        {p.is_bot && <span>🤖</span>}
                                                        {isMyTurn && gameState === "turn" && !actionsLocked && (String(p.id) !== String(myPlayerId)) && (
                                                            <div className="ml-auto flex items-center gap-1.5">
                                                                <button 
                                                                    onClick={() => handleInterrogateClick(p.id || p.name)}
                                                                    className="px-2 py-0.5 bg-accentRed/20 hover:bg-accentRed/40 border border-accentRed/30 rounded text-[10px] text-accentRed font-roboto transition-all"
                                                                    title={`Interrogar ${p.nickname || p.name}`}
                                                                >
                                                                    🔍 Interrogar
                                                                </button>
                                                                <button 
                                                                    onClick={() => handleAccuse(p.id || p.name)}
                                                                    className="px-2 py-0.5 bg-accentRed/20 hover:bg-accentRed/40 border border-accentRed/30 rounded text-[10px] text-accentRed font-roboto transition-all"
                                                                    title={`Acusar ${p.nickname || p.name}`}
                                                                >
                                                                    ⚖️ Acusar
                                                                </button>
                                                            </div>
                                                        )}
                                                    </li>
                                                ))}
                                            </ul>
                                        </div>
                                    )}
                                    
                                    {deadPlayers.length > 0 && (
                                        <div>
                                            <h3 className="text-xs font-bold text-gray-400/70 uppercase tracking-wider font-roboto mb-2">
                                                👻 Espectadores
                                            </h3>
                                            <ul className="space-y-1">
                                                {deadPlayers.map((p, idx) => (
                                                    <li key={idx} className="text-xs text-gray-400/60 font-roboto flex items-center gap-2">
                                                        <div className="w-2 h-2 rounded-full bg-gray-500"></div>
                                                        {p.nickname || p.name || p.id || `Jogador ${idx + 1}`}
                                                    </li>
                                                ))}
                                            </ul>
                                        </div>
                                    )}
                                </>
                            );
                        })()}
                        
                        {/* ✅ BOTÃO DE MATAR - APENAS SE FOR ASSASSINO E SEU TURNO */}
                        {isKiller && isMyTurn && gameState === "turn" && !actionsLocked && alivePlayersForKill.length > 0 && (
                            <div className="mt-4 pt-4 border-t border-accentRed/30">
                                <h3 className="text-xs font-bold text-accentRed/70 uppercase tracking-wider font-roboto mb-2">
                                    🔪 Matar Jogador
                                </h3>
                                <div className="space-y-2">
                                    {alivePlayersForKill.map(player => (
                                        <button
                                            key={player.id}
                                            onClick={() => handleKill(player.id)}
                                            className="w-full px-3 py-2 bg-accentRed/20 hover:bg-accentRed/30 border border-accentRed/40 rounded-lg text-xs text-accentRed font-roboto transition-all"
                                        >
                                            🔪 Matar {player.nickname || player.name || player.id}
                                        </button>
                                    ))}
                                </div>
                            </div>
                        )}
                    </div>
                </div>

                {/* Right Panel - Chat */}
                <div className="flex-1 flex flex-col backdrop-blur-xl bg-darkGray/20">
                    <div className="px-4 py-3 border-b border-accentRed/30">
                        <h2 className="text-xs tracking-widest text-accentRed/70 uppercase font-light font-roboto">
                            Investigação
                        </h2>
                    </div>
                    
                    {/* Messages */}
                    <div className="flex-1 overflow-y-auto p-4 space-y-3">
                        {messages.map((msg) => (
                            <div key={msg.id} className={`${msg.system ? 'text-center' : ''}`}>
                                {msg.system ? (
                                    <div className="inline-block px-3 py-1 rounded-full bg-primaryRed/30 border border-accentRed/30">
                                        <p className="text-xs text-accentRed/70 font-roboto">{msg.text}</p>
                                    </div>
                                ) : (
                                    <div className={`bg-charcoalBlack/50 border rounded-lg p-3 ${msg.dead ? 'border-gray-600/50 opacity-70' : 'border-primaryRed/20'}`}>
                                        <div className="flex items-baseline gap-2 mb-1">
                                            <span className={`text-xs font-medium font-roboto ${msg.dead ? 'text-gray-400' : 'text-accentRed'}`}>
                                                {msg.dead ? "👻 " : ""}{msg.player}
                                            </span>
                                            <span className="text-xs text-mediumGray font-roboto">{msg.time}</span>
                                        </div>
                                        <p className={`text-sm font-roboto ${msg.dead ? 'text-gray-400' : 'text-offWhite'}`}>{msg.text}</p>
                                        {msg.aiSource && (
                                            <p className="text-[10px] text-lightGray/40 font-roboto mt-2">
                                                IA: {msg.aiSource}{msg.aiModel ? ` · ${msg.aiModel}` : ""}
                                            </p>
                                        )}
                                    </div>
                                )}
                            </div>
                        ))}
                        <div ref={messagesEndRef} />
                    </div>
                    
                    {/* Input */}
                    <div className="p-4 border-t border-accentRed/30">
                        {playerStatus === "dead" ? (
                            <div className="px-3 py-4 bg-gray-800/50 border border-gray-600/50 rounded-lg text-center">
                                <p className="text-sm text-gray-400 font-roboto mb-1">
                                    👻 Você está morto
                                </p>
                                <p className="text-xs text-gray-500 font-roboto">
                                    Observando o jogo...
                                </p>
                            </div>
                        ) : (
                            <>
                                {currentPlayerName && (
                                    <div className="mb-2 px-3 py-2 bg-charcoalBlack/40 border border-accentRed/30 rounded-lg">
                                        <p className="text-xs text-offWhite/80 font-roboto text-center">
                                            💬 Chat livre para debate. Vez de realizar ações: <span className="font-bold text-accentRed">{currentPlayerName}</span>
                                        </p>
                                    </div>
                                )}
                                <div className="flex gap-2">
                                    <input
                                        type="text"
                                        value={messageInput}
                                        onChange={(e) => setMessageInput(e.target.value)}
                                        onKeyPress={(e) => e.key === 'Enter' && handleSendMessage()}
                                        placeholder="Digite sua mensagem para o debate..."
                                        className="flex-1 px-3 py-2 bg-charcoalBlack/50 border border-primaryRed/40 rounded-lg text-sm text-offWhite placeholder-lightGray/50 focus:outline-none focus:border-accentRed/60 focus:ring-2 focus:ring-accentRed/20 transition-all font-roboto disabled:opacity-50 disabled:cursor-not-allowed"
                                        disabled={playerStatus === "dead" || !connected}
                                    />
                                    <button
                                        onClick={handleSendMessage}
                                        disabled={playerStatus === "dead" || !connected}
                                        className="px-4 py-2 bg-primaryRed hover:bg-accentRed rounded-lg text-white transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                                        title="Enviar mensagem"
                                    >
                                        <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
                                        </svg>
                                    </button>
                                </div>
                            </>
                        )}
                    </div>
                </div>
            </div>
            
            {/* MENSAGEM DO SISTEMA */}
            {systemMessage && (
                <div className="fixed bottom-4 left-1/2 transform -translate-x-1/2 px-6 py-3 bg-accentRed text-white rounded-lg shadow-lg z-50 font-roboto">
                    {systemMessage}
                </div>
            )}

            {/* ✅ MODAL DE CONFIRMAÇÃO DE MORTE */}
            {showKillModal && (
                <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center">
                    <div className="bg-darkGray border-2 border-accentRed rounded-lg p-6 max-w-md w-full mx-4">
                        <h2 className="text-xl font-bold text-accentRed font-cinzel mb-4">
                            ⚠️ Confirmar Morte
                        </h2>
                        {(() => {
                            const target = players.find(p => String(p.id) === String(selectedTarget));
                            return (
                                <>
                                    <p className="text-offWhite font-roboto mb-2">
                                        Você tem certeza que quer matar <strong className="text-accentRed">{target?.nickname || target?.name || "este jogador"}</strong>?
                                    </p>
                                    <p className="text-yellow-400 font-roboto text-sm mb-4">
                                        ⚠️ Esta ação é irreversível!
                                    </p>
                                    
                                    <div className="flex gap-3">
                                        <button 
                                            onClick={confirmKill}
                                            className="flex-1 px-4 py-2 bg-accentRed hover:bg-red-600 text-white rounded-lg font-medium transition-colors font-roboto"
                                        >
                                            ✅ Confirmar
                                        </button>
                                        <button 
                                            onClick={() => {
                                                setShowKillModal(false);
                                                setSelectedTarget(null);
                                            }}
                                            className="flex-1 px-4 py-2 bg-gray-600 hover:bg-gray-700 text-white rounded-lg font-medium transition-colors font-roboto"
                                        >
                                            ❌ Cancelar
                                        </button>
                                    </div>
                                </>
                            );
                        })()}
                    </div>
                </div>
            )}

            {/* 🔍 MODAL DE ENVIO DE INTERROGATÓRIO */}
            {showInterrogateModal && (
                <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center">
                    <div className="bg-darkGray border-2 border-accentRed rounded-xl p-6 max-w-md w-full mx-4 shadow-2xl">
                        <h2 className="text-xl font-bold text-accentRed font-cinzel mb-4 flex items-center gap-2">
                            🔍 Interrogar Suspeito
                        </h2>
                        {(() => {
                            const target = players.find(p => String(p.id) === String(interrogatedTarget) || p.name === interrogatedTarget);
                            const targetName = target?.nickname || target?.name || interrogatedTarget;
                            return (
                                <>
                                    <p className="text-offWhite font-roboto text-sm mb-4">
                                        Digite a pergunta que deseja fazer para <strong className="text-accentRed">{targetName}</strong>. 
                                        {target?.is_bot && " Como ele é um robô de IA, ele responderá imediatamente baseando-se em sua personalidade."}
                                    </p>
                                    
                                    <textarea
                                        value={questionInput}
                                        onChange={(e) => setQuestionInput(e.target.value)}
                                        placeholder="Ex: Onde você estava no momento do crime? O que você sabe sobre a pista encontrada?"
                                        rows={3}
                                        className="w-full px-3 py-2 bg-charcoalBlack/50 border border-primaryRed/40 rounded-lg text-sm text-offWhite placeholder-lightGray/50 focus:outline-none focus:border-accentRed/60 focus:ring-2 focus:ring-accentRed/20 transition-all font-roboto mb-4"
                                    />
                                    
                                    <div className="flex gap-3">
                                        <button 
                                            onClick={submitInterrogation}
                                            className="flex-1 px-4 py-2.5 bg-gradient-to-r from-primaryRed to-accentRed hover:from-accentRed hover:to-lightRed text-white rounded-lg font-bold font-roboto transition-all duration-300 shadow-md shadow-primaryRed/20 hover:scale-[1.02] active:scale-[0.98]"
                                        >
                                            🔍 Perguntar
                                        </button>
                                        <button 
                                            onClick={() => {
                                                setShowInterrogateModal(false);
                                                setInterrogatedTarget(null);
                                                setQuestionInput("");
                                            }}
                                            className="flex-1 px-4 py-2.5 bg-gray-600 hover:bg-gray-700 text-white rounded-lg font-bold font-roboto transition-all"
                                        >
                                            ❌ Cancelar
                                        </button>
                                    </div>
                                </>
                            );
                        })()}
                    </div>
                </div>
            )}

            {/* 🔍 PAINEL DE INTERROGATÓRIO ATIVO */}
            {activeInterrogation && (
                <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-50 flex items-center justify-center">
                    <div className="bg-darkGray border-2 border-accentRed rounded-xl p-8 max-w-lg w-full mx-4 shadow-2xl relative overflow-hidden">
                        <div className="absolute top-0 left-0 right-0 h-1 bg-gradient-to-r from-transparent via-accentRed to-transparent animate-pulse"></div>
                        
                        <div className="text-center mb-6">
                            <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-accentRed/10 border border-accentRed/30 mb-4 text-accentRed">
                                <svg className="w-8 h-8 animate-pulse" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
                                </svg>
                            </div>
                            <h2 className="text-2xl font-bold text-white font-cinzel tracking-wider">
                                🔍 Interrogatório em Andamento
                            </h2>
                            <p className="text-xs text-lightGray/60 font-roboto mt-1">
                                Uma pergunta crucial foi feita
                            </p>
                        </div>
                        
                        <div className="bg-charcoalBlack/60 border border-accentRed/20 rounded-lg p-5 mb-6">
                            <p className="text-xs text-accentRed uppercase font-bold tracking-wider mb-2 font-roboto">
                                Pergunta de {activeInterrogation.interrogator} para {activeInterrogation.target}:
                            </p>
                            <p className="text-sm font-roboto text-offWhite leading-relaxed italic">
                                "{activeInterrogation.question}"
                            </p>
                        </div>
                        
                        {(() => {
                            const isMeTarget = String(myPlayerId).toLowerCase() === String(activeInterrogation.target).toLowerCase() || 
                                               String(myPlayerName).toLowerCase() === String(activeInterrogation.target).toLowerCase();
                            
                            if (isMeTarget) {
                                return (
                                    <div className="space-y-4">
                                        <p className="text-xs text-yellow-400 font-roboto text-center font-semibold">
                                            ⚠️ Você está sendo interrogado! Digite sua defesa ou resposta abaixo:
                                        </p>
                                        <textarea
                                            value={interrogationResponseInput}
                                            onChange={(e) => setInterrogationResponseInput(e.target.value)}
                                            placeholder="Escreva sua resposta de defesa de forma convincente..."
                                            rows={3}
                                            className="w-full px-3 py-2 bg-charcoalBlack border border-primaryRed/40 rounded-lg text-sm text-offWhite placeholder-lightGray/50 focus:outline-none focus:border-accentRed/60 focus:ring-2 focus:ring-accentRed/20 transition-all font-roboto"
                                        />
                                        <button 
                                            onClick={submitInterrogationResponse}
                                            className="w-full px-4 py-3 bg-gradient-to-r from-primaryRed to-accentRed hover:from-accentRed hover:to-lightRed text-white rounded-lg font-bold font-roboto transition-all duration-300 shadow-md shadow-primaryRed/20 hover:scale-[1.01]"
                                        >
                                            📤 Enviar Defesa
                                        </button>
                                    </div>
                                );
                            } else {
                                return (
                                    <div className="text-center p-5 bg-gray-800/40 border border-gray-700/50 rounded-lg">
                                        <div className="animate-spin h-6 w-6 border-2 border-accentRed border-t-transparent rounded-full mx-auto mb-3"></div>
                                        <p className="text-sm text-gray-400 font-roboto">
                                            Aguardando resposta de <strong className="text-white">{activeInterrogation.target}</strong>...
                                        </p>
                                        <p className="text-xs text-gray-500 font-roboto mt-1">
                                            Todos os jogadores podem acompanhar a resposta no chat.
                                        </p>
                                    </div>
                                );
                            }
                        })()}
                    </div>
                </div>
            )}

            {/* ⚖️ PAINEL DE DEFESA DA ACUSAÇÃO */}
            {gameState === "defense" && activeAccusation && (
                <div className="fixed inset-0 bg-black/85 backdrop-blur-md z-50 flex items-center justify-center">
                    <div className="bg-darkGray border-2 border-accentRed rounded-xl p-8 max-w-lg w-full mx-4 shadow-2xl">
                        <h2 className="text-2xl font-bold text-white font-cinzel tracking-wider text-center mb-4">
                            ⚖️ Defesa da Acusação
                        </h2>
                        <div className="bg-charcoalBlack/60 border border-accentRed/20 rounded-lg p-5 mb-6 text-center">
                            <p className="text-sm text-offWhite font-roboto">
                                <strong className="text-accentRed">{activeAccusation.accuser_id}</strong> acusou <strong className="text-white">{activeAccusation.accused_id}</strong>.
                            </p>
                        </div>
                        {String(myPlayerId) === String(activeAccusation.accused_id) ? (
                            <div className="space-y-4">
                                <p className="text-xs text-yellow-400 text-center font-roboto font-semibold">
                                    Você foi acusado. Apresente sua defesa antes da votação.
                                </p>
                                <textarea
                                    value={defenseInput}
                                    onChange={(e) => setDefenseInput(e.target.value)}
                                    placeholder="Minha defesa..."
                                    rows={4}
                                    className="w-full px-3 py-2 bg-charcoalBlack border border-primaryRed/40 rounded-lg text-sm text-offWhite placeholder-lightGray/50 focus:outline-none focus:border-accentRed/60 focus:ring-2 focus:ring-accentRed/20 transition-all font-roboto"
                                />
                                <button
                                    onClick={submitAccusationDefense}
                                    className="w-full px-4 py-3 bg-gradient-to-r from-primaryRed to-accentRed hover:from-accentRed hover:to-lightRed text-white rounded-lg font-bold font-roboto transition-all"
                                >
                                    Enviar Defesa
                                </button>
                            </div>
                        ) : (
                            <div className="text-center p-5 bg-gray-800/40 border border-gray-700/50 rounded-lg">
                                <div className="animate-spin h-6 w-6 border-2 border-accentRed border-t-transparent rounded-full mx-auto mb-3"></div>
                                <p className="text-sm text-gray-400 font-roboto">
                                    Aguardando defesa de <strong className="text-white">{activeAccusation.accused_id}</strong>...
                                </p>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* ✅ MODAL DE VOTAÇÃO EM ANDAMENTO */}
            {votingActive && (
                <div className="fixed inset-0 bg-black/85 backdrop-blur-md z-50 flex items-center justify-center">
                    <div className="bg-darkGray border-2 border-accentRed rounded-xl p-8 max-w-md w-full mx-4 shadow-2xl relative overflow-hidden">
                        <div className="absolute top-0 left-0 right-0 h-1 bg-gradient-to-r from-transparent via-accentRed to-transparent animate-pulse"></div>
                        
                        <div className="text-center mb-6">
                            <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-accentRed/10 border border-accentRed/30 mb-4 text-accentRed">
                                <svg className="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M3 6l3 1m0 0l-3 9a5.002 5.002 0 006.001 0M6 7l3 9M6 7l6-2m6 2l3-1m-3 1l-3 9a5.002 5.002 0 006.001 0M18 7l3 9m-3-9l-6-2m0-2v2m0 16V5m0 16H9m3 0h3" />
                                </svg>
                            </div>
                            <h2 className="text-2xl font-bold text-white font-cinzel tracking-wider">
                                ⚖️ Tribunal de Acusação
                            </h2>
                            <p className="text-xs text-lightGray/60 font-roboto mt-1">
                                O destino de um suspeito está em jogo
                            </p>
                        </div>
                        
                        <div className="bg-charcoalBlack/60 border border-accentRed/20 rounded-lg p-5 mb-6 text-center">
                            <p className="text-sm font-roboto text-offWhite leading-relaxed">
                                <strong className="text-accentRed font-semibold">{accuserPlayerName}</strong> acusou formalmente <strong className="text-white font-semibold">{accusedPlayerName}</strong> de ser o Assassino!
                            </p>
                            {activeAccusation?.defense_text && (
                                <p className="text-xs text-lightGray font-roboto mt-3 italic">
                                    Defesa: "{activeAccusation.defense_text}"
                                </p>
                            )}
                        </div>
                        
                        {playerStatus === "dead" ? (
                            <div className="text-center p-4 bg-gray-800/40 border border-gray-700/50 rounded-lg">
                                <p className="text-sm text-gray-400 font-roboto">
                                    👻 Você está morto e não pode votar nesta rodada.
                                </p>
                                <p className="text-xs text-gray-500 font-roboto mt-1">
                                    Aguardando apuração dos votos...
                                </p>
                            </div>
                        ) : hasVoted ? (
                            <div className="text-center p-4 bg-green-950/20 border border-green-500/30 rounded-lg">
                                <div className="w-8 h-8 rounded-full bg-green-500/20 border border-green-500/40 flex items-center justify-center mx-auto mb-2 text-green-400 text-sm">✓</div>
                                <p className="text-sm text-green-400 font-medium font-roboto">
                                    Seu voto foi registrado!
                                </p>
                                <p className="text-xs text-lightGray/50 font-roboto mt-1">
                                    Aguardando outros jogadores votarem...
                                </p>
                            </div>
                        ) : (
                            <div className="space-y-3">
                                <p className="text-xs text-lightGray font-roboto text-center mb-2">
                                    Qual é o seu veredicto?
                                </p>
                                <div className="flex gap-3">
                                    <button 
                                        onClick={() => handleVote("culpado")}
                                        className="flex-1 px-4 py-3 bg-gradient-to-r from-primaryRed to-accentRed hover:from-accentRed hover:to-lightRed text-white rounded-lg font-bold font-roboto transition-all duration-300 shadow-md shadow-primaryRed/20 hover:scale-[1.02] active:scale-[0.98]"
                                    >
                                        ☠️ CULPADO
                                    </button>
                                    <button 
                                        onClick={() => handleVote("inocente")}
                                        className="flex-1 px-4 py-3 bg-gray-800 hover:bg-gray-700 border border-gray-600/40 text-offWhite rounded-lg font-bold font-roboto transition-all duration-300 hover:scale-[1.02] active:scale-[0.98]"
                                    >
                                        🕊️ INOCENTE
                                    </button>
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* ✅ OVERLAY DE FIM DE JOGO (ENDGAME SCREEN) */}
            {endgameData && (
                <div className="fixed inset-0 bg-black/95 z-50 flex items-center justify-center p-4">
                    <div className="max-w-md w-full bg-darkGray border-2 border-accentRed rounded-2xl p-8 shadow-2xl relative overflow-hidden text-center">
                        <div className="absolute top-0 left-0 right-0 h-1.5 bg-gradient-to-r from-transparent via-accentRed to-transparent animate-pulse"></div>
                        
                        <div className="mb-6">
                            <div className="inline-flex items-center justify-center w-24 h-24 rounded-full bg-accentRed/10 border border-accentRed/30 mb-4 animate-bounce">
                                <span className="text-4xl">🏆</span>
                            </div>
                            <h2 className="text-3xl font-bold text-accentRed font-cinzel tracking-wider uppercase">
                                Fim de Partida
                            </h2>
                            <p className="text-sm text-lightGray/60 font-roboto mt-2">
                                A verdade foi revelada
                            </p>
                        </div>
                        
                        <div className="bg-charcoalBlack/70 border border-accentRed/30 rounded-xl p-6 mb-8">
                            <p className="text-xs text-accentRed uppercase tracking-widest font-bold mb-1">
                                Vencedores
                            </p>
                            <h3 className="text-2xl font-bold text-white font-cinzel mb-4">
                                {endgameData.winner_name || endgameData.winner}
                            </h3>
                            <div className="w-12 h-0.5 bg-accentRed/30 mx-auto mb-4"></div>
                            <p className="text-sm text-offWhite/80 font-roboto leading-relaxed italic">
                                "{endgameData.reason}"
                            </p>
                            {endgameData.killer_name && (
                                <p className="text-sm text-accentRed font-roboto mt-4">
                                    Assassino: <strong>{endgameData.killer_name}</strong>
                                </p>
                            )}
                        </div>
                        
                        <button 
                            onClick={handleLeave}
                            className="w-full px-6 py-3.5 bg-gradient-to-r from-primaryRed to-accentRed hover:from-accentRed hover:to-lightRed text-white font-bold tracking-wider uppercase text-sm rounded-lg transition-all duration-300 shadow-lg shadow-primaryRed/30 hover:scale-[1.02] active:scale-[0.98]"
                        >
                            Voltar ao Lobby
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
}
