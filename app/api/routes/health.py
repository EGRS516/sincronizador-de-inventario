"""Endpoint de verificación de estado (health check)."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.database import get_database
from app.core.redis import get_redis

router = APIRouter(tags=["health"])


@router.get("/health", summary="Verificación de estado")
async def health_check():
    """
    Retorna el estado operativo de la API y sus dependencias (MongoDB, Redis).
    Utilizado por el healthcheck de Docker y balanceadores de carga.
    """
    status = {"api": "ok", "mongodb": "unknown", "redis": "unknown"}

    # MongoDB ping
    try:
        db: AsyncIOMotorDatabase = get_database()
        await db.command("ping")
        status["mongodb"] = "ok"
    except Exception as exc:  # noqa: BLE001
        status["mongodb"] = f"error: {exc}"

    # Redis ping
    try:
        r = get_redis()
        await r.ping()
        status["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        status["redis"] = f"error: {exc}"

    overall = "ok" if all(v == "ok" for v in status.values()) else "degraded"

    return {
        "status": overall,
        "timestamp": datetime.now(UTC).isoformat(),
        "services": status,
    }
