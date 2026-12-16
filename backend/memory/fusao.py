"""Pernas vetorial e BM25, pipeline $rankFusion, RRF na aplicação, explain e estado dos índices."""

from __future__ import annotations

import asyncio
import math

import search_readiness
from db import MAX_TIME_MS, aggregate_list, tenant_vector_stage

from . import config_busca, longo_prazo, nucleo

def _vector_leg(user_key: str, query: str, fusion: dict) -> dict:
    # O isolamento é ESTA cláusula `filter` (imposta por tenant_vector_stage, que recusa
    # user_key vazio); o índice só a torna um pré-filtro eficiente.
    return tenant_vector_stage(index=nucleo.MEMORY_INDEX, path="fact", query=query,
                               tenant_filter={"user_key": user_key, "active": True},
                               num_candidates=fusion["num_candidates"],
                               limit=fusion["per_branch_limit"])


def _bm25_leg(user_key: str, query: str, fusion: dict) -> list[dict]:
    """Perna lexical: termo exato + termo com fuzzy (typo), MESMO isolamento no compound.filter.

    Exato e fuzzy são `should` separados: o fuzzy (Damerau, maxEdits 1) faz "PED-2041" casar
    "PED-2014"; com as duas cláusulas, o documento com o termo exato pontua nas duas e fica na
    frente. `fuzzy_max_edits=0` desliga o fuzzy pela config.
    """
    should = [{"text": {"query": query, "path": "fact", "score": {"boost": {"value": 2}}}}]
    if fusion["fuzzy_max_edits"]:
        should.append({"text": {"query": query, "path": "fact",
                                "fuzzy": {"maxEdits": fusion["fuzzy_max_edits"]}}})
    if not user_key:
        raise db_tenant_error("$search em agent_memory sem user_key")
    return [
        {"$search": {"index": nucleo.BM25_INDEX, "compound": {
            "should": should, "minimumShouldMatch": 1,
            "filter": [{"equals": {"path": "user_key", "value": user_key}},
                       {"equals": {"path": "active", "value": True}}]}}},
        {"$limit": fusion["per_branch_limit"]},
    ]


def db_tenant_error(message: str):
    from db import TenantFilterMissing
    return TenantFilterMissing(message)


async def _vector_candidates(user_key: str, query: str, fusion: dict | None = None) -> list[dict]:
    fusion = fusion or config_busca._defaults()[0]
    pipeline = [_vector_leg(user_key, query, fusion),
                {"$project": {**config_busca._FACT_FIELDS, "score": {"$meta": "vectorSearchScore"}}}]
    return await aggregate_list(nucleo.poc()[nucleo.MEMORY_COLLECTION], pipeline,
                                length=fusion["per_branch_limit"], maxTimeMS=MAX_TIME_MS)


async def _bm25_candidates(user_key: str, query: str, fusion: dict | None = None) -> list[dict]:
    fusion = fusion or config_busca._defaults()[0]
    pipeline = _bm25_leg(user_key, query, fusion) + [
        {"$project": {**config_busca._FACT_FIELDS, "score": {"$meta": "searchScore"}}}]
    return await aggregate_list(nucleo.poc()[nucleo.MEMORY_COLLECTION], pipeline,
                                length=fusion["per_branch_limit"], maxTimeMS=MAX_TIME_MS)


def rank_fusion_pipeline(user_key: str, query: str, fusion: dict, rerank: dict | None = None,
                         *, limit: int = nucleo.RELEVANT_LIMIT) -> list[dict]:
    """UM `$rankFusion` com as duas pernas filtradas por tenant no servidor (+ `$rerank`).

    O `$rerank` vem DEPOIS da fusão (dentro dela o servidor rejeita, code 12108704) e
    substitui `$meta: "score"`: por isso o score e o scoreDetails da fusão são copiados
    para campos antes dele.
    """
    pool = rerank["pool"] if rerank else limit
    stages = [
        config_busca._ar.build_rank_fusion({"vector": [_vector_leg(user_key, query, fusion)],
                               "bm25": _bm25_leg(user_key, query, fusion)},
                              weights=fusion["weights"], score_details=fusion["score_details"]),
        {"$limit": pool},
        config_busca._ar.fusion_meta_stage(score_details=fusion["score_details"]),
    ]
    if rerank:
        stages += config_busca._ar.build_rerank_stages(
            query, "fact", config_busca._ar.RerankConfig(enabled=True, model=rerank["model"],
                                            pool=pool, top_n=limit))
    stages.append({"$project": {**config_busca._FACT_FIELDS, "fusion_score": 1, "score_details": 1,
                                "rerank_score": 1}})
    return stages


