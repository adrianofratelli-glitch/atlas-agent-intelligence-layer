"""Chat rápido (/api/chat/quick) com histórico curto."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, Field

import auth
import cache
import policy_guardrails as guardrails
import guidance
import memory
import observability
import profiles
import turn_classifier
from agent import clock_block, mentions_order, uses_current_date
from db import SafeQueryError
from llm import call_with_fallback

from . import limites, nucleo

logger = logging.getLogger("poc.main")

class QuickChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4_000)


QUICK_CHAT_HISTORY_TURNS = 10
QUICK_CHAT_HISTORY_CHARS = 6_000


class QuickChatBody(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    # Turnos anteriores da sessão do mini-chat (o estado vive no navegador).
    history: list[QuickChatTurn] = Field(default_factory=list, max_length=40)
    user_key: str | None = Field(default=None, max_length=128)
    # Comparar modelos: ignora o cache (nem lê nem grava), para a mesma pergunta
    # chegar ao modelo configurado em vez de ser servida pela resposta de outro.
    no_cache: bool = False


async def _quick_chat_history(turns: list[QuickChatTurn], area: str) -> list[dict]:
    """Histórico limitado e com PII mascarada, alternando user/assistant (a API
    exige começar em user). Teto de turnos e de caracteres, como no agente."""
    picked, used = [], 0
    for t in reversed(turns[-QUICK_CHAT_HISTORY_TURNS:]):
        text = t.text.strip()
        if not text:
            continue
        used += len(text)
        if used > QUICK_CHAT_HISTORY_CHARS:
            break
        picked.append({"role": t.role,
                       "content": await guardrails.mask_pii(text, area) if t.role == "user" else text})
    picked.reverse()
    while picked and picked[0]["role"] != "user":
        picked.pop(0)
    merged: list[dict] = []
    for m in picked:
        if merged and merged[-1]["role"] == m["role"]:
            merged[-1]["content"] += "\n" + m["content"]
        else:
            merged.append(dict(m))
    if merged and merged[-1]["role"] == "user":
        merged.pop()  # user órfão (sem resposta): a pergunta atual segue em user
    return merged


@nucleo.app.post("/api/chat/quick")
async def quick_chat(body: QuickChatBody, request: Request):
    """Chat do Model Swap. Guardrail de entrada TAMBÉM aqui: proteção é
    transversal — nenhum endpoint que chama o LLM fica fora da política.
    Com user_key, área do usuário governa política, config de modelo e trilha
    de auditoria; sem ele, área default (demo)."""
    limites.enforce_rate_limit(f"quick:{limites.client_ip(request)}")
    area = "default"
    identity = "model-swap-demo"
    resolved = auth.resolve_user_key(request, body.user_key)
    if resolved:
        user = await profiles.require_demo_user(resolved)
        area = user.get("area", "default")
        identity = resolved
    # O histórico vem do NAVEGADOR: um cliente forjado pode plantar a intenção
    # proibida num turno "anterior" e só perguntar "e então?" agora. Os turnos de
    # usuário do histórico passam pelo MESMO guardrail (em paralelo, sem custo de
    # latência sequencial). Cada linha vira uma cláusula na pontuação anti-diluição.
    history_text = "\n".join(t.text.strip() for t in body.history[-QUICK_CHAT_HISTORY_TURNS:]
                             if t.role == "user" and t.text.strip())[-QUICK_CHAT_HISTORY_CHARS:]
    checks = [guardrails.check_input(body.question, identity, "quick-chat", area)]
    if history_text:
        checks.append(guardrails.check_input(history_text, identity, "quick-chat-history", area))
    guards = await asyncio.gather(*checks)
    guard = guards[0]
    if guard["allowed"] and len(guards) > 1 and not guards[1]["allowed"]:
        guard = {**guards[1], "masked_text": guard.get("masked_text")}
    if not guard["allowed"]:
        return {
            "text": guard["block_message"],
            "model": "guardrail",
            "route": "blocked",
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }
    masked = guard.get("masked_text") or body.question
    if guidance.is_obviously_out_of_scope(masked):
        return {
            "text": await guidance.scope_reply(identity),
            "model": "deterministic_scope_router",
            "route": "scope_redirect",
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }
    # Cache semântico também aqui: mesma pergunta (semanticamente) já respondida
    # → serve do MongoDB sem tocar o LLM. Área do usuário escopa a visibilidade.
    # Pergunta pessoal ou sobre a própria conversa depende de quem/quando pergunta:
    # não lê nem grava o cache compartilhado (mesmo gate do agente; falha fechado).
    bypass_cache = (body.no_cache or memory.should_extract(masked)
                    or memory.references_conversation(masked)
                    or mentions_order(masked))  # transacional: nem lê nem grava (agente idem)
    if not bypass_cache:
        bypass_cache = (await turn_classifier.classify(masked))["personal"]
    # Mini-chat não tem busca web: só reaproveita entradas geradas sem ela (e FAQs).
    cached = ({"hit": False, "bypass": True} if bypass_cache
              else await cache.lookup(masked, area=area, web_enabled=False))
    if cached.get("hit"):
        observability.metrics.bump("cache_hits")
        return {
            "text": cached["answer"],
            "model": cached.get("model") or "cache",
            "route": "cache",
            "latency_ms": cached["latency_ms"],
            "input_tokens": 0,
            "output_tokens": 0,
            "cache": cached,
        }
    history = await _quick_chat_history(body.history, area)
    try:
        result = await call_with_fallback(
            system=(clock_block() + "Você é um assistente de e-commerce. "
                    "Responda em português, em poucas frases."),
            messages=history + [{"role": "user", "content": masked}],
            area=area,
        )
    except SafeQueryError:
        raise
    except Exception as exc:  # noqa: BLE001 — primário E fallback falharam
        # Degrada com mensagem, nunca com 500 cru: a aba de troca de modelo é
        # ao vivo, e o cliente precisa ver QUE o modelo falhou e o que fazer.
        logger.warning("quick-chat degradado: %s: %s", type(exc).__name__, exc)
        observability.metrics.bump("llm_degraded")
        return {
            "text": ("Os modelos configurados (primário e fallback) não responderam agora. "
                     "Tente de novo ou troque o modelo primário na lista acima."),
            "model": "indisponível",
            "route": "degraded",
            "degraded": True,
            "error": {"kind": "llm_indisponivel", "type": type(exc).__name__,
                      "status": getattr(exc, "status_code", None)},
            "latency_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache": cached,
        }
    # PII na saída mascarada aqui também — mesma regra do agente
    guard_out = await guardrails.check_output(result["text"], identity, "quick-chat", area)
    result["text"] = guard_out["text"]
    # Sem memória/tools neste endpoint → resposta é genérica por construção,
    # segura para o cache compartilhado da área.
    # Resposta que cita a data de hoje depende de QUANDO foi perguntada: amanhã estaria
    # errada, então não vai para o cache compartilhado (mesma regra do agente).
    if not bypass_cache and not uses_current_date(result["text"]):
        try:
            await cache.store(masked, result["text"], result.get("model", "?"),
                              scope="quick-chat", area=area, web_enabled=False)
        except Exception:  # noqa: BLE001 — falha de cache nunca degrada a resposta
            logger.exception("cache store falhou no quick-chat")
    result["cache"] = cached
    return result
