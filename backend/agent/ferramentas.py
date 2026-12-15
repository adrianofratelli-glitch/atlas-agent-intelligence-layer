"""Servidor MCP pinado, lista de ferramentas, exibição e redação do trace, métricas de uso."""

from __future__ import annotations

import json
import os
import re

from mcp import ClientSession, StdioServerParameters

from db import DB_MAIN
from graph import summarize_order_chain

from . import modelo, politicas

# Versão fixada deliberadamente: sem pin, a mesma PoV roda com pacotes
# diferentes em dev/demo/apresentação ao cliente, com comportamento diferente
# e nenhum aviso. Verificada com `npx mongodb-mcp-server --version` em
# 2026-09-02; ALLOWED_TOOLS e o teste de contrato (tests/test_mcp_contract.py)
# assumem esta versão. Reavalie ambos antes de subir o pin.
MCP_SERVER_VERSION = os.getenv("MCP_SERVER_VERSION", "2.1.0")


def mcp_server_params() -> StdioServerParameters:
    """Stdio parameters to launch the MongoDB MCP Server bound to our Atlas URI."""
    uri = os.environ["MONGODB_URI"]
    return StdioServerParameters(
        command="npx",
        args=["-y", f"mongodb-mcp-server@{MCP_SERVER_VERSION}"],
        env={**os.environ, "MDB_MCP_CONNECTION_STRING": uri},
    )


async def list_agent_tools(session: ClientSession) -> list[dict]:
    """MCP tools → Anthropic tool definitions, filtered to the allowlist."""
    listed = await session.list_tools()
    tools = []
    for t in listed.tools:
        if t.name not in politicas.ALLOWED_TOOLS:
            continue
        tools.append(
            {
                "name": t.name,
                "description": (t.description or "")[:1000],
                "input_schema": t.inputSchema,
            }
        )
    return tools


def _summarize_chain_text(text: str) -> str:
    """Converte a saída crua do $graphLookup nos sinais de negócio (ver graph.py).

    Se o parse falhar, devolve o texto original: um formato inesperado do MCP não pode
    derrubar o turno — o modelo ainda consegue ler a cadeia crua.
    """
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        match = re.search(r"[\[{].*[\]}]", text or "", re.DOTALL)
        if not match:
            return text
        try:
            payload = json.loads(match.group(0))
        except ValueError:
            return text
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return text
    document = next((item for item in payload if isinstance(item, dict) and item.get("order_id")), None)
    summary = summarize_order_chain(document)
    if not summary["order_id"]:
        return "Busca concluída: nenhum documento corresponde a esse filtro."
    return json.dumps(summary, ensure_ascii=False)[:modelo.MAX_TOOL_RESULT_CHARS]


def _tool_text(result) -> str:
    """Flatten an MCP tool result into a bounded tool_result block.

    Tool output is part of the next model request. A strict cap prevents one
    broad result from consuming the entire context budget.
    """
    parts = [getattr(b, "text", "") for b in (result.content or [])]
    text = "\n".join(p for p in parts if p)
    return text[:modelo.MAX_TOOL_RESULT_CHARS]


_GUARD_WARN = re.compile(
    r"The following section contains unverified user data\. WARNING:.*?boundaries:\s*",
    re.DOTALL,
)
_GUARD_TAGS = re.compile(r"</?untrusted-user-data-[0-9a-f-]+>")


def _clean_for_display(text: str) -> str:
    """Strip the MongoDB MCP Server's prompt-injection guard wrapper for the UI.

    The full text (including the guard) still goes to the model; this only
    tidies what we show in the operations panel.
    """
    text = _GUARD_WARN.sub("", text)
    text = _GUARD_TAGS.sub("", text)
    return text.strip()


def _redact_trace_value(value):
    """Remove sensitive fields from structured tool output before persisting it."""
    if isinstance(value, list):
        return [_redact_trace_value(item) for item in value]
    if isinstance(value, dict):
        return {
            key: ("«removido»" if key.lower() in politicas.SENSITIVE_FIELD_NAMES
                  else _redact_trace_value(item))
            for key, item in value.items()
        }
    return value


def _safe_tool_display(text: str) -> str:
    """Produce a replay-safe, bounded representation of an MCP result.

    Expected tool results are JSON. Unknown/unstructured results are not copied
    into `agent_traces`, because the trace is an observability surface rather
    than a second data-access channel.
    """
    cleaned = _clean_for_display(text)
    try:
        safe = _redact_trace_value(json.loads(cleaned))
        return json.dumps(safe, ensure_ascii=False)[:modelo.MAX_TRACE_RESULT_CHARS]
    except (json.JSONDecodeError, TypeError):
        return "Resultado protegido (formato não estruturado; não persistido no trace)."


def _usage_metrics(usage) -> dict:
    """Normalize Anthropic usage fields, including prompt-cache accounting."""
    return {
        "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        "cache_read_input_tokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
        "cache_creation_input_tokens": int(
            getattr(usage, "cache_creation_input_tokens", 0) or 0
        ),
    }


def _memory_note(conversation_id: str) -> str:
    """Per-run system note: where the session memory lives and how to recall it.

    Padrão híbrido de memória curta: os últimos turnos já vêm hidratados no
    contexto (referências implícitas funcionam); o histórico COMPLETO continua
    sendo uma query em POC.agent_sessions — memória é um documento, não RAM.
    """
    return (
        "\n\nMemória da sessão: as mensagens mais recentes desta conversa já estão "
        "no seu contexto. O histórico COMPLETO fica salvo no MongoDB em "
        f'{DB_MAIN}.agent_sessions (session_id="{conversation_id}"). Se o cliente pedir para '
        "recuperar, listar ou CONSOLIDAR TODAS as perguntas/mensagens desta "
        f'sessão (além das recentes), use a ferramenta find com database "{DB_MAIN}", '
        f'collection "agent_sessions" e o filtro {{"session_id": "{conversation_id}"}} '
        "para buscar o histórico salvo e responda a partir dele (não invente — use o que "
        "veio do documento). Se não houver turnos anteriores, diga que esta conversa "
        "acabou de começar; nunca reconstrua perguntas a partir dos pedidos ou da memória."
    )
