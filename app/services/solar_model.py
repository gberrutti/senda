"""Modelo solar astronómico determinístico para CABA (-34.6037, -58.3816).

Calcula la elevación y acimut solar real según fecha/hora local (UTC-3),
clasifica en 6 franjas horarias bioclimáticas y estima el coeficiente de sombra
S(e, t) de cada arista cruzando densidad arbórea, orientación de calle y nubosidad.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

BUENOS_AIRES_TZ = timezone(timedelta(hours=-3))
CABA_LAT_DEG = -34.6037
CABA_LON_DEG = -58.3816

SOLAR_SLOTS = (
    "MADRUGADA",          # 05:00 - 07:59
    "MANANA",             # 08:00 - 11:29
    "MEDIODIA_CENITAL",   # 11:30 - 14:59
    "TARDE_SOL_ALTO",     # 15:00 - 17:59
    "ATARDECER",          # 18:00 - 20:29
    "NOCHE",              # 20:30 - 04:59
)

SLOT_REPRESENTATIVE_HOUR = {
    "MADRUGADA": 6.5,
    "MANANA": 9.5,
    "MEDIODIA_CENITAL": 13.0,
    "TARDE_SOL_ALTO": 16.5,
    "ATARDECER": 19.0,
    "NOCHE": 22.0,
}


@dataclass(frozen=True)
class SolarState:
    slot: str
    elevation_deg: float
    azimuth_deg: float
    solar_intensity: float  # 0.0 (noche) a 1.0 (cenit despejado)


def classify_solar_slot(dt: datetime) -> str:
    local_dt = dt.astimezone(BUENOS_AIRES_TZ)
    h = local_dt.hour + local_dt.minute / 60.0
    if 5.0 <= h < 8.0:
        return "MADRUGADA"
    if 8.0 <= h < 11.5:
        return "MANANA"
    if 11.5 <= h < 15.0:
        return "MEDIODIA_CENITAL"
    if 15.0 <= h < 18.0:
        return "TARDE_SOL_ALTO"
    if 18.0 <= h < 20.5:
        return "ATARDECER"
    return "NOCHE"


def compute_solar_position(
    dt: datetime,
    lat: float = CABA_LAT_DEG,
    lon: float = CABA_LON_DEG,
) -> SolarState:
    """Fórmula astronómica simplificada (Spencer/NOAA) para cualquier lat/lon de Argentina."""
    local_dt = dt.astimezone(BUENOS_AIRES_TZ)
    slot = classify_solar_slot(local_dt)
    day_of_year = local_dt.timetuple().tm_yday
    hour_local = local_dt.hour + local_dt.minute / 60.0

    # Declinación solar en radianes
    decl_deg = 23.44 * math.sin(math.radians((360.0 / 365.0) * (day_of_year - 81)))
    decl_rad = math.radians(decl_deg)
    lat_rad = math.radians(lat)

    # Mediodía solar local en Argentina (huso UTC-3 = meridiano -45° Oeste)
    solar_noon = 12.0 + (abs(lon) - 45.0) / 15.0
    hour_angle_rad = math.radians(15.0 * (hour_local - solar_noon))

    sin_elev = (
        math.sin(lat_rad) * math.sin(decl_rad)
        + math.cos(lat_rad) * math.cos(decl_rad) * math.cos(hour_angle_rad)
    )
    sin_elev = max(-1.0, min(1.0, sin_elev))
    elev_rad = math.asin(sin_elev)
    elev_deg = math.degrees(elev_rad)

    # Acimut solar (0=N, 90=E, 180=S, 270=O)
    cos_az = (
        (math.sin(decl_rad) - math.sin(lat_rad) * sin_elev)
        / max(1e-6, math.cos(lat_rad) * math.cos(elev_rad))
    )
    cos_az = max(-1.0, min(1.0, cos_az))
    az_deg = math.degrees(math.acos(cos_az))
    if hour_local > solar_noon:
        az_deg = 360.0 - az_deg

    intensity = max(0.0, math.sin(elev_rad)) if elev_deg > 0 else 0.0
    return SolarState(
        slot=slot,
        elevation_deg=round(elev_deg, 1),
        azimuth_deg=round(az_deg, 1),
        solar_intensity=round(intensity, 3),
    )


def compute_solar_state_for_slot(slot: str, ref_date: datetime | None = None) -> SolarState:
    base = (ref_date or datetime.now(BUENOS_AIRES_TZ)).astimezone(BUENOS_AIRES_TZ)
    rep_h = SLOT_REPRESENTATIVE_HOUR.get(slot, 16.5)
    hour_int = int(rep_h)
    minute_int = int((rep_h - hour_int) * 60)
    dt = base.replace(hour=hour_int, minute=minute_int, second=0, microsecond=0)
    state = compute_solar_position(dt)
    return SolarState(
        slot=slot,
        elevation_deg=state.elevation_deg,
        azimuth_deg=state.azimuth_deg,
        solar_intensity=state.solar_intensity,
    )


def estimate_edge_shade(
    tree_density: float,
    street_bearing_deg: float,
    solar: SolarState,
    cloud_cover_pct: int = 20,
    is_park_canopy: bool = False,
) -> float:
    """Calcula el coeficiente determinístico de sombra S(e, t) ∈ [0.0, 1.0].

    - De noche o con sol bajo el horizonte, el estrés solar es nulo (sombra = 1.0).
    - Al mediodía cenital, las calles sin árboles quedan muy expuestas, mientras que
      la copa arbórea densa (BA Data + OSM tree_lined) mantiene alta cobertura.
    - En mañana/tarde, la perpendicularidad entre la calle y el acimut solar aporta
      sombra proyectada adicional por arbolado lateral y edificación.
    """
    if solar.elevation_deg <= 2.0:
        return 1.0

    # Sombra directa de copa arbórea (más efectiva en parques y arboledas continuas)
    canopy_factor = tree_density * (0.94 if is_park_canopy else 0.84)

    # Sombra lateral proyectada cuando el sol no está en cenit absoluto
    angle_diff_rad = math.radians(abs(street_bearing_deg - solar.azimuth_deg))
    perpendicularity = abs(math.sin(angle_diff_rad))  # 1 si la calle cruza perpendicular al sol
    low_sun_bonus = max(0.0, 1.0 - (solar.elevation_deg / 78.0))
    projected_shade = perpendicularity * low_sun_bonus * (0.34 + 0.22 * tree_density)

    # Atenuación por nubosidad reportada por el SMN
    cloud_bonus = (max(0, min(100, cloud_cover_pct)) / 100.0) * 0.25

    shade = canopy_factor + projected_shade + cloud_bonus
    return round(max(0.05, min(0.98, shade)), 3)
