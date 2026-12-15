"""Reescrita e negação de chamadas de ferramenta (leitura e escrita) no servidor."""

from __future__ import annotations

import math

from graph import build_order_chain_pipeline

from . import politicas

def _specific_order_id(tool_input: dict) -> str | None:
    """Return a safe scalar order id; reject operators and broad predicates."""
    filt = tool_input.get("filter")
    value = filt.get(politicas.WRITE_FILTER_REQUIRED_FIELD) if isinstance(filt, dict) else None
    if isinstance(value, str) and politicas.ORDER_ID_RE.fullmatch(value):
        return value
    return None


def _write_denial(tool_name: str, target: str, tool_input: dict,
                  user_key: str) -> str | None:
    """Política de escrita do app. Retorna a mensagem de negação, ou None se ok."""
    if target not in politicas.WRITE_SCOPE:
        return (f"Escrita negada pela política do app: {tool_name} só é permitido "
                f"em {', '.join(sorted(politicas.WRITE_SCOPE))} (tentativa: {target}). "
                "A memória do cliente é gerenciada pela plataforma.")
    order_id = _specific_order_id(tool_input)
    if order_id is None:
        return ("Escrita negada pela política do app: o filtro do update precisa "
                f'referenciar um pedido específico (campo "{politicas.WRITE_FILTER_REQUIRED_FIELD}"). '
                "Updates em massa não são permitidos ao agente.")
    update = tool_input.get("update")
    status = ((update or {}).get("$set") or {}).get("status") if isinstance(update, dict) else None
    if status not in politicas.ALLOWED_ORDER_STATUSES:
        return ("Escrita negada pela política do app: o agente só pode alterar o status "
                "para um estado de atendimento aprovado.")
    # Rebuild instead of merely validating: extra operators/fields/options
    # (ex.: upsert) never reach MCP. owner_user_key no filtro: o agente só
    # altera pedido do PRÓPRIO usuário do turno — isolamento também na escrita.
    database, collection = tool_input.get("database"), tool_input.get("collection")
    tool_input.clear()
    tool_input.update({
        "database": database, "collection": collection,
        "filter": {politicas.WRITE_FILTER_REQUIRED_FIELD: order_id, "owner_user_key": user_key},
        "update": {"$set": {"status": status}},
    })
    return None


def _graph_order_id(tool_input: dict) -> str | None:
    """Order_id escalar de dentro do pipeline que o modelo mandou.

    Aceita as duas formas que o modelo alterna — o id no $match do pipeline, ou solto num
    campo `order_id` — e ignora o resto por completo. Operadores ($in, $ne, $regex) não são
    escalares e caem fora: um filtro amplo nunca vira ponto de partida de travessia.
    """
    candidate = tool_input.get("order_id")
    if not isinstance(candidate, str):
        pipeline = tool_input.get("pipeline")
        stages = pipeline if isinstance(pipeline, list) else []
        match = next((stage.get("$match") for stage in stages
                      if isinstance(stage, dict) and isinstance(stage.get("$match"), dict)), {})
        candidate = match.get("order_id")
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip().upper()
    return candidate if politicas.ORDER_ID_RE.fullmatch(candidate) else None


def _valid_budget(budget) -> float | None:
    """Orçamento só vale se for número finito e positivo (nunca string/NaN)."""
    if isinstance(budget, bool) or not isinstance(budget, (int, float)):
        return None
    budget = float(budget)
    return budget if math.isfinite(budget) and budget > 0 else None


