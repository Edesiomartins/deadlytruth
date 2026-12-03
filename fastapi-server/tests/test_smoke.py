import json
import os

import pytest
from fastapi import FastAPI

import auth_utils
import database
import main
import openrouter_client


def test_app_instance_imports_offline() -> None:
    """Garante que o app FastAPI é importável em ambiente de teste sem porta nem rede."""
    assert hasattr(main, "app")
    assert isinstance(main.app, FastAPI)
    assert database.DATABASE_URL == "sqlite:///:memory:"
    assert auth_utils.SECRET_KEY == os.environ["SECRET_KEY"]
    assert auth_utils.SECRET_KEY.startswith("test-secret-key-")
    assert os.getenv("OPENROUTER_API_KEY") is None


@pytest.mark.asyncio
async def test_fake_ai_provider_intercepts_openrouter(fake_ai_provider) -> None:
    """Garante que call_openrouter e generate_case usam o provedor falso offline."""
    reply = await openrouter_client.call_openrouter(
        [{"role": "user", "content": "Olá, quem é o suspeito?"}]
    )
    assert isinstance(reply, str) and len(reply) > 0

    case_raw = await main.generate_case()
    case_data = json.loads(case_raw)
    assert case_data["case_id"] == "TEST-CASE-001"
    assert len(fake_ai_provider) == 2
