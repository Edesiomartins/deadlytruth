# Ambiente de Desenvolvimento — Deadly Truth

Este documento registra a configuração recomendada de ambiente local, o alinhamento com a versão de Python do Railway e o ponto de restauração congelado antes do plano de estabilização.

## 1. Versão do Python (Local vs. Railway)
- **Alvo do Railway**: `python-3.12` (declarado em `fastapi-server/runtime.txt`).
- **Ambiente local observado em 02/12/2026**: Python `3.14.4` como `python` padrão do sistema.
- **Diretriz**: preferir um ambiente virtual (`venv`) com **Python 3.12** para espelhar o ambiente de produção nos testes do backend. Não instale nem substitua o Python do sistema sem solicitação explícita; se o interpretador 3.12 não estiver disponível na máquina, registre essa condição e execute a suíte com o Python disponível no ambiente.

### Verificar interpretadores disponíveis (Windows PowerShell)
```powershell
py -0p
```
*(No ambiente local atual, além do `3.14` padrão, o launcher também listou um interpretador `CPython 3.12.13` gerenciado por `uv`.)*

### Criar e ativar um `venv` com Python 3.12 (opcional, local)
Na raiz do repositório (`Deadly-Truth`):

```powershell
# Opção A: via Python Launcher (quando 3.12 padrão está registrado)
py -3.12 -m venv venv

# Opção B: apontando diretamente para o executável Python 3.12 listado em `py -0p`
# Exemplo: & "<caminho-do-python-3.12>\python.exe" -m venv venv

# Ativar o ambiente virtual no PowerShell
.\venv\Scripts\Activate.ps1

# Confirmar versão ativa
python --version

# Instalar dependências do backend e de testes
python -m pip install -r fastapi-server/requirements.txt -r fastapi-server/requirements-dev.txt
```

> **Atenção**: `venv/` e `.venv` estão no `.gitignore` e nunca devem ser commitados. Da mesma forma, arquivos `.env` nunca devem ser lidos por agentes, logados ou commitados.

## 2. Comandos de Teste, Lint e Build

### Backend (`fastapi-server/`)
Os testes rodam **100% offline**, usando `SECRET_KEY` de teste, SQLite em memória e provedor de IA falso configurados em `fastapi-server/tests/conftest.py`:

```powershell
cd fastapi-server
python -m pytest -q
```

### Frontend (`deadly-truth-frontend/`)
```powershell
cd deadly-truth-frontend
npm run lint
npm run build
```

## 3. Ponto de Restauração Congelado (Local)
Antes de iniciar as alterações das fases de estabilização, o trabalho pré-existente (8 arquivos modificados + pasta `imagens/`, sem `.env` nem secrets) foi preservado localmente em:

- **Branch de backup**: `backup/pre-estabilizacao-2026-12-02`
- **Tag anotada local**: `pre-estabilizacao-2026-12-02`

> Não envie a branch de backup nem a tag ao remoto (`git push --tags`) sem autorização explícita.

### Como inspecionar ou restaurar o ponto congelado
```powershell
# Inspecionar o commit congelado sem alterar a branch atual
git show --stat pre-estabilizacao-2026-12-02

# Navegar em modo leitura (detached HEAD) para a tag congelada
git checkout pre-estabilizacao-2026-12-02

# Ou voltar diretamente para a branch de backup
git checkout backup/pre-estabilizacao-2026-12-02

# Ou criar uma nova branch de trabalho a partir do ponto congelado
git checkout -b recuperacao/meu-experimento pre-estabilizacao-2026-12-02
```
