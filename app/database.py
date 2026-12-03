"""Capa de persistencia SQLAlchemy (PostgreSQL/Supabase/Neon en producción, SQLite en local/serverless)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Float, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import get_settings

Base = declarative_base()


class UserORM(Base):
    """Cuentas de corredores con contraseña hasheada PBKDF2-SHA256."""

    __tablename__ = "users"

    user_id = Column(String(48), primary_key=True, index=True)
    email = Column(String(120), unique=True, index=True, nullable=False)
    full_name = Column(String(80), nullable=False)
    password_hash = Column(String(256), nullable=False)
    runner_level = Column(String(24), default="intermedio", nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class RunnerProfileORM(Base):
    __tablename__ = "runner_profiles"

    user_id = Column(String(48), primary_key=True, index=True)
    runner_level = Column(String(24), default="intermedio", nullable=False)
    preferred_surface = Column(String(32), default="COMPACTED_EARTH", nullable=False)
    prioritize_shade = Column(Integer, default=1, nullable=False)
    privacy_radius_m = Column(Integer, default=250, nullable=False)
    last_rpe = Column(Integer, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class RunSessionORM(Base):
    """Sesiones anonimizadas — jamás almacena domicilio ni los primeros/últimos 250 m (Ley 25.326)."""

    __tablename__ = "run_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(48), index=True, nullable=False)
    route_id = Column(String(64), nullable=False)
    zone_name = Column(String(80), nullable=False)
    distance_km = Column(Float, nullable=False)
    duration_sec = Column(Integer, nullable=False)
    avg_pace_min_km = Column(String(10), nullable=False)
    elevation_gain_m = Column(Integer, default=0, nullable=False)
    shade_coverage_pct = Column(Integer, default=0, nullable=False)
    rpe_score = Column(Integer, nullable=False)
    obfuscation_applied_m = Column(Integer, default=250, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


def _resolve_database_url() -> tuple[str, str]:
    """Resuelve la URL de base de datos soportando Vercel Neon/Supabase y SQLite local."""
    settings = get_settings()
    db_url = (
        settings.database_url.strip()
        or os.getenv("DATABASE_URL", "").strip()
        or os.getenv("POSTGRES_URL", "").strip()
        or os.getenv("POSTGRES_URL_NON_POOLING", "").strip()
    )
    if not db_url:
        # En Vercel/Lambda el filesystem raíz es read-only; /tmp siempre es escribible (pero efímero)
        is_readonly_env = bool(
            os.getenv("VERCEL")
            or os.getenv("VERCEL_ENV")
            or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
            or not os.access(".", os.W_OK)
        )
        if is_readonly_env:
            return "sqlite:////tmp/senda.db", "sqlite_ephemeral"
        return "sqlite:///./senda.db", "sqlite_local"
    return db_url, "postgresql" if db_url.startswith("postgres") else "custom"


def _build_engine():
    db_url, _ = _resolve_database_url()

    connect_args = {}
    if db_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
    else:
        # Normalizar postgres:// o postgresql:// para driver 100% Python (pg8000, ideal para Vercel/Neon/Supabase)
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql+pg8000://", 1)
        elif db_url.startswith("postgresql://"):
            db_url = db_url.replace("postgresql://", "postgresql+pg8000://", 1)
        elif db_url.startswith("postgresql+psycopg://"):
            db_url = db_url.replace("postgresql+psycopg://", "postgresql+pg8000://", 1)
        elif db_url.startswith("postgresql+psycopg2://"):
            db_url = db_url.replace("postgresql+psycopg2://", "postgresql+pg8000://", 1)
        # pg8000 usa ssl_context en vez de query param ?sslmode=require
        if "sslmode=" in db_url or "channel_binding=" in db_url or "neon.tech" in db_url or "supabase" in db_url:
            import ssl
            base_url, _, qs = db_url.partition("?")
            clean_params = [
                p
                for p in qs.split("&")
                if p and not p.startswith("sslmode=") and not p.startswith("channel_binding=")
            ]
            db_url = base_url + ("?" + "&".join(clean_params) if clean_params else "")
            connect_args["ssl_context"] = ssl.create_default_context()

    return create_engine(db_url, connect_args=connect_args, pool_pre_ping=True)


_, DB_BACKEND = _resolve_database_url()
engine = _build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
