"""Application configuration via pydantic-settings."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────────────
    app_name: str = "Sincronizador de Inventario"
    app_version: str = "0.1.0"
    debug: bool = False

    # ── MongoDB ───────────────────────────────────────────────────────
    mongodb_url: str = "mongodb://root:rootpassword@mongodb:27017"
    mongodb_db: str = "inventory_sync"

    # ── Redis ─────────────────────────────────────────────────────────
    redis_url: str = "redis://redis:6379"

    # ── Shopify ───────────────────────────────────────────────────────
    shopify_webhook_secret: str = "changeme"
    shopify_api_key: str = ""
    shopify_api_secret: str = ""
    shopify_store_domain: str = ""

    # Shopify REST leaky-bucket defaults (40 capacity, 2/s refill)
    shopify_bucket_capacity: int = 40
    shopify_bucket_refill_rate: float = 2.0

    # ── HubSpot ───────────────────────────────────────────────────────
    hubspot_access_token: str = ""
    # Free tier = 100 req / 10 s  |  Paid = 150 req / s
    hubspot_rate_limit_per_10s: int = 100

    # ── Salesforce ────────────────────────────────────────────────────
    sf_username: str = ""
    sf_password: str = ""
    sf_security_token: str = ""
    sf_domain: str = "login"   # "test" for sandbox
    sf_api_version: str = "v63.0"

    # ── Worker ────────────────────────────────────────────────────────
    max_job_retries: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings: Settings = get_settings()
