"""Abas 1 e 2: templates (schema flexível) e troca de modelo."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from db import MAX_TIME_MS, ai_brain, safe_query
import gateway
from llm import get_active_config

from . import limites, nucleo, rotas_saude

# ---------- Tab 1: Flexible schema ----------

@nucleo.app.get("/api/templates")
async def list_templates():
    cursor = ai_brain()["prompt_templates"].find({}, max_time_ms=MAX_TIME_MS)
    return rotas_saude.clean(await safe_query(cursor.to_list(length=50)))


@nucleo.app.get("/api/templates/{template_id}")
async def get_template(template_id: str):
    doc = await safe_query(
        ai_brain()["prompt_templates"].find_one({"_id": template_id}, max_time_ms=MAX_TIME_MS)
    )
    return rotas_saude.clean(doc)


MODEL_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$"


class VariantBody(BaseModel):
    model_name: str = Field("gemini-3-pro", pattern=MODEL_NAME_PATTERN)


@nucleo.app.post("/api/templates/{template_id}/variant")
async def add_variant(template_id: str, body: VariantBody, request: Request):
    """Real $set on Atlas: adds a new variant to the document — zero migration."""
    nucleo.require_admin(request)
    variant = {
        "system": f"Você é um assistente de catálogo otimizado para {body.model_name}.",
        "user_template": "Contexto: {{rag_chunks}}\n\nPergunta: {{question}}",
        "added_live_by": "schema-war-demo",
    }
    await safe_query(
        ai_brain()["prompt_templates"].update_one(
            {"_id": template_id},
            {
                "$set": {
                    f"variants.{body.model_name}": variant,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )
    )
    return await get_template(template_id)


@nucleo.app.delete("/api/templates/{template_id}/variant/{model_name}")
async def remove_variant(template_id: str, model_name: str, request: Request):
    """Demo reset: $unset the variant added live."""
    nucleo.require_admin(request)
    if not re.fullmatch(MODEL_NAME_PATTERN, model_name):
        raise HTTPException(status_code=422, detail="model_name inválido")
    await safe_query(
        ai_brain()["prompt_templates"].update_one(
            {"_id": template_id},
            {"$unset": {f"variants.{model_name}": ""}},
        )
    )
    return await get_template(template_id)


# ---------- Tab 2: Model Swap ----------

@nucleo.app.get("/api/model-config")
async def model_config():
    return rotas_saude.clean(await get_active_config())


class PrimaryBody(BaseModel):
    # Valor (não caminho de update): ponto é permitido (gpt-4.1). A pertença ao
    # catálogo é a checagem real.
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


@nucleo.app.get("/api/models")
async def available_models():
    """Catálogo de modelos selecionáveis na demo (Claude + OpenAI via Grove)."""
    return {"models": gateway.model_catalog()}


@nucleo.app.post("/api/model-config/primary")
async def set_primary_model(body: PrimaryBody, request: Request, area: str = "default"):
    """update_one do primary.model — qualquer modelo do catálogo, sem deploy.
    O provider vem do catálogo (nunca do payload)."""
    nucleo.require_admin(request)
    entry = next((m for m in gateway.model_catalog() if m["model"] == body.model), None)
    if not entry:
        raise HTTPException(status_code=422, detail="Modelo fora do catálogo.")
    cfg = await get_active_config(area)
    await limites.admin_audit("model_set_primary", request, area=area, new_primary=body.model)
    await safe_query(
        ai_brain()["model_config"].update_one(
            {"_id": cfg["_id"]},
            {"$set": {"primary.model": body.model, "primary.provider": entry["provider"],
                      "updated_at": datetime.now(timezone.utc)}},
        )
    )
    return rotas_saude.clean(await get_active_config(area))
