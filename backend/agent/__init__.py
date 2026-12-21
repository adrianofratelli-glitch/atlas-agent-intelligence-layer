"""Autonomous support agent driven by the MongoDB MCP Server.

Claude runs a real tool-use loop: it decides which MongoDB tools to call
(find an order, $vectorSearch the catalog, update a status) and we execute them
through the MongoDB MCP Server against Atlas. Every step is recorded as a phase
event (Perceive → Retrieve → Reason → Act → Store → Loop) with real read/write
and latency counters, so the frontend can replay the run with full controls.

The MCP session is long-lived (opened once in the FastAPI lifespan) and reused.
"""

from __future__ import annotations

import sys
import types

# Ordem de import = ordem de registro das rotas (e do OpenAPI).
from . import modelo, politicas, sessao, relogio, negacoes, prompt_sistema, cenarios, ferramentas, laco, turno  # noqa: F401

# Nome de topo -> submódulo dono. Leitura de `api.X` resolve no dono (sempre o valor atual);
# troca (monkeypatch) tem de ser feita no dono, senão não vale para quem chama.
_DONO = {
    **dict.fromkeys(('AGENT_MAX_TURN_TOKENS', 'AGENT_MODEL', 'AGENT_TURN_TIMEOUT_SECONDS', 'CHAOS_BACKOFF_SCALE', 'CHARS_PER_TOKEN_ESTIMATE', 'DEFAULT_USER_KEY', 'HISTORY_TURNS', 'LLM_BACKOFF_SECONDS', 'LLM_RETRIES', 'MAX_HISTORY_CHARS', 'MAX_ITERS', 'MAX_SESSION_TURNS', 'MAX_SUMMARY_CHARS', 'MAX_TOOL_RESULT_CHARS', 'MAX_TRACE_RESULT_CHARS', 'MAX_USER_MESSAGE_CHARS', 'SUMMARY_MODEL', 'SUMMARY_TRIGGER_TURNS', '_create_with_retry', '_resolve_agent_model', 'anthropic_client', 'estimate_tokens'), 'modelo'),
    **dict.fromkeys(('ALLOWED_ORDER_STATUSES', 'ALLOWED_TOOLS', 'CATALOG_TARGET', 'EMPTY_RESULT_MARKERS', 'ORDERS_TARGET', 'ORDER_FIELDS_FOR_AGENT', 'ORDER_ID_RE', 'READ_TOOLS', 'SENSITIVE_FIELD_NAMES', 'SESSIONS_TARGET', 'TAINTED_WRITE_DENIAL', 'WEB_DISABLED_DENIAL', 'WRITE_FILTER_REQUIRED_FIELD', 'WRITE_SCOPE', 'WRITE_TOOLS'), 'politicas'),
    **dict.fromkeys(('DEFAULT_CONNECTION_ID', '_CONNECTION_IDS', '_CONNECTION_RE', '_is_empty_order_read', 'forget_connection_id', 'mentions_order', 'resolve_connection_id', 'transactional_turn', 'warm_up_session'), 'sessao'),
    **dict.fromkeys(('DATE_DIFF_DEFINITION', 'DATE_DIFF_TOOL', 'LOCAL_TZ', '_MONTHS', '_WEEKDAYS', 'clock_block', 'date_diff', 'local_now', 'today_label', 'uses_current_date'), 'relogio'),
    **dict.fromkeys(('_graph_order_id', '_read_denial', '_specific_order_id', '_valid_budget', '_write_denial'), 'negacoes'),
    **dict.fromkeys(('SYSTEM', '_SYSTEM_TEMPLATE', '_render_system'), 'prompt_sistema'),
    **dict.fromkeys(('AREA_SCENARIOS', 'DEMO_PLAYLIST', 'SCENARIOS'), 'cenarios'),
    **dict.fromkeys(('MCP_SERVER_VERSION', '_GUARD_TAGS', '_GUARD_WARN', '_clean_for_display', '_memory_note', '_redact_trace_value', '_safe_tool_display', '_summarize_chain_text', '_tool_text', '_usage_metrics', 'list_agent_tools', 'mcp_server_params'), 'ferramentas'),
    **dict.fromkeys(('_run_tool_loop', 'run_loop_guarded', 'write_took_effect'), 'laco'),
    **dict.fromkeys(('SUMMARY_MAX_TOKENS', '_load_recent_history', '_result', '_store_short_term', '_summarize_older_turns', 'run_agent'), 'turno'),
}

# Nome importado -> submódulos que o usam. Leitura no pacote devolve o do primeiro; troca no pacote
# não alcançaria nenhum deles, então é recusada: troque em cada submódulo (ou no módulo de origem).
_IMPORTADOS = {
    'APIConnectionError': ('modelo',),
    'APIError': ('modelo',),
    'APIStatusError': ('modelo',),
    'ClientSession': ('ferramentas', 'turno'),
    'DB_CATALOG': ('politicas', 'prompt_sistema'),
    'DB_MAIN': ('ferramentas', 'politicas', 'prompt_sistema', 'sessao', 'turno'),
    'GatewayClient': ('modelo',),
    'IncompleteModelResponse': ('modelo',),
    'MAX_TIME_MS': ('turno',),
    'StdioServerParameters': ('ferramentas',),
    'ZoneInfo': ('relogio',),
    'asyncio': ('laco', 'modelo'),
    'build_order_chain_pipeline': ('negacoes',),
    'chaos': ('laco', 'modelo'),
    'datetime': ('relogio', 'turno'),
    'denial_hint': ('laco',),
    'empty_order_hint': ('laco',),
    'get_active_config': ('modelo',),
    'json': ('ferramentas', 'sessao'),
    'logging': ('laco', 'sessao', 'turno'),
    'math': ('negacoes',),
    'metered_turn': ('turno',),
    'observability': ('laco', 'modelo'),
    'os': ('ferramentas', 'modelo', 'relogio'),
    'poc': ('turno',),
    're': ('ferramentas', 'politicas', 'sessao'),
    'resilience': ('laco',),
    'summarize_order_chain': ('ferramentas',),
    'time': ('laco', 'sessao', 'turno'),
    'timezone': ('turno',),
    'web_search': ('laco',),
}

class _Pacote(types.ModuleType):
    def __getattr__(self, nome):
        modulo = _DONO.get(nome) or (_IMPORTADOS.get(nome) or (None,))[0]
        if modulo is None:
            raise AttributeError(f"module {__name__!r} has no attribute {nome!r}")
        # the package's own submodule, not sys.modules: a re-import elsewhere must not cross the wires
        return getattr(self.__dict__[modulo], nome)

    def __setattr__(self, nome, valor):
        if nome in _DONO:
            raise AttributeError(
                f"{nome!r} mora em {__name__}.{_DONO[nome]}: troque lá, senão quem chama não vê a troca"
            )
        if nome in _IMPORTADOS:
            raise AttributeError(
                f"{nome!r} é importado por {', '.join(f'{__name__}.{m}' for m in _IMPORTADOS[nome])}: troque em cada um"
            )
        super().__setattr__(nome, valor)


sys.modules[__name__].__class__ = _Pacote
