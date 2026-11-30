"""Capa Determinística de Seguridad Peatonal y Zonas de Exclusión para Running.

Impide que Senda trace recorridos a través de:
  1. Cementerios y predios cerrados (Recoleta, Chacarita, Flores, etc.).
  2. Zonas de alta vulnerabilidad peatonal / villas / vías ferroviarias sin salida.
  3. Autopistas, túneles o pasillos peatonales no aptos para correr (filtro semántico
     universal en toda la República Argentina sobre etiquetas/nombres de OpenStreetMap).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from app.services.caba_network import haversine_m


@dataclass(frozen=True)
class ExclusionZone:
    zone_id: str
    name: str
    category: str  # CEMETERY | UNSAFE_AREA | RESTRICTED_INFRA
    lat: float
    lon: float
    radius_m: float


# Zonas excluidas en CABA con margen perimetral de seguridad
EXCLUSION_ZONES: tuple[ExclusionZone, ...] = (
    # Cementerios y necrópolis
    ExclusionZone("cem_recoleta",   "Cementerio de la Recoleta",        "CEMETERY",   -34.5877, -58.3930, 260.0),
    ExclusionZone("cem_chacarita",  "Cementerio de la Chacarita",       "CEMETERY",   -34.5898, -58.4585, 620.0),
    ExclusionZone("cem_flores",     "Cementerio de Flores",             "CEMETERY",   -34.6435, -58.4585, 450.0),
    ExclusionZone("cem_britanico",  "Cementerio Británico y Alemán",    "CEMETERY",   -34.5880, -58.4660, 280.0),

    # Sectores de vulnerabilidad / barrios informales / vías ferroviarias cerradas
    ExclusionZone("area_retiro31",  "Barrio 31 y Vías Retiro",          "UNSAFE_AREA", -34.5832, -58.3782, 680.0),
    ExclusionZone("area_bajoflores","Bajo Flores / 1-11-14",            "UNSAFE_AREA", -34.6512, -58.4425, 720.0),
    ExclusionZone("area_v2124",     "Villa 21-24 / Zavaleta",           "UNSAFE_AREA", -34.6538, -58.3965, 780.0),
    ExclusionZone("area_v15",       "Villa 15 / Ciudad Oculta",         "UNSAFE_AREA", -34.6645, -58.4785, 700.0),
    ExclusionZone("area_v20",       "Villa 20 / Lugano",                "UNSAFE_AREA", -34.6790, -58.4680, 680.0),
    ExclusionZone("area_rbueno",    "Barrio Rodrigo Bueno",             "UNSAFE_AREA", -34.6215, -58.3532, 300.0),
    ExclusionZone("area_fraga",     "Playón Chacarita / Fraga",         "UNSAFE_AREA", -34.5856, -58.4525, 340.0),
    ExclusionZone("area_fatima",    "Villa 3 / Fátima",                 "UNSAFE_AREA", -34.6645, -58.4465, 560.0),
    ExclusionZone("area_cildanez",  "Barrio Cildáñez",                  "UNSAFE_AREA", -34.6635, -58.4655, 480.0),
    ExclusionZone("area_v31_bis",   "Terminal Ferroviaria / Empalme",   "RESTRICTED_INFRA", -34.5885, -58.3735, 380.0),
)

# Filtro semántico universal (funciona en TODA Argentina: Misiones, Córdoba, Rosario, CABA, etc.)
FORBIDDEN_STREET_KEYWORDS: tuple[str, ...] = (
    "cementerio",
    "necrópolis",
    "necropolis",
    "panteón",
    "panteon",
    "crematorio",
    "villa 31",
    "villa 21",
    "villa 20",
    "villa 15",
    "villa 1-11-14",
    "1-11-14",
    "barrio 31",
    "rodrigo bueno",
    "ciudad oculta",
    "asentamiento",
    "pasillo ",
    "autopista ",
    "au ",
    "túnel ",
    "tunel ",
    "playa de maniobras",
    "ferrocarril",
)


def find_violated_zone(lat: float, lon: float, extra_margin_m: float = 0.0) -> Optional[ExclusionZone]:
    """Devuelve la zona excluida si (lat, lon) cae dentro de su radio + margen."""
    for zone in EXCLUSION_ZONES:
        if haversine_m(lat, lon, zone.lat, zone.lon) <= (zone.radius_m + extra_margin_m):
            return zone
    return None


def is_forbidden_street_name(street_name: str) -> bool:
    """Detecta nombres de calles/pasajes inseguros, cementerios o autopistas en toda Argentina."""
    norm = f" {street_name.lower().strip()} "
    return any(kw in norm for kw in FORBIDDEN_STREET_KEYWORDS)


def push_point_outside_exclusions(lat: float, lon: float, safety_buffer_m: float = 120.0) -> tuple[float, float]:
    """Si un waypoint cae dentro de una zona excluida, lo desplaza radialmente hacia afuera."""
    cur_lat, cur_lon = lat, lon
    for _ in range(3):
        zone = find_violated_zone(cur_lat, cur_lon, extra_margin_m=safety_buffer_m)
        if zone is None:
            return round(cur_lat, 6), round(cur_lon, 6)

        d_lat = cur_lat - zone.lat
        d_lon = cur_lon - zone.lon
        angle = math.atan2(d_lon, d_lat) if (abs(d_lat) > 1e-6 or abs(d_lon) > 1e-6) else 0.0
        target_dist_m = zone.radius_m + safety_buffer_m + 60.0
        cur_lat = zone.lat + (target_dist_m * math.cos(angle)) / 111320.0
        cur_lon = zone.lon + (target_dist_m * math.sin(angle)) / (111320.0 * math.cos(math.radians(zone.lat)))
    return round(cur_lat, 6), round(cur_lon, 6)


def audit_route_safety(
    coordinates: list[list[float]],
    street_names: list[str],
    allow_start_zone_id: Optional[str] = None,
) -> tuple[bool, list[str]]:
    """Audita todos los puntos de la polilínea y los nombres de calles devueltos por OSRM.

    Retorna (es_segura, lista_de_motivos_detectados).
    """
    violations: list[str] = []

    for st in street_names:
        if is_forbidden_street_name(st):
            msg = f"calle/sector excluido ({st})"
            if msg not in violations:
                violations.append(msg)

    # Revisar cada punto de la polilínea (salteando solo el inicio inmediato si el usuario ya está parado ahí)
    total = len(coordinates)
    for idx, pt in enumerate(coordinates):
        if len(pt) < 2:
            continue
        zone = find_violated_zone(pt[0], pt[1], extra_margin_m=15.0)
        if zone is not None:
            if allow_start_zone_id and zone.zone_id == allow_start_zone_id and (idx <= 2 or idx >= total - 3):
                continue
            msg = f"{zone.name}"
            if msg not in violations:
                violations.append(msg)

    return len(violations) == 0, violations
