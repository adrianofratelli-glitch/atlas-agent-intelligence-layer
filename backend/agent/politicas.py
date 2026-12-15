"""Ferramentas permitidas, alvos de escrita, status válidos, campos sem PII e mensagens de negação."""

from __future__ import annotations

import re

from db import DB_CATALOG, DB_MAIN

# Curated tool allowlist — read tools + a single scoped write (update-many).
# Keeps the loop tight and the demo predictable; no delete/drop reachable.
READ_TOOLS = {"find", "aggregate"}
WRITE_TOOLS = {"update-many"}
ALLOWED_TOOLS = READ_TOOLS | WRITE_TOOLS
# Escrita com ESCOPO por collection: o agente só pode escrever no domínio de
# negócio. Memória, sessões e políticas são geridas pela plataforma — sem isso,
# um agente "criativo" edita a própria memória e fura a trilha de auditoria
# (supersessão). Enforcement no app, não só no prompt.
WRITE_SCOPE = {f"{DB_MAIN}.support_orders"}
# Alvos da política derivados do nome REAL do banco (db.DB_MAIN). Com
# MONGODB_DB=POC_test (scripts isolados) o app e o MCP continuam apontando para
# o mesmo lugar; com literais, um escreveria na demo e o outro no teste.
ORDERS_TARGET = f"{DB_MAIN}.support_orders"
SESSIONS_TARGET = f"{DB_MAIN}.agent_sessions"
CATALOG_TARGET = f"{DB_CATALOG}.produtos_vector"
# Além do escopo por collection, o FILTRO da escrita precisa mirar um pedido
# específico: um agente alucinando (ou injetado) que tente update-many com
# filtro vazio/amplo atualizaria a collection inteira. Defense in depth.
WRITE_FILTER_REQUIRED_FIELD = "order_id"
ALLOWED_ORDER_STATUSES = {"reembolso_solicitado", "troca_solicitada", "chamado_aberto"}
TAINTED_WRITE_DENIAL = (
    "Escrita negada: este turno já usou conteúdo da web (fonte externa, não confiável). "
    "Nenhuma alteração de pedido acontece no mesmo turno de uma busca web — peça ao cliente "
    "que confirme a solicitação numa nova mensagem.")
WEB_DISABLED_DENIAL = "Leitura negada: a busca web está desligada para esta área."
ORDER_FIELDS_FOR_AGENT = {"_id": 0, "order_id": 1, "product_name": 1, "sku": 1,
                          "status": 1, "unit_price": 1, "timeline": 1}
SENSITIVE_FIELD_NAMES = {"name", "customer_name", "email", "address", "endereco",
                         "cpf", "card", "cartao", "phone", "telefone"}
ORDER_ID_RE = re.compile(r"PED-[0-9]{4,12}")
# Como o MongoDB MCP Server ANUNCIA um resultado vazio. Marcador textual, porque o
# servidor devolve texto e não um envelope estruturado.
EMPTY_RESULT_MARKERS = ("found 0 documents", "no documents", "nenhum documento",
                        "0 document", "empty result")
