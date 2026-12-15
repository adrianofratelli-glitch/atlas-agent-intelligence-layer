"""Inspeção e limpeza de cache e memória; políticas e eventos dos guardrails."""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException, Request

import auth
import cache
import policy_guardrails as guardrails
import memory
import profiles
from db import DB_BRAIN, DB_MAIN, MAX_TIME_MS, SESSION_IDLE_SECONDS, poc, safe_query

from . import limites, nucleo, rotas_saude

# ---------- Intelligence features: cache, memory, guardrails (inspect/reset) ----------

@nucleo.app.get("/api/cache")
async def cache_inspect():
    """The semantic cache contents — question, answer, reuse count."""
    cfg = await cache.get_config()
    return rotas_saude.clean({"entries": await cache.recent(), "threshold": cfg["hit_threshold"],
                  "collection": f"{DB_MAIN}.{cache.CACHE_COLLECTION}",
                  "index": cache.CACHE_INDEX})


@nucleo.app.delete("/api/cache")
async def cache_clear(request: Request):
    """Demo reset: empty the cache so the next question is a guaranteed MISS."""
    nucleo.require_admin(request)
    await limites.admin_audit("cache_clear", request)
    return {"deleted": await cache.clear()}


@nucleo.app.get("/api/memory/{user_key}")
async def memory_inspect(user_key: str, request: Request):
    """Long-term memory for a user: active facts + superseded history (audit)."""
    user_key = auth.resolve_user_key(request, user_key) or user_key
    await profiles.require_demo_user(user_key)
    return rotas_saude.clean(await memory.load_longterm(user_key, include_history=True))


@nucleo.app.get("/api/memory-short/{conversation_id}")
async def memory_short_inspect(conversation_id: str, user_key: str, request: Request):
    """Short-term memory (the current conversation's turns), from POC.agent_sessions."""
    user_key = auth.resolve_user_key(request, user_key) or user_key
    await profiles.require_demo_user(user_key)
    doc = await safe_query(
        poc()["agent_sessions"].find_one(
            {"session_id": conversation_id, "user_key": user_key}, max_time_ms=MAX_TIME_MS
        )
    )
    if doc is None:
        return rotas_saude.clean({"session_id": conversation_id, "turns": [],
                      "collection": f"{DB_MAIN}.agent_sessions"})
    # TTL (ADR-002): a session's `updated_at` drives a MongoDB TTL index — no
    # cron, no invalidation code. Surfaced here so the inspector shows it
    # instead of looking like the session lives forever.
    doc["ttl_expires_at"] = doc["updated_at"] + timedelta(seconds=SESSION_IDLE_SECONDS)
    doc["ttl_idle_seconds"] = SESSION_IDLE_SECONDS
    return rotas_saude.clean(doc)


@nucleo.app.delete("/api/memory/{user_key}")
async def memory_clear(user_key: str, request: Request):
    """Demo reset: forget everything about this user (long-term memory)."""
    nucleo.require_admin(request)
    await profiles.require_demo_user(user_key)
    await limites.admin_audit("memory_clear", request, user_key=user_key)
    res = await safe_query(poc()["agent_memory"].delete_many({"user_key": user_key}))
    return {"deleted": res.deleted_count}


@nucleo.app.get("/api/guardrails/policy")
async def guardrails_policy():
    """The live-editable guardrail policy document from ai_brain.guardrail_policies."""
    return rotas_saude.clean(await guardrails.get_policy())


@nucleo.app.get("/api/guardrails/rules")
async def guardrails_rules(area: str = "default"):
    """The active guardrails for an AREA: its policy (PII, banned terms, threshold)
    + the denylist phrases that apply to it (global ones + the area's own).
    This is 'which guardrails do we have', not the log."""
    policy = await guardrails.get_policy(area)
    cursor = poc()[guardrails.DENYLIST_COLLECTION].find(
        {"$or": [{"area": {"$exists": False}}, {"area": None}, {"area": area}]},
        {"phrase": 1, "category": 1, "area": 1}, max_time_ms=MAX_TIME_MS
    )
    denylist = await safe_query(cursor.to_list(length=100))
    return rotas_saude.clean({
        "area": area,
        "policy": policy,
        "denylist": denylist,
        "denylist_collection": f"{DB_MAIN}.{guardrails.DENYLIST_COLLECTION}",
        "policy_collection": f"{DB_BRAIN}.{guardrails.POLICY_COLLECTION}",
    })


async def _scoped_area(request: Request, user_key: str | None,
                       area: str | None) -> str | None:
    """Resolve o escopo de área de um endpoint de auditoria.

    A área NUNCA é auto-declarada: vem do documento do usuário (mesma fronteira
    demo dos endpoints de memória) ou, para visão de operador (`area=all` ou
    área explícita), da admin key. Retorna None = todas as áreas (operador).
    """
    if area == "all":
        nucleo.require_admin(request)
        return None
    user_key = auth.resolve_user_key(request, user_key)
    if user_key:
        user = await profiles.require_demo_user(user_key)
        return user.get("area", "default")
    if area:  # área explícita sem identidade = operador
        nucleo.require_admin(request)
        return area
    return "default"


@nucleo.app.get("/api/guardrails/events")
async def guardrails_events(request: Request, user_key: str | None = None,
                            area: str | None = None):
    """Latest guardrail audit records from POC.guardrail_events, SCOPED ao
    tenant do user_key informado. Visão de outra área ou de todas exige admin."""
    scoped = await _scoped_area(request, user_key, area)
    return rotas_saude.clean({"events": await guardrails.recent_events(area=scoped),
                  "area": scoped or "all",
                  "collection": f"{DB_MAIN}.{guardrails.EVENTS_COLLECTION}"})


@nucleo.app.get("/api/guardrails/candidates")
async def guardrails_candidates(request: Request, status: str = "pending",
                                user_key: str | None = None,
                                area: str | None = None):
    """Near-misses aguardando revisão humana antes de virarem denylist.
    Escopado ao tenant do user_key; outra área ou fila completa exige admin."""
    scoped = await _scoped_area(request, user_key, area)
    return rotas_saude.clean({"candidates": await guardrails.list_candidates(status, area=scoped),
                  "area": scoped or "all",
                  "collection": f"{DB_MAIN}.{guardrails.CANDIDATES_COLLECTION}"})


@nucleo.app.post("/api/guardrails/candidates/{candidate_id}/review")
async def guardrails_review_candidate(candidate_id: str, decision: str,
                                      request: Request, reviewer: str = ""):
    """Aprova (promove ao denylist) ou rejeita um candidato near-miss.
    Promoção muda a política viva → operação administrativa."""
    nucleo.require_admin(request)
    await limites.admin_audit("guardrail_candidate_review", request,
                      candidate_id=candidate_id, decision=decision,
                      reviewer=reviewer[:64])
    try:
        return rotas_saude.clean(await guardrails.review_candidate(candidate_id, decision, reviewer))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
