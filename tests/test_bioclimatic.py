"""Tests del Motor de Ruteo Bioclimático Multivariable y Pre-Cómputo H3."""

from datetime import datetime

from app.schemas import Coords, RouteSuggestRequest, SmnWeather
from app.services.bioclimatic_engine import BioclimaticRoutingEngine
from app.services.solar_model import (
    BUENOS_AIRES_TZ,
    SOLAR_SLOTS,
    compute_solar_position,
    estimate_edge_shade,
)


def _hot_sunny_weather() -> SmnWeather:
    return SmnWeather(
        temp_c=31.0,
        feels_like_c=33.5,
        humidity_pct=68,
        wind_kmh=18.0,
        cloud_cover_pct=10,
        condition="Despejado",
        alert="YELLOW",
        source="SMN Test",
        weather_mode="LIVE",
        updated_at="2026-11-29T13:00:00-03:00",
    )


def test_solar_model_night_vs_midday():
    midday = compute_solar_position(datetime(2026, 11, 29, 13, 0, tzinfo=BUENOS_AIRES_TZ))
    night = compute_solar_position(datetime(2026, 11, 29, 22, 30, tzinfo=BUENOS_AIRES_TZ))

    assert midday.slot == "MEDIODIA_CENITAL"
    assert midday.elevation_deg > 50.0
    assert night.slot == "NOCHE"
    assert estimate_edge_shade(0.1, 90.0, night) == 1.0

    # A mediodía, una calle arbolada debe tener mucha más sombra que una sin árboles
    shaded = estimate_edge_shade(0.92, 90.0, midday, cloud_cover_pct=5, is_park_canopy=True)
    exposed = estimate_edge_shade(0.10, 0.0, midday, cloud_cover_pct=5, is_park_canopy=False)
    assert shaded > exposed + 0.5


def test_h3_precompute_and_geospatial_cache_hit():
    engine = BioclimaticRoutingEngine(geo_cache_ttl_sec=1800)
    weather = _hot_sunny_weather()
    stats = engine.precompute_all_quadrants(weather)

    assert stats["quadrants"] == 4
    assert stats["slots_per_quadrant"] == len(SOLAR_SLOTS)
    assert stats["layers_cached"] == 24
    assert stats["elapsed_ms"] < 200.0

    req = RouteSuggestRequest(
        user_id="usr_test_runner",
        start_coords=Coords(lat=-34.5665, lon=-58.4195),
        target_distance_km=7.0,
        require_elevation=False,
        prioritize_shade=True,
        timestamp="2026-11-29T16:30:00-03:00",
    )

    first = engine.suggest_route(req, weather)
    second = engine.suggest_route(req, weather)

    assert first.geo_cache_status == "PRECOMPUTED_MLD_HIT"
    assert second.geo_cache_status == "REDIS_GEO_HIT"
    assert first.routing_latency_ms < 50.0
    assert second.routing_latency_ms < 20.0
    assert first.shade_coverage_pct >= 75
    assert first.h3_quadrant == "87b8812a1ffffff"


def test_costanera_avoids_wind_and_sun_exposed_river_edge():
    engine = BioclimaticRoutingEngine()
    windy_hot = SmnWeather(
        temp_c=30.0,
        feels_like_c=32.0,
        humidity_pct=60,
        wind_kmh=38.0,
        cloud_cover_pct=5,
        condition="Despejado y ventoso",
        alert="YELLOW",
        source="SMN Test",
        weather_mode="LIVE",
        updated_at="2026-11-29T13:00:00-03:00",
    )
    engine.precompute_all_quadrants(windy_hot)

    req = RouteSuggestRequest(
        user_id="usr_costanera",
        start_coords=Coords(lat=-34.6095, lon=-58.3565),
        target_distance_km=6.0,
        prioritize_shade=True,
        timestamp="2026-11-29T13:00:00-03:00",
    )
    res = engine.suggest_route(req, windy_hot)
    streets = [s.street for s in res.segments]
    assert any("Sauces" in s for s in streets)
    assert not any("Abierto Río de la Plata" in s for s in streets)


def test_free_gps_loop_waypoints_for_arbitrary_caba_origin():
    from app.services.osm_foot_router import _build_loop_waypoints, _select_best_anchor

    # 1. Circuito corto (2 km) saliendo desde Parque Centenario -> anillo circular de 6 puntos alrededor del parque
    anchor_c, dist_c = _select_best_anchor(-34.6064, -58.4357, 2.0, False, False, False)
    assert anchor_c is not None and "Centenario" in anchor_c.name
    ring = _build_loop_waypoints(-34.6064, -58.4357, 320.0, anchor_c, dist_c)
    assert len(ring) == 6
    assert ring[0] == ring[-1] == (-34.6064, -58.4357)

    # 2. Usuario saliendo desde un punto libre en Belgrano (Av. Cabildo y Juramento)
    belgrano_lat, belgrano_lon = -34.5618, -58.4563
    anchor_b, dist_b = _select_best_anchor(belgrano_lat, belgrano_lon, 6.0, True, False, False)
    assert anchor_b is not None
    loop_b = _build_loop_waypoints(belgrano_lat, belgrano_lon, 850.0, anchor_b, dist_b)
    assert loop_b[0] == loop_b[-1] == (belgrano_lat, belgrano_lon)
    assert len(loop_b) >= 5

