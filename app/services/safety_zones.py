"""Capa Determinística de Seguridad Peatonal y Zonas de Exclusión para Running.

Combina polígonos rectangulares estrictos (ExclusionBox), zonas radiales (ExclusionZone)
y un filtro semántico universal sobre nombres de calles de OpenStreetMap para impedir
que Senda trace recorridos a través de:
  1. Cementerios y predios cerrados (Flores, Chacarita, Recoleta, Británico/Alemán).
  2. Zonas de alta vulnerabilidad peatonal / villas / vías ferroviarias cerradas
     (Bajo Flores / 1-11-14, Barrio 31 / Retiro, Villa 21-24, Rodrigo Bueno, etc.).
  3. Autopistas, túneles o pasillos peatonales no aptos para correr en toda Argentina.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from app.services.caba_network import haversine_m


@dataclass(frozen=True)
class ExclusionBox:
    zone_id: str
    name: str
    category: str  # CEMETERY | UNSAFE_AREA | RESTRICTED_INFRA
    min_lat: float
    max_lat: float
    min_lon: float
    max_lon: float

    @property
    def center_lat(self) -> float:
        return (self.min_lat + self.max_lat) / 2.0

    @property
    def center_lon(self) -> float:
        return (self.min_lon + self.max_lon) / 2.0


@dataclass(frozen=True)
class ExclusionZone:
    zone_id: str
    name: str
    category: str
    lat: float
    lon: float
    radius_m: float


# Polígonos rectangulares estrictos con margen de seguridad perimetral
EXCLUSION_BOXES: tuple[ExclusionBox, ...] = (
    # Todo el sector al sur de Av. Castañares / Av. Balbastro (Bajo Flores / Villa 1-11-14 + Cementerio de Flores)
    ExclusionBox("box_1_11_14",    "Bajo Flores / Villa 1-11-14",     "UNSAFE_AREA", -34.6630, -34.6406, -58.4520, -58.4270),
    ExclusionBox("box_cem_flores", "Cementerio de Flores",            "CEMETERY",    -34.6545, -34.6402, -58.4660, -58.4470),
    # Cementerio de la Chacarita + Británico/Alemán + Playón Fraga
    ExclusionBox("box_cem_chaca",  "Cementerio de la Chacarita",      "CEMETERY",    -34.5975, -34.5830, -58.4700, -58.4495),
    # Cementerio de la Recoleta
    ExclusionBox("box_cem_recol",  "Cementerio de la Recoleta",       "CEMETERY",    -34.5902, -34.5856, -58.3960, -58.3902),
    # Barrio 31 y playa ferroviaria Retiro
    ExclusionBox("box_barrio31",   "Barrio 31 y Vías Retiro",         "UNSAFE_AREA", -34.5918, -34.5760, -58.3860, -58.3675),
    # Villa 21-24 / Zavaleta
    ExclusionBox("box_villa2124",  "Villa 21-24 / Zavaleta",          "UNSAFE_AREA", -34.6635, -34.6450, -58.4070, -58.3860),
    # Barrio Rodrigo Bueno (borde Costanera Sur)
    ExclusionBox("box_rbueno",     "Barrio Rodrigo Bueno",            "UNSAFE_AREA", -34.6248, -34.6182, -58.3575, -58.3485),
    # Villa 15 / Ciudad Oculta y Villa 20 / Lugano y Villa 3 / Fátima
    ExclusionBox("box_ciudad_oc",  "Villa 15 / Ciudad Oculta",        "UNSAFE_AREA", -34.6720, -34.6575, -58.4875, -58.4695),
    ExclusionBox("box_villa20",    "Villa 20 / Lugano",               "UNSAFE_AREA", -34.6860, -34.6710, -58.4765, -58.4590),
    ExclusionBox("box_fatima",     "Villa 3 / Fátima y Cildáñez",     "UNSAFE_AREA", -34.6725, -34.6575, -58.4720, -58.4390),
)

EXCLUSION_ZONES: tuple[ExclusionZone, ...] = (
    ExclusionZone("cem_recoleta",   "Cementerio de la Recoleta",        "CEMETERY",    -34.5877, -58.3930, 260.0),
    ExclusionZone("cem_chacarita",  "Cementerio de la Chacarita",       "CEMETERY",    -34.5898, -58.4585, 640.0),
    ExclusionZone("cem_flores",     "Cementerio de Flores",             "CEMETERY",    -34.6450, -58.4555, 580.0),
    ExclusionZone("area_retiro31",  "Barrio 31 y Vías Retiro",          "UNSAFE_AREA", -34.5832, -58.3782, 680.0),
    ExclusionZone("area_bajoflores","Bajo Flores / Villa 1-11-14",      "UNSAFE_AREA", -34.6500, -58.4405, 920.0),
    ExclusionZone("area_v2124",     "Villa 21-24 / Zavaleta",           "UNSAFE_AREA", -34.6538, -58.3965, 780.0),
    ExclusionZone("area_rbueno",    "Barrio Rodrigo Bueno",             "UNSAFE_AREA", -34.6215, -58.3532, 320.0),
)

# Filtro semántico universal (funciona en TODA Argentina)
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
    "barrio rivadavia",
    "rodrigo bueno",
    "ciudad oculta",
    "asentamiento",
    "pasillo ",
    "autopista ",
    "au ",
    "perito moreno",
    "túnel ",
    "tunel ",
    "playa de maniobras",
    "ferrocarril",
)


def find_violated_zone(lat: float, lon: float, extra_margin_m: float = 0.0) -> Optional[ExclusionZone]:
    """Devuelve una zona excluida si (lat, lon) cae dentro de algún polígono o radio prohibido."""
    margin_deg_lat = extra_margin_m / 111320.0
    margin_deg_lon = extra_margin_m / max(40000.0, 111320.0 * math.cos(math.radians(lat)))

    for box in EXCLUSION_BOXES:
        if (
            (box.min_lat - margin_deg_lat) <= lat <= (box.max_lat + margin_deg_lat)
            and (box.min_lon - margin_deg_lon) <= lon <= (box.max_lon + margin_deg_lon)
        ):
            return ExclusionZone(
                zone_id=box.zone_id,
                name=box.name,
                category=box.category,
                lat=box.center_lat,
                lon=box.center_lon,
                radius_m=500.0,
            )

    for zone in EXCLUSION_ZONES:
        if haversine_m(lat, lon, zone.lat, zone.lon) <= (zone.radius_m + extra_margin_m):
            return zone
    return None


def min_distance_to_any_exclusion_m(lat: float, lon: float) -> float:
    """Distancia mínima en metros desde (lat, lon) al borde de la zona excluida más cercana."""
    best = 1e9
    for box in EXCLUSION_BOXES:
        clamped_lat = max(box.min_lat, min(box.max_lat, lat))
        clamped_lon = max(box.min_lon, min(box.max_lon, lon))
        d = haversine_m(lat, lon, clamped_lat, clamped_lon)
        if d < best:
            best = d
    for z in EXCLUSION_ZONES:
        d = max(0.0, haversine_m(lat, lon, z.lat, z.lon) - z.radius_m)
        if d < best:
            best = d
    return best


def is_forbidden_street_name(street_name: str) -> bool:
    """Detecta nombres de calles/pasajes inseguros, cementerios o autopistas en toda Argentina."""
    norm = f" {street_name.lower().strip()} "
    return any(kw in norm for kw in FORBIDDEN_STREET_KEYWORDS)


def push_point_outside_exclusions(
    lat: float,
    lon: float,
    safety_buffer_m: float = 140.0,
    safe_anchor_lat: Optional[float] = None,
    safe_anchor_lon: Optional[float] = None,
) -> tuple[float, float]:
    """Empuja un waypoint hacia afuera de zonas excluidas (siempre hacia el lado del origen seguro)."""
    cur_lat, cur_lon = lat, lon
    for _ in range(4):
        zone = find_violated_zone(cur_lat, cur_lon, extra_margin_m=safety_buffer_m)
        if zone is None:
            return round(cur_lat, 6), round(cur_lon, 6)

        # Si tenemos punto de partida seguro, empujamos hacia el lado del punto de partida (nunca hacia el lado opuesto!)
        if safe_anchor_lat is not None and safe_anchor_lon is not None:
            d_lat = safe_anchor_lat - zone.lat
            d_lon = safe_anchor_lon - zone.lon
        else:
            d_lat = cur_lat - zone.lat
            d_lon = cur_lon - zone.lon

        # Por defecto hacia el norte si coincide con el centro
        angle = math.atan2(d_lon, d_lat) if (abs(d_lat) > 1e-6 or abs(d_lon) > 1e-6) else 0.0
        # Avanzar 280 m en dirección segura
        cur_lat = cur_lat + (280.0 * math.cos(angle)) / 111320.0
        cur_lon = cur_lon + (280.0 * math.sin(angle)) / (111320.0 * math.cos(math.radians(cur_lat)))

    return round(cur_lat, 6), round(cur_lon, 6)


def audit_route_safety(
    coordinates: list[list[float]],
    street_names: list[str],
    allow_start_zone_id: Optional[str] = None,
) -> tuple[bool, list[str]]:
    """Audita todos los puntos de la polilínea y los nombres de calles devueltos por OSRM."""
    violations: list[str] = []

    for st in street_names:
        if is_forbidden_street_name(st):
            msg = f"calle/sector excluido ({st})"
            if msg not in violations:
                violations.append(msg)

    total = len(coordinates)
    for idx, pt in enumerate(coordinates):
        if len(pt) < 2:
            continue
        zone = find_violated_zone(pt[0], pt[1], extra_margin_m=30.0)
        if zone is not None:
            if allow_start_zone_id and zone.zone_id == allow_start_zone_id and (idx <= 2 or idx >= total - 3):
                continue
            msg = f"{zone.name}"
            if msg not in violations:
                violations.append(msg)

    return len(violations) == 0, violations
