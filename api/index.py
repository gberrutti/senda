"""Punto de entrada Serverless para Vercel con restauración exacta de path ASGI."""

import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.main import app as fastapi_app  # noqa: E402


async def app(scope, receive, send):
    """Restaura la ruta original enviada por vercel.json (?__vercel_path=...) antes de despachar a FastAPI."""
    if scope.get("type") == "http":
        path = scope.get("path", "")
        raw_qs = scope.get("query_string", b"").decode("latin-1")
        params = parse_qsl(raw_qs, keep_blank_values=True)
        restored_path = None
        remaining = []
        for k, v in params:
            if k == "__vercel_path" and restored_path is None:
                restored_path = v
            else:
                remaining.append((k, v))

        if restored_path is not None:
            if not restored_path.startswith("/"):
                restored_path = "/" + restored_path
            scope = dict(scope)
            scope["path"] = restored_path
            scope["raw_path"] = restored_path.encode("latin-1")
            scope["query_string"] = urlencode(remaining, doseq=True).encode("latin-1")
        elif path.startswith("/api/index"):
            trimmed = path[len("/api/index"):] or "/"
            scope = dict(scope)
            scope["path"] = trimmed
            scope["raw_path"] = trimmed.encode("latin-1")

    await fastapi_app(scope, receive, send)
