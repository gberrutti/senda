"""Controles de Ciberseguridad OWASP (LLM01, API3, API4) y Privacidad Ley 25.326."""

from __future__ import annotations

import re
import time
from collections import defaultdict, deque
from datetime import datetime

from app.services.solar_model import BUENOS_AIRES_TZ

# Patrones de evasión / Prompt Injection (OWASP LLM01)
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"ignora\s+(todas\s+las\s+)?instrucciones", re.IGNORECASE),
    re.compile(r"system\s*prompt", re.IGNORECASE),
    re.compile(r"<\s*/?\s*contexto_atleta\s*>", re.IGNORECASE),
    re.compile(r"\b(drop\s+table|union\s+select|api_key|gemini_api_key)\b", re.IGNORECASE),
]


def contains_prompt_injection(text: str) -> bool:
    return any(p.search(text) for p in INJECTION_PATTERNS)


def sanitize_xml_value(value: object) -> str:
    """Escapa caracteres XML para prevenir ruptura de delimitadores <contexto_atleta>."""
    s = str(value)
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


class RateLimiter:
    """Control OWASP API4: límite de peticiones por minuto (IP) y cuota diaria IA por usuario."""

    def __init__(self, max_per_minute: int = 30, max_ai_per_day: int = 5) -> None:
        self.max_per_minute = max_per_minute
        self.max_ai_per_day = max_ai_per_day
        self._ip_hits: dict[str, deque[float]] = defaultdict(deque)
        self._daily_ai_usage: dict[tuple[str, str], int] = defaultdict(int)

    def check_ip_rate(self, client_ip: str) -> tuple[bool, int]:
        now = time.time()
        window_start = now - 60.0
        q = self._ip_hits[client_ip]
        while q and q[0] < window_start:
            q.popleft()
        if len(q) >= self.max_per_minute:
            return False, 0
        q.append(now)
        return True, self.max_per_minute - len(q)

    def _today_key(self) -> str:
        return datetime.now(BUENOS_AIRES_TZ).strftime("%Y-%m-%d")

    def can_use_ai(self, user_id: str) -> tuple[bool, int]:
        key = (user_id, self._today_key())
        used = self._daily_ai_usage[key]
        remaining = max(0, self.max_ai_per_day - used)
        return used < self.max_ai_per_day, remaining

    def record_ai_call(self, user_id: str) -> int:
        key = (user_id, self._today_key())
        self._daily_ai_usage[key] += 1
        return max(0, self.max_ai_per_day - self._daily_ai_usage[key])

    def stats(self) -> dict:
        today = self._today_key()
        today_calls = sum(v for (_, d), v in self._daily_ai_usage.items() if d == today)
        return {
            "max_routes_per_minute_per_ip": self.max_per_minute,
            "max_ai_calls_per_user_day": self.max_ai_per_day,
            "ai_calls_today_global": today_calls,
            "active_ips_tracked": len(self._ip_hits),
        }
