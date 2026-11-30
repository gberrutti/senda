"""Router peatonal real sobre calles/senderos de OpenStreetMap (OSRM Foot) + Catálogo Verde CABA.

Toma CUALQUIER punto de partida GPS dentro de CABA, calcula waypoints circulares sesgados
hacia espacios verdes y avenidas arboladas según la capa precomputada H3 (sombra + clima +
concurrencia), y ajusta la geometría 100% a calles/senderos reales de OpenStreetMap (nunca
traza líneas rectas sobre edificios).
"""

from __future__ import annotations

import logging
import math
import ssl
from dataclasses import dataclass
from typing import Optional

import certifi
import httpx

from app.schemas import RoutePoint
from app.services.caba_network import compute_bearing_deg, haversine_m
from app.services.safety_zones import (
    audit_route_safety,
    find_violated_zone,
    min_distance_to_any_exclusion_m,
    push_point_outside_exclusions,
)
from app.services.solar_model import SolarState, estimate_edge_shade

logger = logging.getLogger("senda.osm_router")

OSM_FOOT_ENDPOINTS = (
    "https://routing.openstreetmap.de/routed-foot/route/v1/foot",
    "https://router.project-osrm.org/route/v1/foot",
)

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"


@dataclass(frozen=True)
class GreenAnchor:
    name: str
    lat: float
    lon: float
    tree_density: float
    elevation_m: float
    radius_m: float
    surface: str = "COMPACTED_EARTH"
    is_crowd_hotspot: bool = False
    wind_exposed: bool = False


