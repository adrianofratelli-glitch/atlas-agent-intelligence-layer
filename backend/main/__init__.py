"""FastAPI — MongoDB Intelligence Layer POC.

Tabs:
  1. Flexible schema → /api/templates, /api/templates/{id}/variant
  2. Model swap      → /api/model-config, /api/model-config/primary, /api/chat/quick
  3. Agent           → /api/agent/scenarios | run  (autonomous loop via MongoDB MCP Server)

A sessão com o MongoDB MCP Server é gerida por um SUPERVISOR em background:
uma task própria abre a sessão stdio, faz ping periódico e reconecta com
backoff se o processo morrer — o agente se recupera sozinho, sem reiniciar o
backend. (Enter/exit dos context managers ficam na MESMA task, exigência dos
cancel scopes do anyio usados pelo cliente MCP.)
"""

from __future__ import annotations

import sys
import types

# Ordem de import = ordem de registro das rotas (e do OpenAPI).
from . import mcp_pool, nucleo, limites, rotas_saude, rotas_modelos, rotas_chat, rotas_agente, rotas_admin  # noqa: F401

# Nome de topo -> submódulo dono. Leitura de `api.X` resolve no dono (sempre o valor atual);
# troca (monkeypatch) tem de ser feita no dono, senão não vale para quem chama.
_DONO = {
    **dict.fromkeys(('MCP_PING_SECONDS', 'MCP_POOL_SIZE', 'MCP_RETRY_SECONDS', 'MCP_WAIT_SECONDS', '_MCP_TRANSPORT_ERRORS', '_mcp_supervisor', '_session_alive', '_warm_atlas', 'acquire_mcp_session', 'evict_mcp_session', 'get_mcp_session', 'is_mcp_transport_error', 'kick_mcp_supervisors', 'run_agent_resilient'), 'mcp_pool'),
    **dict.fromkeys(('ADMIN_API_KEY', 'CORS_ORIGINS', 'DEMO_TOKEN_ISSUANCE_ENABLED', 'ENVIRONMENT', 'app', 'lifespan', 'require_admin', 'validate_runtime_security'), 'nucleo'),
    **dict.fromkeys(('RATE_LIMIT_PER_MINUTE', 'RATE_WINDOWS_JANITOR_SECONDS', 'TRUST_PROXY', '_rate_windows', '_rate_windows_janitor', 'admin_audit', 'api_metrics', 'client_ip', 'enforce_rate_limit', 'prometheus_metrics', 'request_observability'), 'limites'),
    **dict.fromkeys(('AI_BRAIN_COLLECTIONS', 'POC_COLLECTIONS', 'clean', 'health', 'liveness', 'safe_query_handler'), 'rotas_saude'),
    **dict.fromkeys(('MODEL_NAME_PATTERN', 'PrimaryBody', 'VariantBody', 'add_variant', 'available_models', 'get_template', 'list_templates', 'model_config', 'remove_variant', 'set_primary_model'), 'rotas_modelos'),
    **dict.fromkeys(('QUICK_CHAT_HISTORY_CHARS', 'QUICK_CHAT_HISTORY_TURNS', 'QuickChatBody', 'QuickChatTurn', '_quick_chat_history', 'quick_chat'), 'rotas_chat'),
    **dict.fromkeys(('AgentRunBody', 'TokenBody', '_persist_agent_trace', '_sse', 'agent_playlist', 'agent_run', 'agent_run_stream', 'agent_scenarios', 'agent_tools', 'auth_token', 'list_users'), 'rotas_agente'),
    **dict.fromkeys(('_scoped_area', 'cache_clear', 'cache_inspect', 'guardrails_candidates', 'guardrails_events', 'guardrails_policy', 'guardrails_review_candidate', 'guardrails_rules', 'memory_clear', 'memory_inspect', 'memory_short_inspect'), 'rotas_admin'),
}

