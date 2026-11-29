"""Telemetría en vivo para Auditoría de Silicio (latencias, caché, tokens y logs JSON)."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime

from app.services.solar_model import BUENOS_AIRES_TZ


@dataclass
class RequestTrace:
    timestamp: str
    endpoint: str
    http_status: int
    zone_name: str
    h3_quadrant: str
    bioclimatic_slot: str
    geo_cache_status: str
    routing_latency_ms: float
    total_latency_ms: float
    shade_coverage_pct: int
    ai_source: str
    model_used: str
    tokens_input: int
    tokens_output: int


class TelemetryCollector:
    """Almacena trazas reales del servidor en memoria circular para el Dashboard /telemetry."""

    def __init__(self, max_events: int = 100) -> None:
        self.events: deque[RequestTrace] = deque(maxlen=max_events)
        self.total_requests: int = 0
        self.geo_cache_hits: int = 0
        self.ai_cache_hits: int = 0
        self.ai_live_calls: int = 0
        self.ai_fallback_calls: int = 0
        self.total_tokens_input: int = 0
        self.total_tokens_output: int = 0
        self.owasp_blocks: int = 0

    def record_route_trace(
        self,
        *,
        endpoint: str,
        http_status: int,
        zone_name: str,
        h3_quadrant: str,
        bioclimatic_slot: str,
        geo_cache_status: str,
        routing_latency_ms: float,
        total_latency_ms: float,
        shade_coverage_pct: int,
        ai_source: str,
        model_used: str,
        tokens_input: int,
        tokens_output: int,
    ) -> RequestTrace:
        trace = RequestTrace(
            timestamp=datetime.now(BUENOS_AIRES_TZ).isoformat(timespec="seconds"),
            endpoint=endpoint,
            http_status=http_status,
            zone_name=zone_name,
            h3_quadrant=h3_quadrant,
            bioclimatic_slot=bioclimatic_slot,
            geo_cache_status=geo_cache_status,
            routing_latency_ms=round(routing_latency_ms, 2),
            total_latency_ms=round(total_latency_ms, 2),
            shade_coverage_pct=shade_coverage_pct,
            ai_source=ai_source,
            model_used=model_used,
            tokens_input=tokens_input,
            tokens_output=tokens_output,
        )
        self.events.appendleft(trace)
        self.total_requests += 1
        if geo_cache_status == "REDIS_GEO_HIT":
            self.geo_cache_hits += 1
        if ai_source == "GEMINI_CACHED":
            self.ai_cache_hits += 1
        elif ai_source == "GEMINI_LIVE":
            self.ai_live_calls += 1
        else:
            self.ai_fallback_calls += 1
        self.total_tokens_input += tokens_input
        self.total_tokens_output += tokens_output
        return trace

    def record_owasp_block(self) -> None:
        self.owasp_blocks += 1

    def snapshot(self) -> dict:
        routing_latencies = sorted(e.routing_latency_ms for e in self.events)
        total_latencies = sorted(e.total_latency_ms for e in self.events)

        def pct(arr: list[float], q: float) -> float:
            if not arr:
                return 0.0
            idx = min(len(arr) - 1, int(round((len(arr) - 1) * q)))
            return round(arr[idx], 2)

        geo_hit_ratio = (
            round((self.geo_cache_hits / self.total_requests) * 100.0, 1)
            if self.total_requests
            else 0.0
        )
        ai_hit_ratio = (
            round((self.ai_cache_hits / self.total_requests) * 100.0, 1)
            if self.total_requests
            else 0.0
        )
        return {
            "total_route_requests": self.total_requests,
            "routing_p50_ms": pct(routing_latencies, 0.50),
            "routing_p95_ms": pct(routing_latencies, 0.95),
            "total_p50_ms": pct(total_latencies, 0.50),
            "total_p95_ms": pct(total_latencies, 0.95),
            "geo_cache_hit_ratio_pct": geo_hit_ratio,
            "ai_cache_hit_ratio_pct": ai_hit_ratio,
            "ai_live_calls": self.ai_live_calls,
            "ai_fallback_calls": self.ai_fallback_calls,
            "total_tokens_input": self.total_tokens_input,
            "total_tokens_output": self.total_tokens_output,
            "owasp_blocks": self.owasp_blocks,
            "recent_traces": [asdict(e) for e in list(self.events)[:25]],
        }
