"""RecoverReady REST API routes wired to adapters, engine, guardrails, sandbox, reporting, and SQLite."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from src.adapters import (
    DatasetBundle,
    MockBackupPlatformAdapter,
    MockCmdbAdapter,
    MockTicketingAdapter,
    load_all_datasets,
    extended_scenarios_for,
)
from src.engine import (
    Dataset,
    RestoreAssessment,
    assess_restore_point,
    classify_points_for_workload,
    compare_results,
    dataset_from_bundle,
    report_plans,
    run_engine,
)
from src.guardrails import (
    GuardrailViolationError,
    HashChainedAuditLog,
    Permission,
    ROLE_PERMISSIONS,
    SYNTHETIC_WATERMARK,
    authorize,
    enforce_simulation_only,
    validate_four_eyes_approval,
)
from src.guardrails.auth import AuthenticationError, authentication_mode, resolve_actor_role
from src.models import (
    RestoreApprovalRequest,
    RestoreEvidence,
    RestoreRequest,
    Role,
    SimulationRequest,
    SimulationResult,
    WhatIfRequest,
)
from src.persistence import RecoverReadyStore
from src.reporting import generate_simulation_reports
from src.sandbox import blocked_restore_evidence, execute_controlled_restore

router = APIRouter(prefix="/api/v1", tags=["RecoverReady"])

_STORE: Optional[RecoverReadyStore] = None
_AUDIT_LOG: Optional[HashChainedAuditLog] = None
_TICKETING: Optional[MockTicketingAdapter] = None


def get_store() -> RecoverReadyStore:
    global _STORE
    if _STORE is None:
        _STORE = RecoverReadyStore()
    return _STORE


def get_audit_log() -> HashChainedAuditLog:
    global _AUDIT_LOG
    if _AUDIT_LOG is None:
        _AUDIT_LOG = get_store().load_audit_log()
    return _AUDIT_LOG


def get_ticketing_adapter() -> MockTicketingAdapter:
    global _TICKETING
    if _TICKETING is None:
        _TICKETING = MockTicketingAdapter()
    return _TICKETING


def _sync_audit() -> None:
    get_store().sync_audit_entries(list(get_audit_log().entries))


@lru_cache(maxsize=1)
def get_bundle() -> DatasetBundle:
    """Load the 7 synthetic datasets once via src.adapters."""
    return load_all_datasets()


@lru_cache(maxsize=1)
def get_dataset() -> Dataset:
    """Bridge DatasetBundle into the engine Dataset."""
    return dataset_from_bundle(get_bundle())


@lru_cache(maxsize=1)
def get_catalog_dataset() -> Dataset:
    """Dataset enriched with the extended scenario pack (SCN006-SCN011) on the organisers' data only."""
    ds = get_dataset()
    return ds.with_scenarios(*extended_scenarios_for(ds.workloads.values()))


