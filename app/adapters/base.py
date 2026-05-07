"""Abstract base class for all CRM adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.transformer import TransformResult


class CRMAdapter(ABC):
    """
    Common interface every CRM adapter must implement.

    Each method receives a ``TransformResult`` (the output of the
    TransformEngine) and is responsible for calling the CRM API and
    returning the CRM-side object ID.
    """

    @abstractmethod
    async def upsert_contact(self, result: "TransformResult") -> str | None:
        """Create or update a Contact / Lead record."""

    @abstractmethod
    async def upsert_product(self, result: "TransformResult") -> str | None:
        """Create, update, or archive a Product record."""

    @abstractmethod
    async def upsert_deal(self, result: "TransformResult") -> str | None:
        """Create or update a Deal / Opportunity, optionally changing stage."""

    @abstractmethod
    async def handle_refund(self, result: "TransformResult") -> str | None:
        """Adjust the monetary value of an existing Deal / Opportunity."""