def _rrf_fuse(rankings: list[list[dict]], k: int = nucleo.RRF_K) -> list[dict]:
    """Reciprocal Rank Fusion local (fallback SEM pov-shared): score(doc) = Σ 1/(k + posição).

    Com pov-shared o fallback usa `atlas_retrieval.app_rrf` (pesos + mesmo formato de
    explain do servidor); este fica para o app subir sem o pacote.
    """
    fused: dict = {}
    for ranking in rankings:
        for pos, doc in enumerate(ranking):
            key = str(doc["_id"])
            entry = fused.setdefault(key, {"doc": doc, "rrf": 0.0})
            entry["rrf"] += 1.0 / (k + pos + 1)
    ordered = sorted(fused.values(), key=lambda e: e["rrf"], reverse=True)
    out = []
    for e in ordered:
        doc = e["doc"]
        doc["fusion_score"] = round(e["rrf"], 6)
        out.append(doc)
    return out


def _explain(doc: dict) -> dict | None:
    """scoreDetails → {legs: [{name, rank, weight, value, contribution}]} ou None.

    Formato não garantido pela doc: parse defensivo, formato inesperado = "detalhe
    indisponível" (None), nunca erro.
    """
    raw = doc.get("score_details")
    if config_busca._ar is None or raw is None:
        return None
    parsed = config_busca._ar.parse_score_details(raw)
    return parsed.as_dict() if parsed else None


def _fact_with_score(doc: dict) -> dict:
    out = longo_prazo._fact_out(doc)
    score = doc.get("rerank_score", doc.get("fusion_score", doc.get("score")))
    if isinstance(score, (int, float)) and not isinstance(score, bool) and math.isfinite(score):
        out["score"] = round(float(score), 6)
    if isinstance(doc.get("fusion_score"), (int, float)):
        out["fusion_score"] = round(float(doc["fusion_score"]), 6)
    if isinstance(doc.get("rerank_score"), (int, float)):
        out["rerank_score"] = round(float(doc["rerank_score"]), 6)
    explain = _explain(doc)
    out["explain"] = explain
    return out


async def _fused_server(user_key: str, query: str, fusion: dict, rerank: dict | None):
    rows = await aggregate_list(nucleo.poc()[nucleo.MEMORY_COLLECTION],
                                rank_fusion_pipeline(user_key, query, fusion, rerank),
                                length=nucleo.RELEVANT_LIMIT, maxTimeMS=MAX_TIME_MS)
    return rows[:nucleo.RELEVANT_LIMIT]


async def _fused_app(user_key: str, query: str, fusion: dict) -> tuple[list[dict], str, str | None]:
    """RRF na aplicação, com as duas pernas REALMENTE em paralelo (asyncio.gather)."""
    vec, lex = await asyncio.gather(_vector_candidates(user_key, query, fusion),
                                    _bm25_candidates(user_key, query, fusion),
                                    return_exceptions=True)
    vec_ok, lex_ok = not isinstance(vec, BaseException), not isinstance(lex, BaseException)
    if vec_ok and lex_ok:
        if config_busca._ar is not None:
            docs = config_busca._ar.app_rrf({"vector": vec, "bm25": lex}, weights=fusion["weights"],
                               limit=nucleo.RELEVANT_LIMIT)
        else:
            docs = _rrf_fuse([vec, lex])[:nucleo.RELEVANT_LIMIT]
        return docs, "app_rrf", None
    if vec_ok:
        return vec[:nucleo.RELEVANT_LIMIT], "vector", f"bm25: {type(lex).__name__}"
    if lex_ok:
        return lex[:nucleo.RELEVANT_LIMIT], "lexical", f"vector: {type(vec).__name__}"
    raise vec


def _cap_usable(name: str) -> bool:
    return config_busca._capabilities is None or config_busca._capabilities.usable(name)


def _cap_failed(name: str, exc: BaseException) -> str:
    if config_busca._capabilities is None:
        return "unsupported"
    return config_busca._capabilities.record_failure(name, exc)


async def _index_states() -> dict[str, bool | None]:
    """Estado dos dois índices da memória (cache curto em `search_readiness`).

    Índice ausente/em construção devolve lista VAZIA sem erro (ADR-013): dentro do
    `$rankFusion` a perna muda some calada e o trace diria "rank_fusion". False =
    fora (a perna sai do caminho); None = não deu para saber (segue como antes).
    """
    coll = nucleo.poc()[nucleo.MEMORY_COLLECTION]
    vs, bm = await asyncio.gather(search_readiness.queryable(coll, nucleo.MEMORY_INDEX),
                                  search_readiness.queryable(coll, nucleo.BM25_INDEX))
    return {"vector": vs, "bm25": bm}
