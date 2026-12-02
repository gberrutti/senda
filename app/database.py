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


def _build_engine():
    settings = get_settings()
    db_url = settings.database_url.strip()
    if not db_url:
        # En Vercel serverless el filesystem raíz es read-only; /tmp es escribible
        if os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
            db_url = "sqlite:////tmp/senda.db"
        else:
            db_url = "sqlite:///./senda.db"

    # Render/Supabase/Neon a veces proveen postgres:// que SQLAlchemy 2 requiere como postgresql+psycopg://
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif db_url.startswith("postgresql://") and "+psycopg" not in db_url:
        db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)

    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    return create_engine(db_url, connect_args=connect_args, pool_pre_ping=True)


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
