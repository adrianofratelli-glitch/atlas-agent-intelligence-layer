"""Pool de sessões MCP: supervisor com ping, espera, despejo e o turno resiliente; aquecimento do Atlas."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import AsyncExitStack

from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.stdio import stdio_client

import observability
from agent import forget_connection_id, mcp_server_params, run_agent, warm_up_session
from db import SafeQueryError, ai_brain, get_client, poc

logger = logging.getLogger("poc.main")

observability.setup_logging()

MCP_PING_SECONDS = 30      # intervalo do health-check de cada sessão MCP
MCP_RETRY_SECONDS = 5      # backoff entre tentativas de reconexão de UM slot

# Pool de sessões MCP: uma sessão stdio única serializava TODO o backend — toda
# call_tool concorrente esperava na mesma pipe, e um subprocess travado derrubava
# TODOS os requests em voo de uma vez. N subprocessos independentes, cada um com
# seu próprio supervisor de reconexão, distribuídos por round-robin.
MCP_POOL_SIZE = max(1, int(os.getenv("MCP_POOL_SIZE", "3")))


async def _mcp_supervisor(app: FastAPI, stop: asyncio.Event, slot: int) -> None:
    """Dona do ciclo de vida de UMA sessão MCP do pool (índice `slot`): abre,
    monitora (ping), reconecta — sem afetar as outras sessões do pool.

    Tudo acontece nesta task — o stdio_client usa cancel scopes do anyio que
    não podem ser abertos numa task e fechados em outra.
    """
    while not stop.is_set():
        session = None
        try:
            async with AsyncExitStack() as stack:
                read, write = await stack.enter_async_context(stdio_client(mcp_server_params()))
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                app.state.mcp_pool[slot] = session
                app.state.mcp_errors[slot] = None
                # Antes de anunciar a sessão como pronta: aquece o caminho de aggregate,
                # senão o primeiro turno da demo que usar catálogo ou cadeia de trocas
                # paga ~5 s de carga sob demanda dentro do MCP Server.
                warm_ms = await warm_up_session(session)
                logger.info("sessão MongoDB MCP Server [slot %d] estabelecida (aggregate aquecido em %d ms)",
                            slot, int(warm_ms))
                while not stop.is_set():
                    # ping a cada MCP_PING_SECONDS, ou JÁ quando um turno viu o transporte
                    # do MCP quebrar (wake): antes a sessão morta ficava no pool até 30 s
                    wake = getattr(app.state, "mcp_wake", None)
                    if wake is None:
                        wake = app.state.mcp_wake = asyncio.Event()
                    waiters = [asyncio.create_task(stop.wait()), asyncio.create_task(wake.wait())]
                    await asyncio.wait(waiters, timeout=MCP_PING_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                    for w in waiters:
                        w.cancel()
                    if stop.is_set():
                        break
                    # os supervisores que esperavam já foram liberados pelo set(); sem limpar,
                    # o próximo wait volta na hora e o slot pinga em laço
                    wake.clear()
                    await asyncio.wait_for(session.send_ping(), timeout=5)  # falhou: reconecta lá fora
                    # ping OK: se um turno despejou o slot por engano (ping lento), devolve
                    app.state.mcp_pool[slot] = session
        except Exception as exc:  # noqa: BLE001 — sessão caiu → reconectar só ESTE slot
            app.state.mcp_pool[slot] = None
            app.state.mcp_errors[slot] = str(exc)
            if not stop.is_set():
                logger.warning("sessão MCP [slot %d] indisponível (%s) — reconectando em %ss",
                               slot, str(exc)[:200], MCP_RETRY_SECONDS)
                # espera o intervalo de retry OU um pedido de reconexão imediata (turno sem slot)
                wake = getattr(app.state, "mcp_wake", None)
                if wake is None:
                    wake = app.state.mcp_wake = asyncio.Event()
                waiters = [asyncio.create_task(stop.wait()), asyncio.create_task(wake.wait())]
                await asyncio.wait(waiters, timeout=MCP_RETRY_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                for w in waiters:
                    w.cancel()
                wake.clear()
        finally:
            app.state.mcp_pool[slot] = None
            if session is not None:
                forget_connection_id(session)  # limpa _CONNECTION_IDS — não cresce sem teto


MCP_WAIT_SECONDS = float(os.getenv("MCP_WAIT_SECONDS", "12"))


_MCP_TRANSPORT_ERRORS = {"BrokenResourceError", "ClosedResourceError", "EndOfStream",
                         "BrokenPipeError", "ConnectionResetError"}


def is_mcp_transport_error(exc: BaseException) -> bool:
    """O subprocess do MCP Server morreu (stdio fechado), não um erro de negócio."""
    if type(exc).__name__ in _MCP_TRANSPORT_ERRORS or "connection closed" in str(exc).lower():
        return True
    inner = getattr(exc, "exceptions", None)   # ExceptionGroup do anyio
    return bool(inner) and any(is_mcp_transport_error(e) for e in inner)


def kick_mcp_supervisors(app: FastAPI) -> None:
    wake = getattr(app.state, "mcp_wake", None)
    if wake is not None:
        wake.set()


def evict_mcp_session(app: FastAPI, session) -> None:
    """Tira do pool uma sessão cujo transporte quebrou (o supervisor reabre o slot)."""
    pool = getattr(app.state, "mcp_pool", None) or []
    for i, item in enumerate(pool):
        if item is session:
            pool[i] = None


async def run_agent_resilient(app: FastAPI, session, **kwargs):
    """run_agent com UMA nova tentativa se o MCP morreu antes do loop de ferramentas (a lista
    de tools é a primeira chamada): nada de negócio foi escrito ainda, e a extração de memória
    deduplica por fact_norm. Medido em 2026-10-16 matando o MCP: antes, 503 na hora."""
    try:
        return await run_agent(session, **kwargs)
    except Exception as exc:  # noqa: BLE001
        if not is_mcp_transport_error(exc):
            raise
        logger.warning("transporte do MCP quebrou no turno; reconectando e refazendo uma vez")
        evict_mcp_session(app, session)
        kick_mcp_supervisors(app)
        fresh = await acquire_mcp_session(app, verify=True)
        if fresh is None:
            raise SafeQueryError("mcp", "O MongoDB MCP Server caiu e ainda está reconectando. "
                                        "Tente de novo em alguns segundos.") from exc
        try:
            return await run_agent(fresh, **kwargs)
        except Exception as again:  # noqa: BLE001
            if not is_mcp_transport_error(again):
                raise
            evict_mcp_session(app, fresh)
            kick_mcp_supervisors(app)
            raise SafeQueryError("mcp", "O MongoDB MCP Server caiu e ainda está reconectando. "
                                        "Tente de novo em alguns segundos.") from again


async def _session_alive(session) -> bool:
    try:
        await asyncio.wait_for(session.send_ping(), timeout=2)
        return True
    except Exception:  # noqa: BLE001 — qualquer falha no ping = sessão inutilizável
        return False


async def acquire_mcp_session(app: FastAPI, wait_seconds: float = MCP_WAIT_SECONDS,
                              verify: bool = False) -> ClientSession | None:
    """Sessão viva do pool; se nenhuma estiver de pé (subprocess do MCP caiu), acorda os
    supervisores para reconectarem JÁ e espera até `wait_seconds`. Medido (2026-10-16, teste
    fora do usual matando o MCP): sem isto o turno recebia 503 na hora e o pool só voltava
    ~40 s depois (ping + intervalo de retry); a reabertura em si leva ~5 s."""
    # verify=True (nova tentativa depois de transporte quebrado): o subprocess costuma cair em
    # todos os slots juntos e o supervisor só percebe no ping; sem o ping aqui a 2ª tentativa
    # pegava outro slot morto (medido: 503 mesmo com retry).
    deadline = time.monotonic() + max(wait_seconds, 0)
    woke = False
    while True:
        session = get_mcp_session(app)
        if session is not None:
            if not verify or await _session_alive(session):
                return session
            evict_mcp_session(app, session)
            continue
        if time.monotonic() >= deadline:
            return None
        if not woke:
            kick_mcp_supervisors(app)
            woke = True
        await asyncio.sleep(0.25)


def get_mcp_session(app: FastAPI) -> ClientSession | None:
    """Round-robin simples sobre o pool: escolhe a próxima sessão viva.

    Se o slot sorteado estiver caído (reconectando), tenta os outros antes de
    desistir — um subprocess travado não derruba requests que caberiam nos
    outros slots do pool.
    """
    pool = getattr(app.state, "mcp_pool", None) or []
    if not pool:
        return None
    n = len(pool)
    start = next(app.state.mcp_rr_counter) % n
    for offset in range(n):
        session = pool[(start + offset) % n]
        if session is not None:
            return session
    return None


async def _warm_atlas() -> None:
    """Abre conexões e toca as coleções lidas em todo turno, em segundo plano.

    Medido em 2026-10-13: o primeiro turno depois do restart levava ~12 s (4 s só no nó
    de identidade, abrindo conexão/TLS com o Atlas) contra ~5 s dos seguintes. Leituras
    concorrentes forçam o pool a abrir várias conexões antes do primeiro cliente. Fail-open:
    falha aqui só é logada; o turno real repete a leitura de qualquer forma.
    """
    try:
        brain, main_db = ai_brain(), poc()
        await asyncio.gather(
            get_client().admin.command("ping"),
            main_db["app_users"].find_one({}, {"_id": 1}),
            brain["model_config"].find_one({"active": True}, {"_id": 1}),
            brain["area_profiles"].find_one({}, {"_id": 1}),
            brain["tool_registry"].find_one({}, {"_id": 1}),
            brain["cache_config"].find_one({}, {"_id": 1}),
            brain["guardrail_policies"].find_one({}, {"_id": 1}),
            main_db["semantic_cache"].find_one({}, {"_id": 1}),
        )
        logger.info("Atlas aquecido (pool de conexões aberto)")
    except Exception as exc:  # noqa: BLE001
        logger.warning("aquecimento do Atlas falhou: %s", exc)
