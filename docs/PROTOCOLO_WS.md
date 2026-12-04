# Protocolo WebSocket v1 — Deadly Truth

Este documento define o contrato único de eventos WebSocket emitidos pelo servidor (`fastapi-server/game/protocol.py`) e consumidos pelo frontend (`Lobby.jsx` e `Game.jsx`).

## 1. Envelope Padrão v1

Toda mensagem enviada pelo servidor (broadcast ou privada) utiliza um envelope JSON plano contendo versão de protocolo e número sequencial monotônico por sala:

```json
{
  "v": 1,
  "seq": 42,
  "type": "turn_start",
  "...": "campos específicos do evento"
}
```

- `v` (`int`, obrigatório): versão do protocolo. Na v1 é sempre `1`.
- `seq` (`int`, obrigatório): inteiro positivo crescente por `room_id`, gerado por `next_seq(room_id)`.
- `type` (`str`, obrigatório): nome canônico do evento (deve pertencer a `CANONICAL_EVENT_TYPES`).

### Compatibilidade no cliente
- O frontend trata **apenas** os nomes canônicos v1 listados abaixo.
- Campos desconhecidos devem ser ignorados sem lançar exceções.
- Durante a transição, o frontend não deve quebrar caso receba uma mensagem sem `v` ou `seq`.

---

## 2. Catálogo Canônico de Eventos v1 (Servidor → Cliente)

| Evento (`type`) | Destinatário | Campos obrigatórios (além de `v`, `seq`, `type`) | Descrição |
|---|---|---|---|
| `hello` | Privado (conexão atual) | `player_id` (string estável, não o índice da lista), `player_name`, `current_turn_player_id`, `payload` (os mesmos ids, mais `room_id`, `players`, `total_players`, `case`, `game_active`), `players_list` | Handshake ao conectar. O apelido é só exibição. Reconectar com o mesmo e-mail devolve o mesmo `player_id`. |
| `snapshot` | Privado (um por conexão) | `phase`, `current_turn_player_id` (id oficial, nunca o índice), `deadlines` (`turn_time_remaining`, `game_time_remaining`, `phase_deadline`), `case` (público), `my_clues` (lista; vazia até as pistas privadas da fase 1.2), `active_accusation`, `active_interrogation`, `you_are_killer` (booleano só deste destinatário), `game_active`. `players` só quando a sala já tem a lista. | Fotografia autoritativa para hidratar ou reconectar. Substitui o `game_start` de late-join. Não contém `is_killer`, `email` nem `killer_id`. |
| `game_starting` | Privado ou Broadcast | `message`, `status` | Avisa que a partida está sendo preparada ou que o Mestre está gerando o caso. |
| `game_start` | Broadcast (início da partida) | `status`, `phase`, `case` (`dict` público, sem `culpado_id` nem `pistas_iniciais`), `players` (lista pública sanitizada), `current_turn_player_id`, `game_duration_minutes`, `timestamp`, `late_join` (`bool`), `mode` (`classico` ou `relampago`), `turn_timeout` | Anuncia o início da partida no formato plano. Quem entra ou reconecta no meio da partida **não** recebe outro `game_start`: o estado vem no `snapshot` enviado logo após o `hello`. No relâmpago o caso é pronto (sem IA), o turno dura 30 s e a partida acaba em 12 min ou 3 rodadas. |
| `caso` | Broadcast | `text` (JSON string do caso estruturado) | Envia o texto/objeto serializado do caso gerado pelo Mestre. |
| `pista` | Broadcast | `text` | Publica uma pista pública (evidência da cena ou pista compartilhada com todos). Opcional: `shared_by`. |
| `players_update` | Broadcast | `players` (lista pública sanitizada, sem `is_killer`/`email`) | Atualiza lista de jogadores. Opcionais: `new_player`, `removed_player`, `disconnected_player`, `message`. |
| `pista_privada` | **Privado** | `text`, `owner_id` (opcional: `from_player_id`) | Entrega uma pista só ao destinatário. Não vai em broadcast. |
| `you_are_killer` | **Privado (apenas assassino)** | `player_id`, `player_name`, `message`, `secret` (`true`) | Revela o papel secreto exclusivamente ao jogador assassino. Nunca deve ir em broadcast. |
| `turn_start` | Broadcast | `phase`, `player_id`, `player_name`, `turn_index`, `time_limit`, `game_time_remaining`, `game_elapsed_time`, `can_end_game`, `is_bot` | Inicia o turno de um jogador. Não inclui `is_killer`, `email` nem `killer_id`. |
| `time_update` | Broadcast | `turn_time_remaining`, `game_time_remaining`, `game_elapsed_time`, `can_end_game` (opcional: `phase`) | Atualização periódica dos temporizadores. Durante interrogatório, defesa ou votação o prazo do turno fica pausado e este evento não apaga a subfase. |
| `time_out` | Broadcast | `player`, `turn_index`, `message` | Informa que o tempo do turno atual esgotou e a vez foi passada. |
| `player_message` | Broadcast | `player`, `message`, `dead` (`bool`) | Mensagem de chat de jogador humano ou bot. Opcionais: `ai_source`, `ai_model`. |
| `player_death` | Broadcast | `victim`, `message`, `clue` (opcional: `victim_id`) | Anuncia a morte ou eliminação de um jogador. |
| `interrogation_started` | Broadcast | `phase`, `interrogator_id`, `target_id`, `question`, `timeout` (opcional: `message`) | Abre a subfase de interrogatório contra um alvo. |
| `interrogation_result` | Broadcast | `target_id`, `question`, `message`, `player` (opcionais: `interrogator_id`, `ai_source`, `ai_model`, `details`) | Publica a resposta do interrogado e encerra a subfase de interrogatório. |
| `interrogation_timeout` | Broadcast | `message` | Informa que o interrogado não respondeu dentro do limite de tempo. |
| `accusation_started` | Broadcast | `phase`, `accuser_id`, `accused_id`, `message`, `defense_timeout` | Inicia uma acusação formal e abre a subfase de defesa do acusado. |
| `voting_started` | Broadcast | `phase`, `accused_id`, `accuser_id`, `defense_text`, `eligible_voters`, `voting_timeout` (opcional: `message`) | Publica a defesa e abre a votação da sala. |
| `vote_registered` | Broadcast | `player_id`, `vote` (opcionais: `player_name`, `message`) | Confirma o registro de um voto (humano, bot ou abstenção por timeout). |
| `voting_result` | Broadcast | `accused_id`, `guilty_votes`, `innocent_votes`, `abstentions`, `was_killer`, `message` | Publica a apuração final da votação. |
| `game_end` | Broadcast | `winner`, `winner_name`, `reason` (opcionais: `killer_id`, `killer_name`, `accused`, `was_killer`) | Encerra a partida e divulga o vencedor e a identidade do assassino. |
| `error` | Privado ou Broadcast | `message` | Reporta erro de validação, permissão, turno ou falha interna. |

