"""Referência à conversa, uso do extrator, formato do fato e memória de longo prazo ativa."""

from __future__ import annotations

from db import MAX_TIME_MS, safe_query

from . import nucleo

# Perguntas sobre a própria conversa ("resuma o que perguntei") dependem do
# histórico da sessão: a resposta certa muda a cada sessão, então nunca podem
# ler nem gravar o cache compartilhado.
_CONVERSATION_PHRASES = (
    "perguntas que eu fiz", "pergunta que eu fiz", "o que eu perguntei",
    "que eu perguntei", "nessa sessao", "nesta sessao", "nessa conversa",
    "nesta conversa", "ate agora", "resum", "que eu disse", "que eu falei",
    "voce disse", "acabei de", "mencionei", "mensagem anterior",
    "pergunta anterior", "perguntas anteriores",
)


def references_conversation(user_message: str) -> bool:
    """Whether the message refers to the conversation itself (history-dependent)."""
    folded = nucleo._fold(user_message)
    return any(f" {p}" in folded for p in _CONVERSATION_PHRASES)


def _extractor_usage(usage) -> dict:
    return {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
    }


def _fact_out(doc: dict) -> dict:
    """Fact document → API/prompt shape (stable across schema versions)."""
    return {
        "_id": str(doc["_id"]),
        "fact": doc["fact"],
        "category": doc.get("category", "contexto"),
        "at": doc.get("created_at"),
        "active": doc.get("active", True),
        "superseded_by": str(doc["superseded_by"]) if doc.get("superseded_by") else None,
    }


async def _active_docs(user_key: str, limit: int = nucleo.MAX_ACTIVE_FACTS) -> list[dict]:
    cursor = (
        nucleo.poc()[nucleo.MEMORY_COLLECTION]
        .find({"user_key": user_key, "active": True}, max_time_ms=MAX_TIME_MS)
        .sort("created_at", -1)
        .limit(limit)
    )
    return await safe_query(cursor.to_list(length=limit))


async def load_longterm(user_key: str, include_history: bool = False) -> dict:
    """All ACTIVE facts for a user (inspector / post-turn panel).

    include_history=True also returns the superseded facts, so the UI can show
    the audit trail of what the agent used to believe.
    """
    docs = await _active_docs(user_key)
    out = {
        "user_key": user_key,
        "facts": [_fact_out(d) for d in docs],
        "collection": f"{nucleo.DB_MAIN}.{nucleo.MEMORY_COLLECTION}",
    }
    if include_history:
        cursor = (
            nucleo.poc()[nucleo.MEMORY_COLLECTION]
            .find({"user_key": user_key, "active": False}, max_time_ms=MAX_TIME_MS)
            .sort("updated_at", -1)
            .limit(20)
        )
        old = await safe_query(cursor.to_list(length=20))
        out["history"] = [_fact_out(d) for d in old]
    return out
