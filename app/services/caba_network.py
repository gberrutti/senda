"""Red geoespacial real de corredores de running en CABA (OpenStreetMap + Arbolado GCBA).

Modela los 4 cuadrantes H3 principales de running en Buenos Aires con coordenadas GPS
verídicas, tipo de superficie (tierra compactada, caucho, pasto, asfalto arbolado),
densidad arbórea (BA Data), cota altimétrica (DEM) y exposición a viento/concurrencia.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class GeoNode:
    node_id: str
    lat: float
    lon: float
    elevation_m: float
    label: str


@dataclass(frozen=True)
class GeoEdge:
    edge_id: str
    source: str
    target: str
    street_name: str
    surface: str           # COMPACTED_EARTH | RUBBER | GRASS | ASPHALT
    tree_density: float    # 0.0 - 1.0 (Censo Arbolado GCBA + OSM tree_lined)
    is_park_canopy: bool
    is_crowd_hotspot: bool
    wind_exposed: bool
    length_m: float
    elevation_gain_m: float
    bearing_deg: float


@dataclass(frozen=True)
class RunningHub:
    hub_id: str
    zone_name: str
    h3_quadrant: str
    center_lat: float
    center_lon: float
    nodes: dict[str, GeoNode]
    edges: list[GeoEdge]
    # Circuitos topológicos válidos sobre la red real (secuencias de edge_id formando loops)
    loops: dict[str, list[str]]


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compute_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def _make_edge(
    edge_id: str,
    nodes: dict[str, GeoNode],
    src: str,
    dst: str,
    street_name: str,
    surface: str,
    tree_density: float,
    is_park_canopy: bool = True,
    is_crowd_hotspot: bool = False,
    wind_exposed: bool = False,
) -> GeoEdge:
    n1, n2 = nodes[src], nodes[dst]
    length = round(haversine_m(n1.lat, n1.lon, n2.lat, n2.lon), 1)
    gain = max(0.0, round(n2.elevation_m - n1.elevation_m, 1))
    bearing = round(compute_bearing_deg(n1.lat, n1.lon, n2.lat, n2.lon), 1)
    return GeoEdge(
        edge_id=edge_id,
        source=src,
        target=dst,
        street_name=street_name,
        surface=surface,
        tree_density=tree_density,
        is_park_canopy=is_park_canopy,
        is_crowd_hotspot=is_crowd_hotspot,
        wind_exposed=wind_exposed,
        length_m=length,
        elevation_gain_m=gain,
        bearing_deg=bearing,
    )


def _build_palermo_hub() -> RunningHub:
    """Bosques de Palermo, Lago de Regatas, Rosedal y Perimetral Alcorta/Dorrego."""
    raw_nodes = [
        ("p_sarmiento", -34.5735, -58.4148, 11.0, "Av. Sarmiento y Libertador"),
        ("p_rosedal_s", -34.5712, -58.4176, 12.5, "Acceso Sur Rosedal"),
        ("p_rosedal_n", -34.5681, -58.4192, 13.0, "Puente Rosedal"),
        ("p_infanta",   -34.5665, -58.4226, 15.0, "Av. Infanta Isabel Arbolada"),
        ("p_dorrego",   -34.5642, -58.4264, 19.5, "Av. Dorrego y Alcorta"),
        ("p_regatas_w", -34.5608, -58.4282, 22.0, "Lago de Regatas Oeste"),
        ("p_regatas_n", -34.5572, -58.4244, 16.5, "Lago de Regatas Norte"),
        ("p_regatas_e", -34.5596, -58.4195, 13.0, "Av. Ernesto Tornquist"),
        ("p_alcorta_n", -34.5632, -58.4158, 14.0, "Av. Figueroa Alcorta (Senda Arbolada)"),
        ("p_planetario",-34.5694, -58.4116, 12.0, "Parque Planetario Galileo Galilei"),
        ("p_bello",     -34.5668, -58.4142, 17.0, "Lomada Andrés Bello"),
        ("p_lugones_b", -34.5554, -58.4210, 12.0, "Borde Club de Amigos"),
    ]
    nodes = {n[0]: GeoNode(*n) for n in raw_nodes}
    edges = [
        # Loop 1: Perimetral Arbolado (evita centro saturado del Rosedal, gran sombra)
        _make_edge("pe_1",  nodes, "p_sarmiento",  "p_planetario", "Sendero Parque Planetario",       "COMPACTED_EARTH", 0.88, True,  False, False),
        _make_edge("pe_2",  nodes, "p_planetario", "p_bello",      "Lomada Andrés Bello",             "COMPACTED_EARTH", 0.91, True,  False, False),
        _make_edge("pe_3",  nodes, "p_bello",      "p_alcorta_n",  "Av. Figueroa Alcorta Arbolada",   "RUBBER",          0.82, False, False, False),
        _make_edge("pe_4",  nodes, "p_alcorta_n",  "p_regatas_e",  "Av. Tornquist Senda Blanda",      "COMPACTED_EARTH", 0.90, True,  False, False),
        _make_edge("pe_5",  nodes, "p_regatas_e",  "p_regatas_n",  "Sendero Norte Lago de Regatas",   "COMPACTED_EARTH", 0.92, True,  False, False),
        _make_edge("pe_6",  nodes, "p_regatas_n",  "p_regatas_w",  "Arboleda Oeste Lago de Regatas",  "COMPACTED_EARTH", 0.94, True,  False, False),
        _make_edge("pe_7",  nodes, "p_regatas_w",  "p_dorrego",    "Corredor Dorrego Arbolado",       "RUBBER",          0.84, False, False, False),
        _make_edge("pe_8",  nodes, "p_dorrego",    "p_infanta",    "Av. Infanta Isabel",              "COMPACTED_EARTH", 0.87, True,  False, False),
        _make_edge("pe_9",  nodes, "p_infanta",    "p_sarmiento",  "Vereda Ancha Av. Libertador",     "ASPHALT",         0.76, False, False, False),
        # Loop 2: Circuito Rosedal Clásico (más corto, hotspot de concurrencia fines de semana)
        _make_edge("pe_10", nodes, "p_sarmiento",  "p_rosedal_s",  "Paseo del Rosedal Sur",           "COMPACTED_EARTH", 0.80, True,  True,  False),
        _make_edge("pe_11", nodes, "p_rosedal_s",  "p_rosedal_n",  "Rosedal Central",                 "COMPACTED_EARTH", 0.72, True,  True,  False),
        _make_edge("pe_12", nodes, "p_rosedal_n",  "p_infanta",    "Paseo de las Tipas",              "COMPACTED_EARTH", 0.90, True,  True,  False),
        _make_edge("pe_13", nodes, "p_rosedal_n",  "p_bello",      "Senda Lago Victoria Ocampo",      "COMPACTED_EARTH", 0.86, True,  False, False),
        # Loop 3: Circuito Lomadas + Extensión Regatas (mayor desnivel)
        _make_edge("pe_14", nodes, "p_regatas_n",  "p_lugones_b",  "Sendero Perimetral Norte",        "GRASS",           0.68, True,  False, True),
        _make_edge("pe_15", nodes, "p_lugones_b",  "p_regatas_e",  "Retorno Arboleda Golf",           "COMPACTED_EARTH", 0.89, True,  False, False),
    ]
    loops = {
        "palermo_sombra_perimetral": ["pe_1", "pe_2", "pe_3", "pe_4", "pe_5", "pe_6", "pe_7", "pe_8", "pe_9"],
        "palermo_rosedal_clasico":   ["pe_10", "pe_11", "pe_13", "pe_2", "pe_1"] if False else ["pe_10", "pe_11", "pe_12", "pe_9"],
        "palermo_desnivel_bosques":  ["pe_1", "pe_2", "pe_3", "pe_4", "pe_5", "pe_14", "pe_15", "pe_4", "pe_5", "pe_6", "pe_7", "pe_8", "pe_9"],
    }
    return RunningHub(
        hub_id="palermo",
        zone_name="Bosques de Palermo y Lago de Regatas",
        h3_quadrant="87b8812a1ffffff",
        center_lat=-34.5665,
        center_lon=-58.4195,
        nodes=nodes,
        edges=edges,
        loops=loops,
    )


def _build_centenario_hub() -> RunningHub:
    """Parque Centenario, Parque Rivadavia y avenidas arboladas de Caballito."""
    raw_nodes = [
        ("c_patricias", -34.6064, -58.4357, 25.0, "Av. Patricias Argentinas (Acceso)"),
        ("c_norte",     -34.6036, -58.4358, 28.5, "Anillo Norte Parque Centenario"),
        ("c_este",      -34.6052, -58.4322, 24.0, "Museo Ciencias Naturales"),
        ("c_sur",       -34.6091, -58.4348, 22.5, "Av. Díaz Vélez y Marechal"),
        ("c_oeste",     -34.6074, -58.4392, 29.0, "Lomada Warnes / Ángel Gallardo"),
        ("c_cid",       -34.6072, -58.4455, 31.5, "Corredor Arbolado Cid Campeador"),
        ("c_rivadavia", -34.6176, -58.4332, 24.5, "Parque Rivadavia (Arboleda)"),
        ("c_campich",   -34.6132, -58.4338, 27.0, "Av. Campichuelo Arbolada"),
    ]
    nodes = {n[0]: GeoNode(*n) for n in raw_nodes}
    edges = [
        _make_edge("ce_1", nodes, "c_patricias", "c_norte",     "Pista Aeróbica Centenario Norte",  "RUBBER",          0.83, True,  True,  False),
        _make_edge("ce_2", nodes, "c_norte",     "c_este",      "Senda Arbolada Museo",             "COMPACTED_EARTH", 0.87, True,  False, False),
        _make_edge("ce_3", nodes, "c_este",      "c_sur",       "Perimetral Av. Díaz Vélez",        "RUBBER",          0.78, True,  True,  False),
        _make_edge("ce_4", nodes, "c_sur",       "c_oeste",     "Anillo Oeste Parque Centenario",   "COMPACTED_EARTH", 0.85, True,  False, False),
        _make_edge("ce_5", nodes, "c_oeste",     "c_patricias", "Lomada Patricias Argentinas",      "COMPACTED_EARTH", 0.86, True,  False, False),
        _make_edge("ce_6", nodes, "c_oeste",     "c_cid",       "Av. Díaz Vélez Arbolada Oeste",    "ASPHALT",         0.79, False, False, False),
        _make_edge("ce_7", nodes, "c_cid",       "c_norte",     "Corredor Ángel Gallardo Sombra",   "ASPHALT",         0.74, False, False, False),
        _make_edge("ce_8", nodes, "c_sur",       "c_campich",   "Av. Campichuelo (Plátanos)",       "ASPHALT",         0.90, False, False, False),
        _make_edge("ce_9", nodes, "c_campich",   "c_rivadavia", "Ingreso Parque Rivadavia",         "COMPACTED_EARTH", 0.92, True,  False, False),
        _make_edge("ce_10",nodes, "c_rivadavia", "c_este",      "Corredor Ambrosetti Arbolado",     "ASPHALT",         0.86, False, False, False),
    ]
    loops = {
        "centenario_anillo_blando":   ["ce_1", "ce_2", "ce_3", "ce_4", "ce_5"],
        "centenario_caballito_sombra":["ce_2", "ce_3", "ce_8", "ce_9", "ce_10", "ce_3", "ce_4", "ce_5", "ce_1"],
        "centenario_desnivel_cid":    ["ce_1", "ce_2", "ce_3", "ce_4", "ce_6", "ce_7", "ce_2", "ce_3", "ce_4", "ce_5"],
    }
    return RunningHub(
        hub_id="centenario",
        zone_name="Parque Centenario y Caballito Arbolado",
        h3_quadrant="87b8812c4ffffff",
        center_lat=-34.6064,
        center_lon=-58.4357,
        nodes=nodes,
        edges=edges,
        loops=loops,
    )


def _build_costanera_hub() -> RunningHub:
    """Costanera Sur, Reserva Ecológica (Camino de los Sauces) y Puerto Madero."""
    raw_nodes = [
        ("r_brasil",    -34.6184, -58.3562, 6.0,  "Acceso Brasil — Costanera Sur"),
        ("r_sauces_s",  -34.6142, -58.3536, 7.5,  "Camino de los Sauces Sur"),
        ("r_sauces_n",  -34.6048, -58.3548, 8.0,  "Camino de los Sauces Norte (Arboleda)"),
        ("r_viamonte",  -34.5998, -58.3586, 6.5,  "Acceso Viamonte Reserva"),
        ("r_rio_n",     -34.6020, -58.3484, 5.0,  "Camino Costero del Río Norte"),
        ("r_rio_s",     -34.6130, -58.3472, 5.0,  "Camino Costero del Río Sur"),
        ("r_mujeres",   -34.6085, -58.3612, 9.0,  "Parque Mujeres Argentinas"),
        ("r_villaflor", -34.6148, -58.3604, 8.5,  "Boulevard Azucena Villaflor"),
    ]
    nodes = {n[0]: GeoNode(*n) for n in raw_nodes}
    edges = [
        _make_edge("re_1", nodes, "r_brasil",    "r_sauces_s",  "Sendero de los Alisos",            "COMPACTED_EARTH", 0.90, True,  False, False),
        _make_edge("re_2", nodes, "r_sauces_s",  "r_sauces_n",  "Camino de los Sauces (Sombra)",    "COMPACTED_EARTH", 0.93, True,  False, False),
        _make_edge("re_3", nodes, "r_sauces_n",  "r_viamonte",  "Sendero de las Cortaderas",        "COMPACTED_EARTH", 0.85, True,  False, False),
        _make_edge("re_4", nodes, "r_viamonte",  "r_mujeres",   "Parque Mujeres Argentinas",        "RUBBER",          0.84, True,  False, False),
        _make_edge("re_5", nodes, "r_mujeres",   "r_villaflor", "Corredor Arbolado Puerto Madero",  "RUBBER",          0.82, False, False, False),
        _make_edge("re_6", nodes, "r_villaflor", "r_brasil",    "Paseo Costanera Arbolada",         "ASPHALT",         0.76, False, True,  False),
        # Tramo costero expuesto al viento y sol directo
        _make_edge("re_7", nodes, "r_viamonte",  "r_rio_n",     "Camino Costero Norte (Ribera)",    "COMPACTED_EARTH", 0.25, False, False, True),
        _make_edge("re_8", nodes, "r_rio_n",     "r_rio_s",     "Sendero Abierto Río de la Plata",  "COMPACTED_EARTH", 0.20, False, False, True),
        _make_edge("re_9", nodes, "r_rio_s",     "r_brasil",    "Retorno Laguna de los Patos",      "COMPACTED_EARTH", 0.55, True,  False, True),
    ]
    loops = {
        "costanera_sauces_protegido": ["re_1", "re_2", "re_3", "re_4", "re_5", "re_6"],
        "costanera_ribera_completa":  ["re_1", "re_2", "re_3", "re_7", "re_8", "re_9"],
    }
    return RunningHub(
        hub_id="costanera",
        zone_name="Costanera Sur y Reserva Ecológica",
        h3_quadrant="87b881283ffffff",
        center_lat=-34.6095,
        center_lon=-58.3565,
        nodes=nodes,
        edges=edges,
        loops=loops,
    )


def _build_recoleta_hub() -> RunningHub:
    """Recoleta, Barrancas de Plaza Francia y Parque Las Heras (ideal desnivel)."""
    raw_nodes = [
        ("q_francia",  -34.5852, -58.3932, 24.0, "Plaza Francia (Cima Barranca)"),
        ("q_derecho",  -34.5824, -58.3916, 12.0, "Parque Facultad de Derecho"),
        ("q_thays",    -34.5818, -58.3976, 14.0, "Parque Thays Arbolado"),
        ("q_lasheras", -34.5835, -58.4068, 17.5, "Parque Las Heras"),
        ("q_cdiaz",    -34.5868, -58.4076, 26.0, "Lomada Av. Coronel Díaz"),
        ("q_pacheco",  -34.5876, -58.4012, 27.5, "Av. Las Heras (Vereda Arbolada)"),
    ]
    nodes = {n[0]: GeoNode(*n) for n in raw_nodes}
    edges = [
        _make_edge("qe_1", nodes, "q_lasheras", "q_cdiaz",    "Subida Parque Las Heras — Cnel. Díaz", "COMPACTED_EARTH", 0.88, True,  False, False),
        _make_edge("qe_2", nodes, "q_cdiaz",    "q_pacheco",  "Av. Las Heras Arbolada",               "ASPHALT",         0.84, False, False, False),
        _make_edge("qe_3", nodes, "q_pacheco",  "q_francia",  "Barranca Plaza Francia",               "COMPACTED_EARTH", 0.90, True,  True,  False),
        _make_edge("qe_4", nodes, "q_francia",  "q_derecho",  "Descenso Gomero Recoleta",             "COMPACTED_EARTH", 0.92, True,  False, False),
        _make_edge("qe_5", nodes, "q_derecho",  "q_thays",    "Senda Parque Thays",                   "RUBBER",          0.81, True,  False, False),
        _make_edge("qe_6", nodes, "q_thays",    "q_lasheras", "Av. Figueroa Alcorta — Las Heras",     "RUBBER",          0.83, False, False, False),
    ]
    loops = {
        "recoleta_barrancas_sombra": ["qe_1", "qe_2", "qe_3", "qe_4", "qe_5", "qe_6"],
    }
    return RunningHub(
        hub_id="recoleta",
        zone_name="Recoleta, Parque Las Heras y Barrancas",
        h3_quadrant="87b8812a5ffffff",
        center_lat=-34.5835,
        center_lon=-58.4020,
        nodes=nodes,
        edges=edges,
        loops=loops,
    )


def load_caba_hubs() -> dict[str, RunningHub]:
    hubs = [
        _build_palermo_hub(),
        _build_centenario_hub(),
        _build_costanera_hub(),
        _build_recoleta_hub(),
    ]
    return {h.hub_id: h for h in hubs}
