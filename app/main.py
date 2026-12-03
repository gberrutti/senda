"""Punto de entrada FastAPI — Monolito Modular Senda (API REST + Worker Batch H3 + PWA + Telemetría)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    create_access_token,
    decode_access_token,
    extract_bearer_token,
    generate_user_id,
    hash_password,
    resolve_jwt_secret,
    verify_password,
)
from app.config import get_settings
from app.database import DB_BACKEND, RunSessionORM, RunnerProfileORM, UserORM, get_db, init_db
from app.schemas import (
    AuthLoginRequest,
    AuthRegisterRequest,
    AuthTokenResponse,
    AuthUserPublic,
    RouteSuggestRequest,
    RouteSuggestResponse,
    SessionCompleteRequest,
    SessionCompleteResponse,
    SessionHistoryItem,
    SmnWeather,
)
from app.security import RateLimiter, contains_prompt_injection
from app.services.ai_prescriber import AiPrescriberService, compute_deterministic_pace_sec
from app.services.bioclimatic_engine import BioclimaticRoutingEngine
from app.services.osm_foot_router import OsmFootRouter
from app.services.solar_model import BUENOS_AIRES_TZ
from app.services.weather_smn import WeatherService
from app.telemetry import TelemetryCollector

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("senda.api")

settings = get_settings()
JWT_SECRET = resolve_jwt_secret(settings.jwt_secret)
weather_service = WeatherService(cache_ttl_sec=settings.weather_cache_ttl_sec)
routing_engine = BioclimaticRoutingEngine(geo_cache_ttl_sec=settings.geo_cache_ttl_sec)
osm_router = OsmFootRouter()
ai_prescriber = AiPrescriberService(settings=settings)
rate_limiter = RateLimiter(
    max_per_minute=settings.rate_limit_routes_per_minute,
    max_ai_per_day=settings.rate_limit_ai_per_day,
)
telemetry = TelemetryCollector(max_events=120)

STATIC_DIR = Path(__file__).parent / "static"
IS_SERVERLESS = bool(
    os.getenv("VERCEL")
    or os.getenv("VERCEL_ENV")
    or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
)

# Inicialización idempotente para compatibilidad serverless (Vercel)
try:
    init_db()
except Exception as _db_exc:
    logger.warning("Deferred init_db (%s)", _db_exc)


def _resolve_authenticated_user_id(request: Request, fallback_user_id: str) -> str:
    """Extrae user_id del JWT firmado cuando existe Bearer token (OWASP API1/BOLA)."""
    token = extract_bearer_token(request.headers.get("authorization"))
    if not token:
        return fallback_user_id
    claims = decode_access_token(token, JWT_SECRET)
    if not claims:
        raise HTTPException(status_code=401, detail="Sesión expirada o token inválido. Iniciá sesión nuevamente.")
    return str(claims["sub"])


async def _ensure_precompute_ready() -> None:
    """Asegura capas H3 precomputadas incluso en cold-start serverless (Vercel)."""
    if not routing_engine.weight_layers:
        weather = await weather_service.get_weather()
        routing_engine.precompute_all_quadrants(weather)


async def _periodic_precompute_worker(stop_event: asyncio.Event) -> None:
    """Paso 0 (Async): cada 30 min actualiza clima SMN y precalcula pesos bioclimáticos H3."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.weather_cache_ttl_sec)
            break
        except asyncio.TimeoutError:
            try:
                weather = await weather_service.get_weather(force_refresh=True)
                stats = routing_engine.precompute_all_quadrants(weather)
                logger.info("Batch H3 precompute refreshed: %s", json.dumps(stats))
            except Exception as exc:
                logger.error("Batch worker error (preserving previous cache): %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if IS_SERVERLESS:
        # En entornos serverless (Vercel) no lanzamos loops infinitos en background
        yield
        return

    weather = await weather_service.get_weather()
    stats = routing_engine.precompute_all_quadrants(weather)
    logger.info("Senda startup ready | weather=%s | precompute=%s", weather.source, json.dumps(stats))

    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(_periodic_precompute_worker(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Senda API — Ruteo Bioclimático para Running en Argentina",
    description=(
        "Plataforma híbrida de ruteo geoespacial adaptativo con pre-cómputo por cuadrantes H3 "
        "y franjas horarias solares, clima oficial SMN por estación cercana, exclusión de zonas "
        "inseguras/cementerios, privacidad On-Device (Ley 25.326) y prescripción con Gemini 3.5 Flash Lite."
    ),
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ==================== FRONTEND & DASHBOARD ====================

@app.get("/", include_in_schema=False)
async def serve_pwa():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/telemetry", include_in_schema=False)
async def serve_telemetry_dashboard():
    return FileResponse(STATIC_DIR / "telemetry.html")


# ==================== AUTENTICACIÓN (PBKDF2 + JWT HS256) ====================

@app.post("/api/v1/auth/register", response_model=AuthTokenResponse, tags=["Autenticación"])
async def register_user(payload: AuthRegisterRequest, db: Session = Depends(get_db)):
    """Crea una cuenta nueva de corredor con contraseña hasheada PBKDF2-SHA256 y devuelve JWT."""
    email_norm = payload.email.strip().lower()
    if contains_prompt_injection(payload.full_name) or contains_prompt_injection(email_norm):
        telemetry.record_owasp_block()
        raise HTTPException(status_code=400, detail="Datos rechazados por filtro de seguridad OWASP.")

    existing = db.query(UserORM).filter(UserORM.email == email_norm).first()
    if existing:
        raise HTTPException(
            status_code=409,
            detail="Ya existe una cuenta registrada con ese correo. Iniciá sesión con tu contraseña.",
        )

    uid = generate_user_id()
    user = UserORM(
        user_id=uid,
        email=email_norm,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        runner_level=payload.runner_level.value,
    )
    profile = RunnerProfileORM(
        user_id=uid,
        runner_level=payload.runner_level.value,
        privacy_radius_m=250,
    )
    db.add(user)
    db.add(profile)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Ya existe una cuenta registrada con ese correo. Iniciá sesión con tu contraseña.",
        )

    token = create_access_token(
        user_id=uid,
        email=user.email,
        full_name=user.full_name,
        secret=JWT_SECRET,
    )
    return AuthTokenResponse(
        access_token=token,
        user=AuthUserPublic(
            user_id=user.user_id,
            email=user.email,
            full_name=user.full_name,
            runner_level=user.runner_level,
        ),
    )


@app.post("/api/v1/auth/login", response_model=AuthTokenResponse, tags=["Autenticación"])
async def login_user(payload: AuthLoginRequest, db: Session = Depends(get_db)):
    """Valida credenciales con verificación en tiempo constante y emite JWT firmado."""
    email_norm = payload.email.strip().lower()
    user = db.query(UserORM).filter(UserORM.email == email_norm).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")

    token = create_access_token(
        user_id=user.user_id,
        email=user.email,
        full_name=user.full_name,
        secret=JWT_SECRET,
    )
    return AuthTokenResponse(
        access_token=token,
        user=AuthUserPublic(
            user_id=user.user_id,
            email=user.email,
            full_name=user.full_name,
            runner_level=user.runner_level,
        ),
    )


@app.post("/api/v1/auth/demo", response_model=AuthTokenResponse, tags=["Autenticación"])
async def demo_login():
    """Emite una sesión temporal de invitado para probar la app sin registrarse."""
    uid = generate_user_id()
    token = create_access_token(
        user_id=uid,
        email=f"{uid}@demo.senda.ar",
        full_name="Corredor Invitado",
        secret=JWT_SECRET,
    )
    return AuthTokenResponse(
        access_token=token,
        user=AuthUserPublic(
            user_id=uid,
            email=f"{uid}@demo.senda.ar",
            full_name="Corredor Invitado",
            runner_level="intermedio",
        ),
    )


@app.get("/api/v1/auth/me", response_model=AuthUserPublic, tags=["Autenticación"])
async def get_current_user(request: Request, db: Session = Depends(get_db)):
    """Devuelve el perfil del usuario autenticado desde el JWT."""
    token = extract_bearer_token(request.headers.get("authorization"))
    if not token:
        raise HTTPException(status_code=401, detail="Token de autenticación requerido.")
    claims = decode_access_token(token, JWT_SECRET)
    if not claims:
        raise HTTPException(status_code=401, detail="Token inválido o expirado.")

    user = db.query(UserORM).filter(UserORM.user_id == claims["sub"]).first()
    if user:
        return AuthUserPublic(
            user_id=user.user_id,
            email=user.email,
            full_name=user.full_name,
            runner_level=user.runner_level,
        )
    return AuthUserPublic(
        user_id=str(claims["sub"]),
        email=str(claims.get("email", "")),
        full_name=str(claims.get("name", "Corredor Invitado")),
        runner_level="intermedio",
    )


# ==================== API REST v1 ====================

@app.get("/api/v1/health", tags=["Sistema"])
async def health_check():
    await _ensure_precompute_ready()
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "db_backend": DB_BACKEND,
        "precompute_runs": routing_engine.precompute_runs,
        "last_precompute_ms": routing_engine.last_precompute_ms,
        "circuit_breaker": ai_prescriber.circuit_breaker.state,
    }


@app.get("/api/v1/weather", response_model=SmnWeather, tags=["Clima SMN"])
async def get_current_weather(
    lat: float = Query(default=-34.6037, ge=-55.5, le=-21.5),
    lon: float = Query(default=-58.3816, ge=-74.0, le=-53.0),
    refresh: bool = Query(default=False),
):
    return await weather_service.get_weather(lat=lat, lon=lon, force_refresh=refresh)


@app.get("/api/v1/geocode", tags=["Ruteo Bioclimático"])
async def geocode_address(q: str = Query(..., min_length=3, max_length=100)):
    """Busca cualquier calle, esquina, barrio, parque o ciudad en Argentina vía OpenStreetMap Nominatim."""
    if contains_prompt_injection(q):
        telemetry.record_owasp_block()
        raise HTTPException(status_code=400, detail="Consulta rechazada por filtro de seguridad OWASP LLM01.")
    results = await osm_router.geocode_argentina(q)
    return {"query": q, "results": results}


@app.get("/api/v1/quadrants", tags=["Motor Bioclimático"])
async def list_precomputed_quadrants():
    await _ensure_precompute_ready()
    return {
        "last_precompute_iso": routing_engine.last_precompute_iso,
        "last_precompute_ms": routing_engine.last_precompute_ms,
        "precompute_runs": routing_engine.precompute_runs,
        "cached_weight_layers": len(routing_engine.weight_layers),
        "cached_hot_routes": len(routing_engine.route_cache),
        "quadrants": routing_engine.get_quadrants_summary(),
    }


@app.post("/api/v1/admin/precompute", tags=["Motor Bioclimático"])
async def trigger_batch_precompute():
    """Dispara manualmente el Paso 0 (batch H3 + 6 franjas solares) para demostración técnica."""
    weather = await weather_service.get_weather(force_refresh=True)
    stats = routing_engine.precompute_all_quadrants(weather)
    return {"status": "refreshed", "weather": weather.model_dump(), "precompute": stats}


@app.post("/api/v1/routes/suggest", response_model=RouteSuggestResponse, tags=["Ruteo Bioclimático"])
async def suggest_route(
    payload: RouteSuggestRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    t_start = time.perf_counter()
    await _ensure_precompute_ready()

    # Si viene JWT firmado, el user_id efectivo SIEMPRE sale del token (OWASP API1)
    effective_user_id = _resolve_authenticated_user_id(request, payload.user_id)
    payload = payload.model_copy(update={"user_id": effective_user_id})

    # OWASP API4: Rate Limit por IP
    client_ip = request.client.host if request.client else "127.0.0.1"
    allowed_ip, _ = rate_limiter.check_ip_rate(client_ip)
    if not allowed_ip:
        telemetry.record_owasp_block()
        raise HTTPException(
            status_code=429,
            detail="Excediste el límite de solicitudes por minuto (OWASP API4). Esperá unos segundos e intentá nuevamente.",
        )

    # OWASP LLM01: Verificación defensiva adicional sobre identificadores
    if contains_prompt_injection(payload.user_id):
        telemetry.record_owasp_block()
        raise HTTPException(status_code=400, detail="Entrada rechazada por filtro de seguridad OWASP LLM01.")

    # Recuperar último RPE del perfil en DB si el usuario no lo envió explícitamente
    profile = db.query(RunnerProfileORM).filter(RunnerProfileORM.user_id == payload.user_id).first()
    if payload.last_rpe is None and profile and profile.last_rpe is not None:
        payload = payload.model_copy(update={"last_rpe": profile.last_rpe})

    # Paso 2: Clima SMN oficial de la estación más cercana al punto GPS del corredor
    weather = await weather_service.get_weather(
        lat=payload.start_coords.lat,
        lon=payload.start_coords.lon,
    )

    # Paso 3: Ruteo real sobre calles/senderos OSM desde el punto GPS exacto + Caché H3
    route = await routing_engine.suggest_route_async(payload, weather, osm_router)

    # Paso 4: Prescripción IA con cuota diaria por usuario + Context Caching + Circuit Breaker
    can_call_ai, _ = rate_limiter.can_use_ai(payload.user_id)
    ai_rx = await ai_prescriber.generate_prescription(
        route=route,
        req=payload,
        weather=weather,
        allow_live_ai=can_call_ai,
    )
    if ai_rx.source == "GEMINI_LIVE":
        rate_limiter.record_ai_call(payload.user_id)

    # Duración estimada consistente con el ritmo objetivo
    pace_sec = compute_deterministic_pace_sec(
        payload.runner_level.value,
        weather.feels_like_c,
        weather.humidity_pct,
        route.elevation_gain_m,
        route.exact_distance_km,
        payload.last_rpe,
    )
    est_minutes = max(5, int(round((pace_sec * route.exact_distance_km) / 60.0)))
    total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    telemetry.record_route_trace(
        endpoint="POST /api/v1/routes/suggest",
        http_status=200,
        zone_name=route.zone_name,
        h3_quadrant=route.h3_quadrant,
        bioclimatic_slot=route.bioclimatic_slot,
        geo_cache_status=route.geo_cache_status,
        routing_latency_ms=route.routing_latency_ms,
        total_latency_ms=total_ms,
        shade_coverage_pct=route.shade_coverage_pct,
        ai_source=ai_rx.source,
        model_used=ai_rx.model_used,
        tokens_input=ai_rx.tokens_input,
        tokens_output=ai_rx.tokens_output,
    )

    logger.info(
        json.dumps(
            {
                "event": "route_suggested",
                "http_status": 200,
                "user_id": payload.user_id,
                "h3_quadrant": route.h3_quadrant,
                "slot": route.bioclimatic_slot,
                "geo_cache_status": route.geo_cache_status,
                "routing_latency_ms": route.routing_latency_ms,
                "total_latency_ms": total_ms,
                "shade_coverage_pct": route.shade_coverage_pct,
                "ai_source": ai_rx.source,
                "tokens_input": ai_rx.tokens_input,
                "tokens_output": ai_rx.tokens_output,
            },
            ensure_ascii=False,
        )
    )

    return RouteSuggestResponse(
        route_id=route.route_id,
        zone_name=route.zone_name,
        h3_quadrant=route.h3_quadrant,
        bioclimatic_slot=route.bioclimatic_slot,
        solar_elevation_deg=route.solar_elevation_deg,
        geo_cache_status=route.geo_cache_status,
        routing_latency_ms=route.routing_latency_ms,
        total_latency_ms=total_ms,
        exact_distance_km=route.exact_distance_km,
        estimated_duration_min=est_minutes,
        elevation_gain_m=route.elevation_gain_m,
        shade_coverage_pct=route.shade_coverage_pct,
        tree_lined_ratio_pct=route.tree_lined_ratio_pct,
        surface_mix=route.surface_mix,
        crowd_inference=route.crowd_inference,
        smn_weather=weather,
        ai_prescription=ai_rx,
        alternative_index=payload.alternative_index,
        safety_verified=route.safety_verified,
        safety_note=route.safety_note,
        street_names=route.street_names,
        coordinates=route.coordinates,
        segments=route.segments,
    )


@app.post("/api/v1/sessions/complete", response_model=SessionCompleteResponse, tags=["Sesiones y Privacidad"])
async def complete_session(
    payload: SessionCompleteRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Persiste únicamente el resumen ofuscado (>=250 m recortados On-Device · Ley 25.326)."""
    effective_user_id = _resolve_authenticated_user_id(request, payload.user_id)
    if contains_prompt_injection(payload.zone_name):
        telemetry.record_owasp_block()
        raise HTTPException(status_code=400, detail="Entrada rechazada por filtro de seguridad OWASP LLM01.")

    session_row = RunSessionORM(
        user_id=effective_user_id,
        route_id=payload.route_id,
        zone_name=payload.zone_name,
        distance_km=payload.distance_km,
        duration_sec=payload.duration_sec,
        avg_pace_min_km=payload.avg_pace_min_km,
        elevation_gain_m=payload.elevation_gain_m,
        shade_coverage_pct=payload.shade_coverage_pct,
        rpe_score=payload.rpe_score,
        obfuscation_applied_m=payload.obfuscation_applied_m,
    )
    db.add(session_row)

    # Actualizar perfil con último esfuerzo subjetivo (escala cerrada 1-5)
    profile = db.query(RunnerProfileORM).filter(RunnerProfileORM.user_id == effective_user_id).first()
    if profile is None:
        profile = RunnerProfileORM(
            user_id=effective_user_id,
            privacy_radius_m=payload.obfuscation_applied_m,
            last_rpe=payload.rpe_score,
        )
        db.add(profile)
    else:
        profile.last_rpe = payload.rpe_score
        profile.privacy_radius_m = payload.obfuscation_applied_m
        profile.updated_at = datetime.now(BUENOS_AIRES_TZ)

    db.commit()
    db.refresh(session_row)

    calibration_notes = {
        1: "Esfuerzo muy liviano: la próxima rutina puede sumar intensidad o +10% de volumen.",
        2: "Sensación cómoda: mantenemos la progresión aeróbica actual.",
        3: "Esfuerzo equilibrado: carga óptima para sostener tu semana de running.",
        4: "Esfuerzo exigente: suavizaremos el ritmo sugerido en tu próxima salida.",
        5: "Fatiga alta detectada: activamos descarga regenerativa y prioridad de superficie blanda.",
    }

    return SessionCompleteResponse(
        session_id=session_row.id,
        status="saved",
        privacy_compliance=(
            f"Ley 25.326 verificada: {payload.obfuscation_applied_m} m recortados localmente "
            f"({payload.trimmed_points_count} puntos extremos descartados en el dispositivo)."
        ),
        next_calibration_note=calibration_notes[payload.rpe_score],
        saved_at=session_row.created_at.isoformat(),
    )


@app.get("/api/v1/sessions", response_model=list[SessionHistoryItem], tags=["Sesiones y Privacidad"])
async def list_user_sessions(
    request: Request,
    user_id: str = Query(default="usr_demo", min_length=3, max_length=48, pattern=r"^[a-zA-Z0-9_\-]+$"),
    db: Session = Depends(get_db),
):
    """Aislamiento de Tenancy: si hay JWT firmado filtra obligatoriamente por el user_id del token."""
    effective_user_id = _resolve_authenticated_user_id(request, user_id)
    rows = (
        db.query(RunSessionORM)
        .filter(RunSessionORM.user_id == effective_user_id)
        .order_by(RunSessionORM.id.desc())
        .limit(20)
        .all()
    )
    return [
        SessionHistoryItem(
            id=r.id,
            user_id=r.user_id,
            route_id=r.route_id,
            zone_name=r.zone_name,
            distance_km=r.distance_km,
            duration_sec=r.duration_sec,
            avg_pace_min_km=r.avg_pace_min_km,
            elevation_gain_m=r.elevation_gain_m,
            shade_coverage_pct=r.shade_coverage_pct,
            rpe_score=r.rpe_score,
            obfuscation_applied_m=r.obfuscation_applied_m,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


@app.get("/api/v1/telemetry", tags=["Auditoría de Silicio"])
async def get_telemetry_metrics():
    """Métricas reales de latencia, caché geoespacial, consumo de tokens y Circuit Breaker."""
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "primary_ai_model": settings.gemini_primary_model,
        "precompute": {
            "last_run_iso": routing_engine.last_precompute_iso,
            "last_run_ms": routing_engine.last_precompute_ms,
            "runs_total": routing_engine.precompute_runs,
            "layers_in_ram": len(routing_engine.weight_layers),
            "hot_routes_cached": len(routing_engine.route_cache),
        },
        "circuit_breaker": ai_prescriber.circuit_breaker.status_dict(),
        "rate_limiter": rate_limiter.stats(),
        "metrics": telemetry.snapshot(),
    }
