"""SyncJob MongoDB document model."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from bson import ObjectId
from pydantic import BaseModel, Field, field_serializer


class JobStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"
    RETRYING = "retrying"


class CRMDestination(StrEnum):
    HUBSPOT = "hubspot"
    SALESFORCE = "salesforce"


class SyncJob(BaseModel):
    """Represents a single synchronization job stored in MongoDB."""

    id: str | None = Field(default=None, alias="_id")
    source: str = "shopify"
    event_type: str
    destination: CRMDestination
    status: JobStatus = JobStatus.PENDING
    payload_raw: dict[str, Any]
    payload_transformed: dict[str, Any] | None = None
    crm_object_id: str | None = None          # ID returned by the CRM after upsert
    attempts: int = 0
    last_error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = {
        "populate_by_name": True,
        "arbitrary_types_allowed": True,
    }

    @field_serializer("id")
    def serialize_id(self, v: str | None) -> str | None:  # noqa: PLR6301
        return str(v) if v is not None else None


def job_to_doc(job: SyncJob) -> dict[str, Any]:
    """Convert a SyncJob to a MongoDB-ready dict (no _id when None)."""
    doc = job.model_dump(by_alias=True, exclude_none=True)
    if "_id" in doc and doc["_id"] is None:
        del doc["_id"]
    return doc


def doc_to_job(doc: dict[str, Any]) -> SyncJob:
    """Convert a raw MongoDB document to a SyncJob instance."""
    if "_id" in doc and isinstance(doc["_id"], ObjectId):
        doc["_id"] = str(doc["_id"])
    return SyncJob.model_validate(doc)
