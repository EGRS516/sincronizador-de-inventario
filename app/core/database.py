"""Async MongoDB client using Motor."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import settings

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

_client: AsyncIOMotorClient | None = None


async def connect_to_mongo() -> None:
    """Open the Motor connection pool."""
    global _client
    logger.info("Connecting to MongoDB at %s", settings.mongodb_url)
    _client = AsyncIOMotorClient(
        settings.mongodb_url,
        serverSelectionTimeoutMS=5_000,
        uuidRepresentation="standard",
    )
    # Trigger a ping to fail fast on bad credentials
    await _client.admin.command("ping")
    logger.info("MongoDB connection established (db=%s)", settings.mongodb_db)


async def close_mongo_connection() -> None:
    """Close the Motor connection pool."""
    global _client
    if _client is not None:
        _client.close()
        _client = None
        logger.info("MongoDB connection closed")


def get_database() -> AsyncIOMotorDatabase:
    """Return the application database handle."""
    if _client is None:
        raise RuntimeError("MongoDB client not initialised — call connect_to_mongo() first")
    return _client[settings.mongodb_db]
