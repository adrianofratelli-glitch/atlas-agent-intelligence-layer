"""Configuração da recuperação (pernas, modos, limites), cache de capacidade do pov-shared e leitura do config no Atlas."""

from __future__ import annotations

import logging

from db import MAX_TIME_MS, ai_brain

from . import nucleo

logger = logging.getLogger("memory")

# --- retrieval híbrido -------------------------------------------------------------
#
# Config viva em ai_brain.memory_retrieval_config ("agents are data"): pesos das pernas,
# candidatos por perna, fuzzy e $rerank. Lida a CADA chamada (em paralelo com as outras
# leituras da 1ª onda), então um update_one vale no turno seguinte, sem restart. Documento
# ausente ou malformado → defaults seguros (FusionConfig/RerankConfig.from_doc nunca levantam).
RETRIEVAL_CONFIG_COLLECTION = "memory_retrieval_config"
RETRIEVAL_CONFIG_ID = "default"
RETRIEVAL_LEGS = ("vector", "bm25")
DEFAULT_PER_BRANCH = 8                 # candidatos por perna > RELEVANT_LIMIT: a fusão precisa
                                       # de profundidade para reordenar. Medido (eval/
                                       # memory_recall.json, lucene.portuguese): 6-8 dão recall@5
                                       # 1,0 e MRR 0,918; 10 → 0,972; 20 → 0,917 (ruído lexical)
MODES = ("all", "rank_fusion", "rank_fusion+rerank", "rerank_unavailable", "app_rrf",
         "vector", "lexical", "recent")
_FACT_FIELDS = {"fact": 1, "category": 1, "created_at": 1, "active": 1, "superseded_by": 1}
MAX_QUERY_CHARS = 2_000                # a pergunta vira texto de busca, nunca operador; acima
                                       # disso só custa embedding e não muda o ranking

try:  # pov-shared >= 0.3.0; sem ele o app sobe e a fusão roda no RRF local abaixo
    import atlas_retrieval as _ar
except ImportError:  # pragma: no cover — coberto por test_memory_retrieval (sem pov-shared)
    _ar = None

# Estágio rejeitado pelo servidor ($rankFusion/$rerank) fica fora por 5 min: sem isso cada
# turno pagaria o round-trip de uma recusa. Timeout/rede não marcam (classify_stage_error).
_capabilities = _ar.CapabilityCache(ttl_seconds=300) if _ar else None


def _defaults() -> tuple[dict, dict]:
    return ({"weights": {leg: 1.0 for leg in RETRIEVAL_LEGS},
             "per_branch_limit": DEFAULT_PER_BRANCH, "num_candidates": 100,
             "fuzzy_max_edits": 1, "score_details": True},
            {"enabled": False, "model": "rerank-2.5-lite", "pool": 20, "top_n": nucleo.RELEVANT_LIMIT})


def parse_retrieval_config(doc) -> tuple[dict, dict, list[str]]:
    """Documento de config → (fusão, rerank, avisos). Nunca levanta."""
    fusion, rerank = _defaults()
    if _ar is None:
        return fusion, rerank, ["pov-shared ausente: config padrão"]
    src = doc if isinstance(doc, dict) else None
    cfg, warns = _ar.FusionConfig.from_doc(src, legs=RETRIEVAL_LEGS,
                                           min_branch=nucleo.RELEVANT_LIMIT, max_branch=100,
                                           default_branch=DEFAULT_PER_BRANCH)
    rr, rwarns = _ar.RerankConfig.from_doc(src.get("rerank") if src else None)
    fusion = {"weights": cfg.weights, "per_branch_limit": cfg.per_branch_limit,
              "num_candidates": cfg.num_candidates, "fuzzy_max_edits": cfg.fuzzy_max_edits,
              "score_details": cfg.score_details}
    rerank = {"enabled": rr.enabled, "model": rr.model, "pool": max(rr.pool, nucleo.RELEVANT_LIMIT),
              "top_n": min(rr.top_n, nucleo.RELEVANT_LIMIT)}
    return fusion, rerank, warns + [f"rerank: {w}" for w in rwarns]


async def _retrieval_config_doc():
    try:
        return await ai_brain()[RETRIEVAL_CONFIG_COLLECTION].find_one(
            {"_id": RETRIEVAL_CONFIG_ID}, max_time_ms=MAX_TIME_MS)
    except Exception:  # noqa: BLE001 — config ilegível → defaults, o turno segue
        logger.warning("memory_retrieval_config ilegível; usando defaults", exc_info=True)
        return None
