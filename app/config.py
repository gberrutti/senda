"""Configuración tipada de Senda (OWASP API3: secretos solo vía entorno/.env)."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Senda — Ruteo Bioclimático CABA"
    app_version: str = "2.0.0"
    app_env: str = "development"
    log_level: str = "INFO"

    # Inferencia IA (Google AI Studio Free Tier)
    gemini_api_key: str = ""
    gemini_primary_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_model: str = "gemini-3.1-flash-lite"
    gemini_timeout_seconds: float = 3.0

    # Persistencia y Caché
    database_url: str = ""
    redis_url: str = ""

    # Autenticación JWT (OWASP API2 / API3)
    jwt_secret: str = "cambiar-en-produccion"

    # Seguridad y Cuotas (OWASP API4)
    rate_limit_ai_per_day: int = 5
    rate_limit_routes_per_minute: int = 30
    circuit_breaker_threshold: int = 5
    circuit_breaker_cooldown_sec: int = 120

    # Caché TTLs (segundos)
    weather_cache_ttl_sec: int = 1800   # 30 min (cron SMN)
    geo_cache_ttl_sec: int = 1800       # 30 min (Capa 2 rutas)
    ai_cache_ttl_sec: int = 3600        # 60 min (Capa 3 IA)


@lru_cache
def get_settings() -> Settings:
    return Settings()
