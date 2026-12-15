"""Rate limit por IP, auditoria admin, middleware de observabilidade e /metrics."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import Response

import auth
import observability
from db import poc

from . import nucleo

logger = logging.getLogger("poc.main")

# Rate limit por identidade (sliding window em memória, por processo). Protege o
# fair use entre tenants na demo; produção usa gateway/API management na frente.
# A chave inclui o IP do chamador: rotacionar user_key no payload não ganha
# janela nova, e janelas vazias são removidas (sem crescimento sem teto).
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))
_rate_windows: dict[str, deque] = defaultdict(deque)


# X-Forwarded-For é spoofável quando o backend está exposto direto (sem proxy
# na frente): qualquer cliente ganharia janela nova de rate limit forjando o
# header. Só confie nele com TRUST_PROXY=1 (deploy atrás de nginx/gateway).
TRUST_PROXY = os.getenv("TRUST_PROXY", "0") == "1"


def client_ip(request: Request) -> str:
    if TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def admin_audit(action: str, request: Request, **details) -> None:
    """Best-effort: toda ação administrativa vira documento em POC.admin_audit
    (quem — IP —, o quê, quando). Falha no log nunca derruba a ação."""
    try:
        await poc()["admin_audit"].insert_one({
            "action": action,
            "ip": client_ip(request),
            "details": details,
            "at": datetime.now(timezone.utc),
        })
    except Exception:  # noqa: BLE001
        logger.exception("falha ao gravar admin_audit (best-effort)")


def enforce_rate_limit(identity: str, multiplier: float = 1.0) -> None:
    """`multiplier` vem da claim de tier do token (área com tier "priority"
    ganha mais requisições/minuto sem tocar código — é dado de area_profiles,
    não uma constante por área espalhada aqui).

    Limpeza PASSIVA: só a janela DESTA identidade é podada aqui — O(1)
    amortizado por request, nunca um scan de todas as identidades vistas no
    último minuto. Identidades totalmente inativas (sem request algum) são
    varridas do dict por uma tarefa periódica em background
    (`_rate_windows_janitor`), não a cada chamada."""
    limit = max(1, round(RATE_LIMIT_PER_MINUTE * multiplier))
    now = time.monotonic()
    window = _rate_windows[identity]
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= limit:
        raise HTTPException(
            status_code=429,
            detail=f"Limite de {limit} requisições/minuto atingido "
                   "para esta identidade. Aguarde e tente novamente.",
        )
    window.append(now)


RATE_WINDOWS_JANITOR_SECONDS = 60


async def _rate_windows_janitor(stop: asyncio.Event) -> None:
    """Remove do dict identidades sem nenhum timestamp recente (janela vazia).

    Só existe para não deixar `_rate_windows` crescer sem teto com identidades
    que nunca mais fazem outro request — a poda por request (`enforce_rate_limit`)
    já mantém CADA janela viva em O(1), esta tarefa só libera memória das mortas.
    """
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=RATE_WINDOWS_JANITOR_SECONDS)
        except asyncio.TimeoutError:
            now = time.monotonic()
            dead = []
            for key, window in list(_rate_windows.items()):
                while window and now - window[0] > 60:
                    window.popleft()
                if not window:
                    dead.append(key)
            for key in dead:
                _rate_windows.pop(key, None)


@nucleo.app.middleware("http")
async def request_observability(request: Request, call_next):
    """request_id em toda resposta + latência/erros por rota em /api/metrics."""
    request_id = request.headers.get("x-request-id") or uuid4().hex[:16]
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        observability.metrics.observe(request.url.path, 500,
                                      (time.perf_counter() - start) * 1000)
        raise
    elapsed_ms = (time.perf_counter() - start) * 1000
    observability.metrics.observe(request.url.path, response.status_code, elapsed_ms)
    response.headers["X-Request-Id"] = request_id
    return response


@nucleo.app.get("/api/metrics")
async def api_metrics(request: Request):
    """Contadores em processo: requests/erros/latência por rota + contadores de
    negócio (cache hits, bloqueios). Produção pluga OTel/Prometheus por cima."""
    auth.resolve_user_key(request, None)
    snap = observability.metrics.snapshot()
    # Heuristic savings uses complete measured turn costs, never a fixed tariff.
    c = snap["counters"]
    turns = c.get("priced_turns", 0)
    avg = c.get("estimated_cost_nanousd", 0) / 1e9 / turns if turns and not c.get("unpriced_turns", 0) else None
    snap["savings"] = {"cache_hits": c.get("cache_hits", 0),
        "avg_llm_call_usd": avg,
        "estimated_saved_usd": c.get("cache_hits", 0) * avg if avg is not None else None,
        "basis": "heuristic: cache hits times mean observed turn cost; not invoice savings"}
    return snap


@nucleo.app.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request):
    nucleo.require_admin(request)
    return Response(observability.metrics.prometheus(), media_type="text/plain; version=0.0.4")
