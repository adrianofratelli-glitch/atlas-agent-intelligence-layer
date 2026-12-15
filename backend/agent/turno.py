"""Memória de curto prazo, resumo de turnos antigos, histórico e run_agent."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from mcp import ClientSession

from gateway import metered_turn
from db import DB_MAIN, MAX_TIME_MS, poc

from . import cenarios, modelo

logger = logging.getLogger("poc.agent")

async def _store_short_term(conversation_id, user_key, user_msg, final_answer,
                            emit, metrics) -> int:
    """$push this turn onto POC.agent_sessions — short-term (conversational) memory.

    PII: `user_msg` chega aqui JÁ mascarado pelo guardrail de entrada e
    `final_answer` já passou pelo guardrail de saída — nada é persistido em claro.
    O $slice limita turns[] (arrays sem teto são anti-pattern de schema design).
    """
    sg0 = time.perf_counter()
    now = datetime.now(timezone.utc)
    coll = poc()["agent_sessions"]
    await coll.update_one(
        {"session_id": conversation_id, "user_key": user_key},
        {
            "$push": {
                "turns": {
                    "$each": [
                        {"role": "user", "content": user_msg, "at": now},
                        {"role": "assistant", "content": final_answer, "at": now},
                    ],
                    "$slice": -modelo.MAX_SESSION_TURNS,
                }
            },
            "$setOnInsert": {"session_id": conversation_id, "created_at": now,
                             "user_key": user_key},
            "$set": {"updated_at": now},
        },
        upsert=True,
    )
    doc = await coll.find_one(
        {"session_id": conversation_id, "user_key": user_key}, {"turns": 1}
    )
    turn_count = len(doc.get("turns", [])) if doc else 2
    metrics["writes"] += 1
    metrics["latency_ms"] += int((time.perf_counter() - sg0) * 1000)
    emit("store", "tool_call", actor="mongodb", tool="update-one ($push)",
         args={"database": DB_MAIN, "collection": "agent_sessions",
               "filter": {"session_id": conversation_id, "user_key": user_key}},
         result=f"Turno salvo em agent_sessions (curto prazo) — {turn_count} mensagens.",
         reads=metrics["reads"], writes=metrics["writes"])
    return turn_count


# Teto de saída do resumo. Medido no Grove (2026-12-15): um resumo de 3 frases em português
# gasta ~215 tokens para ~490 caracteres. Com 250, a resposta batia em max_tokens, o gateway
# a tratava como incompleta e a conversa longa ficava sem resumo. O corte real é
# MAX_SUMMARY_CHARS (caracteres), então o teto em tokens precisa folgar acima dele.
SUMMARY_MAX_TOKENS = 512


async def _summarize_older_turns(conversation_id: str, older_turns: list[dict]) -> str | None:
    """Condensa turnos fora da janela recente num resumo curto (1 chamada Sonnet).

    Só roda quando a sessão cruza SUMMARY_TRIGGER_TURNS e o resumo salvo já
    ficou defasado — não é chamado a cada turno. O resumo substitui o corte
    bruto por caractere para o contexto ANTIGO; a janela recente continua
    hidratada literalmente (referências implícitas seguem funcionando).
    """
    if not older_turns:
        return None
    transcript = "\n".join(
        f"{'Cliente' if t['role'] == 'user' else 'Agente'}: {t['content']}"
        for t in older_turns
    )[:8_000]
    try:
        resp = await modelo.anthropic_client.messages.create(
            model=modelo.SUMMARY_MODEL,
            max_tokens=SUMMARY_MAX_TOKENS,
            system=(
                "Resuma esta parte ANTIGA de uma conversa de atendimento em até "
                "3 frases, em português, mantendo fatos concretos (pedidos, "
                "valores, decisões) e omitindo saudações. Não invente nada."
            ),
            messages=[{"role": "user", "content": transcript}],
        )
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return text.strip()[:modelo.MAX_SUMMARY_CHARS] or None
    except Exception:  # noqa: BLE001 — resumo é otimização; falha nunca derruba o turno
        logger.exception("resumo de histórico falhou (conversation_id=%s)", conversation_id)
        return None


async def _load_recent_history(conversation_id: str, user_key: str) -> tuple[list[dict], str | None]:
    """Últimos turnos da conversa, para hidratar o contexto do loop (padrão
    híbrido: janela recente em contexto + find para o histórico completo).

    Turnos além da janela recente não são apenas cortados: a partir de
    SUMMARY_TRIGGER_TURNS eles viram um resumo (ver _summarize_older_turns),
    cacheado no próprio documento da sessão até novos turnos antigos surgirem.
    """
    doc = await poc()["agent_sessions"].find_one(
        {"session_id": conversation_id, "user_key": user_key},
        max_time_ms=MAX_TIME_MS,
    )
    if not doc:
        return [], None
    all_turns = [
        {"role": t["role"], "content": t["content"]}
        for t in doc.get("turns", [])
        if t.get("role") in ("user", "assistant") and t.get("content")
    ]
    older = all_turns[:-modelo.HISTORY_TURNS] if len(all_turns) > modelo.HISTORY_TURNS else []
    turns = all_turns[-modelo.HISTORY_TURNS:]

    summary = None
    summary_covers = doc.get("history_summary_covers", 0)
    if len(all_turns) >= modelo.SUMMARY_TRIGGER_TURNS and len(older) > summary_covers:
        summary = await _summarize_older_turns(conversation_id, older)
        if summary:
            await poc()["agent_sessions"].update_one(
                {"session_id": conversation_id, "user_key": user_key},
                {"$set": {"history_summary": summary,
                          "history_summary_covers": len(older)}},
            )
    elif summary_covers and doc.get("history_summary"):
        summary = doc["history_summary"]  # já cacheado, nada novo pra resumir

    # Keep the newest context that fits the deterministic budget, then restore
    # chronological order so the conversation remains coherent.
    selected: list[dict] = []
    used = 0
    for turn in reversed(turns):
        size = len(turn["content"])
        if selected and used + size > modelo.MAX_HISTORY_CHARS:
            break
        selected.append({**turn, "content": turn["content"][:modelo.MAX_HISTORY_CHARS - used]})
        used += min(size, modelo.MAX_HISTORY_CHARS - used)
    return list(reversed(selected)), summary


@metered_turn
async def run_agent(
    session: ClientSession,
    *,
    scenario: str | None,
    message: str | None,
    conversation_id: str,
    user_key: str = modelo.DEFAULT_USER_KEY,
    on_event=None,
) -> dict:
    """Run one real agentic turn through the full intelligence pipeline.

    A orquestração do turno (Guardrail → Cache → Memória → loop de ferramentas
    → Guardrail saída → Memória curta/longa → cache) vive agora em
    `agent_graph.py` como um StateGraph do LangGraph, com checkpoint nativo
    (`MongoDBSaver`, `thread_id=conversation_id`). Esta função só faz a
    validação de entrada que precisa rodar ANTES de qualquer leitura de
    estado (mensagem vazia/grande demais, reuso de conversation_id por outra
    identidade) e delega o resto — import local para evitar ciclo de import
    (agent_graph importa este módulo no nível de topo).
    """
    if scenario and scenario in cenarios.SCENARIOS:
        user_msg = cenarios.SCENARIOS[scenario]["message"]
    elif message:
        user_msg = message.strip()
    else:
        raise ValueError("É preciso um cenário válido ou uma mensagem.")
    if len(user_msg) > modelo.MAX_USER_MESSAGE_CHARS:
        raise ValueError(
            f"A mensagem excede o limite de {modelo.MAX_USER_MESSAGE_CHARS} caracteres para esta demonstração."
        )

    # A conversation id is opaque, but it is still client-provided in this POC.
    # Reject a cross-user reuse before an upsert can append to another user's turn log.
    existing_session = await poc()["agent_sessions"].find_one(
        {"session_id": conversation_id}, {"user_key": 1}, max_time_ms=MAX_TIME_MS
    )
    if existing_session and existing_session.get("user_key") != user_key:
        raise ValueError("Esta conversa pertence a outra identidade de demonstração.")

    import agent_graph
    return await agent_graph.run_turn(
        session, scenario=scenario, user_msg=user_msg,
        conversation_id=conversation_id, user_key=user_key, on_event=on_event,
    )


def _result(scenario, user_msg, final_answer, conversation_id, turn_count, trace,
            metrics, guard_in, cache_res, memory_info, guard_out, model,
            profile=None, lf_trace_url=None) -> dict:
    """Assemble the response envelope with the panel-ready feature flags."""
    return {
        "scenario": scenario,
        "user_message": user_msg,
        "answer": final_answer,
        "conversation_id": conversation_id,
        "turn_count": turn_count,
        "trace": trace,
        "metrics": metrics,
        "model": model,
        "profile": profile,
        "guardrail": {"input": guard_in, "output": guard_out},
        "cache": cache_res,
        "memory": memory_info,
        "langfuse_trace_url": lf_trace_url,
    }
