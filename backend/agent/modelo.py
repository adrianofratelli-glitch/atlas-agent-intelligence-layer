"""Cliente LLM (gateway), retry com backoff, escolha do modelo e tetos do turno."""

from __future__ import annotations

import asyncio
import os

from anthropic import APIConnectionError, APIError, APIStatusError

from gateway import GatewayClient, IncompleteModelResponse
import chaos
import observability
from llm import get_active_config

def estimate_tokens(text: str) -> int:
    """Rough chars/4 estimate — same heuristic as the MultiAgent PoV's budget.py,
    used only to show 'tokens saved' when a cache hit skips the LLM entirely
    (no real provider usage exists for that turn to report instead)."""
    return max(1, (len(text or "") + 3) // 4)

DEFAULT_USER_KEY = "cliente-demo"

AGENT_MODEL = "claude-sonnet-5-5"  # default if model_config is unreadable
MAX_ITERS = 6  # safety cap on tool-use rounds
MAX_SESSION_TURNS = 200   # $slice no $push: turns[] nunca cresce sem limite
HISTORY_TURNS = 6         # janela recente hidratada no contexto do loop (3 trocas)
# Turnos mais antigos que a janela recente não são descartados nem despejados
# crus no prompt — a partir deste tamanho de sessão passam por UM resumo (Sonnet)
# em vez de corte por caractere. Alinhado à recomendação de "context summarization"
# de arquiteturas de referência (GCP) para não estourar a janela em sessões longas.
SUMMARY_TRIGGER_TURNS = 12
SUMMARY_MODEL = "claude-sonnet-5-5"
MAX_SUMMARY_CHARS = 600
MAX_USER_MESSAGE_CHARS = 4_000
MAX_HISTORY_CHARS = 6_000
MAX_TOOL_RESULT_CHARS = 1_500
MAX_TRACE_RESULT_CHARS = 1_200

# The provider tokenizes text, but character budgets are deterministic without
# tying this MongoDB POC to a model-specific tokenizer. For Portuguese prose,
# 4 chars/token is deliberately conservative enough to keep the context bounded.
CHARS_PER_TOKEN_ESTIMATE = 4

# Um único client HTTP para todos os turnos (pool de conexões reutilizado)


anthropic_client = GatewayClient(role="support_agent")

LLM_RETRIES = 2            # novas tentativas no MESMO modelo antes do fallback
LLM_BACKOFF_SECONDS = 1.0  # backoff exponencial: 1s, 2s
# A bateria de caos exercita o MESMO caminho de retry, mas não pode gastar 3s de
# relógio por cenário só esperando o backoff real. Nunca muda o caminho da demo:
# fora de CHAOS=1 o fator é 1.
CHAOS_BACKOFF_SCALE = float(os.getenv("CHAOS_BACKOFF_SCALE", "1"))
# Deadline do turno inteiro (loop + tools): MCP travado não segura a request
# para sempre. Budget de tokens: MAX_ITERS limita rounds, isto limita CUSTO.
AGENT_TURN_TIMEOUT_SECONDS = float(os.getenv("AGENT_TURN_TIMEOUT_SECONDS", "120"))
AGENT_MAX_TURN_TOKENS = int(os.getenv("AGENT_MAX_TURN_TOKENS", "60000"))


async def _create_with_retry(client, *, model: str, fallback_model: str | None = None,
                             **kwargs):
    """messages.create com retry exponencial e fallback de modelo.

    Erro transitório da API (rede, 5xx, rate limit) não pode derrubar o turno
    inteiro do agente: tenta de novo com backoff e, esgotado o primário, tenta
    uma vez o modelo de fallback do model_config antes de propagar. Erro
    NÃO-transitório (400/401/403: request inválida, chave errada) propaga na
    hora — repetir não muda o resultado, só soma latência.
    """
    def _transient(exc: APIError) -> bool:
        if isinstance(exc, APIConnectionError):
            return True
        if isinstance(exc, APIStatusError):
            return exc.status_code == 429 or exc.status_code >= 500
        return False

    last_exc: Exception | None = None
    for attempt in range(LLM_RETRIES + 1):
        try:
            with observability.span("llm.create", **{"llm.model": model,
                                                     "llm.attempt": attempt}):
                if chaos.enabled():
                    # Falha do provedor ANTES do primeiro token: o retry tem que
                    # ver o mesmo erro que o SDK entregaria.
                    await chaos.hook("llm", name=model,
                                     phase="before_first_token" if attempt == 0 else "retry")
                return await client.messages.create(model=model, **kwargs)
        except chaos.ChaosProviderError as exc:
            last_exc = exc
            if attempt < LLM_RETRIES:
                await asyncio.sleep(LLM_BACKOFF_SECONDS * (2 ** attempt) * CHAOS_BACKOFF_SCALE)
                continue
            break
        except APIError as exc:
            if isinstance(exc, APIStatusError) and exc.status_code == 404:
                last_exc = exc
                break  # unavailable model: go directly to the configured fallback
            if not _transient(exc):
                raise
            last_exc = exc
            if attempt < LLM_RETRIES:
                await asyncio.sleep(LLM_BACKOFF_SECONDS * (2 ** attempt))
        except IncompleteModelResponse as exc:
            last_exc = exc
            break
    if fallback_model and fallback_model != model:
        try:
            return await client.messages.create(model=fallback_model, **({"_fallback": True} if isinstance(client, GatewayClient) else {}), **kwargs)
        except APIError as exc:
            last_exc = exc
    raise last_exc


async def _resolve_agent_model(area: str = "default") -> tuple[str, str | None]:
    """(primary, fallback) do ai_brain.model_config ATIVO da área, so the
    Model Swap tab controls the agent's speed/cost live (model picker, no deploy)."""
    try:
        cfg = await get_active_config(area)
        return cfg["primary"]["model"], (cfg.get("fallback") or {}).get("model")
    except Exception:  # noqa: BLE001 — never let config break a run
        return AGENT_MODEL, None
