"""Fábrica de aplicaciones FastAPI — utiliza el gestor de contexto lifespan (sin on_event obsoletos)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from pathlib import Path

from app.api.routes import health, sync, webhooks
from app.core.config import settings
from app.core.database import close_mongo_connection, connect_to_mongo
from app.core.redis import close_redis, init_redis

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gestiona el inicio y cierre de recursos compartidos."""
    logger.info("Iniciando %s v%s", settings.app_name, settings.app_version)
    await connect_to_mongo()
    await init_redis()
    yield
    logger.info("Cerrando aplicación ...")
    await close_mongo_connection()
    await close_redis()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Middleware listo para producción que sincroniza el inventario y los "
            "datos de clientes de Shopify con los CRMs HubSpot y Salesforce en tiempo real "
            "mediante webhooks. Implementa límites de tasa token-bucket, transformación "
            "de campos basada en YAML y reintentos con retroceso exponencial vía ARQ."
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(webhooks.router)
    app.include_router(sync.router)

    # ── Panel de Control (Dashboard) ──────────────────────────────────
    static_path = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_path)), name="static")

    @app.get("/", response_class=HTMLResponse, tags=["ui"])
    async def dashboard():
        """Sirve el panel de monitoreo en tiempo real."""
        return FileResponse(static_path / "index.html")

    return app


app = create_app()
