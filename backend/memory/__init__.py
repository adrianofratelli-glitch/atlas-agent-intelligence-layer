"""None"""

from __future__ import annotations

import sys
import types

# Ordem de import = ordem de registro das rotas (e do OpenAPI). Não ordene.
# isort: off
from . import nucleo  # noqa: F401
from . import injecao  # noqa: F401
from . import orcamento  # noqa: F401
from . import longo_prazo  # noqa: F401
from . import config_busca  # noqa: F401
from . import fusao  # noqa: F401
from . import relevantes  # noqa: F401
from . import extracao  # noqa: F401
# isort: on

# Nome de topo -> submódulo dono. Leitura de `api.X` resolve no dono (sempre o valor atual);
# troca (monkeypatch) tem de ser feita no dono, senão não vale para quem chama.
_DONO = {
    **dict.fromkeys(('DB_MAIN', 'poc'), 'nucleo'),
    **dict.fromkeys(('BM25_INDEX', 'EXTRACTOR_MODEL', 'MAX_ACTIVE_FACTS', 'MAX_EXTRACTED_FACTS', 'MAX_FACT_CHARS', 'MAX_PROMPT_MEMORY_CHARS', 'MEMORY_COLLECTION', 'MEMORY_INDEX', 'RECENT_MERGE', 'RELEVANT_LIMIT', 'RRF_K', '_DURABLE_PHRASES', '_fold', '_norm', '_utcnow', 'client'), 'nucleo'),
    **dict.fromkeys(('_INSTRUCTION_MARKERS', '_shared_injection', 'looks_like_instruction', 'quarantine'), 'injecao'),
    **dict.fromkeys(('_BUDGET_CUES', '_brl_number', '_budget_tokens', '_clean_budget', 'active_budget', 'budget_from_message', 'should_extract'), 'orcamento'),
    **dict.fromkeys(('_CONVERSATION_PHRASES', '_active_docs', '_extractor_usage', '_fact_out', 'load_longterm', 'references_conversation'), 'longo_prazo'),
    **dict.fromkeys(('DEFAULT_PER_BRANCH', 'MAX_QUERY_CHARS', 'MODES', 'RETRIEVAL_CONFIG_COLLECTION', 'RETRIEVAL_CONFIG_ID', 'RETRIEVAL_LEGS', '_FACT_FIELDS', '_ar', '_capabilities', '_defaults', '_retrieval_config_doc', 'parse_retrieval_config'), 'config_busca'),
    **dict.fromkeys(('_bm25_candidates', '_bm25_leg', '_cap_failed', '_cap_usable', '_explain', '_fact_with_score', '_fused_app', '_fused_server', '_index_states', '_rrf_fuse', '_vector_candidates', '_vector_leg', 'db_tenant_error', 'rank_fusion_pipeline'), 'fusao'),
    **dict.fromkeys(('_neutralize_delimiters', '_with_quarantine', 'format_for_prompt', 'load_relevant', 'load_relevant_with'), 'relevantes'),
    **dict.fromkeys(('_EXTRACT_SCHEMA', 'extract_and_store'), 'extracao'),
}

# Nome importado -> submódulos que o usam. Leitura no pacote devolve o do primeiro; troca no pacote
# não alcançaria nenhum deles, então é recusada: troque em cada submódulo (ou no módulo de origem).
_IMPORTADOS = {
    'GatewayClient': ('nucleo',),
    'MAX_TIME_MS': ('config_busca', 'extracao', 'fusao', 'longo_prazo', 'orcamento', 'relevantes'),
    'ObjectId': ('extracao',),
    'aggregate_list': ('fusao',),
    'ai_brain': ('config_busca',),
    'asyncio': ('fusao', 'relevantes'),
    'datetime': ('nucleo',),
    'get_client': ('extracao',),
    'json': ('extracao',),
    'logging': ('config_busca', 'extracao', 'relevantes'),
    'math': ('fusao', 'orcamento'),
    'metered_turn': ('nucleo',),
    'safe_query': ('extracao', 'longo_prazo', 'orcamento', 'relevantes'),
    'search_readiness': ('fusao',),
    'tenant_vector_stage': ('fusao',),
    'timezone': ('nucleo',),
    'unicodedata': ('nucleo', 'orcamento'),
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