# 14 espacios verdes y corredores arbolados reales de CABA (BA Data + OSM)
CABA_GREEN_ANCHORS: tuple[GreenAnchor, ...] = (
    GreenAnchor("Bosques de Palermo / Lago de Regatas", -34.5608, -58.4244, 0.93, 16.0, 900, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Tres de Febrero / Rosedal",     -34.5702, -58.4176, 0.88, 12.5, 600, "COMPACTED_EARTH", True,  False),
    GreenAnchor("Parque Centenario",                    -34.6064, -58.4357, 0.85, 27.0, 420, "RUBBER",          True,  False),
    GreenAnchor("Parque Rivadavia",                     -34.6181, -58.4332, 0.90, 24.5, 280, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Chacabuco",                     -34.6358, -58.4426, 0.88, 22.0, 480, "RUBBER",          False, False),
    GreenAnchor("Parque Saavedra",                      -34.5504, -58.4796, 0.89, 18.0, 420, "COMPACTED_EARTH", False, False),
    GreenAnchor("Barrancas de Belgrano",                -34.5589, -58.4494, 0.92, 26.0, 320, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Las Heras",                     -34.5835, -58.4068, 0.87, 17.5, 340, "COMPACTED_EARTH", False, False),
    GreenAnchor("Plaza Francia / Barrancas Recoleta",   -34.5852, -58.3932, 0.89, 25.0, 320, "COMPACTED_EARTH", True,  False),
    GreenAnchor("Costanera Sur / Camino de los Sauces", -34.6095, -58.3545, 0.91, 7.5,  850, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Mujeres Argentinas",            -34.6085, -58.3612, 0.84, 9.0,  320, "RUBBER",          False, False),
    GreenAnchor("Parque Lezama",                        -34.6270, -58.3694, 0.91, 24.0, 320, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Patricios",                     -34.6383, -58.4052, 0.86, 17.0, 360, "COMPACTED_EARTH", False, False),
    GreenAnchor("Plaza Irlanda",                        -34.6143, -58.4581, 0.87, 25.0, 260, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Avellaneda",                    -34.6458, -58.4775, 0.90, 21.0, 620, "COMPACTED_EARTH", False, False),
    GreenAnchor("Corredor Arbolado Av. Pedro Goyena",   -34.6263, -58.4422, 0.89, 23.0, 350, "ASPHALT",         False, False),
    # Corredores verdes y costaneras reales en otras provincias de Argentina
    GreenAnchor("Costanera de Posadas y Parque Paraguayo (Misiones)", -27.3622, -55.8878, 0.90, 118.0, 900, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque de la Ciudad — Posadas (Misiones)",           -27.3917, -55.9482, 0.92, 125.0, 750, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Nacional / Selva Iryapú — Iguazú (Misiones)", -25.6050, -54.5600, 0.96, 175.0, 900, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque de las Naciones — Oberá (Misiones)",          -27.4820, -55.1255, 0.91, 298.0, 600, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque Sarmiento (Córdoba)",                         -31.4304, -64.1755, 0.90, 415.0, 850, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque de la Independencia (Rosario)",               -32.9577, -60.6584, 0.91, 32.0,  750, "COMPACTED_EARTH", False, False),
    GreenAnchor("Parque General San Martín (Mendoza)",                -32.8902, -68.8758, 0.93, 815.0, 1100,"COMPACTED_EARTH", False, False),
    GreenAnchor("Parque San Martín y Playa Grande (Mar del Plata)",   -38.0279, -57.5326, 0.84, 24.0,  650, "COMPACTED_EARTH", False, True),
    GreenAnchor("Costanera Nahuel Huapi (Bariloche)",                 -41.1325, -71.3082, 0.88, 775.0, 800, "COMPACTED_EARTH", False, True),
)


def _offset_latlon(lat: float, lon: float, dist_m: float, bearing_deg: float) -> tuple[float, float]:
    """Desplaza una coordenada GPS en metros según un rumbo en grados (esfera WGS84)."""
    rad = math.radians(bearing_deg)
    d_lat = (dist_m * math.cos(rad)) / 111320.0
    d_lon = (dist_m * math.sin(rad)) / (111320.0 * math.cos(math.radians(lat)))
    # Acotar al territorio de la República Argentina
    new_lat = max(-55.4, min(-21.6, lat + d_lat))
    new_lon = max(-73.9, min(-53.1, lon + d_lon))
    return round(new_lat, 6), round(new_lon, 6)


def _select_best_anchor(
    start_lat: float,
    start_lon: float,
    target_km: float,
    prefer_elevation: bool,
    avoid_crowd: bool,
    high_wind: bool,
) -> tuple[Optional[GreenAnchor], float]:
    """Elige el mejor espacio verde alcanzable. Si el usuario ya está en un parque pero pide una
    distancia larga (> 2.5 km), prioriza extender hacia otro parque/corredor seguro cercano
    (ej. desde Parque Chacabuco hacia el norte: Av. Pedro Goyena / Parque Rivadavia)."""
    max_reach_m = max(900.0, target_km * 1000.0 * 0.52)
    best: Optional[GreenAnchor] = None
    best_score = -1e9
    best_dist = 1e9

    for anchor in CABA_GREEN_ANCHORS:
        d = haversine_m(start_lat, start_lon, anchor.lat, anchor.lon)
        if d > max_reach_m:
            continue
        # Para distancias > 2.8 km, si ya estamos encima de un parque, preferir un destino verde
        # vecino alejado de zonas excluidas (ej. Chacabuco -> Pedro Goyena / Rivadavia hacia arriba)
        if target_km > 2.8 and d < 250.0:
            continue
        if find_violated_zone(anchor.lat, anchor.lon, extra_margin_m=150.0) is not None:
            continue

        safety_clearance = min(1500.0, min_distance_to_any_exclusion_m(anchor.lat, anchor.lon)) / 1500.0
        score = anchor.tree_density * 1.8 + safety_clearance * 1.6 - (d / max_reach_m) * 0.7
        if prefer_elevation:
            score += (anchor.elevation_m / 30.0) * 1.1
        if avoid_crowd and anchor.is_crowd_hotspot:
            score -= 0.75
        if high_wind and anchor.wind_exposed:
            score -= 1.0
        if score > best_score:
            best_score = score
            best = anchor
            best_dist = d

    # Si no hubo otro parque en rango (ej. circuito corto <= 2.8 km), usar el parque donde está parado
    if best is None:
        for anchor in CABA_GREEN_ANCHORS:
            d = haversine_m(start_lat, start_lon, anchor.lat, anchor.lon)
            if d <= max_reach_m and d < best_dist:
                best = anchor
                best_dist = d
    return best, best_dist


def _score_waypoints_safety(waypoints: list[tuple[float, float]]) -> float:
    """Evalúa cuán lejos de cementerios y zonas excluidas está un conjunto de waypoints."""
    if len(waypoints) <= 2:
        return 0.0
    mids = waypoints[1:-1]
    return min(min_distance_to_any_exclusion_m(lat, lon) for lat, lon in mids)


def _build_loop_waypoints(
    start_lat: float,
    start_lon: float,
    radius_m: float,
    anchor: Optional[GreenAnchor],
    anchor_dist_m: float,
    bearing_offset_deg: float = 0.0,
    lock_apex_to_anchor: bool = False,
    allow_ring: bool = True,
) -> list[tuple[float, float]]:
    """Genera 4–5 waypoints circulares saliendo y volviendo al punto GPS exacto del usuario.

    - Solo usa anillo 360° alrededor del parque para circuitos cortos que entren en su perímetro real.
    - Para distancias medias/largas proyecta un lazo direccional escalable proporcionalmente
      a radius_m sobre el rumbo seguro elegido para converger a la distancia exacta pedida.
    """
    if (
        allow_ring
        and bearing_offset_deg == 0.0
        and anchor
        and anchor_dist_m <= max(260.0, anchor.radius_m * 0.75)
        and radius_m <= max(460.0, anchor.radius_m * 1.05)
    ):
        ring_r = max(160.0, min(radius_m, anchor.radius_m * 0.95))
        start_bearing = compute_bearing_deg(anchor.lat, anchor.lon, start_lat, start_lon)
        pts = [(start_lat, start_lon)]
        for step in (72, 144, 216, 288):
            raw_pt = _offset_latlon(anchor.lat, anchor.lon, ring_r, (start_bearing + step) % 360)
            pts.append(
                push_point_outside_exclusions(
                    raw_pt[0], raw_pt[1], safe_anchor_lat=start_lat, safe_anchor_lon=start_lon
                )
            )
        pts.append((start_lat, start_lon))
        return pts

    if anchor and anchor_dist_m >= 180.0:
        base_bearing = compute_bearing_deg(start_lat, start_lon, anchor.lat, anchor.lon)
    else:
        base_bearing = 0.0  # Norte por defecto ("para arriba")
    main_bearing = (base_bearing + bearing_offset_deg) % 360.0

    # Lazo direccional escalable proporcionalmente con radius_m (convergencia exacta a distancia objetivo)
    w1_raw = _offset_latlon(start_lat, start_lon, radius_m * 1.05, (main_bearing - 28) % 360)
    if lock_apex_to_anchor and bearing_offset_deg == 0.0 and anchor and (radius_m * 0.85 <= anchor_dist_m <= radius_m * 1.75):
        w2_raw = (anchor.lat, anchor.lon)
    else:
        w2_raw = _offset_latlon(start_lat, start_lon, radius_m * 1.85, main_bearing)
    w3_raw = _offset_latlon(start_lat, start_lon, radius_m * 1.05, (main_bearing + 28) % 360)

    w1 = push_point_outside_exclusions(w1_raw[0], w1_raw[1], safe_anchor_lat=start_lat, safe_anchor_lon=start_lon)
    w2 = push_point_outside_exclusions(w2_raw[0], w2_raw[1], safe_anchor_lat=start_lat, safe_anchor_lon=start_lon)
    w3 = push_point_outside_exclusions(w3_raw[0], w3_raw[1], safe_anchor_lat=start_lat, safe_anchor_lon=start_lon)
    return [(start_lat, start_lon), w1, w2, w3, (start_lat, start_lon)]


def _estimate_local_tree_density(lat: float, lon: float, street_name: str) -> tuple[float, str, bool]:
    """Estima cobertura arbórea y superficie según cercanía a espacios verdes CABA y tipo de vía."""
    for anchor in CABA_GREEN_ANCHORS:
        if haversine_m(lat, lon, anchor.lat, anchor.lon) <= anchor.radius_m * 1.15:
            return anchor.tree_density, anchor.surface, True

    lower = street_name.lower()
    if any(k in lower for k in ("parque", "plaza", "sendero", "paseo", "rosedal", "lago", "bosque")):
        return 0.88, "COMPACTED_EARTH", True
    if any(k in lower for k in ("libertador", "alcorta", "goyena", "sarmiento", "patricias", "melian", "dorrego", "las heras", "coronel díaz", "díaz vélez", "gallardo", "cabildo")):
        return 0.80, "ASPHALT", False
    if "avenida" in lower or "av." in lower or "boulevard" in lower:
        return 0.72, "ASPHALT", False
    return 0.64, "ASPHALT", False


@dataclass
class SnappedOsmRoute:
    coordinates: list[list[float]]   # [[lat, lon], ...] sobre calles reales
    segments: list[RoutePoint]
    exact_distance_km: float
    elevation_gain_m: int
    shade_coverage_pct: int
    tree_lined_ratio_pct: int
    surface_mix: str
    street_summary: list[str]
    anchor_name: str
    router_source: str
    safety_verified: bool = True
    safety_note: str = "Ruta segura verificada: evita cementerios, villas y vías cerradas."


class OsmFootRouter:
    """Cliente liviano para OSRM peatonal abierto (OpenStreetMap) + Nominatim CABA."""

    def __init__(self) -> None:
        self._ssl_ctx = ssl.create_default_context(cafile=certifi.where())

    async def _query_osrm(self, waypoints: list[tuple[float, float]]) -> Optional[tuple[dict, str]]:
        coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in waypoints)
        params = "?overview=full&geometries=geojson&steps=true"

        async with httpx.AsyncClient(timeout=3.0, verify=self._ssl_ctx) as client:
            for base in OSM_FOOT_ENDPOINTS:
                try:
                    resp = await client.get(
                        f"{base}/{coord_str}{params}",
                        headers={"User-Agent": "SendaRunningCABA/2.0 (UTN-FRBA)"},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    if data.get("code") == "Ok" and data.get("routes"):
                        return data["routes"][0], base
                except Exception as exc:
                    logger.warning("OSRM foot endpoint %s failed: %s", base, exc)
        return None

    async def compute_street_snapped_loop(
        self,
        *,
        start_lat: float,
        start_lon: float,
        target_km: float,
        require_elevation: bool,
        avoid_crowd: bool,
        high_wind: bool,
        solar: SolarState,
        cloud_cover_pct: int,
        alternative_index: int = 0,
    ) -> Optional[SnappedOsmRoute]:
        anchor, anchor_dist = _select_best_anchor(
            start_lat, start_lon, target_km, require_elevation, avoid_crowd, high_wind
        )

        # Radio inicial calibrado a la grilla urbana (perímetro real ≈ 7.8 × radius_m)
        target_m = target_km * 1000.0
        radius_m = max(140.0, min(4200.0, target_m / 7.8))
        start_zone = find_violated_zone(start_lat, start_lon)
        start_zone_id = start_zone.zone_id if start_zone else None

        # Pre-ordenamos 6 rumbos priorizando los que maximizan distancia a zonas excluidas (1er intento ya seguro!)
        candidate_rots = [0.0, 45.0, -45.0, 95.0, -95.0, 180.0]
        scored_candidates = []
        for rot in candidate_rots:
            wps = _build_loop_waypoints(
                start_lat,
                start_lon,
                radius_m,
                anchor,
                anchor_dist,
                bearing_offset_deg=rot,
                allow_ring=(alternative_index == 0),
            )
            safety_dist = _score_waypoints_safety(wps)
            # Preferimos levemente rot=0 si ya está bien lejos (> 350 m) de toda zona excluida
            priority = safety_dist + (250.0 if (rot == 0.0 and safety_dist >= 350.0) else 0.0)
            scored_candidates.append((priority, rot, wps))
        scored_candidates.sort(key=lambda x: x[0], reverse=True)

        # Si el usuario pidió una ruta alternativa (1, 2...), rotamos el orden entre los 3 mejores rumbos seguros
        if alternative_index > 0 and len(scored_candidates) >= 3:
            top_safe = scored_candidates[:3]
            shift = alternative_index % len(top_safe)
            scored_candidates = top_safe[shift:] + top_safe[:shift] + scored_candidates[3:]

        chosen_route_obj = None
        chosen_router_url = ""
        chosen_coords: list[list[float]] = []
        chosen_safe = False
        chosen_rot = 0.0
        avoided_list: list[str] = []

        for _, rot_deg, waypoints in scored_candidates[:5]:
            result = await self._query_osrm(waypoints)
            if not result:
                continue

            cand_obj, cand_url = result
            cand_raw = cand_obj["geometry"]["coordinates"]
            if len(cand_raw) < 4:
                continue
            cand_coords = [[round(pt[1], 6), round(pt[0], 6)] for pt in cand_raw]
            cand_streets = [
                (step.get("name") or "").strip()
                for leg in cand_obj.get("legs", [])
                for step in leg.get("steps", [])
                if (step.get("name") or "").strip()
            ]
            is_safe, violations = audit_route_safety(cand_coords, cand_streets, allow_start_zone_id=start_zone_id)

            if is_safe:
                chosen_route_obj = cand_obj
                chosen_router_url = cand_url
                chosen_coords = cand_coords
                chosen_safe = True
                chosen_rot = rot_deg
                break
            else:
                avoided_list.extend(v for v in violations if v not in avoided_list)
                if chosen_route_obj is None:
                    chosen_route_obj, chosen_router_url, chosen_coords, chosen_rot = (
                        cand_obj,
                        cand_url,
                        cand_coords,
                        rot_deg,
                    )

        if chosen_route_obj is None:
            return None

        route_obj = chosen_route_obj
        router_url = chosen_router_url
        coords = chosen_coords
        actual_m = float(route_obj.get("distance", 0.0))

        # Calibración proporcional iterativa (hasta 3 pasos, tolerancia ±6%) manteniendo el rumbo seguro
        cur_radius = radius_m
        cal_rot = chosen_rot
        last_dist = actual_m
        for _ in range(3):
            if not chosen_safe or last_dist <= 150.0:
                break
            rel_err = abs(actual_m - target_m) / target_m
            if rel_err <= 0.06:
                break
            scale = max(0.45, min(1.85, target_m / last_dist))
            cur_radius = max(110.0, min(5000.0, cur_radius * scale))
            waypoints_cal = _build_loop_waypoints(
                start_lat,
                start_lon,
                cur_radius,
                anchor,
                anchor_dist,
                bearing_offset_deg=cal_rot,
                lock_apex_to_anchor=False,
                allow_ring=False,
            )
            res_cal = await self._query_osrm(waypoints_cal)
            if not res_cal:
                break
            c_obj, c_url = res_cal
            c_raw = c_obj["geometry"]["coordinates"]
            if len(c_raw) < 4:
                break
            c_coords = [[round(pt[1], 6), round(pt[0], 6)] for pt in c_raw]
            c_streets = [
                (s.get("name") or "").strip()
                for leg in c_obj.get("legs", [])
                for s in leg.get("steps", [])
                if (s.get("name") or "").strip()
            ]
            c_safe, _ = audit_route_safety(c_coords, c_streets, allow_start_zone_id=start_zone_id)
            c_dist = float(c_obj.get("distance", 0.0))
            last_dist = c_dist if c_dist > 150.0 else last_dist
            if c_safe and abs(c_dist - target_m) < abs(actual_m - target_m):
                route_obj, router_url, coords, actual_m = c_obj, c_url, c_coords, c_dist
            elif not c_safe:
                cal_rot = (cal_rot + 30.0) % 360.0

        # Extraer calles reales, calcular sombra bioclimática S(e, t) y mezcla de superficies
        surface_meters: dict[str, float] = {}
        weighted_shade = 0.0
        weighted_trees = 0.0
        total_step_m = 0.0
        streets_seen: list[str] = []
        segments: list[RoutePoint] = []

        for leg in route_obj.get("legs", []):
            for step in leg.get("steps", []):
                step_dist = float(step.get("distance", 0.0))
                if step_dist < 5.0:
                    continue
                st_name = (step.get("name") or "").strip() or "Sendero peatonal"
                loc = step.get("maneuver", {}).get("location")
                if not loc or len(loc) < 2:
                    continue
                s_lon, s_lat = float(loc[0]), float(loc[1])
                bearing = float(step.get("maneuver", {}).get("bearing_after", 90.0))

                tree_dens, surf, is_park = _estimate_local_tree_density(s_lat, s_lon, st_name)
                shade = estimate_edge_shade(
                    tree_density=tree_dens,
                    street_bearing_deg=bearing,
                    solar=solar,
                    cloud_cover_pct=cloud_cover_pct,
                    is_park_canopy=is_park,
                )

                surface_meters[surf] = surface_meters.get(surf, 0.0) + step_dist
                weighted_shade += shade * step_dist
                weighted_trees += tree_dens * step_dist
                total_step_m += step_dist

                if st_name != "Sendero peatonal" and st_name not in streets_seen:
                    streets_seen.append(st_name)

                segments.append(
                    RoutePoint(
                        lat=round(s_lat, 6),
                        lon=round(s_lon, 6),
                        shade=shade,
                        surface=surf,
                        street=st_name,
                    )
                )

        denom = max(1.0, total_step_m)
        shade_pct = int(round((weighted_shade / denom) * 100))
        tree_pct = int(round((weighted_trees / denom) * 100))

        label_es = {
            "COMPACTED_EARTH": "Tierra compactada / Parque",
            "RUBBER": "Senda aeróbica / Caucho",
            "ASPHALT": "Vereda / Asfalto arbolado",
        }
        sorted_surfs = sorted(surface_meters.items(), key=lambda kv: kv[1], reverse=True)
        mix_parts = [
            f"{label_es.get(k, k)} ({int(round((m / denom) * 100))}%)"
            for k, m in sorted_surfs[:2]
            if int(round((m / denom) * 100)) > 0
        ]
        surface_mix = " / ".join(mix_parts) or "Vereda arbolada (100%)"

        # Desnivel acumulado estimado por micro-topografía CABA (barrancas + distancia)
        base_gain_per_km = 11.5 if require_elevation else 6.0
        if anchor and anchor.elevation_m >= 24.0:
            base_gain_per_km += 4.5
        elevation_gain = int(round((actual_m / 1000.0) * base_gain_per_km))

        # Si no hubo ancla local en el catálogo, nombrar con las calles principales reales del lugar
        if anchor:
            anchor_label = anchor.name
        elif streets_seen:
            anchor_label = f"Circuito Local ({streets_seen[0]})"
        else:
            anchor_label = "Circuito Peatonal Local"

        if avoided_list and chosen_safe:
            safety_note = f"Desvío de seguridad aplicado: evitó {', '.join(avoided_list[:2])}."
        elif chosen_safe:
            safety_note = "Ruta segura verificada: evita cementerios, villas y vías cerradas."
        else:
            safety_note = "Precaución: revisá el trazado en zonas linderas antes de iniciar."

        return SnappedOsmRoute(
            coordinates=coords,
            segments=segments[:28],
            exact_distance_km=round(actual_m / 1000.0, 2),
            elevation_gain_m=elevation_gain,
            shade_coverage_pct=min(98, max(15, shade_pct)),
            tree_lined_ratio_pct=min(98, max(20, tree_pct)),
            surface_mix=surface_mix,
            street_summary=streets_seen[:8],
            anchor_name=anchor_label,
            router_source="OSM-OSRM-Foot" if "openstreetmap.de" in router_url else "OSRM-Foot",
            safety_verified=chosen_safe,
            safety_note=safety_note,
        )

    async def geocode_argentina(self, query: str) -> list[dict]:
        """Geocodificación gratuita en toda la República Argentina vía OpenStreetMap Nominatim."""
        clean_q = query.strip()
        if len(clean_q) < 3:
            return []
        params = {
            "q": clean_q,
            "countrycodes": "ar",
            "format": "json",
            "limit": 6,
            "addressdetails": 1,
        }
        try:
            async with httpx.AsyncClient(timeout=4.0, verify=self._ssl_ctx) as client:
                resp = await client.get(
                    NOMINATIM_SEARCH_URL,
                    params=params,
                    headers={"User-Agent": "SendaRunningAR/2.0 (UTN-FRBA)"},
                )
                resp.raise_for_status()
                items = resp.json()
            results = []
            for it in items:
                lat = float(it["lat"])
                lon = float(it["lon"])
                if -55.5 <= lat <= -21.5 and -74.0 <= lon <= -53.0:
                    parts = [p.strip() for p in str(it.get("display_name", "")).split(",")]
                    short_name = ", ".join(parts[:3])
                    results.append({"label": short_name, "lat": round(lat, 6), "lon": round(lon, 6)})
            return results
        except Exception as exc:
            logger.warning("Nominatim geocode failed: %s", exc)
            return []
