"""
Endpoint de ingesta de webhooks de Shopify.

POST /webhooks/shopify/{event_type}

Valores soportados para event_type (use "/" reemplazado por "-" en la URL):
  customers-create, customers-update,
  products-create, products-update, products-delete,
  orders-create, orders-updated, orders-cancelled, orders-fulfilled,
  refunds-create, checkouts-update
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from arq import create_pool
from arq.connections import RedisSettings
from bson import ObjectId
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, status

from app.core.config import settings
from app.core.database import get_database
from app.core.security import verify_shopify_webhook
from app.models.shopify_payload import SUPPORTED_EVENTS
from app.models.sync_job import CRMDestination, JobStatus, SyncJob, job_to_doc

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)


def _normalise_event(raw: str) -> str:
    """Convierte el slug del evento seguro para URL al formato de Shopify: "orders-create" → "orders/create"."""
    return raw.replace("-", "/")


async def _enqueue_job(job_id: str) -> None:
    """Inserta el ID del trabajo en la cola de Redis de ARQ."""
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    pool = await create_pool(redis_settings)
    await pool.enqueue_job("process_sync_job", job_id)
    await pool.close()
    logger.info("Trabajo encolado %s", job_id)


@router.post(
    "/shopify/{event_slug}",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Recibir un webhook de Shopify",
    response_description="Trabajo aceptado y encolado para su procesamiento",
)
async def receive_shopify_webhook(
    event_slug: str,
    request: Request,
    background_tasks: BackgroundTasks,
    x_shopify_shop_domain: str | None = Header(default=None),
    destination: str = "hubspot",
) -> dict:
    """
    Ingiere un webhook de Shopify, verifica su firma HMAC, persiste un documento
    ``SyncJob`` en MongoDB y lo encola para procesamiento asíncrono.

    **Parámetro de consulta**: ``destination`` — ``hubspot`` (defecto) o ``salesforce``.
    """
    event_type = _normalise_event(event_slug)

    # ── Validar tipo de evento ─────────────────────────────────────────
    if event_type not in SUPPORTED_EVENTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Tipo de evento no soportado: '{event_type}'. "
                   f"Soportados: {sorted(SUPPORTED_EVENTS)}",
        )

    # ── Validar destino ────────────────────────────────────────────────
    try:
        crm_destination = CRMDestination(destination)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Destino inválido '{destination}'. Use 'hubspot' o 'salesforce'.",
        )

    # ── Verificar firma HMAC de Shopify ───────────────────────────────
    body_bytes = await verify_shopify_webhook(request)

    try:
        payload_raw = json.loads(body_bytes)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cuerpo JSON inválido: {exc}",
        )

    # ── Persistir SyncJob ──────────────────────────────────────────────
    db = get_database()
    collection = db["sync_jobs"]

    job = SyncJob(
        event_type=event_type,
        destination=crm_destination,
        status=JobStatus.PENDING,
        payload_raw=payload_raw,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    doc = job_to_doc(job)
    result = await collection.insert_one(doc)
    job_id = str(result.inserted_id)

    logger.info(
        "Webhook recibido: evento=%s tienda=%s dest=%s job_id=%s",
        event_type, x_shopify_shop_domain, destination, job_id,
    )

    # ── Encolar para procesamiento en segundo plano ───────────────────
    background_tasks.add_task(_enqueue_job, job_id)

    return {
        "job_id": job_id,
        "event_type": event_type,
        "destination": crm_destination,
        "status": JobStatus.PENDING,
        "message": "Webhook aceptado y encolado para su procesamiento",
    }
