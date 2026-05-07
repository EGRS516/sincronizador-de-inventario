"""
Limitador de tasa (rate limiter) Token-bucket respaldado por Redis.

Este módulo implementa un algoritmo **token-bucket** mediante un script Lua
atómico en Redis. Cada servicio externo (Shopify, HubSpot, Salesforce) tiene su
propia cubeta (bucket) nombrada. Los workers llaman a ``acquire()`` antes de cada
solicitud API saliente; la llamada retorna inmediatamente (tokens disponibles) o
se detiene hasta que los tokens se rellenen — regulando las solicitudes de forma
transparente sin errores 429.

Detalles del leaky-bucket de Shopify
────────────────────────────────────
  Capacidad : 40 créditos API
  Recarga   : 2 créditos / segundo
  Llamada REST: cuesta 1 crédito por defecto
  https://shopify.dev/docs/api/usage/rate-limits

Límites de HubSpot (nivel gratuito)
──────────────────────────────────
  100 solicitudes por cada 10 segundos por token
  https://developers.hubspot.com/docs/api/usage-details

Salesforce
──────────────────────────
  Límite diario a nivel de organización rastreado por separado en MongoDB.
  La regulación por solicitud aquí es conservadora (10 req/s).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Final

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

# ─── Script Lua ───────────────────────────────────────────────────────────────
# Token-bucket atómico ejecutado en el servidor.
# KEYS[1]  : clave de la cubeta
# ARGV[1]  : capacidad (máximo de tokens)
# ARGV[2]  : tasa de recarga (tokens por segundo, float)
# ARGV[3]  : costo (tokens a deducir para esta solicitud)
# ARGV[4]  : ahora (segundos epoch actuales, float)
#
# Retorna  : tokens disponibles tras la deducción (>= 0) cuando se permite,
#            o -(espera_ms) cuando se deniega.
_TOKEN_BUCKET_SCRIPT: Final[str] = """
local key         = KEYS[1]
local capacity    = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local cost        = tonumber(ARGV[3])
local now         = tonumber(ARGV[4])

local data        = redis.call('HMGET', key, 'tokens', 'last_refill')
local tokens      = tonumber(data[1]) or capacity
local last_refill = tonumber(data[2]) or now

-- Recarga proporcional al tiempo transcurrido
local elapsed     = math.max(0, now - last_refill)
local new_tokens  = math.min(capacity, tokens + elapsed * refill_rate)

if new_tokens >= cost then
    -- Consumir tokens y persistir estado
    redis.call('HMSET', key, 'tokens', new_tokens - cost, 'last_refill', now)
    redis.call('EXPIRE', key, 3600)
    return tostring(new_tokens - cost)
else
    -- Persist updated token count WITHOUT deducting (request denied)
    redis.call('HMSET', key, 'tokens', new_tokens, 'last_refill', now)
    redis.call('EXPIRE', key, 3600)
    local wait_ms = math.ceil((cost - new_tokens) / refill_rate * 1000)
    return tostring(-wait_ms)
end
"""


@dataclass(frozen=True)
class BucketConfig:
    """Configuración para la cubeta de tokens de un solo servicio."""
    capacity: float       # máximo de tokens en la cubeta
    refill_rate: float    # tokens añadidos por segundo
    max_wait_s: float     # desistir si la espera excediera esto (lanza excepción)


# ─── Cubetas preconfiguradas para cada servicio externo ───────────────────────
BUCKET_CONFIGS: dict[str, BucketConfig] = {
    # Leaky-bucket REST de Shopify (conservador — se mantiene dentro del límite de 40)
    "shopify": BucketConfig(capacity=40, refill_rate=2.0, max_wait_s=30.0),
    # HubSpot nivel gratuito: 100 req / 10 s  →  ~10 req/s sostenidos
    "hubspot": BucketConfig(capacity=100, refill_rate=10.0, max_wait_s=15.0),
    # Salesforce: conservador 10 req/s (límite diario rastreado en otro lugar)
    "salesforce": BucketConfig(capacity=50, refill_rate=10.0, max_wait_s=15.0),
}


class RateLimitExceeded(Exception):
    """Lanzada cuando se agota max_wait_s esperando a que la cubeta se rellene."""


class RateLimiter:
    """
    Limitador de tasa asíncrono tipo token-bucket.

    Uso::

        limiter = RateLimiter(redis_client)
        await limiter.acquire("hubspot")     # se bloquea hasta que haya tokens
        response = await hubspot_api.call()
    """

    def __init__(self, redis: aioredis.Redis) -> None:
        self._redis = redis
        self._script_sha: dict[str, str] = {}

    async def _load_script(self) -> str:
        """CARGA EL SCRIPT una vez y cachea el SHA para llamadas EVALSHA."""
        if "bucket" not in self._script_sha:
            sha = await self._redis.script_load(_TOKEN_BUCKET_SCRIPT)
            self._script_sha["bucket"] = sha
        return self._script_sha["bucket"]

    async def acquire(
        self,
        service: str,
        cost: float = 1.0,
    ) -> None:
        """
        Bloquea (async sleep) hasta que haya ``cost`` tokens disponibles en la
        cubeta para el ``service``.

        :param service: Uno de ``"shopify"``, ``"hubspot"``, ``"salesforce"``.
        :param cost: Número de créditos API que consume esta llamada (defecto 1).
        :raises RateLimitExceeded: Si se alcanza max_wait_s.
        :raises KeyError: Si el ``service`` no está en BUCKET_CONFIGS.
        """
        cfg = BUCKET_CONFIGS[service]
        key = f"rate_limit:{service}"
        sha = await self._load_script()
        total_waited = 0.0

        while True:
            now = time.time()
            result = await self._redis.evalsha(
                sha,
                1,           # número de KEYS
                key,         # KEYS[1]
                cfg.capacity,
                cfg.refill_rate,
                cost,
                now,
            )
            result_val = float(result)

            if result_val >= 0:
                # Permitido — los tokens fueron deducidos
                logger.debug(
                    "Limitador [%s]: adquiridos %.0f token(s), %.2f restantes",
                    service, cost, result_val,
                )
                return

            wait_s = abs(result_val) / 1000.0

            if total_waited + wait_s > cfg.max_wait_s:
                raise RateLimitExceeded(
                    f"El servicio '{service}' está saturado; "
                    f"necesitaría esperar {wait_s:.1f}s pero el máximo es {cfg.max_wait_s}s"
                )

            logger.info(
                "Limitador [%s]: regulando, esperando %.3fs (total esperado: %.3fs)",
                service, wait_s, total_waited,
            )
            await asyncio.sleep(wait_s)
            total_waited += wait_s

    async def get_bucket_state(self, service: str) -> dict[str, float]:
        """Retorna el estado actual de la cubeta y el último rellenado (para monitoreo)."""
        key = f"rate_limit:{service}"
        data = await self._redis.hmget(key, "tokens", "last_refill")
        cfg = BUCKET_CONFIGS[service]
        return {
            "tokens": float(data[0]) if data[0] else cfg.capacity,
            "capacity": cfg.capacity,
            "refill_rate": cfg.refill_rate,
            "last_refill": float(data[1]) if data[1] else 0.0,
        }