def _parse_role(x_role: Optional[str], default: Role = Role.BACKUP_ENGINEER) -> Role:
    if not x_role:
        return default
    try:
        return Role(x_role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid X-Role '{x_role}': {exc}")


def _actor_role(actor: str, claimed_role: Optional[Role], authorization: Optional[str], *,
                default: Role = Role.BACKUP_ENGINEER) -> Role:
    try:
        return resolve_actor_role(actor, claimed_role, authorization, demo_default=default)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def _raise_guardrail_http(exc: GuardrailViolationError) -> None:
    raise HTTPException(status_code=403, detail=str(exc))


def _assess_restore(
    workload_id: str, recovery_point_id: str, scenario_id: Optional[str]
) -> RestoreAssessment:
    """Approved-recovery-point guardrail: the engine's trust rules decide, same as the simulation."""
    try:
        return assess_restore_point(
            get_catalog_dataset(), workload_id, recovery_point_id, scenario_id
        )
    except ValueError as exc:  # unknown IDs, or a point that belongs to another workload
        raise HTTPException(status_code=400, detail=str(exc))


def _point_trust(assessment: RestoreAssessment) -> Dict[str, Any]:
    return {
        "approved": assessment.approved,
        "trust_state": assessment.trust_state.value,
        "rule_trace": list(assessment.reasons),
        "usable_copy_targets": list(assessment.usable_copy_targets),
        "copy_issues": list(assessment.copy_issues),
    }


@router.get("/workloads")
def list_workloads():
    bundle = get_bundle()
    backup_adapter = MockBackupPlatformAdapter(bundle=bundle)
    cmdb_adapter = MockCmdbAdapter(bundle=bundle)
    workloads = backup_adapter.list_workloads()
    deps = cmdb_adapter.list_dependencies()
    upstream_count: Dict[str, int] = {}
    downstream_count: Dict[str, int] = {}
    for edge in deps:
        upstream_count[edge.workload_id] = upstream_count.get(edge.workload_id, 0) + 1
        downstream_count[edge.depends_on_workload_id] = (
            downstream_count.get(edge.depends_on_workload_id, 0) + 1
        )

    items = []
    for w in workloads:
        policy = bundle.get_policy_for_workload(w.workload_id)
        rps = bundle.get_recovery_points_for_workload(w.workload_id)
        latest_rp = rps[0] if rps else None
        items.append(
            {
                **w.model_dump(mode="json"),
                "policy": policy.model_dump(mode="json") if policy else None,
                "recovery_point_count": len(rps),
                "latest_recovery_point_id": latest_rp.recovery_point_id if latest_rp else None,
                "latest_recovery_point_time": (
                    latest_rp.created_time.isoformat() if latest_rp else None
                ),
                "latest_integrity_status": latest_rp.integrity_status if latest_rp else None,
                "latest_malware_scan_status": (
                    latest_rp.malware_scan_status if latest_rp else None
                ),
                "upstream_dependencies": upstream_count.get(w.workload_id, 0),
                "downstream_dependents": downstream_count.get(w.workload_id, 0),
            }
        )
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/data-quality")
def data_quality():
    """Notes from loading the dataset: references to missing records, unknown values and what was done."""
    warnings = get_bundle().warnings
    return {"items": warnings, "total": len(warnings), "watermark": SYNTHETIC_WATERMARK}


@router.get("/roles")
def list_roles():
    """Role -> permission matrix, so clients can show who may do what. The server still enforces it."""
    return {
        "roles": [
            {"role": role.value, "permissions": sorted(p.value for p in perms)}
            for role, perms in ROLE_PERMISSIONS.items()
        ],
        "four_eyes": "A controlled restore needs an approver who is not the requester.",
        "identity_mode": authentication_mode(),
        "identity_note": "Demo roles are self-asserted; token mode binds actors to server-side credentials.",
    }


@router.get("/scenarios")
def list_scenarios(include_extended: bool = Query(default=False)):
    bundle = get_bundle()
    backup_adapter = MockBackupPlatformAdapter(bundle=bundle)
    scenarios = list(backup_adapter.list_scenarios())
    if include_extended:
        scenarios.extend(extended_scenarios_for(bundle.workloads))
    items = [s.model_dump(mode="json") for s in scenarios]
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/targets")
def list_targets():
    bundle = get_bundle()
    backup_adapter = MockBackupPlatformAdapter(bundle=bundle)
    items = [t.model_dump(mode="json") for t in backup_adapter.list_recovery_targets()]
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/dependencies")
def list_dependencies():
    bundle = get_bundle()
    cmdb_adapter = MockCmdbAdapter(bundle=bundle)
    items = [d.model_dump(mode="json") for d in cmdb_adapter.list_dependencies()]
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/recovery-points/{workload_id}")
def list_recovery_points(
    workload_id: str,
    scenario_id: Optional[str] = Query(default=None),
):
    bundle = get_bundle()
    if bundle.get_workload(workload_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown workload '{workload_id}'.")

    if scenario_id is not None:
        try:
            points = classify_points_for_workload(get_catalog_dataset(), workload_id, scenario_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    else:
        points = bundle.get_recovery_points_for_workload(workload_id)

    items = []
    for rp in points:
        job = bundle.get_job(rp.job_id)
        target = bundle.resolve_target_for_recovery_point(rp.recovery_point_id)
        items.append(
            {
                **rp.model_dump(mode="json"),
                "job_status": job.status if job else None,
                "target_id": target.target_id if target else None,
                "target_name": target.target_name if target else None,
            }
        )
    return {
        "workload_id": workload_id,
        "scenario_id": scenario_id,
        "items": items,
        "total": len(items),
        "watermark": SYNTHETIC_WATERMARK,
    }


@router.get("/backup-history/{workload_id}")
def list_backup_history(workload_id: str):
    bundle = get_bundle()
    if bundle.get_workload(workload_id) is None:
        raise HTTPException(status_code=404, detail=f"Unknown workload '{workload_id}'.")
    backup_adapter = MockBackupPlatformAdapter(bundle=bundle)
    jobs = sorted(
        backup_adapter.list_backup_jobs(workload_id),
        key=lambda j: j.end_time,
        reverse=True,
    )
    items = [j.model_dump(mode="json") for j in jobs]
    return {
        "workload_id": workload_id,
        "items": items,
        "total": len(items),
        "watermark": SYNTHETIC_WATERMARK,
    }


def _execute_and_persist_simulation(
    request: SimulationRequest,
    *,
    actor: str,
    role: Role,
    permission: Permission,
) -> tuple[SimulationResult, Any]:
    audit = get_audit_log()
    try:
        authorize(
            role,
            permission,
            actor=actor,
            resource=f"scenario:{request.scenario_id}",
            audit_log=audit,
        )
    except GuardrailViolationError as exc:
        _sync_audit()
        _raise_guardrail_http(exc)

    try:
        dataset = get_catalog_dataset()
        bundle = get_bundle()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503, detail=f"Synthetic data not available: {exc}"
        )

    try:
        run = run_engine(dataset, request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    result = run.to_result()
    plans = report_plans(run)
    scenario = dataset.scenarios.get(request.scenario_id)
    deps = [d.model_dump(mode="json") for d in bundle.dependencies]
    restores = [
        r.model_dump(mode="json")
        for r in get_store().list_restores()
        if r.scenario_id == request.scenario_id
    ]
    reports = generate_simulation_reports(
        result,
        scenario,
        plans,
        dependencies=deps,
        evidence_list=restores,
    )
    get_store().save_simulation(request.model_dump(mode="json"), result, plans)
    get_store().save_reports(result.simulation_id, reports)
    _sync_audit()
    return result, run


@router.post("/simulate", response_model=SimulationResult)
def run_simulation(
    request: SimulationRequest,
    x_actor: str = Header(default="simulator-user"),
    x_role: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    role = _actor_role(x_actor, _parse_role(x_role) if x_role else None, authorization)
    result, _ = _execute_and_persist_simulation(
        request, actor=x_actor, role=role, permission=Permission.RUN_SIMULATION
    )
    return result


@router.post("/what-if", response_model=SimulationResult)
def run_what_if(
    request: WhatIfRequest,
    x_actor: str = Header(default="simulator-user"),
    x_role: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
):
    role = _actor_role(x_actor, _parse_role(x_role) if x_role else None, authorization)
    baseline: Optional[SimulationResult] = None
    if request.baseline_simulation_id:
        baseline = get_store().get_simulation(request.baseline_simulation_id)
        if baseline is None:
            raise HTTPException(
                status_code=404,
                detail=f"Baseline simulation '{request.baseline_simulation_id}' not found.",
            )
        if baseline.scenario_id != request.scenario_id:
            raise HTTPException(status_code=400, detail="Baseline and what-if scenario must match.")
    modified, _ = _execute_and_persist_simulation(
        request, actor=x_actor, role=role, permission=Permission.RUN_WHAT_IF
    )

    if baseline is None:
        baseline_req = SimulationRequest(
            scenario_id=request.scenario_id,
            workload_ids=request.workload_ids,
            seed=request.seed,
        )
        baseline = run_engine(get_catalog_dataset(), baseline_req).to_result()

    comparison = compare_results(baseline, modified)
    modified_with_diff = modified.model_copy(update={"comparison": comparison})
    # Update persisted copy with comparison
    rec = get_store().get_simulation_record(modified.simulation_id)
    if rec is not None:
        get_store().save_simulation(
            request.model_dump(mode="json"), modified_with_diff, rec["report_plans"]
        )
        _ensure_reports(modified.simulation_id)
    return modified_with_diff


@router.get("/simulations")
def list_simulations():
    items = get_store().list_simulations()
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/simulations/{simulation_id}", response_model=SimulationResult)
def get_simulation(simulation_id: str):
    result = get_store().get_simulation(simulation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    return result


@router.post("/restore", response_model=RestoreEvidence)
def run_controlled_restore(
    request: RestoreRequest,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    authorization: Optional[str] = Header(default=None),
):
    _actor_role(request.requested_by, request.role, authorization)
    if authentication_mode() == "token" and (request.execute_immediately or request.approved_by):
        raise HTTPException(
            status_code=403,
            detail="Token mode requires a pending request and a separately authenticated approval.",
        )
    audit = get_audit_log()
    try:
        enforce_simulation_only(
            actor=request.requested_by,
            role=request.role,
            resource=f"{request.workload_id}:{request.recovery_point_id}->{request.target_id}",
            audit_log=audit,
        )
    except GuardrailViolationError as exc:
        _sync_audit()
        _raise_guardrail_http(exc)

    idem = idempotency_key or request.idempotency_key
    if idem:
        existing = get_store().get_restore_by_idempotency(idem)
        if existing is not None:
            previous: RestoreRequest = existing["request"]
            stable_fields = ("workload_id", "recovery_point_id", "target_id", "requested_by", "role", "scenario_id")
            changed_core = any(getattr(previous, field) != getattr(request, field) for field in stable_fields)
            changed_execution = request.execute_immediately and not previous.execute_immediately
            changed_approver = bool(request.approved_by and request.approved_by != previous.approved_by)
            if changed_core or changed_execution or changed_approver:
                raise HTTPException(status_code=409, detail="Idempotency key belongs to a different restore request.")
            return existing["evidence"]

    bundle = get_bundle()
    workload = bundle.get_workload(request.workload_id)
    rp = bundle.get_recovery_point(request.recovery_point_id)
    target = bundle.get_target(request.target_id)
    if workload is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown workload '{request.workload_id}'."
        )
    if rp is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown recovery_point '{request.recovery_point_id}'.",
        )
    if target is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown target '{request.target_id}'."
        )
    scenario = (
        get_catalog_dataset().scenarios.get(request.scenario_id)
        if request.scenario_id
        else None
    )
    if request.scenario_id and scenario is None:
        raise HTTPException(
            status_code=400, detail=f"Unknown scenario '{request.scenario_id}'."
        )
    assessment = _assess_restore(
        request.workload_id, request.recovery_point_id, request.scenario_id
    )

    # Two-step workflow: create PENDING_APPROVAL record when requested without immediate execution
    if not request.execute_immediately and not request.approved_by:
        try:
            authorize(
                request.role,
                Permission.REQUEST_RESTORE,
                actor=request.requested_by,
                resource=f"{request.workload_id}:{request.recovery_point_id}->{request.target_id}",
                audit_log=audit,
            )
        except GuardrailViolationError as exc:
            _sync_audit()
            _raise_guardrail_http(exc)

        rid = f"RST-{uuid.uuid4().hex[:8].upper()}"
        if not assessment.approved:
            refused = blocked_restore_evidence(
                request,
                restore_id=rid,
                reason=assessment.blocked_reason or "not an approved recovery point",
                logs=[f"Restore request {rid} refused before approval: not an approved recovery point."],
                audit_log=audit,
                action="RECOVERY_POINT_GUARDRAIL",
                extra_checks={"point_trust": _point_trust(assessment)},
            )
            get_store().save_restore(
                request=request,
                evidence=refused,
                validation=refused.checks,
                idempotency_key=idem,
            )
            _sync_audit()
            return refused
        ticket = get_ticketing_adapter().create_ticket(
            title=f"Controlled Restore Request for {workload.workload_id}",
            workload_id=workload.workload_id,
            requested_by=request.requested_by,
            scenario_id=request.scenario_id,
        )
        entry = audit.append(
            actor=request.requested_by,
            role=request.role,
            action="CONTROLLED_RESTORE_REQUESTED",
            resource=rid,
            outcome="PENDING_APPROVAL",
            details={"ticket_id": ticket.ticket_id},
        )
        pending_ev = RestoreEvidence(
            restore_id=rid,
            workload_id=request.workload_id,
            recovery_point_id=request.recovery_point_id,
            target_id=request.target_id,
            status="PENDING_APPROVAL",
            requested_by=request.requested_by,
            scenario_id=request.scenario_id,
            checks={"ticket_id": ticket.ticket_id, "watermark": SYNTHETIC_WATERMARK},
            logs=[
                f"Restore {rid} queued awaiting four-eyes RecoveryApprover sign-off (ticket {ticket.ticket_id})."
            ],
            created_at=datetime.now(timezone.utc),
            audit_hash=entry.entry_hash,
        )
        get_store().save_restore(
            request=request,
            evidence=pending_ev,
            validation=pending_ev.checks,
            idempotency_key=idem,
        )
        _sync_audit()
        return pending_ev

    # Immediate execution requires four-eyes approval
    try:
        evidence, validation = execute_controlled_restore(
            request,
            workload=workload,
            recovery_point=rp,
            target=target,
            scenario=scenario,
            approver_role=Role.RECOVERY_APPROVER,
            audit_log=audit,
            point_block_reason=assessment.blocked_reason,
            point_trust=_point_trust(assessment),
        )
    except GuardrailViolationError as exc:
        _sync_audit()
        _raise_guardrail_http(exc)

    ticket = get_ticketing_adapter().create_ticket(
        title=f"Controlled Restore {evidence.status} for {workload.workload_id}",
        workload_id=workload.workload_id,
        requested_by=request.requested_by,
        scenario_id=request.scenario_id,
        approved_by=request.approved_by,
    )
    get_ticketing_adapter().update_ticket_status(
        ticket.ticket_id, evidence.status, f"hash_match={evidence.hash_match}"
    )
    get_store().save_restore(
        request=request,
        evidence=evidence,
        validation=validation,
        idempotency_key=idem,
    )
    _sync_audit()
    return evidence


@router.post("/restore/{restore_id}/approve", response_model=RestoreEvidence)
def approve_or_reject_restore(
    restore_id: str, approval: RestoreApprovalRequest,
    authorization: Optional[str] = Header(default=None),
):
    _actor_role(approval.approved_by, approval.approver_role, authorization,
                default=Role.RECOVERY_APPROVER)
    rec = get_store().get_restore(restore_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Restore request not found.")
    req: RestoreRequest = rec["request"]
    prev_ev: RestoreEvidence = rec["evidence"]
    if prev_ev.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=409,
            detail=f"Restore '{restore_id}' is already in status '{prev_ev.status}'.",
        )

    audit = get_audit_log()
    updated_req = req.model_copy(
        update={"approved_by": approval.approved_by, "execute_immediately": True}
    )
    try:
        authorize(
            approval.approver_role,
            Permission.APPROVE_RESTORE,
            actor=approval.approved_by,
            resource=restore_id,
            audit_log=audit,
        )
        validate_four_eyes_approval(
            updated_req, approver_role=approval.approver_role, audit_log=audit
        )
    except GuardrailViolationError as exc:
        _sync_audit()
        _raise_guardrail_http(exc)

    decision = approval.decision  # validated: exactly APPROVE or REJECT
    if decision == "REJECT":
        entry = audit.append(
            actor=approval.approved_by,
            role=approval.approver_role,
            action="CONTROLLED_RESTORE_REJECTED",
            resource=restore_id,
            outcome="REJECTED",
            details={"comment": approval.comment},
        )
        rejected_ev = prev_ev.model_copy(
            update={
                "status": "REJECTED",
                "approved_by": approval.approved_by,
                "logs": prev_ev.logs
                + [f"Rejected by {approval.approved_by}: {approval.comment or 'No reason'}"],
                "audit_hash": entry.entry_hash,
            }
        )
        get_store().save_restore(
            request=updated_req,
            evidence=rejected_ev,
            validation={"rejected_by": approval.approved_by, "comment": approval.comment},
            idempotency_key=rec["idempotency_key"],
        )
        _sync_audit()
        return rejected_ev

    bundle = get_bundle()
    workload = bundle.get_workload(req.workload_id)
    rp = bundle.get_recovery_point(req.recovery_point_id)
    target = bundle.get_target(req.target_id)
    scenario = (
        get_catalog_dataset().scenarios.get(req.scenario_id)
        if req.scenario_id
        else None
    )
    if workload is None or rp is None or target is None:
        raise HTTPException(
            status_code=409,
            detail=f"Restore '{restore_id}' refers to a workload, recovery point or target that no longer exists.",
        )
    assessment = _assess_restore(req.workload_id, req.recovery_point_id, req.scenario_id)

    try:
        evidence, validation = execute_controlled_restore(
            updated_req,
            workload=workload,
            recovery_point=rp,
            target=target,
            scenario=scenario,
            approver_role=approval.approver_role,
            audit_log=audit,
            restore_id=restore_id,
            point_block_reason=assessment.blocked_reason,
            point_trust=_point_trust(assessment),
        )
    except GuardrailViolationError as exc:
        _sync_audit()
        _raise_guardrail_http(exc)

    get_store().save_restore(
        request=updated_req,
        evidence=evidence,
        validation=validation,
        idempotency_key=rec["idempotency_key"],
    )
    _sync_audit()
    return evidence


@router.get("/restores")
def list_restores():
    items = [r.model_dump(mode="json") for r in get_store().list_restores()]
    return {"items": items, "total": len(items), "watermark": SYNTHETIC_WATERMARK}


@router.get("/restore/{restore_id}", response_model=RestoreEvidence)
def get_restore(restore_id: str):
    rec = get_store().get_restore(restore_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Restore record not found.")
    return rec["evidence"]


@router.get("/restore/{restore_id}/validation")
def get_restore_validation(restore_id: str):
    rec = get_store().get_restore(restore_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Restore record not found.")
    ev: RestoreEvidence = rec["evidence"]
    return {
        "restore_id": restore_id,
        "status": ev.status,
        "workload_id": ev.workload_id,
        "recovery_point_id": ev.recovery_point_id,
        "target_id": ev.target_id,
        "sha256_before": ev.sha256_before,
        "sha256_after": ev.sha256_after,
        "hash_match": ev.hash_match,
        "elapsed_seconds": ev.elapsed_seconds,
        "sandbox_mode": ev.sandbox_mode,
        "watermark": ev.watermark,
        "checks": rec["validation"],
        "logs": ev.logs,
        "audit_hash": ev.audit_hash,
    }


def _ensure_reports(simulation_id: str) -> Dict[str, Any]:
    # Rebuild on read so what-if comparisons and later controlled restores appear in the report.
    rec = get_store().get_simulation_record(simulation_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Simulation not found.")
    bundle = get_bundle()
    scenario = get_catalog_dataset().scenarios.get(rec["scenario_id"])
    deps = [d.model_dump(mode="json") for d in bundle.dependencies]
    workload_ids = {p["workload_id"] for p in rec["report_plans"]}
    evidence = [
        restore.model_dump(mode="json")
        for restore in get_store().list_restores(limit=10_000)
        if restore.scenario_id == rec["scenario_id"] and restore.workload_id in workload_ids
    ]
    reports = generate_simulation_reports(
        rec["result"], scenario, rec["report_plans"], dependencies=deps,
        evidence_list=evidence,
    )
    get_store().save_reports(simulation_id, reports)
    return reports


@router.get("/reports/{simulation_id}")
def get_report(simulation_id: str, format: str = "json"):
    reports = _ensure_reports(simulation_id)
    if format in ("management", "management_json"):
        return reports["management_json"]
    if format == "management_html":
        return HTMLResponse(content=reports["management_html"])
    if format in ("management_md", "management_markdown"):
        return PlainTextResponse(content=reports["management_markdown"], media_type="text/markdown")
    if format == "html":
        return HTMLResponse(content=reports["technical_html"])
    if format in ("md", "markdown"):
        return PlainTextResponse(
            content=reports["technical_markdown"], media_type="text/markdown"
        )
    return {
        "simulation_id": simulation_id,
        "format": format,
        "result": reports["result"],
        "sections": reports["technical_json"]["sections"],
        "management_summary": reports["management_json"],
        "markdown": reports["technical_markdown"],
    }


@router.get("/reports/{simulation_id}/json")
def download_report_json(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return JSONResponse(
        content=reports["technical_json"],
        headers={
            "Content-Disposition": f'attachment; filename="recoverready-{simulation_id}.json"'
        },
    )


@router.get("/reports/{simulation_id}/html")
def download_report_html(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return HTMLResponse(
        content=reports["technical_html"],
        headers={
            "Content-Disposition": f'attachment; filename="recoverready-{simulation_id}.html"'
        },
    )


@router.get("/reports/{simulation_id}/markdown")
def download_report_markdown(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return PlainTextResponse(
        content=reports["technical_markdown"],
        media_type="text/markdown",
        headers={
            "Content-Disposition": f'attachment; filename="recoverready-{simulation_id}.md"'
        },
    )


@router.get("/reports/{simulation_id}/management/json")
def download_management_json(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return JSONResponse(content=reports["management_json"])


@router.get("/reports/{simulation_id}/management/html")
def download_management_html(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return HTMLResponse(content=reports["management_html"])


@router.get("/reports/{simulation_id}/management/markdown")
def download_management_markdown(simulation_id: str):
    reports = _ensure_reports(simulation_id)
    return PlainTextResponse(content=reports["management_markdown"], media_type="text/markdown")


@router.get("/audit")
def get_audit_trail():
    log = get_audit_log()
    verification = log.verify()
    return {
        "total": len(log.entries),
        "head_hash": log.head_hash,
        "verification": verification.model_dump(mode="json"),
        "entries": [e.model_dump(mode="json") for e in reversed(log.entries)],
    }


@router.get("/audit/verify")
def verify_audit_trail():
    return get_audit_log().verify().model_dump(mode="json")
