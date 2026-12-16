"""Constantes da memória, frases de fato durável, normalização de texto e o cliente do extrator (gateway Grove)."""

from __future__ import annotations

import unicodedata
from datetime import datetime, timezone

# One owner for the database handle and name: the other submodules read nucleo.poc and
# nucleo.DB_MAIN, so a test swaps them once, here.
from db import DB_MAIN, poc  # noqa: F401

MEMORY_COLLECTION = "agent_memory"
MEMORY_INDEX = "agent_memory_vs"       # autoEmbed vector index on `fact`
BM25_INDEX = "agent_memory_bm25"       # Atlas Search (lexical) on `fact`
RRF_K = 60                             # constante padrão do Reciprocal Rank Fusion
EXTRACTOR_MODEL = "claude-sonnet-5-5"
MAX_ACTIVE_FACTS = 60                  # safety cap per user
RELEVANT_LIMIT = 5                     # facts injected via $vectorSearch
RECENT_MERGE = 2                       # freshest facts always merged in (autoEmbed
                                       # indexing is async — a fact written seconds
                                       # ago may not be searchable yet)
MAX_PROMPT_MEMORY_CHARS = 1_200        # deterministic context budget for LTM
MAX_FACT_CHARS = 280
MAX_EXTRACTED_FACTS = 3

# Cheap local gate: most support turns are transactional questions and contain
# no durable user fact. Avoid paying for an extraction call unless the message
# carries a first-person identity/preference/history signal. The extractor still
# performs the authoritative decision and may return an empty list.
_DURABLE_PHRASES = (
    # identidade / tratamento
    "meu nome", "me chamo", "me chame", "me chama", "me chamar", "pode me chamar",
    # preferência e restrição em 1ª pessoa
    "prefiro", "preferencia", "gosto de", "nao gosto de", "fale comigo",
    "meu contato", "meu idioma", "meu limite", "meu orcamento",
    "nunca me", "sempre me", "nao me ", "so me ", "a partir de agora",
    "quero receber", "me avise", "me avisa",
    # perguntas de recall sobre a própria memória
    "sobre mim", "lembra de mim", "voce lembra", "meu apelido",
    "minhas preferencias",
    # perfil / histórico
    "moro em", "sou alergic", "tenho alergia", "costumo", "sempre compro",
    "ja comprei",
)


def _fold(text: str) -> str:
    """Minúsculas, sem acentos, pontuação → espaço, com sentinelas de borda."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    base = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " " + " ".join(
        "".join(c if c.isalnum() or c == " " else " " for c in base).split()
    ) + " "


from gateway import GatewayClient, metered_turn

client = GatewayClient(role="memory_extractor")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _norm(text: str) -> str:
    return " ".join(text.lower().split())
