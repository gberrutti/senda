"""Capa de persistencia SQLAlchemy (PostgreSQL/Supabase en producción, SQLite en local)."""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Float, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import get_settings

Base = declarative_base()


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
    db_url = settings.database_url.strip() or "sqlite:///./senda.db"
    # Render/Supabase a veces proveen postgres:// que SQLAlchemy 2 requiere como postgresql://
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