# Nome importado -> submódulos que o usam. Leitura no pacote devolve o do primeiro; troca no pacote
# não alcançaria nenhum deles, então é recusada: troque em cada submódulo (ou no módulo de origem).
_IMPORTADOS = {
    'AREA_SCENARIOS': ('rotas_agente',),
    'AsyncExitStack': ('mcp_pool',),
    'BaseModel': ('rotas_agente', 'rotas_chat', 'rotas_modelos'),
    'CORSMiddleware': ('nucleo',),
    'ClientSession': ('mcp_pool',),
    'DB_BRAIN': ('rotas_admin',),
    'DB_MAIN': ('rotas_admin',),
    'DEFAULT_USER_KEY': ('rotas_agente',),
    'DEMO_PLAYLIST': ('rotas_agente',),
    'FastAPI': ('mcp_pool', 'nucleo'),
    'Field': ('rotas_agente', 'rotas_chat', 'rotas_modelos'),
    'HTTPException': ('limites', 'nucleo', 'rotas_admin', 'rotas_agente', 'rotas_modelos'),
    'JSONResponse': ('rotas_saude',),
    'Literal': ('rotas_chat',),
    'MAX_TIME_MS': ('rotas_admin', 'rotas_modelos', 'rotas_saude'),
    'ObjectId': ('rotas_saude',),
    'Request': ('limites', 'nucleo', 'rotas_admin', 'rotas_agente', 'rotas_chat', 'rotas_modelos', 'rotas_saude'),
    'Response': ('limites',),
    'SESSION_IDLE_SECONDS': ('rotas_admin',),
    'SafeQueryError': ('mcp_pool', 'rotas_agente', 'rotas_chat', 'rotas_saude'),
    'StreamingResponse': ('rotas_agente',),
    'WRITE_TOOLS': ('rotas_agente',),
    'ai_brain': ('mcp_pool', 'rotas_modelos', 'rotas_saude'),
    'asynccontextmanager': ('nucleo',),
    'asyncio': ('limites', 'mcp_pool', 'nucleo', 'rotas_agente', 'rotas_chat', 'rotas_saude'),
    'auth': ('limites', 'nucleo', 'rotas_admin', 'rotas_agente', 'rotas_chat'),
    'cache': ('rotas_admin', 'rotas_chat'),
    'cache_invalidation': ('nucleo', 'rotas_saude'),
    'call_with_fallback': ('rotas_chat',),
    'clock_block': ('rotas_chat',),
    'datetime': ('limites', 'rotas_agente', 'rotas_modelos', 'rotas_saude'),
    'defaultdict': ('limites',),
    'deque': ('limites',),
    'forget_connection_id': ('mcp_pool',),
    'gateway': ('rotas_modelos',),
    'get_active_config': ('rotas_modelos', 'rotas_saude'),
    'get_client': ('mcp_pool', 'rotas_saude'),
    'guardrails': ('rotas_admin', 'rotas_chat'),
    'guidance': ('rotas_chat',),
    'itertools': ('nucleo',),
    'json': ('rotas_agente',),
    'list_agent_tools': ('rotas_agente',),
    'logging': ('limites', 'mcp_pool', 'nucleo', 'rotas_agente', 'rotas_chat'),
    'mcp_server_params': ('mcp_pool',),
    'memory': ('rotas_admin', 'rotas_chat'),
    'mentions_order': ('rotas_chat',),
    'observability': ('limites', 'mcp_pool', 'nucleo', 'rotas_agente', 'rotas_chat'),
    'os': ('limites', 'mcp_pool', 'nucleo'),
    'poc': ('limites', 'mcp_pool', 'rotas_admin', 'rotas_agente', 'rotas_saude'),
    'profiles': ('rotas_admin', 'rotas_agente', 'rotas_chat'),
    're': ('rotas_modelos',),
    'run_agent': ('mcp_pool',),
    'safe_query': ('rotas_admin', 'rotas_modelos', 'rotas_saude'),
    'secrets': ('nucleo',),
    'stdio_client': ('mcp_pool',),
    'time': ('limites', 'mcp_pool'),
    'timedelta': ('rotas_admin',),
    'timezone': ('limites', 'rotas_agente', 'rotas_modelos', 'rotas_saude'),
    'turn_classifier': ('rotas_chat',),
    'uses_current_date': ('rotas_chat',),
    'uuid4': ('limites', 'rotas_agente'),
    'warm_up_session': ('mcp_pool',),
    'web_search': ('rotas_agente',),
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
