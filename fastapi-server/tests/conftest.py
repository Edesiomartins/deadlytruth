import json
import os
import sys
from pathlib import Path
from typing import Any

import dotenv
import pytest

# Garante que fastapi-server/ esteja no sys.path independentemente do diretório atual
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


# Impede que módulos do app carreguem o .env real durante a suíte de testes
def _noop_load_dotenv(*args: Any, **kwargs: Any) -> bool:
    return False


dotenv.load_dotenv = _noop_load_dotenv

# Define ambiente isolado de teste antes de importar módulos do backend
os.environ["ENVIRONMENT"] = "test"
os.environ["SECRET_KEY"] = "test-secret-key-deadly-truth-0123456789abcdef0123456789abcdef"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["AI_TIMEOUT_SECONDS"] = "2"
os.environ.pop("OPENROUTER_API_KEY", None)
os.environ.pop("OPENROUTER_BASE_URL", None)


FAKE_CASE_DATA: dict[str, Any] = {
    "case_id": "TEST-CASE-001",
    "descricao": "Um mistério de teste na mansão silenciosa.",
    "historia": "Durante um jantar fechado, a luz caiu e um convidado foi encontrado sem vida.",
    "local_corpo": "Biblioteca",
    "arma_crime": "Castiçal de bronze",
    "suspeitos": [
        {"nome": "Suspeito A", "descricao": "Estava próximo à biblioteca."},
        {"nome": "Suspeito B", "descricao": "Discutiu com a vítima horas antes."},
    ],
    "evidencias": [
        "Pegadas de lama perto da estante principal.",
        "Relógio quebrado marcando 22h15.",
    ],
}


@pytest.fixture(autouse=True)
def fake_ai_provider(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """
    Substitui o provedor OpenRouter e a geração de caso por respostas determinísticas offline.
    Retorna a lista de chamadas registradas para inspeção nos testes.
    """
    calls: list[dict[str, Any]] = []

    async def _fake_call_openrouter(
        messages: list[dict[str, Any]],
        temperature: float = 0.85,
        max_tokens: int = 220,
        timeout: float = 10,
    ) -> str:
        calls.append(
            {
                "kind": "call_openrouter",
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "timeout": timeout,
            }
        )
        _fake_call_openrouter.last_result = {
            "source": "fake_test_provider",
            "model": "fake-offline-model",
            "elapsed_ms": 0,
        }
        joined = " ".join(str(m.get("content", "")) for m in messages).lower()
        if "case_id" in joined or "suspeitos" in joined or "evidencias" in joined:
            return json.dumps(FAKE_CASE_DATA, ensure_ascii=False)
        return "Resposta simulada do provedor de IA offline."

    _fake_call_openrouter.last_result = {"source": "fake_test_provider", "model": "fake-offline-model"}

    async def _fake_generate_case(prompt_template: str | None = None) -> str:
        calls.append({"kind": "generate_case", "prompt_template": prompt_template})
        return json.dumps(FAKE_CASE_DATA, ensure_ascii=False)

    import openrouter_client

    monkeypatch.setattr(openrouter_client, "call_openrouter", _fake_call_openrouter)

    if "game.ai_text" in sys.modules:
        monkeypatch.setattr(sys.modules["game.ai_text"], "call_openrouter", _fake_call_openrouter)

    if "main" in sys.modules:
        main_module = sys.modules["main"]
        if hasattr(main_module, "call_openrouter"):
            monkeypatch.setattr(main_module, "call_openrouter", _fake_call_openrouter)
        if hasattr(main_module, "generate_case"):
            monkeypatch.setattr(main_module, "generate_case", _fake_generate_case)

    return calls
