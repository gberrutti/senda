"""Servicio de Ingesta Climática Abierta: SMN Argentina + Fallback Open-Meteo + Caché 30 min."""

from __future__ import annotations

import logging
import ssl
import time
from datetime import datetime
from typing import Optional

import certifi
import httpx

from app.schemas import SmnWeather
from app.services.solar_model import BUENOS_AIRES_TZ

logger = logging.getLogger("senda.weather")

SMN_WEATHER_URL = "https://ws.smn.gob.ar/map_items/weather"
OPEN_METEO_CABA_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=-34.6037&longitude=-58.3816"
    "&current=temperature_2m,relative_humidity_2m,apparent_temperature,cloud_cover,wind_speed_10m,weather_code"
    "&timezone=America%2FArgentina%2FBuenos_Aires"
)

WMO_WEATHER_ES = {
    0: "Despejado",
    1: "Mayormente despejado",
    2: "Parcialmente nublado",
    3: "Nublado",
    45: "Neblina",
    51: "Llovizna ligera",
    61: "Lluvia ligera",
    63: "Lluvia moderada",
    80: "Chaparrones",
    95: "Tormenta eléctrica",
}


def _evaluate_alert(feels_like: float, wind_kmh: float, condition: str) -> str:
    cond = condition.lower()
    if "tormenta" in cond or feels_like >= 38.0 or wind_kmh >= 65.0:
        return "RED"
    if feels_like >= 34.0 or wind_kmh >= 48.0:
        return "ORANGE"
    if feels_like >= 30.0 or wind_kmh >= 34.0 or "lluvia" in cond:
        return "YELLOW"
    return "NONE"


class WeatherService:
    """Consulta el feed público del SMN cada 30 min con respaldo abierto y degradación segura."""

    def __init__(self, cache_ttl_sec: int = 1800) -> None:
        self.cache_ttl_sec = cache_ttl_sec
        self._cached: Optional[SmnWeather] = None
        self._expires_at: float = 0.0
        self._ssl_ctx = ssl.create_default_context(cafile=certifi.where())

    def default_fallback(self) -> SmnWeather:
        now_iso = datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds")
        return SmnWeather(
            temp_c=26.5,
            feels_like_c=28.2,
            humidity_pct=64,
            wind_kmh=16.0,
            cloud_cover_pct=20,
            condition="Algo nublado con sol",
            alert="NONE",
            source="SMN CABA (Respaldo Local)",
            weather_mode="FALLBACK",
            updated_at=now_iso,
        )

    async def get_weather(self, force_refresh: bool = False) -> SmnWeather:
        now = time.time()
        if not force_refresh and self._cached and now < self._expires_at:
            return self._cached.model_copy(update={"weather_mode": "CACHED"})

        # 1. Intentar API oficial pública del Servicio Meteorológico Nacional (SMN)
        smn_data = await self._fetch_smn()
        if smn_data is not None:
            self._cached = smn_data
            self._expires_at = now + self.cache_ttl_sec
            return smn_data

        # 2. Respaldo abierto gratuito (Open-Meteo) si SMN bloquea IPs cloud o cae
        om_data = await self._fetch_open_meteo()
        if om_data is not None:
            self._cached = om_data
            self._expires_at = now + self.cache_ttl_sec
            return om_data

        # 3. Último dato válido en caché o fallback determinístico
        if self._cached is not None:
            return self._cached.model_copy(update={"weather_mode": "CACHED"})
        fallback = self.default_fallback()
        self._cached = fallback
        self._expires_at = now + 300
        return fallback

    async def _fetch_smn(self) -> Optional[SmnWeather]:
        try:
            async with httpx.AsyncClient(timeout=3.5, verify=self._ssl_ctx) as client:
                resp = await client.get(
                    SMN_WEATHER_URL,
                    headers={"User-Agent": "SendaRunningCABA/2.0 (UTN-FRBA)"},
                )
                resp.raise_for_status()
                items = resp.json()

            target = None
            for item in items:
                name = str(item.get("name", "")).lower()
                prov = str(item.get("province", "")).lower()
                if "capital federal" in name or "aeroparque" in name or "ciudad autónoma" in prov:
                    target = item
                    break

            if not target or not isinstance(target.get("weather"), dict):
                return None

            w = target["weather"]
            temp = float(w.get("temp", 24.0))
            st_raw = w.get("st")
            feels_like = float(st_raw) if st_raw is not None else temp
            humidity = int(float(w.get("humidity", 60)))
            wind = float(w.get("wind_speed", 12.0))
            cond = str(w.get("description", "Despejado"))
            cloud = 80 if "nubl" in cond.lower() or "cubier" in cond.lower() else (45 if "parcial" in cond.lower() else 15)
            alert = _evaluate_alert(feels_like, wind, cond)

            return SmnWeather(
                temp_c=round(temp, 1),
                feels_like_c=round(feels_like, 1),
                humidity_pct=max(0, min(100, humidity)),
                wind_kmh=round(wind, 1),
                cloud_cover_pct=cloud,
                condition=cond,
                alert=alert,
                source=f"SMN Oficial ({target.get('name', 'CABA')})",
                weather_mode="LIVE",
                updated_at=datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds"),
            )
        except Exception as exc:
            logger.warning("SMN live fetch unavailable (%s); trying open fallback.", exc)
            return None

    async def _fetch_open_meteo(self) -> Optional[SmnWeather]:
        try:
            async with httpx.AsyncClient(timeout=3.5, verify=self._ssl_ctx) as client:
                resp = await client.get(OPEN_METEO_CABA_URL)
                resp.raise_for_status()
                cur = resp.json().get("current", {})

            temp = float(cur.get("temperature_2m", 24.5))
            feels = float(cur.get("apparent_temperature", temp))
            hum = int(float(cur.get("relative_humidity_2m", 62)))
            wind = float(cur.get("wind_speed_10m", 14.0))
            cloud = int(float(cur.get("cloud_cover", 25)))
            code = int(cur.get("weather_code", 1))
            cond = WMO_WEATHER_ES.get(code, "Parcialmente nublado")
            alert = _evaluate_alert(feels, wind, cond)

            return SmnWeather(
                temp_c=round(temp, 1),
                feels_like_c=round(feels, 1),
                humidity_pct=max(0, min(100, hum)),
                wind_kmh=round(wind, 1),
                cloud_cover_pct=max(0, min(100, cloud)),
                condition=cond,
                alert=alert,
                source="Open-Meteo CABA (Respaldo SMN)",
                weather_mode="LIVE",
                updated_at=datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds"),
            )
        except Exception as exc:
            logger.warning("Open-Meteo fallback unavailable (%s).", exc)
            return None
