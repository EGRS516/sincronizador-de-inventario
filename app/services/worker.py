"""
Worker en segundo plano ARQ — procesa SyncJobs de la cola de Redis.

Estrategia de reintentos: retroceso exponencial
  intento 1 → inmediato
  intento 2 → 2 s
  intento 3 → 4 s
  intento 4 → 8 s
  intento 5 → 16 s  (luego marcar como FAILED)
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
from arq import ArqRedis

from app.adapters.hubspot import HubSpotAdapter
from app.adapters.salesforce import SalesforceAdapter
from app.core.config import settings
from app.core.database import connect_to_mongo, get_database
from app.models.sync_job import CRMDestination, JobStatus, doc_to_job
from app.services.rate_limiter import RateLimiter
from app.services.transformer import TransformEngine

logger = logging.getLogger(__name__)

_transformer = TransformEngine()

# ─── Despachador de método Evento → CRM ───────────────────────────────────────

_CONTACT_EVENTS = {"customers/create", "customers/update", "checkouts/update"}
_PRODUCT_EVENTS = {"products/create", "products/update", "products/delete"}
_DEAL_EVENTS = {
    "orders/create", "orders/updated", "orders/cancelled",
    "orders/fulfilled",
}
_REFUND_EVENTS = {"refunds/create"}


def _get_adapter(destination: str, rate_limiter: RateLimiter):
    if destination == CRMDestination.HUBSPOT:
        return HubSpotAdapter(rate_limiter)
    if destination == CRMDestination.SALESFORCE:
        return SalesforceAdapter(rate_limiter)
    raise ValueError(f"Destino desconocido: {destination}")


# ─── Función principal del trabajo ────────────────────────────────────────────

async def process_sync_job(ctx: dict[str, Any], job_id: str) -> None:
    """
    Función de trabajo ARQ. Carga el SyncJob desde MongoDB, transforma la carga útil,
    llama al adaptador de CRM apropiado y actualiza el estado del trabajo.
    """
    db = get_database()
    collection = db["sync_jobs"]
    rate_limiter: RateLimiter = ctx["rate_limiter"]

    # Cargar documento del trabajo
    from bson import ObjectId
    doc = await collection.find_one({"_id": ObjectId(job_id)})
    if doc is None:
        logger.error("Trabajo %s no encontrado en MongoDB", job_id)
        return

    job = doc_to_job(doc)
    attempt = job.attempts + 1
    logger.info(
        "Procesando trabajo %s | evento=%s | destino=%s | intento=%d",
        job_id, job.event_type, job.destination, attempt,
    )

    # Marcar como PROCESSING
    await collection.update_one(
        {"_id": ObjectId(job_id)},
        {"$set": {"status": JobStatus.PROCESSING, "attempts": attempt,
                  "updated_at": datetime.now(UTC)}},
    )

    try:
        # ── Transformación ─────────────────────────────────────────────
        result = _transformer.transform(
            event_type=job.event_type,
            destination=job.destination,
            raw_payload=job.payload_raw,
        )

        # ── Despachar al adaptador CRM ─────────────────────────────────
        adapter = _get_adapter(job.destination, rate_limiter)
        crm_id: str | None = None

        if job.event_type in _CONTACT_EVENTS:
            crm_id = await adapter.upsert_contact(result)
        elif job.event_type in _PRODUCT_EVENTS:
            crm_id = await adapter.upsert_product(result)
        elif job.event_type in _DEAL_EVENTS:
            crm_id = await adapter.upsert_deal(result)
        elif job.event_type in _REFUND_EVENTS:
            crm_id = await adapter.handle_refund(result)
        else:
            raise ValueError(f"No hay manejador de despacho para el evento: {job.event_type}")

        # ── Marcar como DONE ───────────────────────────────────────────
        await collection.update_one(
            {"_id": ObjectId(job_id)},
            {"$set": {
                "status": JobStatus.DONE,
                "payload_transformed": result.data,
                "crm_object_id": crm_id,
                "last_error": None,
                "updated_at": datetime.now(UTC),
            }},
        )
        logger.info("Trabajo %s completado — CRM id=%s", job_id, crm_id)

    except Exception as exc:  # noqa: BLE001
        logger.warning("Trabajo %s falló en el intento %d: %s", job_id, attempt, exc)

        if attempt >= settings.max_job_retries:
            await collection.update_one(
                {"_id": ObjectId(job_id)},
                {"$set": {
                    "status": JobStatus.FAILED,
                    "last_error": str(exc),
                    "updated_at": datetime.now(UTC),
                }},
            )
            logger.error("Trabajo %s falló permanentemente tras %d intentos", job_id, attempt)
        else:
            # Retroceso exponencial: 2^intento segundos
            defer_seconds = 2 ** attempt
            await collection.update_one(
                {"_id": ObjectId(job_id)},
                {"$set": {
                    "status": JobStatus.RETRYING,
                    "last_error": str(exc),
                    "updated_at": datetime.now(UTC),
                }},
            )
            # Re-encolar con ejecución diferida
            redis: ArqRedis = ctx["redis"]
            await redis.enqueue_job(
                "process_sync_job",
                job_id,
                _defer_by=defer_seconds,
            )
            logger.info(
                "Trabajo %s re-encolado — próximo intento en %ds", job_id, defer_seconds
            )


# ─── Inicio / cierre del Worker ────────────────────────────────────────────────

async def startup(ctx: dict[str, Any]) -> None:
    """Inicializa recursos compartidos para el proceso worker."""
    logger.info("Iniciando worker ARQ ...")
    await connect_to_mongo()
    redis_conn = aioredis.from_url(settings.redis_url, decode_responses=True)
    ctx["rate_limiter"] = RateLimiter(redis_conn)
    logger.info("Worker ARQ listo")


async def shutdown(ctx: dict[str, Any]) -> None:
    """Limpia recursos al cerrar el worker."""
    logger.info("Cerrando worker ARQ ...")


# ─── WorkerSettings (entry point for `python -m arq`) ────────────────────────

class WorkerSettings:
    functions = [process_sync_job]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = None   # set dynamically from env at import time

    @classmethod
    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)

    # ARQ reads redis_settings at class level; we patch it here.
    from arq.connections import RedisSettings as _RS

    @staticmethod
    def get_redis_settings() -> "_RS":  # type: ignore[name-defined]
        from arq.connections import RedisSettings
        return RedisSettings.from_dsn(settings.redis_url)


# Patch at module level so ARQ CLI picks it up
from arq.connections import RedisSettings as _RedisSettings  # noqa: E402
WorkerSettings.redis_settings = _RedisSettings.from_dsn(settings.redis_url)  # type: ignore[attr-defined]
