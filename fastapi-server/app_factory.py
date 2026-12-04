"""Aplicação FastAPI. O .env continua ao lado deste arquivo, em fastapi-server/."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv  # pyright: ignore[reportMissingImports]
from fastapi import FastAPI, Request, status  # pyright: ignore[reportMissingImports]
from fastapi.middleware.cors import CORSMiddleware  # pyright: ignore[reportMissingImports]
from fastapi.responses import JSONResponse  # pyright: ignore[reportMissingImports]

from auth_routes import router as auth_router
from database import init_db
from game.ai_text import get_active_ai_provider, is_openrouter_configured
from game.runtime import ROOMS
from openrouter_client import (
    OPENROUTER_DEFAULT_FALLBACK_MODEL,
    OPENROUTER_DEFAULT_PRIMARY_MODEL,
)
from persistence_layer import load_active_rooms

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

env_path = Path(__file__).parent / ".env"
if env_path.exists():
    load_dotenv(env_path, override=True)
    logger.info(".env carregado localmente: %s", env_path)
else:
    logger.info("Arquivo .env não encontrado; usando variáveis do ambiente")
load_dotenv(override=False)

openrouter_primary_model = os.getenv("OPENROUTER_PRIMARY_MODEL", OPENROUTER_DEFAULT_PRIMARY_MODEL)
openrouter_fallback_model = os.getenv("OPENROUTER_FALLBACK_MODEL", OPENROUTER_DEFAULT_FALLBACK_MODEL)
active_ai_provider = "OpenRouter" if get_active_ai_provider() == "openrouter" else get_active_ai_provider().title()
logger.info("[AI_CONFIG] OpenRouter configurado: %s", "sim" if is_openrouter_configured() else "não")
logger.info("[AI_CONFIG] Modelo principal: %s", openrouter_primary_model)
logger.info("[AI_CONFIG] Modelo fallback: %s", openrouter_fallback_model)
logger.info("[AI_CONFIG] Provedor principal ativo: %s", active_ai_provider)

app = FastAPI()


@app.on_event("startup")
def on_startup():
    init_db()
    try:
        recovered = load_active_rooms()
        ROOMS.update(recovered)
        for rid, rdata in recovered.items():
            ROOMS[rid] = {**ROOMS.get(rid, {}), **rdata}
        if recovered:
            logger.info("🔄 %s salas recuperadas do banco de dados", len(recovered))
    except Exception as exc:
        logger.warning("⚠️ Não foi possível recuperar salas do banco: %s", exc)


allowed_origins_env = os.getenv("ALLOWED_ORIGINS", "")
if allowed_origins_env:
    allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",")]
    logger.info("CORS: usando origens de ALLOWED_ORIGINS: %s", allowed_origins)
else:
    allowed_origins = [
        "https://deadlytruth-frontend-production.up.railway.app",
        "https://deadlytruth-production.up.railway.app",
        "http://localhost:5173",
        "http://localhost:3000",
    ]
    logger.info("CORS: usando origens padrão: %s", allowed_origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
    max_age=3600,
)


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    import traceback

    logger.error("❌ Erro não tratado: %s", exc)
    logger.error(traceback.format_exc())
    response = JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Erro interno do servidor"},
    )
    origin = request.headers.get("origin")
    if origin and origin in allowed_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
    return response


app.include_router(auth_router)

# Importar os routers registra as rotas HTTP e o WebSocket no app já criado.
from routers import http_game as _http_game  # noqa: E402, F401
from routers import ws_connect as _ws_connect  # noqa: E402, F401
