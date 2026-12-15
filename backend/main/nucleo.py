"""App FastAPI: lifespan, CORS, chave admin e validação de segurança do ambiente."""

from __future__ import annotations

import asyncio
import itertools
import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

import auth
import cache_invalidation
import observability

from . import mcp_pool

logger = logging.getLogger("poc.main")

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Sobe o supervisor da sessão MCP. Se o MCP não subir (npx ausente, Atlas
    inacessível), o app continua no ar — só o endpoint do agente reporta o erro,
    via Banner amigável — e o supervisor segue tentando reconectar."""
    validate_runtime_security(
        ENVIRONMENT,
        ADMIN_API_KEY,
        os.getenv("JWT_SECRET", ""),
        auth.AUTH_REQUIRED,
        DEMO_TOKEN_ISSUANCE_ENABLED,
        CORS_ORIGINS,
    )
    # Tracing distribuído (pov-shared): sink por env, PII sempre mascarada.
    logger.info("tracing: sink=%s", observability.init_tracing_once())
    app.state.mcp_pool = [None] * mcp_pool.MCP_POOL_SIZE
    app.state.mcp_errors = ["pool MCP ainda inicializando"] * mcp_pool.MCP_POOL_SIZE
    app.state.mcp_rr_counter = itertools.count()
    app.state.mcp_wake = asyncio.Event()
    stop = asyncio.Event()
    pool_tasks = [
        asyncio.create_task(mcp_pool._mcp_supervisor(app, stop, slot))
        for slot in range(mcp_pool.MCP_POOL_SIZE)
    ]
    janitor_task = asyncio.create_task(limites._rate_windows_janitor(stop))
    warm_task = asyncio.create_task(mcp_pool._warm_atlas())
    # Change stream area_profiles → invalida o cache semântico (ADR-010). Fail-open: sem
    # pov-shared ou com o watch recusado, o cache segue só com o TTL e a demo não muda.
    try:
        await cache_invalidation.start()
    except Exception:  # noqa: BLE001
        logger.warning("invalidação do cache por change stream não subiu", exc_info=True)
    try:
        yield
    finally:
        stop.set()
        await cache_invalidation.stop()
        await asyncio.gather(*pool_tasks, janitor_task, warm_task)


app = FastAPI(title="MongoDB Intelligence Layer", version="1.3.1", lifespan=lifespan)

# Origens permitidas configuráveis por ambiente (CSV) — atrás de um domínio real
# basta setar CORS_ORIGINS, sem alteração de código.
CORS_ORIGINS = [
    o.strip() for o in os.getenv(
        "CORS_ORIGINS", "http://localhost:5183,http://127.0.0.1:5183"
    ).split(",") if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Admin boundary + rate limiting ----------

# Endpoints administrativos (config global, resets, aprovação de denylist) exigem
# X-Admin-Key quando ADMIN_API_KEY está definida. Sem a env var o PoV roda em
# modo demo aberto — com warning explícito no log, nunca silencioso.
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
DEMO_TOKEN_ISSUANCE_ENABLED = os.getenv("DEMO_TOKEN_ISSUANCE_ENABLED", "1") == "1"
if not ADMIN_API_KEY:
    logger.warning(
        "ADMIN_API_KEY não definida — endpoints administrativos abertos (modo demo). "
        "Defina a env var para exigir X-Admin-Key."
    )


def require_admin(request: Request) -> None:
    if not ADMIN_API_KEY:
        return  # modo demo
    supplied = request.headers.get("x-admin-key", "")
    # compare em bytes: header não-ASCII não pode virar TypeError/500
    if not secrets.compare_digest(supplied.encode(), ADMIN_API_KEY.encode()):
        raise HTTPException(status_code=401, detail="X-Admin-Key ausente ou inválida.")


def validate_runtime_security(
    environment: str,
    admin_api_key: str,
    jwt_secret: str,
    auth_required: bool,
    demo_token_issuance_enabled: bool,
    cors_origins: list[str],
) -> None:
    if environment in {"development", "dev", "local"}:
        return
    if len(admin_api_key) < 24 or len(jwt_secret) < 32:
        raise RuntimeError("ADMIN_API_KEY/JWT_SECRET inseguros fora de development")
    if not auth_required:
        raise RuntimeError("AUTH_REQUIRED deve permanecer ligado fora de development")
    if demo_token_issuance_enabled:
        raise RuntimeError("DEMO_TOKEN_ISSUANCE_ENABLED deve estar desligado fora de development")
    if "*" in cors_origins:
        raise RuntimeError("CORS_ORIGINS='*' é recusado fora de development")


# Módulos posteriores na ordem do pacote: importados no fim (uso só em tempo de chamada).
from . import limites  # noqa: E402
