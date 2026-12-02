"""Tests de Autenticación (PBKDF2-SHA256 + JWT HS256) y Aislamiento de Tenancy OWASP API1."""

from fastapi.testclient import TestClient

from app.auth import create_access_token, decode_access_token, hash_password, verify_password
from app.main import app


def test_pbkdf2_password_hashing_and_jwt_integrity():
    h = hash_password("MiClaveSegura123")
    assert h.startswith("pbkdf2_sha256$")
    assert verify_password("MiClaveSegura123", h) is True
    assert verify_password("ClaveIncorrecta", h) is False

    token = create_access_token(
        user_id="usr_abc123",
        email="gigi@example.com",
        full_name="Giselle",
        secret="secret-test-key",
    )
    claims = decode_access_token(token, "secret-test-key")
    assert claims is not None
    assert claims["sub"] == "usr_abc123"
    # Token manipulado o con clave distinta debe rechazarse
    assert decode_access_token(token, "wrong-secret") is None
    assert decode_access_token(token + "tamper", "secret-test-key") is None


def test_register_login_and_jwt_tenancy_enforcement():
    with TestClient(app) as client:
        # 1. Registrar usuario nuevo
        reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": "corredora_test@senda.ar",
                "password": "senda2026password",
                "full_name": "Giselle Test",
                "runner_level": "intermedio",
            },
        )
        assert reg.status_code in (200, 409)
        if reg.status_code == 200:
            token = reg.json()["access_token"]
            uid = reg.json()["user"]["user_id"]
        else:
            # Si ya existía en DB local, hacemos login
            log = client.post(
                "/api/v1/auth/login",
                json={"email": "corredora_test@senda.ar", "password": "senda2026password"},
            )
            assert log.status_code == 200
            token = log.json()["access_token"]
            uid = log.json()["user"]["user_id"]

        # 2. Verificar /auth/me con Bearer JWT
        me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["user_id"] == uid

        # 3. Token inválido debe devolver HTTP 401
        bad = client.get("/api/v1/sessions", headers={"Authorization": "Bearer token.falso.123"})
        assert bad.status_code == 401

        # 4. Guardar sesión intentando suplantar otro user_id en el JSON -> el JWT manda (OWASP API1)
        save = client.post(
            "/api/v1/sessions/complete",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "user_id": "usr_suplantado_999",
                "route_id": "rt_palermo_jwt",
                "zone_name": "Bosques de Palermo",
                "distance_km": 5.2,
                "duration_sec": 1650,
                "avg_pace_min_km": "05:17",
                "elevation_gain_m": 25,
                "shade_coverage_pct": 88,
                "rpe_score": 3,
                "obfuscation_applied_m": 250,
                "trimmed_points_count": 3,
            },
        )
        assert save.status_code == 200

        # La sesión quedó guardada bajo el uid real del JWT, NO bajo usr_suplantado_999
        mine = client.get("/api/v1/sessions", headers={"Authorization": f"Bearer {token}"})
        assert mine.status_code == 200
        assert all(item["user_id"] == uid for item in mine.json())
        assert len(mine.json()) >= 1
