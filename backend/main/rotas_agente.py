"""Token de demo, usuários, cenários e o agente (/api/agent/run e stream)."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import auth
import observability
import profiles
from agent import DEFAULT_USER_KEY, AREA_SCENARIOS, DEMO_PLAYLIST, WRITE_TOOLS, list_agent_tools
import web_search
from db import SafeQueryError, poc

from . import limites, mcp_pool, nucleo, rotas_saude

logger = logging.getLogger("poc.main")

# ---------- Auth (JWT demo-issuer; produção troca a emissão pelo IdP) ----------

class TokenBody(BaseModel):
    user_key: str = Field(min_length=1, max_length=128)


@nucleo.app.post("/api/auth/token")
async def auth_token(body: TokenBody):
    """Troca uma identidade demo cadastrada por um JWT. O switcher do frontend
    é o 'login' da demo; produção substitui esta emissão por OIDC/JWKS."""
    if not nucleo.DEMO_TOKEN_ISSUANCE_ENABLED:
        raise HTTPException(status_code=404, detail="emissão de token demo desabilitada")
    user = await profiles.require_demo_user(body.user_key)
    area = user.get("area", profiles.DEFAULT_AREA)
    area_profile = await profiles.get_area_profile(area)
    return auth.issue_token(
        user["user_key"], area, user.get("name", ""),
        tier=area_profile.get("tier", "standard"),
        rate_limit_multiplier=area_profile.get("rate_limit_multiplier", 1.0),
    )


# ---------- Tab 3: Agent (autonomous loop via MongoDB MCP Server) ----------

@nucleo.app.get("/api/users")
async def list_users():
    """Registered users (POC.app_users) with their area resolved — powers the
    identity switcher. In production the user_key comes from real auth (JWT/OIDC),
    never from the client payload; the switcher stands in for a login."""
    return rotas_saude.clean({"users": await profiles.list_users()})


@nucleo.app.get("/api/agent/scenarios")
async def agent_scenarios(user_key: str | None = None):
    """Sugestões de perguntas DA ÁREA do usuário — cada departamento vê chips
    contextuais que referenciam os pedidos do próprio usuário. Sem user_key
    (ou área sem entrada própria), cai na área default."""
    area = profiles.DEFAULT_AREA
    if user_key:
        user = await profiles.get_user(user_key)
        area = user.get("area", profiles.DEFAULT_AREA)
    scenarios = AREA_SCENARIOS.get(area) or AREA_SCENARIOS["default"]
    return {
        "area": area,
        "scenarios": [
            {"key": key, "label": s["label"], "message": s["message"]}
            for key, s in scenarios.items()
        ],
    }


@nucleo.app.get("/api/agent/playlist")
async def agent_playlist():
    """Curated auto-demo scripts for the ▶ Demo automática button."""
    return {"playlist": DEMO_PLAYLIST}


@nucleo.app.get("/api/agent/tools")
async def agent_tools(request: Request):
    """The MongoDB tools the agent has available through the MCP Server."""
    session = await mcp_pool.acquire_mcp_session(request.app)
    if session is None:
        return {"tools": []}
    tools = [{"name": t["name"], "kind": "write" if t["name"] in WRITE_TOOLS else "read"}
             for t in await list_agent_tools(session)]
    # Ferramenta externa (fora do MCP), governada por ai_brain.tool_registry. A pílula
    # reflete a área default; a decisão real é por área, no turno.
    if await web_search.get_config("default"):
        tools.append({"name": web_search.TOOL_NAME, "kind": "external"})
    return {"tools": tools}


class AgentRunBody(BaseModel):
    scenario: str | None = None
    message: str | None = Field(default=None, max_length=4_000)
    conversation_id: str | None = Field(default=None, max_length=64)
    user_key: str | None = Field(default=None, max_length=128)


@nucleo.app.post("/api/agent/run")
async def agent_run(request: Request, body: AgentRunBody):
    session = await mcp_pool.acquire_mcp_session(request.app)
    if session is None:
        errors = getattr(request.app.state, "mcp_errors", None) or []
        detail = next((e for e in errors if e), "")
        raise SafeQueryError(
            "mcp",
            "O MongoDB MCP Server não está disponível (o supervisor está tentando "
            "reconectar). Confira se o Node/npx está instalado e o cluster acessível. "
            + detail,
        )
    # Identidade: claim `sub` do JWT vence o payload; payload é fallback demo
    user_key = auth.resolve_user_key(request, body.user_key) or DEFAULT_USER_KEY
    # uuid4: id de conversa não-adivinhável (timestamp em segundos colide entre
    # usuários e é enumerável)
    # IP compõe a chave: rotacionar user_key não escapa do limite
    limites.enforce_rate_limit(f"agent:{limites.client_ip(request)}:{user_key}",
                       multiplier=auth.resolve_rate_limit_multiplier(request))
    conversation_id = body.conversation_id or f"conv_{uuid4().hex[:16]}"
    try:
        result = await mcp_pool.run_agent_resilient(request.app, session, scenario=body.scenario,
                                           message=body.message, conversation_id=conversation_id,
                                           user_key=user_key)
    except SafeQueryError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise SafeQueryError("agente", f"Falha ao executar o agente: {exc}")

    # Contadores de negócio para /api/metrics
    observability.metrics.bump("agent_turns")
    if (result.get("cache") or {}).get("hit"):
        observability.metrics.bump("cache_hits")
        observability.metrics.bump("tokens_economizados", (result.get("cache") or {}).get("tokens_economizados", 0))
    if ((result.get("guardrail") or {}).get("input") or {}).get("action") == "block":
        observability.metrics.bump("guardrail_blocks")

    # Observabilidade: o trace replayável também é um documento (POC.agent_traces).
    # PII: user_message/answer/trace chegam aqui já mascarados pelos guardrails.
    # Best-effort: falha em gravar o trace nunca derruba a resposta ao usuário.
    try:
        await poc()["agent_traces"].insert_one({
            "conversation_id": result.get("conversation_id"),
            "user_key": user_key,
            "area": (result.get("profile") or {}).get("area"),
            "scenario": result.get("scenario"),
            "user_message": result.get("user_message"),
            "answer": result.get("answer"),
            "model": result.get("model"),
            "metrics": result.get("metrics"),
            "llm_calls": result.get("llm_calls", []),
            "economics": result.get("economics", {}),
            "cache_hit": (result.get("cache") or {}).get("hit"),
            "guardrail_action": ((result.get("guardrail") or {}).get("input") or {}).get("action"),
            "trace": result.get("trace"),
            "at": datetime.now(timezone.utc),
        })
    except Exception:  # noqa: BLE001
        logger.exception("falha ao gravar agent_trace (best-effort)")
    return rotas_saude.clean(result)


async def _persist_agent_trace(result: dict, user_key: str) -> None:
    """Mesma escrita best-effort de POC.agent_traces usada por /api/agent/run,
    fatorada para ser reaproveitada pelo endpoint de streaming sem duplicar
    a lógica de observabilidade/contadores."""
    observability.metrics.bump("agent_turns")
    if (result.get("cache") or {}).get("hit"):
        observability.metrics.bump("cache_hits")
        observability.metrics.bump("tokens_economizados", (result.get("cache") or {}).get("tokens_economizados", 0))
    if ((result.get("guardrail") or {}).get("input") or {}).get("action") == "block":
        observability.metrics.bump("guardrail_blocks")
    try:
        await poc()["agent_traces"].insert_one({
            "conversation_id": result.get("conversation_id"),
            "user_key": user_key,
            "area": (result.get("profile") or {}).get("area"),
            "scenario": result.get("scenario"),
            "user_message": result.get("user_message"),
            "answer": result.get("answer"),
            "model": result.get("model"),
            "metrics": result.get("metrics"),
            "llm_calls": result.get("llm_calls", []),
            "economics": result.get("economics", {}),
            "cache_hit": (result.get("cache") or {}).get("hit"),
            "guardrail_action": ((result.get("guardrail") or {}).get("input") or {}).get("action"),
            "trace": result.get("trace"),
            "at": datetime.now(timezone.utc),
        })
    except Exception:  # noqa: BLE001
        logger.exception("falha ao gravar agent_trace (best-effort)")


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(rotas_saude.clean(data), ensure_ascii=False)}\n\n"


@nucleo.app.post("/api/agent/run/stream")
async def agent_run_stream(request: Request, body: AgentRunBody):
    """Mesmo turno de /api/agent/run, mas via Server-Sent Events: cada evento de
    `emit()` (Perceive/Retrieve/Reason/Act/Store/Loop) chega ao cliente assim
    que é gerado, em vez do trace inteiro só no final — o turno pode levar até
    AGENT_TURN_TIMEOUT_SECONDS (120s) sem feedback incremental era o problema.
    Endpoint novo em vez de mudar o antigo: mantém /api/agent/run compatível
    para quem ainda consome request/response simples (smoke test, scripts)."""
    session = await mcp_pool.acquire_mcp_session(request.app)
    if session is None:
        errors = getattr(request.app.state, "mcp_errors", None) or []
        detail = next((e for e in errors if e), "")
        raise SafeQueryError(
            "mcp",
            "O MongoDB MCP Server não está disponível (o supervisor está tentando "
            "reconectar). Confira se o Node/npx está instalado e o cluster acessível. "
            + detail,
        )
    user_key = auth.resolve_user_key(request, body.user_key) or DEFAULT_USER_KEY
    limites.enforce_rate_limit(f"agent:{limites.client_ip(request)}:{user_key}",
                       multiplier=auth.resolve_rate_limit_multiplier(request))
    conversation_id = body.conversation_id or f"conv_{uuid4().hex[:16]}"

    async def event_stream():
        loop = asyncio.get_event_loop()
        queue: asyncio.Queue = asyncio.Queue()
        SENTINEL = object()

        def on_event(event: dict) -> None:
            # emit() roda de forma síncrona dentro da task do agente — repassa
            # pra fila sem bloquear (thread-safe pois estamos na mesma loop).
            loop.call_soon_threadsafe(queue.put_nowait, event)

        async def run() -> None:
            try:
                result = await mcp_pool.run_agent_resilient(
                    request.app, session, scenario=body.scenario, message=body.message,
                    conversation_id=conversation_id, user_key=user_key,
                    on_event=on_event,
                )
                await queue.put(("result", result))
            except SafeQueryError as exc:
                await queue.put(("error", {"kind": exc.kind, "message": exc.message}))
            except ValueError as exc:
                await queue.put(("error", {"kind": "validacao", "message": str(exc)}))
            except Exception as exc:  # noqa: BLE001
                await queue.put(("error", {"kind": "agente", "message": f"Falha ao executar o agente: {exc}"}))
            finally:
                await queue.put(("__done__", SENTINEL))

        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                if isinstance(item, dict):  # evento de trace (emitido via on_event)
                    yield _sse("trace", item)
                    continue
                kind, payload = item
                if kind == "__done__":
                    break
                if kind == "result":
                    await _persist_agent_trace(payload, user_key)
                    yield _sse("result", payload)
                elif kind == "error":
                    yield _sse("error", payload)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
