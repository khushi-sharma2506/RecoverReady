"""One workload's plan in the shape the report generator (src.reporting) reads.

``generate_reports(plan)`` and ``python -m src.reporting --plan-file`` take a single-workload plan
with ``status``, ``timing``, ``reasons`` and so on. This builds that dictionary from an EngineRun, so
the reports are produced from the engine's real output rather than a hand-written sample.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

import networkx as nx

from src.models import Verdict

from .assumptions import ASSUMPTION_IDS
from .capacity import recovery_volume_gb
from .explain import BLOCKER_TEXT, fmt_minutes
from .simulate import EngineRun, WorkloadOutcome

SYNTHETIC_NOTE = "Synthetic simulation only; no production restore is performed."


def _iso(ts: Optional[datetime]) -> Optional[str]:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _within(verdict: Verdict) -> Optional[bool]:
    """True when the estimate is inside the objective (Met or At risk), None when it can't be estimated."""
    if verdict == Verdict.BLOCKED:
        return None
    return verdict in (Verdict.MET, Verdict.AT_RISK)


def _round(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 2)


def _recovery_sequence(run: EngineRun, workload_id: str) -> List[str]:
    """Prerequisites recovered in this run, in wave order, ending with the workload itself."""
    g = run.graph
    if g is None or workload_id not in g:
        return [workload_id]
    try:
        before = nx.ancestors(g, workload_id)
    except nx.NetworkXError:
        before = set()
    wave = {w: o.wave for w, o in run.outcomes.items()}
    return sorted(before, key=lambda w: (wave.get(w, 0), w)) + [workload_id]


def _reasons(o: WorkloadOutcome) -> List[str]:
    w = o.workload
    out: List[str] = []
    if o.blocker:
        out.append(f"Blocked ({o.blocker}): {BLOCKER_TEXT.get(o.blocker, o.blocker)} - {o.blocker_detail}")
    loss = o.rpo.data_loss_minutes
    if loss is not None and o.rpo_verdict == Verdict.FAILED:
        out.append(f"RPO exceeded: {loss:,.1f} > {w.rpo_minutes} minutes")
    elif loss is not None and o.rpo_verdict == Verdict.AT_RISK:
        out.append(f"RPO at risk: {loss:,.1f} of {w.rpo_minutes} minutes used")
    if o.scheduled is not None:
        total = o.scheduled.components.total
        if o.rto_verdict == Verdict.FAILED:
            out.append(f"RTO exceeded: {total:,.1f} > {w.rto_minutes} minutes")
        elif o.rto_verdict == Verdict.AT_RISK:
            out.append(f"RTO at risk: estimate {total:,.1f} min, P90 {o.p90:,.1f} min, objective {w.rto_minutes} min")
    if o.policy_flagged:
        out.append(
            f"Backup policy exposure: the schedule can lose up to {fmt_minutes(o.policy_exposure_minutes)} "
            f"against a {fmt_minutes(w.rpo_minutes)} RPO"
        )
    if o.impact:
        out.append(o.impact)
    return out


def _rejected_points(o: WorkloadOutcome) -> List[Dict[str, object]]:
    sel = o.selection
    rejected = sel.skipped_newer if sel.selected is not None else [d for d in sel.decisions if not d.usable]
    return [
        {"recovery_point_id": d.point_id, "trust_state": d.state.value, "reasons": [d.why_not()]}
        for d in rejected
    ]


def _rejected_targets(o: WorkloadOutcome) -> List[Dict[str, object]]:
    if o.choice is None:
        return []
    return [{"target_id": c.target_id, "reasons": list(c.reasons)} for c in o.choice.checks if not c.eligible]


def _timing(run: EngineRun, o: WorkloadOutcome) -> Dict[str, Optional[float]]:
    a = run.assumptions
    sch = o.scheduled
    point = o.selection.selected.point if o.selection.selected else None
    volume = recovery_volume_gb(o.workload, point, a, o.scenario)
    c = sch.components if sch else None
    return {
        "provision_minutes": _round(c.provision) if c else None,
        "queue_minutes": _round(c.queue) if c else None,
        "retrieval_minutes": _round(c.retrieve) if c else None,
        "transfer_minutes": _round(c.transfer) if c else None,
        "restore_processing_minutes": _round(c.restore) if c else None,
        "dependency_wait_minutes": _round(c.dep_wait) if c else None,
        "startup_minutes": _round(c.startup) if c else None,
        "validation_minutes": _round(c.validate) if c else None,
        "estimated_rto_minutes": _round(c.total) if c else None,
        "p50_minutes": _round(o.p50),
        "p90_minutes": _round(o.p90),
        "effective_bandwidth_mbps": _round(sch.effective_mbps) if sch else None,
        "transfer_volume_gb": _round(volume),
        "required_capacity_gb": _round(volume * a.capacity_headroom),
    }


def _assumption_lines(run: EngineRun) -> List[str]:
    values = run.assumptions.as_dict()
    return [SYNTHETIC_NOTE] + [f"{aid} {name} = {values[aid]}" for aid, name in ASSUMPTION_IDS.items()]


def report_plan(run: EngineRun, workload_id: str) -> Dict[str, object]:
    """The single-workload plan dictionary src.reporting.generate_reports expects."""
    if workload_id not in run.outcomes:
        raise ValueError(f"Workload '{workload_id}' is not part of this run")
    o = run.outcomes[workload_id]
    sel = o.selection.selected
    return {
        "status": o.verdict.name,  # MET / AT_RISK / FAILED / BLOCKED
        "verdict": o.verdict.value,
        "workload_id": workload_id,
        "workload_name": o.workload.workload_name,
        "scenario_id": run.scenario.scenario_id,
        "simulation_id": run.simulation_id,
        "inputs_hash": run.inputs_hash,
        "simulation_only": True,
        "incident_time": _iso(run.scenario.incident_time),
        "selected_recovery_point_id": sel.point_id if sel else None,
        "selected_recovery_point_time": _iso(sel.recoverable_time) if sel else None,
        "target_id": o.choice.target.target_id if o.choice and o.choice.target else None,
        "wave": o.wave,
        "recovery_sequence": _recovery_sequence(run, workload_id),
        "data_loss_minutes": _round(o.rpo.data_loss_minutes),
        "rpo_limit_minutes": o.workload.rpo_minutes,
        "rto_limit_minutes": o.workload.rto_minutes,
        "rpo_met": _within(o.rpo_verdict),
        "rto_met": _within(o.rto_verdict),
        "rpo_verdict": o.rpo_verdict.value,
        "rto_verdict": o.rto_verdict.value,
        "timing": _timing(run, o),
        "bottleneck": o.bottleneck,
        "reasons": _reasons(o),
        "rejected_points": _rejected_points(o),
        "rejected_targets": _rejected_targets(o),
        "corrective_actions": list(o.actions),
        "reliability_score": o.to_plan().reliability_score.model_dump(mode="json"),
        "explanation": o.explanation,
        "rule_trace": list(o.trace),
        "assumptions": _assumption_lines(run),
    }


def report_plans(run: EngineRun) -> List[Dict[str, object]]:
    return [report_plan(run, wid) for wid in run.outcomes]
