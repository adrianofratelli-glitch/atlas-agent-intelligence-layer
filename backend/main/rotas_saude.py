"""Tratamento de erro de query, /health e /health/live."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from bson import ObjectId
from fastapi import Request
from fastapi.responses import JSONResponse

import cache_invalidation
from db import MAX_TIME_MS, SafeQueryError, ai_brain, get_client, poc, safe_query
from llm import get_active_config

from . import nucleo

@nucleo.app.exception_handler(SafeQueryError)
async def safe_query_handler(_: Request, exc: SafeQueryError):
    return JSONResponse(status_code=503, content={"error": {"kind": exc.kind, "message": exc.message}})


def clean(doc):
    """ObjectId/datetime → string for JSON (datas sempre como ISO-8601 UTC "Z")."""
    if isinstance(doc, list):
        return [clean(d) for d in doc]
    if isinstance(doc, dict):
        return {k: clean(v) for k, v in doc.items()}
    if isinstance(doc, datetime):
        if doc.tzinfo is not None:
            doc = doc.astimezone(timezone.utc)
        return doc.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(doc, ObjectId):
        return str(doc)
    return doc


# ---------- Sidebar / health ----------

AI_BRAIN_COLLECTIONS = ["prompt_templates", "model_config", "cache_config",
                        "guardrail_policies", "area_profiles"]
# POC collections that power the agent + the intelligence features
POC_COLLECTIONS = ["support_orders", "agent_sessions", "agent_memory",
                   "semantic_cache", "guardrail_denylist", "guardrail_events",
                   "app_users", "agent_traces"]


@nucleo.app.get("/api/health")
async def health():
    db = ai_brain()
    await safe_query(get_client().admin.command("ping"))
    # 13 counts sequenciais viravam soma de RTTs; em paralelo o health responde
    # no tempo do count mais lento.
    names = AI_BRAIN_COLLECTIONS + POC_COLLECTIONS
    results = await asyncio.gather(
        *[safe_query(db[c].count_documents({}, maxTimeMS=MAX_TIME_MS))
          for c in AI_BRAIN_COLLECTIONS],
        *[safe_query(poc()[c].count_documents({}, maxTimeMS=MAX_TIME_MS))
          for c in POC_COLLECTIONS],
        get_active_config(),
    )
    counts = dict(zip(names, results[:-1]))
    cfg = results[-1]
    return {
        "ping": "ok",
        "counts": counts,
        "primary_model": cfg["primary"]["model"],
        "fallback_model": cfg["fallback"]["model"],
        "cache_invalidation": cache_invalidation.stats(),
    }


@nucleo.app.get("/health/live")
async def liveness():
    return {"status": "alive"}
