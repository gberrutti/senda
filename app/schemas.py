"""Esquemas Pydantic estrictos — Contratos REST y defensa OWASP LLM01."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


class SurfaceType(str, Enum):
    COMPACTED_EARTH = "COMPACTED_EARTH"
    RUBBER = "RUBBER"
    GRASS = "GRASS"
    ASPHALT = "ASPHALT"


class RunnerLevel(str, Enum):
    BEGINNER = "principiante"
    INTERMEDIATE = "intermedio"
    ADVANCED = "avanzado"


class Coords(BaseModel):
    lat: float = Field(..., ge=-55.5, le=-21.5, description="Latitud dentro de la República Argentina")
    lon: float = Field(..., ge=-74.0, le=-53.0, description="Longitud dentro de la República Argentina")


class RouteSuggestRequest(BaseModel):
    user_id: str = Field(
        default="usr_demo_caba",
        min_length=3,
        max_length=48,
        pattern=r"^[a-zA-Z0-9_\-]+$",
        description="Identificador alfanumérico estricto (anti-inyección)",
    )
    start_coords: Coords
    target_distance_km: float = Field(..., ge=1.0, le=30.0, description="Distancia objetivo en km (1 a 30)")
    require_elevation: bool = Field(default=False, description="Priorizar desnivel acumulado")
    prioritize_shade: bool = Field(default=True, description="Priorizar sombra y calles arboladas")
    preferred_surfaces: list[SurfaceType] = Field(
        default_factory=lambda: [SurfaceType.COMPACTED_EARTH, SurfaceType.RUBBER],
        max_length=4,
    )
    runner_level: RunnerLevel = Field(default=RunnerLevel.INTERMEDIATE)
    last_rpe: Optional[int] = Field(default=None, ge=1, le=5, description="Último RPE (escala cerrada 1-5)")
    alternative_index: int = Field(default=0, ge=0, le=5, description="Índice de ruta alternativa (0, 1, 2...)")
    timestamp: Optional[str] = Field(
        default=None,
        max_length=35,
        description="ISO-8601 opcional para simular franja horaria solar",
    )

    @field_validator("timestamp")
    @classmethod
    def validate_iso_timestamp(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("timestamp debe estar en formato ISO-8601 válido") from exc
        return v


class CrowdInference(BaseModel):
    level: Literal["VERY_LOW", "LOW", "MODERATE", "HIGH"]
    score: float = Field(..., ge=0.0, le=1.0)
    action: str


class SmnWeather(BaseModel):
    temp_c: float
    feels_like_c: float
    humidity_pct: int
    wind_kmh: float
    cloud_cover_pct: int
    condition: str
    alert: Literal["NONE", "YELLOW", "ORANGE", "RED"]
    source: str
    weather_mode: Literal["LIVE", "CACHED", "FALLBACK"]
    updated_at: str


class AiPrescription(BaseModel):
    target_pace_min_km: str
    hydration_tip: str
    advice: str
    source: Literal["GEMINI_LIVE", "GEMINI_CACHED", "DETERMINISTIC_FALLBACK"]
    model_used: str
    tokens_input: int = 0
    tokens_output: int = 0


class RoutePoint(BaseModel):
    lat: float
    lon: float
    shade: float = Field(..., ge=0.0, le=1.0)
    surface: str
    street: str


class RouteSuggestResponse(BaseModel):
    route_id: str
    zone_name: str
    h3_quadrant: str
    bioclimatic_slot: str
    solar_elevation_deg: float
    geo_cache_status: Literal["REDIS_GEO_HIT", "PRECOMPUTED_MLD_HIT"]
    routing_latency_ms: float
    total_latency_ms: float
    exact_distance_km: float
    estimated_duration_min: int
    elevation_gain_m: int
    shade_coverage_pct: int
    tree_lined_ratio_pct: int
    surface_mix: str
    crowd_inference: CrowdInference
    smn_weather: SmnWeather
    ai_prescription: AiPrescription
    alternative_index: int = 0
    safety_verified: bool = True
    safety_note: str = "Ruta segura verificada: evita cementerios, villas y vías cerradas."
    street_names: list[str] = Field(default_factory=list)
    coordinates: list[list[float]]  # [[lat, lon], ...]
    segments: list[RoutePoint]


class SessionCompleteRequest(BaseModel):
    user_id: str = Field(..., min_length=3, max_length=48, pattern=r"^[a-zA-Z0-9_\-]+$")
    route_id: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_\-]+$")
    zone_name: str = Field(default="Palermo", min_length=2, max_length=80)
    distance_km: float = Field(..., ge=0.1, le=50.0)
    duration_sec: int = Field(..., ge=30, le=36000)
    avg_pace_min_km: str = Field(..., pattern=r"^\d{2}:\d{2}$")
    elevation_gain_m: int = Field(default=0, ge=0, le=5000)
    shade_coverage_pct: int = Field(default=0, ge=0, le=100)
    rpe_score: int = Field(..., ge=1, le=5, description="Escala gráfica cerrada 1-5 (anti Prompt Injection)")
    obfuscation_applied_m: int = Field(
        ...,
        ge=250,
        le=1000,
        description="Radio de ofuscación On-Device aplicado antes de sincronizar (Ley 25.326)",
    )
    trimmed_points_count: int = Field(default=0, ge=0)


class SessionCompleteResponse(BaseModel):
    session_id: int
    status: str
    privacy_compliance: str
    next_calibration_note: str
    saved_at: str


class SessionHistoryItem(BaseModel):
    id: int
    user_id: str
    route_id: str
    zone_name: str
    distance_km: float
    duration_sec: int
    avg_pace_min_km: str
    elevation_gain_m: int
    shade_coverage_pct: int
    rpe_score: int
    obfuscation_applied_m: int
    created_at: str


class AuthRegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(..., min_length=6, max_length=72)
    full_name: str = Field(..., min_length=2, max_length=80)
    runner_level: RunnerLevel = Field(default=RunnerLevel.INTERMEDIATE)


class AuthLoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(..., min_length=6, max_length=72)


class AuthUserPublic(BaseModel):
    user_id: str
    email: str
    full_name: str
    runner_level: str


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: AuthUserPublic
