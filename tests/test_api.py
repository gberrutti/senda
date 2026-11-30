"""Tests end-to-end de la API REST FastAPI de Senda."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_and_quadrants_endpoints():
    with TestClient(app) as client:
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        q = client.get("/api/v1/quadrants")
        assert q.status_code == 200
        body = q.json()
        assert body["cached_weight_layers"] == 24
        assert len(body["quadrants"]) == 4


def test_route_suggest_and_session_tenancy_isolation():
    with TestClient(app) as client:
        req_body = {
            "user_id": "usr_test_e2e",
            "start_coords": {"lat": -34.5835, "lon": -58.4068},
            "target_distance_km": 8.5,
            "require_elevation": True,
            "prioritize_shade": True,
            "preferred_surfaces": ["COMPACTED_EARTH", "RUBBER"],
            "runner_level": "intermedio",
            "timestamp": "2026-11-29T16:30:00-03:00",
        }
        r1 = client.post("/api/v1/routes/suggest", json=req_body)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["exact_distance_km"] > 0
        assert d1["shade_coverage_pct"] >= 50
        assert d1["routing_latency_ms"] < 150
        assert len(d1["coordinates"]) >= 4

        # Segunda llamada idéntica debe golpear caché geoespacial
        r2 = client.post("/api/v1/routes/suggest", json=req_body)
        assert r2.status_code == 200
        assert r2.json()["geo_cache_status"] == "REDIS_GEO_HIT"

        # Guardar sesión ofuscada >= 250 m
        s_resp = client.post(
            "/api/v1/sessions/complete",
            json={
                "user_id": "usr_test_e2e",
                "route_id": d1["route_id"],
                "zone_name": d1["zone_name"],
                "distance_km": 8.5,
                "duration_sec": 2640,
                "avg_pace_min_km": "05:11",
                "elevation_gain_m": d1["elevation_gain_m"],
                "shade_coverage_pct": d1["shade_coverage_pct"],
                "rpe_score": 3,
                "obfuscation_applied_m": 250,
                "trimmed_points_count": 4,
            },
        )
        assert s_resp.status_code == 200
        assert "Ley 25.326" in s_resp.json()["privacy_compliance"]

        # Verificar aislamiento de Tenancy: otro usuario no ve sesiones de usr_test_e2e
        own = client.get("/api/v1/sessions", params={"user_id": "usr_test_e2e"})
        other = client.get("/api/v1/sessions", params={"user_id": "usr_otro_distinto"})
        assert own.status_code == 200 and len(own.json()) >= 1
        assert other.status_code == 200 and len(other.json()) == 0

        # Verificar telemetría de silicio
        tel = client.get("/api/v1/telemetry")
        assert tel.status_code == 200
        assert tel.json()["metrics"]["total_route_requests"] >= 2


def test_out_of_argentina_coords_rejected():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/routes/suggest",
            json={
                "user_id": "usr_test_bad",
                "start_coords": {"lat": 40.7128, "lon": -74.0060},  # Nueva York
                "target_distance_km": 5.0,
            },
        )
        assert r.status_code == 422


def test_misiones_local_route_never_redirects_to_palermo():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/routes/suggest",
            json={
                "user_id": "usr_amigo_misiones",
                "start_coords": {"lat": -27.3622, "lon": -55.8878},  # Posadas, Misiones
                "target_distance_km": 5.0,
                "prioritize_shade": True,
                "timestamp": "2026-11-29T17:00:00-03:00",
            },
        )
        assert r.status_code == 200
        body = r.json()
        # Debe quedar cerca de Posadas (-27.36, -55.88), jamás en Palermo (-34.56)
        first_lat, first_lon = body["coordinates"][0]
        assert -27.6 <= first_lat <= -27.1
        assert -56.1 <= first_lon <= -55.6
        assert "Palermo" not in body["zone_name"]
        assert body["h3_quadrant"].startswith("h3_ar_")


def test_alternative_route_index_accepted():
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/routes/suggest",
            json={
                "user_id": "usr_alt_test",
                "start_coords": {"lat": -34.6358, "lon": -58.4426},
                "target_distance_km": 6.0,
                "alternative_index": 2,
                "timestamp": "2026-11-29T17:00:00-03:00",
            },
        )
        assert r.status_code == 200
        assert r.json()["alternative_index"] == 2
