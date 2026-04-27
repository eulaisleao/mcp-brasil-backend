"""
MCP Brasil API — entry point para Vercel serverless.

Expõe o mcp-brasil de duas formas:
  1. /mcp   → endpoint MCP Streamable HTTP (para Claude, Cursor, etc.)
  2. /api/* → REST API para integração com qualquer cliente
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mangum import Mangum

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mcp-brasil-api")

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MCP Brasil API",
    description=(
        "REST API e MCP Streamable HTTP para 70 fontes de dados públicas brasileiras. "
        "533 ferramentas cobrindo economia, legislação, transparência, judiciário, "
        "eleições, meio ambiente, saúde, educação e mais."
    ),
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Monta o mcp-brasil como sub-app Starlette no caminho /mcp
# ---------------------------------------------------------------------------
_mcp_mounted = False

def _mount_mcp() -> None:
    global _mcp_mounted
    if _mcp_mounted:
        return
    try:
        from mcp_brasil.server import mcp as mcp_server  # type: ignore[import]

        # FastMCP ≥ 3.x expõe um método para obter o ASGI app HTTP
        mcp_asgi_app = mcp_server.http_app(path="/")
        app.mount("/mcp", mcp_asgi_app)
        _mcp_mounted = True
        logger.info("mcp-brasil montado em /mcp")
    except Exception as exc:
        logger.warning("Não foi possível montar mcp-brasil: %s", exc)


_mount_mcp()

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
async def list_tools(area: str | None = None) -> dict[str, Any]:
    """Lista todas as ferramentas disponíveis, opcionalmente filtradas por área."""
    try:
        from mcp_brasil.server import mcp as mcp_server  # type: ignore[import]
        from mcp_brasil._shared.feature import FeatureRegistry  # type: ignore[import]

        registry = FeatureRegistry()
        registry.discover()

        features = []
        for feat in registry.features:
            if area and feat.area != area:
                continue
            features.append(
                {
                    "name": feat.name,
                    "description": feat.description,
                    "area": getattr(feat, "area", None),
                    "requires_key": getattr(feat, "requires_key", False),
                }
            )

        return {"total": len(features), "features": features}
    except Exception as exc:
        logger.error("Erro ao listar ferramentas: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/areas", tags=["tools"])
async def list_areas() -> dict[str, Any]:
    """Lista as áreas temáticas disponíveis."""
    try:
        from mcp_brasil._shared.feature import FeatureRegistry  # type: ignore[import]

        registry = FeatureRegistry()
        registry.discover()

        areas: dict[str, int] = {}
        for feat in registry.features:
            a = getattr(feat, "area", "outros") or "outros"
            areas[a] = areas.get(a, 0) + 1

        return {"areas": areas}
    except Exception as exc:
        logger.error("Erro ao listar áreas: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/call/{tool_name}", tags=["tools"])
async def call_tool(
    tool_name: str,
    params: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    """
    Chama uma ferramenta do mcp-brasil pelo nome.

    Exemplos de tool_name: `bacen_selic`, `ibge_localidades`, `camara_proposicoes`
    """
    try:
        from mcp_brasil.server import mcp as mcp_server  # type: ignore[import]

        tool = mcp_server._tool_manager.get_tool(tool_name)  # type: ignore[attr-defined]
        if tool is None:
            raise HTTPException(status_code=404, detail=f"Ferramenta '{tool_name}' não encontrada.")

        result = await tool.run(params)
        return {"tool": tool_name, "result": result}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Erro ao chamar ferramenta %s: %s", tool_name, exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Vercel handler (ASGI → Lambda adapter)
# ---------------------------------------------------------------------------
handler = Mangum(app, lifespan="off")
