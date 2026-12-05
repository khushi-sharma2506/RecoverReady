import uuid
from functools import lru_cache
from typing import Dict
from fastapi import APIRouter, HTTPException
from src.engine import Dataset, load_dataset
from src.engine import run_simulation as simulate_with_engine
from src.models import (
    RestoreEvidence,
    RestoreRequest,
    SimulationRequest,
    SimulationResult,
    WhatIfRequest,
)

router = APIRouter(prefix="/api/v1", tags=["RecoverReady"])

SIMULATION_STORE: Dict[str, SimulationResult] = {}


@lru_cache(maxsize=1)
def get_dataset() -> Dataset:
    """The organisers' synthetic data, loaded once (APP_DATA_DIR, else docs/Data and FAQs/data.zip)."""
    return load_dataset()


@router.get("/workloads")
def list_workloads():
    items = [w.model_dump() for w in get_dataset().workloads.values()]
    return {"items": items, "total": len(items)}


@router.get("/scenarios")
def list_scenarios():
    items = [s.model_dump() for s in get_dataset().scenarios.values()]
    return {"items": items, "total": len(items)}


@router.get("/targets")
def list_targets():
    items = [t.model_dump() for t in get_dataset().targets.values()]
    return {"items": items, "total": len(items)}


@router.get("/dependencies")
def list_dependencies():
    items = [d.model_dump() for d in get_dataset().dependencies]
    return {"items": items, "total": len(items)}


@router.get("/recovery-points/{workload_id}")
def list_recovery_points(workload_id: str):
    items = [rp.model_dump() for rp in get_dataset().recovery_points if rp.workload_id == workload_id]
    return {"workload_id": workload_id, "items": items, "total": len(items)}


@router.post("/simulate", response_model=SimulationResult)
def run_simulation(request: SimulationRequest):
    try:
        dataset = get_dataset()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=f"Synthetic data not available: {exc}")
    try:
        result = simulate_with_engine(dataset, request)
    except ValueError as exc:  # unknown scenario, workload, target or condition flag
        raise HTTPException(status_code=400, detail=str(exc))
    SIMULATION_STORE[result.simulation_id] = result
    return result


@router.post("/what-if", response_model=SimulationResult)
def run_what_if(request: WhatIfRequest):
    return run_simulation(request)


@router.get("/simulations/{simulation_id}", response_model=SimulationResult)
def get_simulation(simulation_id: str):
    if simulation_id not in SIMULATION_STORE:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    return SIMULATION_STORE[simulation_id]


@router.post("/restore", response_model=RestoreEvidence)
def run_controlled_restore(request: RestoreRequest):
    if not request.approved_by or request.approved_by == request.requested_by:
        raise HTTPException(
            status_code=403,
            detail="Four-eyes approval required: approved_by must differ from requested_by.",
        )
    return RestoreEvidence(
        restore_id=f"RST-{uuid.uuid4().hex[:8].upper()}",
        workload_id=request.workload_id,
        recovery_point_id=request.recovery_point_id,
        target_id=request.target_id,
        status="PENDING_SANDBOX_WIRING",
    )


@router.get("/reports/{simulation_id}")
def get_report(simulation_id: str, format: str = "json"):
    if simulation_id not in SIMULATION_STORE:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    return {
        "simulation_id": simulation_id,
        "format": format,
        "result": SIMULATION_STORE[simulation_id].model_dump(),
    }
