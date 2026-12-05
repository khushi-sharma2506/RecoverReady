"""FastAPI application entrypoint for RecoverReady."""

import os
import sys
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from src.api.routes import get_bundle  # noqa: E402
from src.api.routes import router as api_router  # noqa: E402
from src.guardrails import SYNTHETIC_WATERMARK, is_simulation_only  # noqa: E402

# Static UI: plain HTML/CSS/ES modules, no build step and no third-party JavaScript.
UI_DIR = CODE_DIR / "src" / "ui"

# The UI only ever loads its own files and talks to this origin.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)
REPORT_CONTENT_SECURITY_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'"

app = FastAPI(
    title="RecoverReady: Data Protection & Recovery Simulator",
    version="1.0.0",
    description="API-first cyber-recovery readiness & simulation platform (SIMULATION_ONLY).",
)

# Cross-origin access is off unless origins are listed explicitly (comma-separated).
_cors_origins = [o.strip() for o in os.getenv("RECOVERREADY_CORS_ORIGINS", "").split(",") if o.strip()]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Role", "X-Actor", "Idempotency-Key", "Authorization"],
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    path = request.url.path
    if path.startswith("/api/v1/reports/"):
        # Generated reports carry one inline <style> block and no scripts at all.
        response.headers.setdefault("Content-Security-Policy", REPORT_CONTENT_SECURITY_POLICY)
    elif not path.startswith(("/docs", "/redoc")):  # Swagger UI loads its own CDN assets
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    if path == "/" or path.startswith("/assets/"):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response

app.include_router(api_router)

if (UI_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(UI_DIR / "assets")),
        name="ui-assets",
    )


@app.get("/", include_in_schema=False)
def root(request: Request):
    index_file = UI_DIR / "index.html"
    accept = request.headers.get("accept", "")
    if index_file.is_file() and "application/json" not in accept:
        return FileResponse(index_file)
    return JSONResponse(
        {
            "service": "RecoverReady",
            "simulation_only": is_simulation_only(),
            "watermark": SYNTHETIC_WATERMARK,
            "docs": "/docs",
            "health": "/health",
        }
    )


@app.get("/health")
def health():
    bundle = get_bundle()
    return {
        "status": "ok",
        "simulation_only": is_simulation_only(),
        "watermark": SYNTHETIC_WATERMARK,
        "datasets_loaded": True,
        "workloads": len(bundle.workloads),
        "scenarios": len(bundle.scenarios),
        "targets": len(bundle.recovery_targets),
        "port": int(os.getenv("APP_PORT", "8080")),
    }
