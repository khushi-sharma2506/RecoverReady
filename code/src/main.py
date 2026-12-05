import os
import sys
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from src.api.routes import router as api_router

app = FastAPI(
    title="RecoverReady: Data Protection & Recovery Simulator",
    version="1.0.0",
    description="API-first backup & recovery simulator (SIMULATION_ONLY).",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/")
def root():
    return {
        "service": "RecoverReady",
        "simulation_only": os.getenv("SIMULATION_ONLY", "true").lower() == "true",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
def health():
    return {"status": "ok", "simulation_only": True}