---

## 3. Eventos Legados Removidos na v1

Os eventos abaixo foram descontinuados no servidor (`LEGACY_EVENT_TYPES` em `fastapi-server/game/protocol.py`) e não são mais emitidos nem tratados pelo frontend:

| Evento legado | Substituto canônico v1 | Motivo |
|---|---|---|
| `turno` | `turn_start` | Duplicava `turn_start` imediatamente após a emissão. |
| `turn_change` | `turn_start` | Não emitido pelo servidor; redundante com `turn_start`. |
| `jogadores` | `players_update` | Duplicava `players_update`. |
| `game_state` | `snapshot` | Renomeado para o termo canônico `snapshot`. |
| `votacao_iniciada` | `voting_started` | Duplicava `voting_started` em português. |
| `voto_registrado` | `vote_registered` | Duplicava `vote_registered` em português. |
| `resultado_votacao` | `voting_result` | Duplicava `voting_result` em português. |
| `interrogatorio_iniciado` | `interrogation_started` | Duplicava `interrogation_started` em português. |
| `resposta_interrogatorio` *(servidor → cliente)* | `interrogation_result` | Duplicava `interrogation_result` em português. *(Nota: o comando cliente → servidor `resposta_interrogatorio` permanece aceito.)* |
| `interrogation` | `interrogation_result` | Emitido apenas pelo endpoint HTTP `/interrogate`; unificado em `interrogation_result`. |
| `bot_message` | `player_message` | Bots já publicam como `player_message`. |
| `chat` | `player_message` | Fallback de texto puro unificado em `player_message`. |
| `status` | `game_starting` | Mensagem de preparação da história unificada em `game_starting`. |
| `kill_success` / `kill_error` | `player_death` / `error` | Morte já é anunciada por `player_death`; erros usam `error`. |
| `player_disconnected` | `players_update` | Desconexão já notificada via `players_update` (com `disconnected_player` e `message`). |

---

## 4. Referência: Comandos Cliente → Servidor (inalterados na F0.2)

Os comandos recebidos pelo servidor em `/ws/{room_id}` permanecem compatíveis:
- `start` (`mode`: `classico` ou `relampago`; `cenario` opcional; `use_ai_case` só tem efeito no clássico)
- `compartilhar_pista` (`text`, `target`: id do jogador ou `todos`). Só na fase `turn`, no próprio turno, e só com uma pista que já está em `my_clues`. Alvo individual não revela o texto aos demais.
- `investigar` (`comodo`: id do cômodo). Só na fase `turn`, no próprio turno, estando vivo. Consome o turno. No máximo uma pista nova por cômodo por rodada; a pista volta em `pista_privada`. A lista `comodos` (com `investigated`) vem no `game_start`, no `snapshot` e na mensagem pública que anuncia a busca, sem o texto da pista.
- `message` / `action`
- `pass_turn` / `passar_vez`
- `kill` / `kill_player`
- `interrogar`
- `resposta_interrogatorio`
- `acusar`
- `defesa_acusacao`
- `voto` / `vote`
