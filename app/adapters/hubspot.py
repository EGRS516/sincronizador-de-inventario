"""
Adaptador para el CRM HubSpot.

Utiliza el SDK oficial ``hubspot-api-client`` (síncrono) ejecutado en un ejecutor
de pool de hilos asíncrono para que el bucle de eventos de FastAPI/ARQ nunca se bloquee.

Todas las llamadas API salientes pasan por ``self._rate_limiter.acquire("hubspot")``
antes de la ejecución para mantenerse dentro de los límites de tasa de HubSpot.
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
_executor = ThreadPoolExecutor(max_workers=10, thread_name_prefix="hubspot")


class HubSpotAdapter(CRMAdapter):
    """
    Envuelve la API v3 de HubSpot para realizar upserts de Contactos, Productos y Negocios.

    La inicialización es perezosa (lazy) — el cliente del SDK se crea en el primer uso
    para que las pruebas unitarias puedan construir el adaptador sin credenciales reales.
    """

    def __init__(self, rate_limiter: RateLimiter) -> None:
        self._rate_limiter = rate_limiter
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import hubspot
            self._client = hubspot.Client.create(
                access_token=settings.hubspot_access_token
            )
        return self._client

    async def _run_sync(self, fn, *args, **kwargs):
        """Ejecuta una llamada síncrona del SDK en el pool de hilos."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            _executor, lambda: fn(*args, **kwargs)
        )

    # ─── Contactos ────────────────────────────────────────────────────────────

    async def upsert_contact(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("hubspot")
        data = result.data
        client = self._get_client()

        from hubspot.crm.contacts import SimplePublicObjectInputForCreate
        from hubspot.crm.contacts.exceptions import ApiException

        properties = {k: str(v) for k, v in data.items() if k != "associatedEmail"}

        try:
            # Intentar encontrar contacto existente por email
            email = data.get("email")
            if email and result.upsert_key == "email":
                await self._rate_limiter.acquire("hubspot")
                search_result = await self._run_sync(
                    client.crm.contacts.basic_api.get_by_id,
                    email,
                    id_property="email",
                )
                contact_id = search_result.id
                # Actualizar existente
                await self._rate_limiter.acquire("hubspot")
                from hubspot.crm.contacts import SimplePublicObjectInput
                update_input = SimplePublicObjectInput(properties=properties)
                await self._run_sync(
                    client.crm.contacts.basic_api.update,
                    contact_id,
                    simple_public_object_input=update_input,
                )
                logger.info("HubSpot: contacto actualizado %s", contact_id)
                return contact_id

        except Exception:  # noqa: BLE001
            pass  # El contacto no existe — proceder a crearlo

        try:
            create_input = SimplePublicObjectInputForCreate(properties=properties, associations=[])
            response = await self._run_sync(
                client.crm.contacts.basic_api.create,
                simple_public_object_input_for_create=create_input,
            )
            logger.info("HubSpot: contacto creado %s", response.id)
            return response.id
        except ApiException as exc:
            if exc.status == 409:
                # Conflicto — ya existe; extraer ID del cuerpo del error
                import json
                body = json.loads(exc.body)
                contact_id = body.get("message", "").split(":")[-1].strip()
                logger.info("HubSpot: el contacto ya existe, id=%s", contact_id)
                return contact_id
            raise

    # ─── Productos ────────────────────────────────────────────────────────────

    async def upsert_product(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("hubspot")
        data = result.data
        client = self._get_client()

        if result.action == "archive":
            shopify_id = data.get("hs_product_id")
            if shopify_id:
                logger.info("HubSpot: archivando producto con shopify_id=%s", shopify_id)
                # Buscar por propiedad personalizada y luego archivar
                await self._rate_limiter.acquire("hubspot")
                from hubspot.crm.products.models import PublicObjectSearchRequest, Filter, FilterGroup
                f = Filter(property_name="hs_product_id", operator="EQ", value=str(shopify_id))
                fg = FilterGroup(filters=[f])
                search_req = PublicObjectSearchRequest(filter_groups=[fg])
                search_resp = await self._run_sync(
                    client.crm.products.search_api.do_search,
                    public_object_search_request=search_req,
                )
                if search_resp.results:
                    pid = search_resp.results[0].id
                    await self._rate_limiter.acquire("hubspot")
                    await self._run_sync(client.crm.products.basic_api.archive, pid)
                    logger.info("HubSpot: producto archivado %s", pid)
                    return pid
            return None

        from hubspot.crm.products import SimplePublicObjectInputForCreate
        properties = {k: str(v) for k, v in data.items()}
        create_input = SimplePublicObjectInputForCreate(properties=properties, associations=[])
        response = await self._run_sync(
            client.crm.products.basic_api.create,
            simple_public_object_input_for_create=create_input,
        )
        logger.info("HubSpot: producto creado/actualizado %s", response.id)
        return response.id

    # ─── Negocios (Deals) ─────────────────────────────────────────────────────

    async def upsert_deal(self, result: TransformResult) -> str | None:
        await self._rate_limiter.acquire("hubspot")
        data = result.data
        client = self._get_client()

        properties = {k: str(v) for k, v in data.items()}
        if result.stage:
            properties["dealstage"] = result.stage

        from hubspot.crm.deals import SimplePublicObjectInputForCreate
        create_input = SimplePublicObjectInputForCreate(properties=properties, associations=[])
        response = await self._run_sync(
            client.crm.deals.basic_api.create,
            simple_public_object_input_for_create=create_input,
        )
        logger.info("HubSpot: negocio actualizado/creado %s (etapa=%s)", response.id, result.stage)
        return response.id

    # ─── Reembolsos ───────────────────────────────────────────────────────────

    async def handle_refund(self, result: TransformResult) -> str | None:
        """
        Busca el negocio asociado con el pedido de Shopify y resta el monto
        del reembolso de su propiedad ``amount``.
        """
        await self._rate_limiter.acquire("hubspot")
        data = result.data
        client = self._get_client()

        order_id = data.get("shopify_order_id")
        refund_amount = float(data.get("refund_amount", 0))

        if not order_id:
            logger.warning("HubSpot handle_refund: no hay shopify_order_id en la carga útil")
            return None

        # Buscar negocio por el ID de pedido de Shopify almacenado en el nombre o propiedad personalizada
        await self._rate_limiter.acquire("hubspot")
        from hubspot.crm.deals.models import PublicObjectSearchRequest, Filter, FilterGroup
        f = Filter(
            property_name="dealname",
            operator="CONTAINS_TOKEN",
            value=f"#{order_id}",
        )
        fg = FilterGroup(filters=[f])
        search_req = PublicObjectSearchRequest(
            filter_groups=[fg],
            properties=["dealname", "amount"],
        )
        search_resp = await self._run_sync(
            client.crm.deals.search_api.do_search,
            public_object_search_request=search_req,
        )

        if not search_resp.results:
            logger.warning("HubSpot: no se encontró negocio para el pedido %s", order_id)
            return None

        deal = search_resp.results[0]
        current_amount = float(deal.properties.get("amount", 0) or 0)
        new_amount = max(0.0, current_amount - refund_amount)

        await self._rate_limiter.acquire("hubspot")
        from hubspot.crm.deals import SimplePublicObjectInput
        update_input = SimplePublicObjectInput(
            properties={"amount": str(round(new_amount, 2))}
        )
        await self._run_sync(
            client.crm.deals.basic_api.update,
            deal.id,
            simple_public_object_input=update_input,
        )
        logger.info(
            "HubSpot: monto del negocio %s actualizado %.2f → %.2f (reembolso=%.2f)",
            deal.id, current_amount, new_amount, refund_amount,
        )
        return deal.id
