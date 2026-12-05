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

UI_DIST_DIR = CODE_DIR / "src" / "ui" / "dist"

app = FastAPI(
    title="RecoverReady: Data Protection & Recovery Simulator",
    version="1.0.0",
    description="API-first cyber-recovery readiness & simulation platform (SIMULATION_ONLY).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

if (UI_DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(UI_DIST_DIR / "assets")),
        name="ui-assets",
    )


@app.get("/")
def root(request: Request):
    index_file = UI_DIST_DIR / "index.html"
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
