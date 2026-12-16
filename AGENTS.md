# AGENTS.md — Regras de Trabalho no Repositório Deadly Truth

Este arquivo define as regras obrigatórias para qualquer agente ou colaborador trabalhando no repositório **Deadly Truth**.

## 1. Visão Geral da Arquitetura
- **Frontend**: React 19 + Vite + Tailwind CSS em `deadly-truth-frontend/`.
- **Backend**: FastAPI + WebSocket em `fastapi-server/` (ponto de entrada atual: `fastapi-server/main.py`, instância `app`).
- **IA / Bots**: Integração via OpenRouter em `fastapi-server/openrouter_client.py` com fallback local.
- **Auth e Persistência**: JWT (`auth_routes.py`, `auth_utils.py`), estado em memória (`ROOMS` e `game_states` em `game_state.py`) e persistência SQLAlchemy opcional (`database.py`, `game_models.py`, `persistence_layer.py`).

## 2. Regras de Git e Branches
- **Nunca** trabalhe, faça commit, faça merge ou dê push diretamente em `main`.
- Trabalhe sempre em uma feature branch dedicada (ex.: `fase-0/setup`, `fase-1/...`), criada a partir da última branch de fase revisada/aprovada.
- **Nunca** faça `git push`, abra PR ou acione deploy (Railway ou qualquer ambiente de produção) sem solicitação explícita do mantenedor.
- **Preserve sempre** alterações locais não commitadas; nunca descarte trabalho existente (`git reset --hard`, `git checkout --`, `git clean`) sem autorização explícita.
- Mantenha diffs pequenos, focados no escopo da tarefa atual, sem refatorações não solicitadas.

## 3. Segurança, Secrets e Produção
- **Nunca** leia, imprima, logue ou commite arquivos `.env`, chaves de API (`OPENROUTER_API_KEY`, `SECRET_KEY`), credenciais ou dumps de banco.
- **Nunca** altere configurações de produção, variáveis do Railway, `Procfile`, `runtime.txt` ou arquivos `.env` sem autorização explícita.
- Garanta que `.env`, `venv/`, `__pycache__/` e `.pytest_cache/` permaneçam ignorados no `.gitignore`.
- **Segredo do assassino**: nunca envie campos sensíveis (como `is_killer` ou identidade do assassino) em mensagens de broadcast; informações de papel secreto devem ser enviadas apenas em mensagem privada ao próprio jogador.

## 4. Protocolo WebSocket, Estado e IDs
- Preserve todas as funcionalidades existentes: lobby, chat, turnos, interrogatório, acusação, defesa, votação, bots e autenticação JWT.
- **Consistência de IDs**: o identificador oficial é `player_id`, uma string estável (`"1"`, `"2"`, ...). O apelido é só exibição. Reconexão com o mesmo e-mail recupera o mesmo id; dois apelidos iguais não compartilham registro. Não usar o índice da lista como id.
- **Ciclo de turno e subfases**: o avanço de turno deve ocorrer em um único ponto determinístico (sem avanço duplicado) e o timer do turno principal deve respeitar pausas/subfases (interrogatório, acusação, defesa, votação).
- **Limites de sala**: mantenha consistência entre o limite de jogadores da UI e o disparo de início de partida no backend.

## 5. Dependências e Testes Offline (Sem Internet)
- Não adicione dependências de produção (`requirements.txt` ou `package.json`) sem autorização explícita no escopo da tarefa. Dependências exclusivas de teste do backend devem ficar em `fastapi-server/requirements-dev.txt`.
- **Testes nunca podem usar internet, chaves reais ou chamadas pagas de IA**:
  - Os testes do backend devem rodar a partir de `fastapi-server/` com `python -m pytest -q`, concluindo em menos de 60 segundos.
  - `fastapi-server/tests/conftest.py` deve bloquear a leitura do `.env` real, configurar `SECRET_KEY` de teste e `DATABASE_URL=sqlite:///:memory:` e fornecer provedor de IA falso (mock/monkeypatch) para `call_openrouter` e geração de casos.
- Antes de encerrar qualquer tarefa, execute a suíte de testes relevante e reporte: branch atual, commits locais, arquivos criados/alterados, comandos executados com saída, status dos critérios de aceite e próximos passos/riscos.
- O workflow `.github/workflows/ci.yml` roda `pytest` (Python 3.12), `npm run lint` e `npm run build` (Node 20) em pull requests e pushes de branch. Ele não faz deploy e não usa secrets de produção.

## 6. Ambiente de Desenvolvimento e Ponto de Restauração
- **Versão do Python**: o ambiente local observado em 02/12/2026 utiliza Python `3.14.4`, enquanto o alvo de produção no Railway (`fastapi-server/runtime.txt`) é **Python `3.12`**. Sempre que possível, execute testes em um `venv` com Python `3.12` (ver instruções detalhadas em `docs/AMBIENTE.md`), sem alterar a instalação global do Python no sistema.
- **Comandos principais**:
  - Backend (testes offline): `cd fastapi-server && python -m pytest -q`
  - Frontend (lint): `cd deadly-truth-frontend && npm run lint`
  - Frontend (build): `cd deadly-truth-frontend && npm run build`
- **Ponto de restauração congelado (local)**: branch `backup/pre-estabilizacao-2026-12-02` e tag anotada `pre-estabilizacao-2026-12-02` (não fazer `git push --tags`). Para consultar ou voltar a esse estado, veja `docs/AMBIENTE.md`.
