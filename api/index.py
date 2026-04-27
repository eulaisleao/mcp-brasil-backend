"""
MCP Brasil API — Vercel serverless entry point.

Expõe o mcp-brasil de duas formas:
  1. /mcp   → endpoint MCP Streamable HTTP (para Claude, Cursor, etc.)
  2. /api/* → REST API para integração com qualquer cliente
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mcp-brasil-api")

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MCP Brasil API",
    description=(
        "REST API e MCP HTTP endpoint para 70 fontes de dados públicas brasileiras. "
        "Powered by mcp-brasil: economia, legislação, transparência, judiciário, "
        "eleições, meio ambiente, saúde, educação e mais."
    ),
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Monta o mcp-brasil como sub-app MCP HTTP no caminho /mcp
# ---------------------------------------------------------------------------
def _mount_mcp() -> None:
    try:
        from mcp_brasil.server import mcp as mcp_server  # type: ignore[import]

        # FastMCP ≥ 3.x expõe http_app() para obter o ASGI Streamable HTTP app
        mcp_asgi = mcp_server.http_app(path="/")
        app.mount("/mcp", mcp_asgi)
        logger.info("mcp-brasil montado em /mcp (MCP Streamable HTTP)")
    except Exception as exc:
        logger.warning("Não foi possível montar endpoint /mcp: %s", exc)


_mount_mcp()

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_registry():
    """Retorna FeatureRegistry com todas as features descobertas."""
    from mcp_brasil._shared.feature import FeatureRegistry  # type: ignore[import]

    registry = FeatureRegistry()
    registry.discover("mcp_brasil.data")
    try:
        registry.discover("mcp_brasil.agentes")
    except Exception:
        pass  # agentes é opcional
    return registry


# ---------------------------------------------------------------------------
# Endpoints REST
# ---------------------------------------------------------------------------

@app.get("/", tags=["info"])
async def root() -> dict[str, Any]:
    return {
        "name": "mcp-brasil-api",
        "version": "0.1.0",
        "description": "MCP Server para 70 APIs públicas brasileiras",
        "links": {
            "docs": "/docs",
            "mcp_endpoint": "/mcp",
            "health": "/health",
            "tools": "/api/tools",
            "areas": "/api/areas",
            "source": "https://github.com/Mcp-Brasil/mcp-brasil",
        },
    }


@app.get("/health", tags=["info"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/tools", tags=["tools"])
async def list_tools(tag: str | None = None) -> dict[str, Any]:
    """
    Lista todas as features/APIs disponíveis.

    - `tag` (opcional): filtra por tag (ex: `economia`, `legislativo`, `saude`)
    """
    try:
        registry = _get_registry()

        features = []
        for feat_name, registered in registry.features.items():
            meta = registered.meta
            if tag and tag not in meta.tags:
                continue
            features.append(
                {
                    "id": feat_name,
                    "name": meta.name,
                    "description": meta.description,
                    "api_base": meta.api_base,
                    "requires_auth": meta.requires_auth,
                    "auth_env_var": meta.auth_env_var,
                    "tags": meta.tags,
                    "version": meta.version,
                }
            )

        skipped = [
            {"id": k, "reason": v}
            for k, v in registry.skipped.items()
            if "missing env var" not in v  # omite os de auth ausente na listagem
        ]

        return {
            "total": len(features),
            "features": features,
            "skipped": skipped,
        }
    except Exception as exc:
        logger.error("Erro ao listar features: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/areas", tags=["tools"])
async def list_areas() -> dict[str, Any]:
    """Lista as tags temáticas com contagem de features por tag."""
    try:
        registry = _get_registry()

        tag_counts: dict[str, int] = {}
        for registered in registry.features.values():
            for t in registered.meta.tags:
                tag_counts[t] = tag_counts.get(t, 0) + 1

        return {
            "total_features": len(registry.features),
            "tags": dict(sorted(tag_counts.items(), key=lambda x: -x[1])),
        }
    except Exception as exc:
        logger.error("Erro ao listar áreas: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/call/{tool_name}", tags=["tools"])
async def call_tool(
    tool_name: str,
    params: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """
    Chama uma ferramenta do mcp-brasil pelo nome completo (namespace + tool).

    O nome segue o padrão `<feature>_<tool>`, por exemplo:
    - `bacen_selic` → taxa Selic
    - `ibge_localidades` → localidades IBGE
    - `camara_proposicoes` → proposições da Câmara

    Envie os parâmetros no body como JSON.
    """
    try:
        from mcp_brasil.server import mcp as mcp_server  # type: ignore[import]

        result = await mcp_server.call_tool(tool_name, params)
        return {"tool": tool_name, "result": result}
    except HTTPException:
        raise
    except Exception as exc:
        detail = str(exc)
        status = 404 if "not found" in detail.lower() else 500
        raise HTTPException(status_code=status, detail=detail) from exc


# ---------------------------------------------------------------------------
# Vercel handler (ASGI → Lambda adapter)
# ---------------------------------------------------------------------------
handler = Mangum(app, lifespan="off")
