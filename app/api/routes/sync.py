"""
Endpoints para la gestión de trabajos de sincronización.

GET  /sync/jobs              — lista trabajos con paginación y filtro de estado
GET  /sync/jobs/{job_id}     — recupera un solo trabajo
GET  /sync/rate-limits       — inspecciona el estado actual del token-bucket por servicio
"""

from __future__ import annotations

import logging
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, status

from app.core.database import get_database
from app.core.redis import get_redis
from app.models.sync_job import JobStatus, doc_to_job
from app.services.rate_limiter import BUCKET_CONFIGS, RateLimiter

router = APIRouter(prefix="/sync", tags=["sync"])
logger = logging.getLogger(__name__)


@router.get("/jobs", summary="Listar trabajos de sincronización")
async def list_jobs(
    page: int = Query(default=1, ge=1, description="Número de página (basado en 1)"),
    page_size: int = Query(default=20, ge=1, le=100, description="Elementos por página"),
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    destination: Literal["hubspot", "salesforce"] | None = Query(default=None),
    event_type: str | None = Query(default=None),
) -> dict:
    """
    Retorna una lista paginada de documentos SyncJob, opcionalmente filtrada
    por ``status``, ``destination`` y/o ``event_type``.
    """
    db = get_database()
    collection = db["sync_jobs"]

    query: dict = {}
    if status_filter:
        query["status"] = status_filter
    if destination:
        query["destination"] = destination
    if event_type:
        query["event_type"] = event_type

    total = await collection.count_documents(query)
    skip = (page - 1) * page_size

    cursor = (
        collection.find(query)
        .sort("created_at", -1)
        .skip(skip)
        .limit(page_size)
    )
    docs = await cursor.to_list(length=page_size)
    jobs = [doc_to_job(doc).model_dump(by_alias=False, exclude_none=False) for doc in docs]

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "items": jobs,
    }


@router.get("/jobs/{job_id}", summary="Obtener un solo trabajo de sincronización")
async def get_job(job_id: str) -> dict:
    """Recupera los detalles completos de un documento SyncJob por su ObjectId de MongoDB."""
    if not ObjectId.is_valid(job_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Formato de job_id inválido",
        )

    db = get_database()
    doc = await db["sync_jobs"].find_one({"_id": ObjectId(job_id)})

    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Trabajo '{job_id}' no encontrado",
        )

    return doc_to_job(doc).model_dump(by_alias=False, exclude_none=False)


@router.get("/rate-limits", summary="Inspeccionar estados de las cubetas de límites de tasa")
async def get_rate_limits() -> dict:
    """
    Retorna el conteo actual de tokens y la configuración para cada cubeta
    de límite de tasa (Shopify, HubSpot, Salesforce). Útil para paneles de monitoreo.
    """
    redis = get_redis()
    limiter = RateLimiter(redis)

    buckets = {}
    for service in BUCKET_CONFIGS:
        buckets[service] = await limiter.get_bucket_state(service)

    return {"buckets": buckets}
