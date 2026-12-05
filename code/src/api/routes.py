import hashlib
import json
import uuid
from fastapi import APIRouter, HTTPException
from src.models import (
    RestoreEvidence,
    RestoreRequest,
    SimulationRequest,
    SimulationResult,
    Verdict,
    WhatIfRequest,
)

router = APIRouter(prefix="/api/v1", tags=["RecoverReady"])


@router.get("/workloads")
def list_workloads():
    return {"items": [], "total": 0}


@router.get("/scenarios")
def list_scenarios():
    return {"items": [], "total": 0}


@router.get("/recovery-points/{workload_id}")
def list_recovery_points(workload_id: str):
    return {"workload_id": workload_id, "items": []}


@router.post("/simulate", response_model=SimulationResult)
def run_simulation(request: SimulationRequest):
    inputs_hash = hashlib.sha256(
        json.dumps(request.model_dump(), sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return SimulationResult(
        simulation_id=f"SIM-{uuid.uuid4().hex[:8].upper()}",
        inputs_hash=inputs_hash,
        scenario_id=request.scenario_id,
        overall_verdict=Verdict.BLOCKED,
        bottleneck_summary="Simulation engine not yet wired.",
        corrective_actions=["Wire engine module in code/src/engine/"],
    )


@router.post("/what-if", response_model=SimulationResult)
def run_what_if(request: WhatIfRequest):
    return run_simulation(request)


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
    return {
        "simulation_id": simulation_id,
        "format": format,
        "status": "Report generator not yet wired.",
    }
