"""Sessão MCP: connection id por sessão, aquecimento e classificação de leitura vazia/transacional."""

from __future__ import annotations

import json
import logging
import re
import time

from db import DB_MAIN

from . import politicas

logger = logging.getLogger("poc.agent")

# ---------------------------------------------------------------------------
# Conexão do MCP: propriedade do servidor, nunca do modelo
# ---------------------------------------------------------------------------
# Versões recentes do MongoDB MCP Server exigem `connectionId` em cada chamada.
# Deixar isso a cargo do modelo produz o pior tipo de falha numa demo: ele inventa
# "default"/"mongodb-atlas", o servidor responde "Connection does not exist or has
# expired", e o agente conclui em voz alta que "não consigo acessar o catálogo" —
# quando o cluster estava no ar o tempo todo. Resolvemos o id uma vez por sessão e
# injetamos em toda chamada já reescrita.
DEFAULT_CONNECTION_ID = "preconfigured"
_CONNECTION_IDS: dict[int, str] = {}
_CONNECTION_RE = re.compile(r'"([^"]+)"')


async def resolve_connection_id(session) -> str:
    """Id da conexão ativa do MCP, cacheado por sessão (reconectou → resolve de novo)."""
    cached = _CONNECTION_IDS.get(id(session))
    if cached:
        return cached
    resolved = DEFAULT_CONNECTION_ID
    try:
        result = await session.call_tool("list-connections", {})
        match = _CONNECTION_RE.search(ferramentas._tool_text(result) or "")
        if match:
            resolved = match.group(1)
    except Exception:  # noqa: BLE001 — sem list-connections, o default cobre
        logger.warning("não consegui listar conexões do MCP; usando %s", DEFAULT_CONNECTION_ID)
    _CONNECTION_IDS[id(session)] = resolved
    return resolved


def forget_connection_id(session) -> None:
    """Limpa a entrada de `_CONNECTION_IDS` de uma sessão que saiu do pool
    (reconexão/health-check substituiu-a) — sem isso o dict cresce sem limite
    a cada ciclo de reconexão."""
    _CONNECTION_IDS.pop(id(session), None)


async def warm_up_session(session) -> float:
    """Aquece o caminho de `aggregate` do MCP Server logo depois de conectar.

    Medido: a PRIMEIRA agregação de uma sessão MCP custa ~5 s; as seguintes, ~650 ms.
    O `find` não paga isso (~260 ms, igual ao pymongo direto), então o custo é do caminho
    de aggregate sendo carregado sob demanda dentro do servidor Node. Sem este aquecimento
    quem paga os 5 s é o primeiro cliente da demo — seja no catálogo (`$vectorSearch`) ou
    na cadeia de trocas (`$graphLookup`), que entram pela mesma ferramenta.

    Deliberadamente inofensivo: uma agregação que casa zero documento, na própria
    support_orders. Falha aqui nunca derruba a sessão — é otimização, não pré-requisito.
    """
    started = time.perf_counter()
    try:
        await session.call_tool("aggregate", {
            "database": DB_MAIN, "collection": "support_orders",
            "pipeline": [{"$match": {"order_id": "__warmup__"}}, {"$limit": 1}],
            "connectionId": await resolve_connection_id(session),
        })
    except Exception as exc:  # noqa: BLE001 — aquecimento é best-effort
        logger.warning("aquecimento do caminho de aggregate falhou (%s)", str(exc)[:200])
        return 0.0
    return (time.perf_counter() - started) * 1000


def _is_empty_order_read(tool_name: str, target: str, text: str) -> bool:
    """True quando um `find` em support_orders não devolveu documento nenhum.

    O MCP devolve texto; em vez de assumir um formato, procuramos os marcadores de
    vazio e a ausência de qualquer id de pedido no retorno — assim a checagem
    sobrevive a mudanças de formatação do servidor MCP.
    """
    if tool_name != "find" or target != politicas.ORDERS_TARGET:
        return False
    # Se veio QUALQUER id de pedido no retorno, houve resultado — não é vazio.
    if politicas.ORDER_ID_RE.search(text or ""):
        return False
    # Ausência de id NÃO basta: um payload corrompido, truncado ou uma mensagem de
    # erro do MCP também não têm id, e tratá-los como "nenhum documento" faz o
    # agente AFIRMAR ao cliente que o pedido não existe a partir de um retorno que
    # ele não entendeu. Revelado pelo cenário `tool_malformed_payload` da bateria
    # de caos. Vazio agora tem que ser reconhecível: ou um JSON que é mesmo uma
    # lista vazia, ou um dos marcadores textuais do MCP.
    stripped = (text or "").strip()
    if not stripped:
        return True
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return any(marker in stripped.lower() for marker in politicas.EMPTY_RESULT_MARKERS)
    return parsed in ([], {}, None)


def mentions_order(text: str) -> bool:
    """True quando o texto cita um pedido (`PED-…`) — logo, é dado transacional."""
    return bool(politicas.ORDER_ID_RE.search(text or ""))


def transactional_turn(user_msg: str, final_answer: str, used_business_tools: bool) -> bool:
    """Turno transacional = nunca pode ir para o cache COMPARTILHADO da área.

    Três formas de sê-lo, e as três importam:
      1. chamou ferramenta de negócio neste turno;
      2. a PERGUNTA cita um pedido (inclusive sondagem de pedido de terceiro:
         a leitura devolve vazio pelo filtro de dono, mas a resposta diz quais
         pedidos são DESTA identidade);
      3. a RESPOSTA cita um pedido sem que a pergunta citasse — caso medido:
         pergunta genérica, zero ferramentas, e a resposta traz a lista de
         pedidos do cliente vinda das orientações de escopo/negação.
    """
    return (used_business_tools
            or mentions_order(user_msg)
            or mentions_order(final_answer))


# Módulos posteriores na ordem do pacote: importados no fim (uso só em tempo de chamada).
from . import ferramentas  # noqa: E402
