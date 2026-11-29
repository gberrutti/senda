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
from app.services.caba_network import haversine_m
from app.services.solar_model import BUENOS_AIRES_TZ

logger = logging.getLogger("senda.weather")

SMN_WEATHER_URL = "https://ws.smn.gob.ar/map_items/weather"
OPEN_METEO_BASE_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?current=temperature_2m,relative_humidity_2m,apparent_temperature,cloud_cover,wind_speed_10m,weather_code"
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
    """Consulta el feed público nacional del SMN (estación más cercana a lat/lon) con caché de 30 min."""

    def __init__(self, cache_ttl_sec: int = 1800) -> None:
        self.cache_ttl_sec = cache_ttl_sec
        self._smn_stations: list[dict] = []
        self._smn_expires_at: float = 0.0
        self._point_cache: dict[str, tuple[float, SmnWeather]] = {}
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
            source="SMN Argentina (Respaldo Local)",
            weather_mode="FALLBACK",
            updated_at=now_iso,
        )

    async def get_weather(
        self,
        lat: float = -34.6037,
        lon: float = -58.3816,
        force_refresh: bool = False,
    ) -> SmnWeather:
        now = time.time()
        # Cuantizamos a grilla regional (~10 km) para maximizar cache hits sin repetir consultas
        point_key = f"{round(lat, 1):.1f},{round(lon, 1):.1f}"
        cached = self._point_cache.get(point_key)
        if not force_refresh and cached and now < cached[0]:
            return cached[1].model_copy(update={"weather_mode": "CACHED"})

        # 1. Intentar API oficial pública del Servicio Meteorológico Nacional (toda Argentina)
        smn_data = await self._fetch_smn_nearest(lat, lon, force_refresh=force_refresh)
        if smn_data is not None:
            self._point_cache[point_key] = (now + self.cache_ttl_sec, smn_data)
            return smn_data

        # 2. Respaldo abierto gratuito (Open-Meteo para la coordenada exacta)
        om_data = await self._fetch_open_meteo(lat, lon)
        if om_data is not None:
            self._point_cache[point_key] = (now + self.cache_ttl_sec, om_data)
            return om_data

        # 3. Último dato válido en caché o fallback determinístico
        if cached is not None:
            return cached[1].model_copy(update={"weather_mode": "CACHED"})
        fallback = self.default_fallback()
        self._point_cache[point_key] = (now + 300, fallback)
        return fallback

    async def _fetch_smn_nearest(
        self, lat: float, lon: float, force_refresh: bool = False
    ) -> Optional[SmnWeather]:
        try:
            now = time.time()
            if force_refresh or not self._smn_stations or now >= self._smn_expires_at:
                async with httpx.AsyncClient(timeout=4.0, verify=self._ssl_ctx) as client:
                    resp = await client.get(
                        SMN_WEATHER_URL,
                        headers={"User-Agent": "SendaRunningAR/2.0 (UTN-FRBA)"},
                    )
                    resp.raise_for_status()
                    items = resp.json()
                if isinstance(items, list) and items:
                    self._smn_stations = items
                    self._smn_expires_at = now + self.cache_ttl_sec

            # Elegir la estación oficial SMN más cercana a (lat, lon)
            best_item = None
            best_dist = float("inf")
            for item in self._smn_stations:
                try:
                    s_lat = float(item.get("lat"))
                    s_lon = float(item.get("lon"))
                except (TypeError, ValueError):
                    continue
                if not isinstance(item.get("weather"), dict):
                    continue
                d = haversine_m(lat, lon, s_lat, s_lon)
                if d < best_dist:
                    best_dist = d
                    best_item = item

            if not best_item:
                return None

            w = best_item["weather"]
            temp = float(w.get("temp", 24.0))
            st_raw = w.get("st")
            feels_like = float(st_raw) if st_raw is not None else temp
            humidity = int(float(w.get("humidity", 60)))
            wind = float(w.get("wind_speed", 12.0))
            cond = str(w.get("description", "Despejado"))
            cloud = 80 if "nubl" in cond.lower() or "cubier" in cond.lower() else (45 if "parcial" in cond.lower() else 15)
            alert = _evaluate_alert(feels_like, wind, cond)

            st_name = best_item.get("name", "Argentina")
            st_prov = best_item.get("province", "")
            label = f"{st_name}, {st_prov}" if st_prov and st_prov.lower() not in st_name.lower() else st_name

            return SmnWeather(
                temp_c=round(temp, 1),
                feels_like_c=round(feels_like, 1),
                humidity_pct=max(0, min(100, humidity)),
                wind_kmh=round(wind, 1),
                cloud_cover_pct=cloud,
                condition=cond,
                alert=alert,
                source=f"SMN Oficial ({label})",
                weather_mode="LIVE",
                updated_at=datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds"),
            )
        except Exception as exc:
            logger.warning("SMN live fetch unavailable (%s); trying open fallback.", exc)
            return None

    async def _fetch_open_meteo(self, lat: float, lon: float) -> Optional[SmnWeather]:
        try:
            url = f"{OPEN_METEO_BASE_URL}&latitude={lat:.4f}&longitude={lon:.4f}"
            async with httpx.AsyncClient(timeout=3.5, verify=self._ssl_ctx) as client:
                resp = await client.get(url)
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
                source="Open-Meteo Local (Respaldo SMN)",
                weather_mode="LIVE",
                updated_at=datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds"),
            )
        except Exception as exc:
            logger.warning("Open-Meteo fallback unavailable (%s).", exc)
            return None
