"""
Adaptador para el CRM Salesforce.

Utiliza ``simple-salesforce`` (síncrono) ejecutado dentro de un ejecutor de pool
de hilos asíncrono. Todas las llamadas API salientes pasan por
``self._rate_limiter.acquire("salesforce")`` antes de la ejecución.
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.adapters.base import CRMAdapter
from app.core.config import settings
from app.services.rate_limiter import RateLimiter
from app.services.transformer import TransformResult

logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=10, thread_name_prefix="salesforce")


class SalesforceAdapter(CRMAdapter):
    """
    Envuelve la API REST de Salesforce para realizar upserts de Contactos, Productos y Oportunidades.

    La conexión con Salesforce se establece de forma perezosa (lazy) en el primer uso.
    Los campos personalizados (ej. ``Shopify_Order_ID__c``) deben existir en la organización
    de Salesforce — consulta el README para la configuración de campos requerida.
    """

    def __init__(self, rate_limiter: RateLimiter) -> None:
        self._rate_limiter = rate_limiter
        self._sf: Any = None

    def _get_sf(self) -> Any:
        if self._sf is None:
            from simple_salesforce import Salesforce
            self._sf = Salesforce(
                username=settings.sf_username,
                password=settings.sf_password,
                security_token=settings.sf_security_token,
                domain=settings.sf_domain,
                version=settings.sf_api_version,
            )
        return self._sf

    async def _run_sync(self, fn, *args, **kwargs):
        """Ejecuta una función síncrona en el pool de hilos."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            _executor, lambda: fn(*args, **kwargs)
        )

    # ─── Contactos / Leads ────────────────────────────────────────────────────

    async def upsert_contact(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("salesforce")
        data = result.data
        sf = self._get_sf()

        # checkouts/update → objeto Lead
        if result.target_object == "Lead":
            response = await self._run_sync(sf.Lead.create, data)
            lead_id = response.get("id")
            logger.info("Salesforce: Lead creado %s", lead_id)
            return lead_id

        # customers/* → Contact, upsert por Shopify_Customer_ID__c
        shopify_id = data.get("Shopify_Customer_ID__c")
        if shopify_id and result.upsert_key:
            response = await self._run_sync(
                sf.Contact.upsert,
                f"Shopify_Customer_ID__c/{shopify_id}",
                data,
            )
            # upsert retorna HTTP 200 (actualización) o 201 (creación)
            contact_id = response if isinstance(response, str) else data.get("Shopify_Customer_ID__c")
            logger.info("Salesforce: Contact actualizado/creado (shopify_id=%s)", shopify_id)
            return str(contact_id)

        response = await self._run_sync(sf.Contact.create, data)
        contact_id = response.get("id")
        logger.info("Salesforce: Contact creado %s", contact_id)
        return contact_id

    # ─── Productos ────────────────────────────────────────────────────────────

    async def upsert_product(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("salesforce")
        data = result.data
        sf = self._get_sf()

        if result.action == "archive":
            shopify_id = data.get("Shopify_Product_ID__c")
            if shopify_id:
                # Desactivar el producto estableciendo IsActive = False
                response = await self._run_sync(
                    sf.Product2.upsert,
                    f"Shopify_Product_ID__c/{shopify_id}",
                    {"IsActive": False, "Shopify_Product_ID__c": str(shopify_id)},
                )
                logger.info("Salesforce: Product2 archivado (shopify_id=%s)", shopify_id)
                return str(shopify_id)
            return None

        shopify_id = data.get("Shopify_Product_ID__c")
        if shopify_id and result.upsert_key:
            await self._run_sync(
                sf.Product2.upsert,
                f"Shopify_Product_ID__c/{shopify_id}",
                data,
            )
            logger.info("Salesforce: Product2 actualizado/creado (shopify_id=%s)", shopify_id)
            return str(shopify_id)

        response = await self._run_sync(sf.Product2.create, data)
        product_id = response.get("id")
        logger.info("Salesforce: Product2 creado %s", product_id)
        return product_id

    # ─── Oportunidades (Deals) ────────────────────────────────────────────────

    async def upsert_deal(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("salesforce")
        data = result.data
        sf = self._get_sf()

        if result.stage:
            data = {**data, "StageName": result.stage}

        # Campos obligatorios de Salesforce
        data.setdefault("Name", data.get("Name", "Shopify Order"))

        shopify_order_id = data.get("Shopify_Order_ID__c")
        if shopify_order_id and result.upsert_key:
            await self._run_sync(
                sf.Opportunity.upsert,
                f"Shopify_Order_ID__c/{shopify_order_id}",
                data,
            )
            logger.info(
                "Salesforce: Opportunity actualizada/creada (order_id=%s, etapa=%s)",
                shopify_order_id, result.stage,
            )
            return str(shopify_order_id)

        response = await self._run_sync(sf.Opportunity.create, data)
        opp_id = response.get("id")
        logger.info("Salesforce: Opportunity creada %s", opp_id)
        return opp_id

    # ─── Reembolsos ───────────────────────────────────────────────────────────

    async def handle_refund(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("salesforce")
        data = result.data
        sf = self._get_sf()

        order_id = data.get("Shopify_Order_ID__c")
        refund_amount = float(data.get("Refund_Amount__c", 0))

        if not order_id:
            logger.warning("Salesforce handle_refund: no hay Shopify_Order_ID__c en la carga útil")
            return None

        # Obtener monto actual
        query = (
            f"SELECT Id, Amount FROM Opportunity "
            f"WHERE Shopify_Order_ID__c = '{order_id}' LIMIT 1"
        )
        result_set = await self._run_sync(sf.query, query)
        records = result_set.get("records", [])

        if not records:
            logger.warning("Salesforce: no se encontró Opportunity para el pedido %s", order_id)
            return None

        opp = records[0]
        current_amount = float(opp.get("Amount") or 0)
        new_amount = max(0.0, current_amount - refund_amount)

        await self._run_sync(
            sf.Opportunity.update,
            opp["Id"],
            {"Amount": round(new_amount, 2)},
        )
        logger.info(
            "Salesforce: monto de Opportunity %s actualizado %.2f → %.2f (reembolso=%.2f)",
            opp["Id"], current_amount, new_amount, refund_amount,
        )
        return opp["Id"]