def _read_denial(tool_name: str, target: str, tool_input: dict,
                 conversation_id: str, user_key: str,
                 budget_brl: float | None = None) -> str | None:
    """Enforce least privilege for reads before the MCP server is called.

    `budget_brl`: limite de preço do cliente vindo da memória de longo prazo. Na
    busca de catálogo ele vira um `$match` montado pelo servidor — o modelo não
    consegue ignorá-lo nem substituí-lo, ao contrário de uma instrução no prompt.
    """
    if tool_name == "find":
        if target == politicas.ORDERS_TARGET:
            order_id = _specific_order_id(tool_input)
            if order_id is None:
                return "Leitura negada: pedidos exigem filtro por order_id específico."
            # The agent never needs the customer's identity to service an order.
            # owner_user_key no filtro: pedido de OUTRO usuário simplesmente não
            # existe para este agente — a query volta vazia, sem vazar existência.
            # Rebuild: nenhuma opção extra (sort/limit/collation) sobrevive.
            database, collection = tool_input.get("database"), tool_input.get("collection")
            tool_input.clear()
            tool_input.update({
                "database": database, "collection": collection,
                "filter": {"order_id": order_id, "owner_user_key": user_key},
                "projection": politicas.ORDER_FIELDS_FOR_AGENT,
            })
            return None
        if target == politicas.SESSIONS_TARGET:
            requested = tool_input.get("filter")
            if not isinstance(requested, dict) or requested.get("session_id") != conversation_id:
                return "Leitura negada: o agente só pode consultar a conversa atual."
            # Bind the conversation to its owner even if the model omits the filter.
            tool_input["filter"] = {"session_id": conversation_id, "user_key": user_key}
            tool_input["projection"] = {"_id": 0, "turns": 1}
            return None
        return f"Leitura negada: {tool_name} não é permitido em {target}."

    if tool_name == "aggregate":
        if target == politicas.ORDERS_TARGET:
            # Cadeia de trocas do pedido. Único ponto onde $graphLookup é alcançável, e ele
            # NÃO vem do modelo: extraímos só o order_id escalar do que veio e remontamos o
            # pipeline canônico, com o dono amarrado no $match e em cada salto. Um pipeline
            # inventado (outra collection, outro connectFromField, sem filtro de dono) morre
            # aqui — a política é reescrita, não validação.
            order_id = _graph_order_id(tool_input)
            if order_id is None:
                return ("Leitura negada: a cadeia de trocas exige um pedido específico "
                        "(order_id no formato PED-0000).")
            database, collection = tool_input.get("database"), tool_input.get("collection")
            tool_input.clear()
            tool_input.update({"database": database, "collection": collection,
                               "pipeline": build_order_chain_pipeline(order_id, user_key)})
            return None
        if target != politicas.CATALOG_TARGET:
            return "Leitura negada: aggregate é permitido somente no catálogo vetorial."
        pipeline = tool_input.get("pipeline")
        if not isinstance(pipeline, list) or not pipeline or "$vectorSearch" not in pipeline[0]:
            return "Leitura negada: o catálogo só pode ser consultado com $vectorSearch."
        vector = pipeline[0]["$vectorSearch"]
        if vector.get("index") != "produtos_vector":
            return "Leitura negada: índice vetorial do catálogo inválido."
        # O modelo alterna entre "query": "texto" e "query": {"text": "texto"} — as duas
        # formas aparecem na documentação do $vectorSearch com autoEmbed. Rejeitar a
        # segunda fazia a busca de catálogo falhar no meio da demo, com o modelo
        # concluindo que "não consigo acessar o catálogo". Normaliza aqui; a remontagem
        # do pipeline abaixo continua sendo do servidor.
        query = vector.get("query")
        if isinstance(query, dict):
            query = query.get("text") or query.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            return "Leitura negada: consulta vetorial do catálogo inválida."
        try:
            limit = min(max(int(vector.get("limit", 3)), 1), 3)
            candidates = min(max(int(vector.get("numCandidates", 100)), limit), 100)
        except (TypeError, ValueError):
            return "Leitura negada: limites do catálogo devem ser numéricos."
        # Rebuild the whole input, not just the pipeline: opções extras inventadas pelo
        # modelo (ex.: "connectionId": "default"/"mongodb-atlas") fazem o MCP recusar a
        # chamada inteira — "Connection does not exist or has expired" — e o agente
        # conclui na frente do cliente que "não consigo acessar o catálogo". A conexão é
        # do servidor, nunca do modelo.
        database, collection = tool_input.get("database"), tool_input.get("collection")
        tool_input.clear()
        tool_input.update({"database": database, "collection": collection})
        budget = _valid_budget(budget_brl)
        if budget is None:
            tool_input["pipeline"] = [
                {"$vectorSearch": {
                    "index": "produtos_vector", "path": "descricao",
                    "query": query.strip(), "numCandidates": candidates, "limit": limit,
                }},
                {"$project": {"nome": 1, "preco": 1, "_id": 0}},
            ]
            return None
        # Com orçamento: `preco` é campo `filter` do índice produtos_vector, então o
        # teto entra como PRÉ-FILTRO nativo — o $vectorSearch só percorre vetores
        # dentro do orçamento e devolve sempre `limit` itens, sem janela larga nem
        # $match depois do ranking. Filtro vindo do modelo nunca é copiado.
        tool_input["pipeline"] = [
            {"$vectorSearch": {
                "index": "produtos_vector", "path": "descricao",
                "query": query.strip(), "numCandidates": candidates, "limit": limit,
                "filter": {"preco": {"$lte": budget}},
            }},
            {"$project": {"nome": 1, "preco": 1, "_id": 0}},
        ]
        return None

    return f"Leitura negada: ferramenta {tool_name} fora da política."
