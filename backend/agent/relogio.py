"""Relógio local, data de hoje no prompt e a ferramenta pura date_diff."""

from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

# Relógio do turno. O modelo não sabe que dia é hoje: sem isto, "que dia é hoje?" vira
# "não tenho acesso à data" e um resultado de busca de 2022 não parece velho. Vai no bloco
# DINÂMICO do system (muda a cada turno), nunca no estático (quebraria o prompt cache).
LOCAL_TZ = ZoneInfo(os.getenv("AGENT_TIMEZONE", "America/Sao_Paulo"))
_WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
             "sexta-feira", "sábado", "domingo")
_MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
           "agosto", "setembro", "outubro", "novembro", "dezembro")


def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)


def today_label(now: datetime | None = None) -> str:
    now = now or local_now()
    return f"{_WEEKDAYS[now.weekday()]}, {now.day} de {_MONTHS[now.month - 1]} de {now.year}"


def clock_block(now: datetime | None = None) -> str:
    now = now or local_now()
    # Âncora calculada no servidor: medido, o modelo contava "72 dias" de 13/10 a 25/12
    # (são 73). Com a distância até 31/12 pronta, ele só ajusta a partir dela.
    to_year_end = (datetime(now.year, 12, 31, tzinfo=now.tzinfo).date() - now.date()).days
    return (f"Data e hora atuais: {today_label(now)}, {now:%H:%M} "
            f"(fuso {LOCAL_TZ.key}). Use isto para interpretar \"hoje\", \"amanhã\", "
            "\"este ano\" e para julgar se uma informação está desatualizada. Se a "
            "resposta for calculada a partir de hoje (dias que faltam, idade, prazo), "
            f"cite a data de referência ({now:%d/%m/%Y}) na resposta. Para contar dias, "
            f"parta da âncora exata: de hoje até 31/12/{now.year} faltam {to_year_end} "
            "dias.\n\n")


def uses_current_date(answer: str, now: datetime | None = None) -> bool:
    """A resposta cita a data de HOJE → depende de quando foi perguntada → fora do cache.

    Regra pela ORIGEM da resposta (ela usou o relógio do turno), não por lista de
    palavras da pergunta: "que dia é hoje?", "quantos dias faltam para o Natal?" e
    qualquer outra que o modelo responda a partir da data injetada caem aqui, porque
    a resposta traz a data. Falso positivo só custa um cache miss (lado seguro).
    """
    now = now or local_now()
    text = " ".join((answer or "").lower().split())
    forms = (
        f"{now:%d/%m/%Y}", f"{now.day}/{now.month}/{now.year}", f"{now:%d/%m}",
        f"{now:%Y-%m-%d}", f"{now.day} de {_MONTHS[now.month - 1]}",
        f"{now.day:02d} de {_MONTHS[now.month - 1]}",
    )
    return any(f in text for f in forms)


# Contagem de dias é CÓDIGO, não o modelo: medido, "quantos dias faltam para o Natal?" em
# 13/10 voltou "72" três vezes seguidas (são 73), mesmo com âncora no prompt. Função pura,
# sem rede e sem efeito colateral — por isso não passa pelo registro nem contamina o turno.
DATE_DIFF_TOOL = "date_diff"
DATE_DIFF_DEFINITION = {
    "name": DATE_DIFF_TOOL,
    "description": ("Conta os dias de HOJE até uma data (ou desde ela, se já passou). Use "
                    "sempre que a resposta envolver quantos dias faltam/passaram — não conte "
                    "de cabeça."),
    "input_schema": {
        "type": "object",
        "properties": {"target_date": {"type": "string",
                                       "description": "data alvo no formato AAAA-MM-DD"}},
        "required": ["target_date"],
    },
}


def date_diff(target_date: str, now: datetime | None = None) -> str:
    now = now or local_now()
    try:
        target = datetime.strptime(str(target_date).strip(), "%Y-%m-%d").date()
    except ValueError:
        return "Data inválida: use o formato AAAA-MM-DD."
    days = (target - now.date()).days
    span = f"de {now:%d/%m/%Y} até {target:%d/%m/%Y}"
    if days > 0:
        return f"Faltam {days} dia(s) ({span})."
    if days < 0:
        return f"Já passaram {-days} dia(s) ({span})."
    return f"É hoje ({target:%d/%m/%Y})."
