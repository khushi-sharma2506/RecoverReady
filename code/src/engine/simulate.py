"""Wire trust, capacity, graph, RPO/RTO and explanations into one simulation run.

    run_simulation(dataset, request)  -> models.SimulationResult  (what the API returns)
    run_engine(dataset, request)      -> EngineRun                (every intermediate result)

Condition flags (``SimulationRequest.condition_flags``), all optional:
    target_down:TGT004            the target can't be a source or a destination
    region_down:India             every target in the region is down
    exclude_point:RP00323         treat the point as untrusted (what-if)
    corrupt_point:RP00323         the point fails its integrity check, so it is Corrupted (what-if)
    dependency_down:WL012         that workload is down; anything needing it is blocked
    add_dependency:WL009->WL001   WL009 now depends on WL001 (can create a cycle)
    remove_dependency:DEP003      drop an edge (a dependency_id, or 'A->B')
    available_tb:TGT003=1.5       set a target's free space (capacity what-if)
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

import networkx as nx

from src.models import (
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    SimulationRequest,
    SimulationResult,
    TrustState,
    Verdict,
    WhatIfComparison,
    WhatIfRequest,
    WhatIfWorkloadDelta,
    Workload,
    WorkloadRecoveryPlan,
)

from . import explain
from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from .capacity import CapacityLedger, TargetChoice, TargetLoad, choose_target, find_bottleneck, recovery_volume_gb
from .dataset import Dataset
from .graph import (
    blocked_by_cycles,
    build_dependency_graph,
    dependents,
    find_cycles,
    parse_edge,
    recovery_waves,
    wave_of,
)
from .rto_rpo import (
    RecoveryJob,
    RpoEstimate,
    ScheduledRecovery,
    estimate_rpo,
    exceed_target_probability,
    monte_carlo,
    schedule,
    structural_exposure_minutes,
    to_breakdown,
    verdict_for,
    worst,
)
from .reliability import score_simulation, score_workload
from .trust import Selection, classify_workload_points, select_recovery_point, target_unavailable_reason
from .validate import validate_simulation_result

Request = Union[SimulationRequest, WhatIfRequest]


@dataclass
class Conditions:
    down_targets: Set[str] = field(default_factory=set)
    down_regions: Set[str] = field(default_factory=set)
    excluded_points: Set[str] = field(default_factory=set)
    corrupted_points: Set[str] = field(default_factory=set)
    down_workloads: Set[str] = field(default_factory=set)
    added_edges: List[Tuple[str, str]] = field(default_factory=list)  # (prerequisite, dependent)
    removed_edges: List[Tuple[str, str]] = field(default_factory=list)
    available_tb: Dict[str, float] = field(default_factory=dict)


def parse_conditions(flags: Sequence[str], dataset: Dataset) -> Conditions:
    c = Conditions()
    for raw in flags:
        key, _, value = raw.partition(":")
        key, value = key.strip().lower(), value.strip()
        if not value:
            raise ValueError(f"Condition flag '{raw}' needs a value, e.g. target_down:<target_id>")
        if key == "target_down":
            c.down_targets.add(value)
        elif key == "region_down":
            c.down_regions.add(value)
        elif key == "exclude_point":
            c.excluded_points.add(value)
        elif key == "corrupt_point":
            c.corrupted_points.add(value)
        elif key == "dependency_down":
            c.down_workloads.add(value)
        elif key == "add_dependency":
            if "->" not in value:
                raise ValueError("add_dependency needs 'WORKLOAD->DEPENDS_ON'")
            dependent, prerequisite = (s.strip() for s in value.split("->", 1))
            c.added_edges.append((prerequisite, dependent))
        elif key == "remove_dependency":
            c.removed_edges.append(parse_edge(value, dataset.dependencies))
        elif key == "available_tb":
            tid, _, amount = value.partition("=")
            try:
                c.available_tb[tid.strip()] = float(amount)
            except ValueError:
                raise ValueError("available_tb needs '<target_id>=<terabytes>'") from None
        else:
            raise ValueError(f"Unknown condition flag '{raw}'")
    return c


def apply_target_overrides(targets: Dict[str, RecoveryTarget], request: Request) -> Dict[str, RecoveryTarget]:
    """Bandwidth / concurrency overrides hit ``target_id`` if given, else every target.
    The clean-room capacity override sets free space on every isolated target."""
    out: Dict[str, RecoveryTarget] = {}
    for tid, t in targets.items():
        upd: Dict[str, object] = {}
        hit = request.target_id is None or request.target_id == tid
        if hit and request.bandwidth_mbps_override:
            upd["bandwidth_mbps"] = request.bandwidth_mbps_override
        if hit and request.concurrency_override:
            upd["concurrent_recoveries"] = request.concurrency_override
        if t.isolated and request.clean_room_capacity_tb_override is not None:
            upd["available_tb"] = request.clean_room_capacity_tb_override
        out[tid] = t.model_copy(update=upd) if upd else t
    return out


@dataclass
class WorkloadOutcome:
    workload: Workload
    wave: int
    selection: Selection
    choice: Optional[TargetChoice]
    scheduled: Optional[ScheduledRecovery]
    rpo: RpoEstimate
    rpo_verdict: Verdict
    rto_verdict: Verdict
    verdict: Verdict
    p50: Optional[float]
    p90: Optional[float]
    exceed_prob: Optional[float]
    blocker: Optional[str]
    blocker_detail: Optional[str]
    policy_exposure_minutes: Optional[float]
    policy_flagged: bool
    bottleneck: Optional[str]
    explanation: str
    impact: Optional[str]
    actions: List[str]
    trace: List[str]
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS
    scenario: Optional[Scenario] = None

    def to_plan(self) -> WorkloadRecoveryPlan:
        sel = self.selection.selected
        breakdown = (
            to_breakdown(self.scheduled.components, self.p50 or 0.0, self.p90 or 0.0, self.exceed_prob)
            if self.scheduled
            else None
        )
        rejected_source = (
            self.selection.skipped_newer
            if sel is not None
            else [d for d in self.selection.decisions if not d.usable]
        )
        rejected_points = [
            {
                "recovery_point_id": d.point_id,
                "created_time": d.point.created_time.isoformat(),
                "trust_state": d.state.value,
                "reason": d.why_not(),
            }
            for d in rejected_source[:15]
        ]
        target_checks = (
            [
                {
                    "target_id": c.target_id,
                    "eligible": c.eligible,
                    "reasons": list(c.reasons),
                    "required_gb": round(c.required_gb, 2),
                    "available_gb": round(c.available_gb, 2),
                }
                for c in self.choice.checks
            ]
            if self.choice is not None
            else []
        )
        volume_gb = (
            round(recovery_volume_gb(self.workload, sel.point if sel else None, self.assumptions, self.scenario), 2)
            if self.scheduled is not None
            else None
        )
        rpo_est = round(self.rpo.data_loss_minutes, 1) if self.rpo.data_loss_minutes is not None else None
        rpo_var = round(rpo_est - self.workload.rpo_minutes, 1) if rpo_est is not None else None
        kwargs = dict(
            workload_id=self.workload.workload_id,
            workload_name=self.workload.workload_name,
            wave=self.wave,
            incident_timestamp=self.scenario.incident_time if self.scenario else None,
            selected_recovery_point_id=sel.point_id if sel else None,
            selected_recovery_point_time=sel.recoverable_time if sel else None,
            selected_point_trust_state=sel.state if sel else None,
            selection_reason=self.selection.trace[-1] if self.selection.trace else None,
            selected_target_id=self.choice.target.target_id if self.choice and self.choice.target else None,
            rpo_estimated_minutes=rpo_est,
            rpo_objective_minutes=self.workload.rpo_minutes,
            rpo_variance_minutes=rpo_var,
            rto_objective_minutes=self.workload.rto_minutes,
            rpo_verdict=self.rpo_verdict,
            rto_verdict=self.rto_verdict,
            restore_start_minutes=round(self.scheduled.restore_start, 1) if self.scheduled else None,
            restore_finish_minutes=round(self.scheduled.restore_finish, 1) if self.scheduled else None,
            online_minutes=round(self.scheduled.online, 1) if self.scheduled else None,
            effective_bandwidth_mbps=round(self.scheduled.effective_mbps, 1) if self.scheduled else None,
            transfer_volume_gb=volume_gb,
            required_capacity_gb=round(volume_gb * self.assumptions.capacity_headroom, 2) if volume_gb is not None else None,
            verdict=self.verdict,
            blocker=self.blocker,
            bottleneck=self.bottleneck,
            explanation=self.explanation,
            rule_trace=self.trace,
            rejected_points=rejected_points,
            target_checks=target_checks,
            corrective_actions=list(self.actions),
        )
        if breakdown is not None:
            kwargs["rto_breakdown"] = breakdown
        plan = WorkloadRecoveryPlan(**kwargs)
        return plan.model_copy(update={"reliability_score": score_workload(plan)})


@dataclass
class EngineRun:
    scenario: Scenario
    inputs_hash: str
    outcomes: Dict[str, WorkloadOutcome]
    cycles: List[List[str]]
    waves: Dict[int, List[str]]
    critical_path: List[str]
    critical_path_minutes: float
    bottleneck_summary: str
    corrective_actions: List[str]
    overall_verdict: Verdict
    assumptions: Assumptions = DEFAULT_ASSUMPTIONS
    graph: Optional[nx.DiGraph] = None  # dependencies among this run's workloads
    target_utilization: List[Dict[str, object]] = field(default_factory=list)
    random_seed: int = 42
    indirectly_affected_count: int = 0
    validation_warnings: List[str] = field(default_factory=list)
    data_warnings: List[str] = field(default_factory=list)

    @property
    def simulation_id(self) -> str:
        return f"SIM-{self.inputs_hash[:8].upper()}"

    def to_result(self) -> SimulationResult:
        plans = [o.to_plan() for o in self.outcomes.values()]
        met = sum(1 for p in plans if p.verdict == Verdict.MET)
        at_risk = sum(1 for p in plans if p.verdict == Verdict.AT_RISK)
        failed = sum(1 for p in plans if p.verdict == Verdict.FAILED)
        blocked = sum(1 for p in plans if p.verdict == Verdict.BLOCKED)
        recovered = len(plans) - blocked

        rpo_vals = [p.rpo_estimated_minutes for p in plans if p.rpo_estimated_minutes is not None]
        rto_vals = [p.online_minutes for p in plans if p.online_minutes is not None and p.verdict != Verdict.BLOCKED]
        tier1_rto_vals = [
            p.online_minutes
            for wid, o in self.outcomes.items()
            for p in [o.to_plan()]
            if o.workload.criticality == "Tier-1" and p.online_minutes is not None and p.verdict != Verdict.BLOCKED
        ]

        app_rpo_summary = {
            "worst_case_rpo_minutes": max(rpo_vals) if rpo_vals else None,
            "min_rpo_minutes": min(rpo_vals) if rpo_vals else None,
            "rpo_met_count": sum(1 for p in plans if p.rpo_verdict == Verdict.MET),
            "rpo_at_risk_count": sum(1 for p in plans if p.rpo_verdict == Verdict.AT_RISK),
            "rpo_failed_count": sum(1 for p in plans if p.rpo_verdict == Verdict.FAILED),
            "rpo_blocked_count": sum(1 for p in plans if p.rpo_verdict == Verdict.BLOCKED),
        }
        app_rto_summary = {
            "makespan_minutes": max(rto_vals) if rto_vals else None,
            "critical_path_minutes": round(self.critical_path_minutes, 1),
            "worst_tier1_rto_minutes": max(tier1_rto_vals) if tier1_rto_vals else None,
            "rto_met_count": sum(1 for p in plans if p.rto_verdict == Verdict.MET),
            "rto_at_risk_count": sum(1 for p in plans if p.rto_verdict == Verdict.AT_RISK),
            "rto_failed_count": sum(1 for p in plans if p.rto_verdict == Verdict.FAILED),
            "rto_blocked_count": sum(1 for p in plans if p.rto_verdict == Verdict.BLOCKED),
            "aggregation_note": "Makespan equals maximum chain completion time (not an average).",
        }

        res = SimulationResult(
            simulation_id=self.simulation_id,
            inputs_hash=self.inputs_hash,
            scenario_id=self.scenario.scenario_id,
            scenario_name=self.scenario.scenario_name,
            incident_timestamp=self.scenario.incident_time,
            random_seed=self.random_seed,
            overall_verdict=self.overall_verdict,
            affected_workload_count=len(plans),
            directly_affected_count=len(plans),
            indirectly_affected_count=self.indirectly_affected_count,
            recovered_count=recovered,
            met_count=met,
            at_risk_count=at_risk,
            failed_count=failed,
            blocked_count=blocked,
            reliability_score=score_simulation(
                plans,
                {wid: outcome.workload.criticality for wid, outcome in self.outcomes.items()},
                self.overall_verdict,
            ),
            circular_dependencies=self.cycles,
            recovery_waves=self.waves,
            critical_path=self.critical_path,
            critical_path_minutes=round(self.critical_path_minutes, 1),
            workload_plans=plans,
            target_utilization=list(self.target_utilization),
            application_rpo_summary=app_rpo_summary,
            application_rto_summary=app_rto_summary,
            bottleneck_summary=self.bottleneck_summary,
            corrective_actions=self.corrective_actions,
            assumptions=self.assumptions.as_dict(),
            measured_parameters=[
                "workload.data_size_gb",
                "workload.rpo_minutes",
                "workload.rto_minutes",
                "policy.interval_hours",
                "policy.retention_days",
                "target.available_tb",
                "target.bandwidth_mbps",
                "target.concurrent_recoveries",
                "recovery_point.created_time",
                "backup_job.start_time",
            ],
            estimated_parameters=[
                "rto_breakdown.queue_minutes (discrete-event contention model)",
                "rto_breakdown.retrieve_minutes (A2)",
                "rto_breakdown.transfer_minutes (A1 network efficiency)",
                "rto_breakdown.restore_minutes (A3 platform restore profile)",
                "rto_breakdown.validate_minutes (A4 validation duration)",
                "rto_breakdown.p50_minutes / p90_minutes (A7/A8 Monte Carlo modeled range)",
            ],
            plausibility_passed=len(self.validation_warnings) == 0,
            validation_warnings=list(self.validation_warnings),
            data_warnings=list(self.data_warnings),
            simulation_only=True,
        )
        return res


def inputs_hash(dataset: Dataset, request: Request, a: Assumptions) -> str:
    payload = json.dumps(
        {"request": request.model_dump(mode="json"), "assumptions": a.as_dict(), "data": dataset.fingerprint()},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _objectives(w: Workload, request: Request) -> Workload:
    upd: Dict[str, int] = {}
    if isinstance(request, WhatIfRequest):
        if request.rpo_target_override_minutes:
            upd["rpo_minutes"] = request.rpo_target_override_minutes
        if request.rto_target_override_minutes:
            upd["rto_minutes"] = request.rto_target_override_minutes
    return w.model_copy(update=upd) if upd else w


def _expand_synthetic_scale(dataset: Dataset, scenario: Scenario, seed: int) -> Tuple[Dataset, List[str]]:
    """Deterministically generate labelled synthetic workloads for mass concurrent stress runs."""
    count = scenario.synthetic_scale_count
    if count <= 0:
        return dataset, []
    from src.models import BackupJob as ModelBackupJob, BackupPolicy

    rng = random.Random(seed)
    base_wls = list(dataset.workloads.values())
    target_ids = sorted(dataset.targets.keys())
    workloads = dict(dataset.workloads)
    policies = dict(dataset.policies)
    jobs = dict(dataset.jobs)
    rps = list(dataset.recovery_points)
    added_ids: List[str] = []

    for idx in range(1, count + 1):
        tmpl = base_wls[(idx - 1) % len(base_wls)]
        wid = f"SYN-W{idx:04d}"
        pid = f"SYN-P{idx:04d}"
        jid = f"SYN-J{idx:04d}"
        rpid = f"SYN-R{idx:04d}"
        tid = target_ids[idx % len(target_ids)]
        tier = rng.choice(["Tier-1", "Tier-2", "Tier-3"])
        size_gb = float(rng.choice([25, 50, 100, 150, 200, 300]))
        workloads[wid] = tmpl.model_copy(
            update={
                "workload_id": wid,
                "workload_name": f"Synthetic Stress Workload {idx:04d}",
                "criticality": tier,
                "data_size_gb": size_gb,
                "rpo_minutes": 60 if tier == "Tier-1" else 240,
                "rto_minutes": 180 if tier == "Tier-1" else 480,
            }
        )
        base_pol = dataset.policies.get(tmpl.workload_id)
        if base_pol is not None:
            policies[wid] = BackupPolicy(
                **{
                    **base_pol.model_dump(),
                    "policy_id": pid,
                    "workload_id": wid,
                    "immutability_enabled": True,
                }
            )
        end_ts = scenario.incident_time - timedelta(minutes=rng.randint(15, 90))
        start_ts = end_ts - timedelta(minutes=15)
        jobs[jid] = ModelBackupJob(
            job_id=jid,
            workload_id=wid,
            policy_id=pid,
            start_time=start_ts,
            end_time=end_ts,
            status="SUCCESS",
            backup_type="Incremental",
            backup_size_gb=round(size_gb * 0.1, 2),
            duration_minutes=15.0,
            target_id=tid,
            error_code=None,
        )
        rps.append(
            RecoveryPoint(
                recovery_point_id=rpid,
                workload_id=wid,
                job_id=jid,
                created_time=end_ts,
                backup_type="Incremental",
                backup_size_gb=round(size_gb * 0.1, 2),
                integrity_status="VERIFIED",
                malware_scan_status="CLEAN",
                immutable=True,
                replicated=True,
                isolated_copy=False,
            )
        )
        added_ids.append(wid)

    expanded = Dataset(
        workloads=workloads,
        policies=policies,
        targets=dict(dataset.targets),
        jobs=jobs,
        recovery_points=rps,
        dependencies=list(dataset.dependencies),
        scenarios=dict(dataset.scenarios),
    )
    return expanded, added_ids


def run_engine(dataset: Dataset, request: Request, assumptions: Optional[Assumptions] = None) -> EngineRun:
    a = assumptions or DEFAULT_ASSUMPTIONS
    if request.scenario_id not in dataset.scenarios:
        raise ValueError(f"Unknown scenario '{request.scenario_id}'")
    scenario = dataset.scenarios[request.scenario_id]
    extra_ids: List[str] = []
    if scenario.synthetic_scale_count > 0 and not request.workload_ids:
        dataset, extra_ids = _expand_synthetic_scale(dataset, scenario, request.seed)
    if isinstance(request, WhatIfRequest):
        scn_updates: Dict[str, object] = {}
        if request.unavailable_regions_override is not None:
            scn_updates["unavailable_regions"] = list(request.unavailable_regions_override)
        if request.unavailable_targets_override is not None:
            scn_updates["unavailable_targets"] = list(request.unavailable_targets_override)
        if request.require_clean_room_override is not None:
            scn_updates["required_target_type"] = a.isolated_copy_target_type if request.require_clean_room_override else None
            if not request.require_clean_room_override and scenario.scenario_type in a.clean_room_scenario_types:
                a = a.with_overrides(clean_room_scenario_types=())
        if scn_updates:
            scenario = scenario.model_copy(update=scn_updates)
    run_ids = list(request.workload_ids or (list(scenario.affected_workloads) + extra_ids))
    if not run_ids:
        raise ValueError(f"Scenario '{scenario.scenario_id}' has no affected workloads to recover")
    unknown = [w for w in run_ids if w not in dataset.workloads]
    if unknown:
        raise ValueError(f"Unknown workload(s): {unknown}")
    if request.target_id and request.target_id not in dataset.targets:
        raise ValueError(f"Unknown target '{request.target_id}'")
    if isinstance(request, WhatIfRequest):
        bad_prio = sorted(w for w in request.priority_overrides if w not in dataset.workloads)
        if bad_prio:
            raise ValueError(f"Unknown workload(s) in priority_overrides: {bad_prio}")
        bad_tgt = sorted(t for t in (request.unavailable_targets_override or []) if t not in dataset.targets)
        if bad_tgt:
            raise ValueError(f"Unknown target(s) in unavailable_targets_override: {bad_tgt}")

    cond = parse_conditions(request.condition_flags, dataset)
    removed = list(cond.removed_edges)
    if isinstance(request, WhatIfRequest) and request.break_cycle_edge:
        removed.append(parse_edge(request.break_cycle_edge, dataset.dependencies))
    targets = apply_target_overrides(dataset.targets, request)
    for tid, tb in scenario.target_capacity_overrides_tb.items():
        if tid in targets:
            targets[tid] = targets[tid].model_copy(update={"available_tb": tb})
    for tid, tb in cond.available_tb.items():
        if tid not in targets:
            raise ValueError(f"Unknown target '{tid}' in available_tb flag")
        targets[tid] = targets[tid].model_copy(update={"available_tb": tb})
    workloads = {w: _objectives(dataset.workloads[w], request) for w in run_ids}

    graph = build_dependency_graph(dataset.dependencies, nodes=run_ids, removed=removed, extra=cond.added_edges)
    estate = build_dependency_graph(dataset.dependencies, removed=removed, extra=cond.added_edges)
    # A loop blocks a workload even when the other members are outside this run: its chain of
    # prerequisites never bottoms out, so it can't be brought online in a valid order.
    run_set = set(run_ids)
    cycles = [c for c in find_cycles(estate) if run_set.intersection(c)]
    in_cycle = {n for c in cycles for n in c}
    cycle_blocked = blocked_by_cycles(estate, cycles) & run_set
    waves = recovery_waves(graph)
    wave_map = wave_of(waves)

    # 1. trust + selection
    selections: Dict[str, Selection] = {}
    for wid in run_ids:
        points = [
            p.model_copy(update={"integrity_status": "FAILED"}) if p.recovery_point_id in cond.corrupted_points else p
            for p in dataset.points_for(wid)
        ]
        decisions = classify_workload_points(
            points, dataset.jobs, dataset.policies.get(wid), scenario, targets, a,
            cond.down_targets, cond.down_regions, cond.excluded_points,
        )
        selections[wid] = select_recovery_point(wid, decisions, scenario)

    # 2. pre-schedule blockers
    blockers: Dict[str, Tuple[str, str]] = {}
    # No usable copy only because every target of the required type is down: the destination is the problem.
    req_type = scenario.required_target_type
    dest_down = [
        target_unavailable_reason(t, scenario, set(scenario.unavailable_targets) | set(cond.down_targets),
                                  set(scenario.unavailable_regions) | set(cond.down_regions))
        for t in targets.values() if t.target_type == req_type
    ] if req_type else []
    for wid in run_ids:
        sel = selections[wid]
        if sel.blocker == "NO_AVAILABLE_COPY" and req_type and all(dest_down):
            why = f"every {req_type} target is unavailable: " + "; ".join(dest_down) if dest_down else f"no target has type {req_type}"
            blockers[wid] = ("NO_ELIGIBLE_TARGET", why)
        elif sel.blocker:
            blockers[wid] = (sel.blocker, sel.blocker_detail or "")
        elif wid in in_cycle:
            cyc = next(c for c in cycles if wid in c)
            blockers[wid] = ("CIRCULAR_DEPENDENCY", " -> ".join(cyc + [cyc[0]]))
        elif wid in cycle_blocked:
            blockers[wid] = ("DEPENDENCY_BLOCKED", "depends on a workload inside a circular dependency")
        elif wid in cond.down_workloads:
            blockers[wid] = ("DEPENDENCY_BLOCKED", f"{wid} is flagged down")
        else:
            needs_down = sorted(p for p in (estate.predecessors(wid) if wid in estate else []) if p in cond.down_workloads)
            if needs_down:
                blockers[wid] = ("DEPENDENCY_BLOCKED", f"needs {', '.join(needs_down)}, which is down")

    # 3. targets, in priority order, sharing capacity
    prio_overrides = request.priority_overrides if isinstance(request, WhatIfRequest) else {}
    sched_policy = request.scheduling_policy if isinstance(request, WhatIfRequest) else "tier_weighted"

    def priority(wid: str) -> Tuple:
        w = workloads[wid]
        custom = prio_overrides.get(wid, a.tier_rank.get(w.criticality, 99))
        if sched_policy == "rto_first":
            return (wave_map.get(wid, 0), w.rto_minutes, custom, wid)
        if sched_policy == "size_first":
            return (wave_map.get(wid, 0), w.data_size_gb, custom, wid)
        return (wave_map.get(wid, 0), custom, w.rto_minutes, wid)

    ledger = CapacityLedger(targets)
    choices: Dict[str, TargetChoice] = {}
    jobs: List[RecoveryJob] = []
    for wid in sorted(run_ids, key=priority):
        if wid in blockers:
            continue
        sel = selections[wid]
        choice = choose_target(workloads[wid], sel.selected, targets, scenario, ledger, a,
                               cond.down_targets, cond.down_regions, request.target_id)
        choices[wid] = choice
        if choice.blocker:
            blockers[wid] = (choice.blocker, choice.blocker_detail or "")
            continue
        dest, src = choice.target, choice.source
        jobs.append(RecoveryJob(
            workload_id=wid,
            target_id=dest.target_id,
            target_bandwidth_mbps=float(dest.bandwidth_mbps),
            target_slots=dest.concurrent_recoveries,
            source_bandwidth_mbps=float(targets[src.target_id].bandwidth_mbps),
            source_type=targets[src.target_id].target_type,
            platform=workloads[wid].platform,
            volume_gb=recovery_volume_gb(workloads[wid], sel.selected.point, a, scenario),
            priority=priority(wid),
            tier=workloads[wid].criticality,
        ))

    # 4. schedule
    scheduled, dep_blocked = schedule(jobs, graph, a, blocked=set(blockers))
    for wid in sorted(dep_blocked):
        if wid not in blockers:
            bad = [p for p in graph.predecessors(wid) if p in blockers or p in dep_blocked]
            blockers[wid] = ("DEPENDENCY_BLOCKED", f"needs {', '.join(sorted(bad))}, which cannot be recovered")

    # 5. outcomes
    outcomes: Dict[str, WorkloadOutcome] = {}
    for wid in run_ids:
        w = workloads[wid]
        sel = selections[wid]
        choice = choices.get(wid)
        sch = scheduled.get(wid) if wid not in blockers else None
        rpo = estimate_rpo(sel.selected.recoverable_time if sel.selected else None, scenario.incident_time, w.rpo_minutes, a)
        p50 = p90 = exceed_prob = None
        if sch is not None:
            p50, p90 = monte_carlo(sch.components, a.monte_carlo_runs, a.monte_carlo_jitter, request.seed, wid)
            exceed_prob = exceed_target_probability(
                sch.components, w.rto_minutes, a.monte_carlo_runs, a.monte_carlo_jitter, request.seed, wid
            )
            rto_verdict = verdict_for(sch.components.total, w.rto_minutes, a, p90)
        else:
            rto_verdict = Verdict.BLOCKED
        blocker, detail = blockers.get(wid, (None, None))
        verdict = Verdict.BLOCKED if blocker else worst([rpo.verdict, rto_verdict])

        policy = dataset.policies.get(wid)
        exposure = structural_exposure_minutes(policy.interval_hours) if policy else None
        flagged = exposure is not None and exposure > w.rpo_minutes

        bottleneck = None
        if sch is not None:
            big = sch.components.largest()
            bottleneck = f"{big} ({explain.fmt_minutes(getattr(sch.components, big))}) on {sch.target_id}"

        skipped_loss = {
            d.point_id: max(0.0, (scenario.incident_time - d.recoverable_time).total_seconds() / 60.0)
            for d in sel.skipped_newer
        }
        target = choice.target if choice else None
        share_fraction = (sch.share_mbps / target.bandwidth_mbps) if sch and target else 1.0
        actions = explain.corrective_actions(
            w, policy, sel, rpo, sch.components if sch else None, rto_verdict, target,
            recovery_volume_gb(w, sel.selected.point if sel.selected else None, a, scenario), share_fraction,
            skipped_loss, blocker, a,
        )
        if blocker == "CIRCULAR_DEPENDENCY":
            actions.append(f"{wid}: break the cycle {detail} (for example a break-glass identity account), then re-run.")

        impact = explain.rto_miss_impact(w, sch.components.total if sch else None, verdict if blocker else rto_verdict,
                                         dependents(estate, wid), dataset.workloads)
        parts = [
            explain.headline(w, verdict, sel, rpo, blocker, sch.components.total if sch else None),
            explain.explain_selection(sel, targets),
        ]
        if blocker and not sel.blocker:
            parts.append(f"Blocked: {explain.BLOCKER_TEXT.get(blocker, blocker)} ({detail}).")
        parts.append(explain.explain_rpo(rpo))
        parts.append(explain.explain_rto(sch.components if sch else None, p90, w.rto_minutes, rto_verdict))
        if flagged:
            parts.append(
                f"Policy exposure (separate from this incident): backups every {policy.interval_hours:g} h can lose up to "
                f"{explain.fmt_minutes(exposure)} against a {explain.fmt_minutes(w.rpo_minutes)} RPO."
            )
        if impact:
            parts.append(impact)

        trace = list(sel.trace)
        if choice:
            trace += choice.trace
        if sch:
            trace += sch.trace
            trace.append(
                f"P50/P90 (modeled, {a.monte_carlo_runs} runs, +/-{a.monte_carlo_jitter:.0%} jitter, seed {request.seed}, A7/A8) = "
                f"{p50:,.1f} / {p90:,.1f} min"
            )
        trace += rpo.trace
        trace.append(
            f"RTO verdict {rto_verdict.value}" + (f": {sch.components.total:,.1f} vs {w.rto_minutes} min" if sch else "")
        )
        if blocker:
            trace.append(f"BLOCKED {blocker}: {detail}")
        trace.append(f"VERDICT {verdict.value} (worst of RPO {rpo.verdict.value} and RTO {rto_verdict.value})"
                     if not blocker else f"VERDICT {verdict.value}")

        outcomes[wid] = WorkloadOutcome(
            w, wave_map.get(wid, 0), sel, choice, sch, rpo, rpo.verdict, rto_verdict, verdict, p50, p90, exceed_prob,
            blocker, detail, exposure, flagged, bottleneck, " ".join(parts), impact, actions, trace, a, scenario,
        )

    # 6. run-level views
    indirect_downstream: Set[str] = set()
    for wid in run_ids:
        indirect_downstream |= dependents(estate, wid)
    indirectly_affected_count = len(indirect_downstream - run_set)

    # Critical path: from the last workload online, follow the prerequisite it actually waited for.
    # Each online time is already measured from the incident, so the end of the chain is its length.
    sched = {wid: o.scheduled for wid, o in outcomes.items() if o.scheduled is not None}
    path: List[str] = []
    path_minutes = 0.0
    if sched:
        cur: Optional[str] = max(sorted(sched), key=lambda w: sched[w].online)
        path_minutes = sched[cur].online
        while cur is not None:
            path.append(cur)
            step = sched[cur]
            cur = step.binding_dependency if step.components.dep_wait > 0 and step.binding_dependency in sched else None
        path.reverse()

    loads: List[TargetLoad] = []
    target_utilization: List[Dict[str, object]] = []
    for tid, t in sorted(targets.items()):
        mine = [o for o in outcomes.values() if o.scheduled and o.scheduled.target_id == tid]
        busy = sum(o.scheduled.components.retrieve + o.scheduled.components.transfer + o.scheduled.components.restore for o in mine)
        loads.append(TargetLoad(tid, [o.workload.workload_id for o in mine], busy, t.concurrent_recoveries, t.bandwidth_mbps))
        used_by_run_gb = round(t.available_tb * 1000.0 - ledger.free_gb(tid), 2)
        total_avail_gb = round(t.available_tb * 1000.0, 2)
        target_utilization.append({
            "target_id": tid,
            "target_name": t.target_name,
            "target_type": t.target_type,
            "region": t.region,
            "isolated": t.isolated,
            "immutable": t.immutable,
            "enabled": t.enabled,
            "bandwidth_mbps": t.bandwidth_mbps,
            "concurrent_recoveries": t.concurrent_recoveries,
            "assigned_workloads": [o.workload.workload_id for o in mine],
            "busy_minutes": round(busy, 2),
            "used_by_run_gb": used_by_run_gb,
            "initial_free_gb": total_avail_gb,
            "remaining_free_gb": round(ledger.free_gb(tid), 2),
            "capacity_utilization_pct": round((used_by_run_gb / total_avail_gb) * 100.0, 1) if total_avail_gb > 0 else 0.0,
        })
    hot = find_bottleneck(loads)
    if hot is None:
        summary = "No recovery could be scheduled: every workload is blocked."
    else:
        t = targets[hot.target_id]
        vol = sum(recovery_volume_gb(outcomes[w].workload, None, a, scenario) for w in hot.workloads)
        last = max(outcomes[w].scheduled.restore_finish for w in hot.workloads)
        summary = (
            f"{t.target_name} ({t.target_id}) is the bottleneck: {len(hot.workloads)} recoveries ({vol:,.0f} GB) "
            f"share {t.concurrent_recoveries} slot(s) and {t.bandwidth_mbps:,} Mbps; its last data restore "
            f"finishes {explain.fmt_minutes(last)} after the incident."
        )

    actions: List[str] = []
    for o in sorted(outcomes.values(), key=lambda o: (-explain_severity(o.verdict), priority(o.workload.workload_id))):
        for act in o.actions:
            if act not in actions:
                actions.append(act)

    run = EngineRun(
        scenario=scenario,
        inputs_hash=inputs_hash(dataset, request, a),
        outcomes=outcomes,
        cycles=cycles,
        waves=waves,
        critical_path=path,
        critical_path_minutes=path_minutes,
        bottleneck_summary=summary,
        corrective_actions=actions,
        overall_verdict=worst(o.verdict for o in outcomes.values()),
        assumptions=a,
        graph=graph,
        target_utilization=target_utilization,
        random_seed=request.seed,
        indirectly_affected_count=indirectly_affected_count,
    )
    run.validation_warnings = validate_simulation_result(
        run.to_result(),
        capacity_by_target_gb={tid: t.available_tb * 1000.0 for tid, t in targets.items()},
    )
    # data-quality notes from loading that touch this run (its scenario, workloads or targets)
    names = set(run_ids) | set(targets) | {scenario.scenario_id}
    run.data_warnings = [w for w in dataset.warnings if names & set(re.findall(r"[\w.-]+", w))]
    return run


def explain_severity(v: Verdict) -> int:
    return {Verdict.MET: 0, Verdict.AT_RISK: 1, Verdict.FAILED: 2, Verdict.BLOCKED: 3}[v]


def run_simulation(dataset: Dataset, request: Request, assumptions: Optional[Assumptions] = None) -> SimulationResult:
    return run_engine(dataset, request, assumptions).to_result()


def compare_results(baseline: SimulationResult, modified: SimulationResult) -> WhatIfComparison:
    """Compute structured before-vs-after what-if deltas between two SimulationResults."""
    base_by_id = {p.workload_id: p for p in baseline.workload_plans}
    mod_by_id = {p.workload_id: p for p in modified.workload_plans}
    ordered_ids = list(dict.fromkeys([*base_by_id.keys(), *mod_by_id.keys()]))

    status_changes: List[str] = []
    deltas: List[WhatIfWorkloadDelta] = []
    base_eligible_targets: Set[str] = set()
    mod_eligible_targets: Set[str] = set()

    for wid in ordered_ids:
        bp = base_by_id.get(wid)
        mp = mod_by_id.get(wid)
        if bp:
            for c in bp.target_checks:
                if c.get("eligible"):
                    base_eligible_targets.add(str(c["target_id"]))
        if mp:
            for c in mp.target_checks:
                if c.get("eligible"):
                    mod_eligible_targets.add(str(c["target_id"]))

        b_verdict = bp.verdict if bp else Verdict.BLOCKED
        m_verdict = mp.verdict if mp else Verdict.BLOCKED
        b_rpo = bp.rpo_estimated_minutes if bp else None
        m_rpo = mp.rpo_estimated_minutes if mp else None
        b_rto = bp.rto_breakdown.total_minutes if bp and bp.verdict != Verdict.BLOCKED else None
        m_rto = mp.rto_breakdown.total_minutes if mp and mp.verdict != Verdict.BLOCKED else None

        rpo_delta = round(m_rpo - b_rpo, 2) if (b_rpo is not None and m_rpo is not None) else None
        rto_delta = round(m_rto - b_rto, 2) if (b_rto is not None and m_rto is not None) else None
        b_tgt = bp.selected_target_id if bp else None
        m_tgt = mp.selected_target_id if mp else None

        changed = (
            b_verdict != m_verdict
            or (rpo_delta is not None and abs(rpo_delta) > 0.01)
            or (rto_delta is not None and abs(rto_delta) > 0.01)
            or b_tgt != m_tgt
        )
        if b_verdict != m_verdict:
            status_changes.append(f"{wid}: {b_verdict.value} -> {m_verdict.value}")

        deltas.append(
            WhatIfWorkloadDelta(
                workload_id=wid,
                workload_name=(mp.workload_name if mp else bp.workload_name if bp else wid),
                baseline_verdict=b_verdict,
                modified_verdict=m_verdict,
                baseline_rpo_minutes=b_rpo,
                modified_rpo_minutes=m_rpo,
                rpo_delta_minutes=rpo_delta,
                baseline_rto_minutes=b_rto,
                modified_rto_minutes=m_rto,
                rto_delta_minutes=rto_delta,
                baseline_target_id=b_tgt,
                modified_target_id=m_tgt,
                changed=changed,
            )
        )

    newly_eligible = sorted(mod_eligible_targets - base_eligible_targets)
    newly_ineligible = sorted(base_eligible_targets - mod_eligible_targets)
    improved = sum(
        1
        for d in deltas
        if explain_severity(d.modified_verdict) < explain_severity(d.baseline_verdict)
        or (d.rto_delta_minutes is not None and d.rto_delta_minutes < -0.5)
        or (d.rpo_delta_minutes is not None and d.rpo_delta_minutes < -0.5)
    )
    degraded = sum(
        1
        for d in deltas
        if explain_severity(d.modified_verdict) > explain_severity(d.baseline_verdict)
        or (d.rto_delta_minutes is not None and d.rto_delta_minutes > 0.5)
        or (d.rpo_delta_minutes is not None and d.rpo_delta_minutes > 0.5)
    )
    summary = (
        f"Overall verdict: {baseline.overall_verdict.value} -> {modified.overall_verdict.value}. "
        f"{improved} workload(s) improved, {degraded} degraded, {len(status_changes)} status transition(s)."
    )
    return WhatIfComparison(
        baseline_simulation_id=baseline.simulation_id,
        modified_simulation_id=modified.simulation_id,
        baseline_verdict=baseline.overall_verdict,
        modified_verdict=modified.overall_verdict,
        baseline_reliability_score=baseline.reliability_score.value if baseline.reliability_score else None,
        modified_reliability_score=modified.reliability_score.value if modified.reliability_score else None,
        reliability_score_delta=(modified.reliability_score.value - baseline.reliability_score.value)
        if baseline.reliability_score and modified.reliability_score else None,
        status_changes=status_changes,
        newly_eligible_targets=newly_eligible,
        newly_ineligible_targets=newly_ineligible,
        bottleneck_before=baseline.bottleneck_summary,
        bottleneck_after=modified.bottleneck_summary,
        critical_path_before=list(baseline.critical_path),
        critical_path_after=list(modified.critical_path),
        workload_deltas=deltas,
        summary=summary,
    )


def classify_points_for_workload(dataset: Dataset, workload_id: str, scenario_id: str,
                                 assumptions: Optional[Assumptions] = None) -> List[RecoveryPoint]:
    """Every point of one workload, newest first, with trust_state and rule_trace filled in."""
    a = assumptions or DEFAULT_ASSUMPTIONS
    if scenario_id not in dataset.scenarios:
        raise ValueError(f"Unknown scenario '{scenario_id}'")
    if workload_id not in dataset.workloads:
        raise ValueError(f"Unknown workload '{workload_id}'")
    scenario = dataset.scenarios[scenario_id]
    decisions = classify_workload_points(
        dataset.points_for(workload_id), dataset.jobs, dataset.policies.get(workload_id), scenario, dataset.targets, a
    )
    return [d.point for d in decisions]


@dataclass(frozen=True)
class RestoreAssessment:
    """Whether one recovery point may be restored, decided by the same trust rules as the simulation."""

    workload_id: str
    recovery_point_id: str
    scenario_id: Optional[str]
    trust_state: TrustState
    reasons: List[str]
    usable_copy_targets: List[str]
    copy_issues: List[str]

    @property
    def approved(self) -> bool:
        return self.trust_state == TrustState.TRUSTED and bool(self.usable_copy_targets)

    @property
    def blocked_reason(self) -> Optional[str]:
        if self.trust_state != TrustState.TRUSTED:
            return f"{self.recovery_point_id} is {self.trust_state.value}: " + "; ".join(self.reasons)
        if not self.usable_copy_targets:
            return f"{self.recovery_point_id} has no reachable copy: " + "; ".join(self.copy_issues)
        return None


def assess_restore_point(dataset: Dataset, workload_id: str, recovery_point_id: str,
                         scenario_id: Optional[str] = None,
                         assumptions: Optional[Assumptions] = None) -> RestoreAssessment:
    """Decide if a point is an approved source for a controlled restore.

    Raises ValueError for an unknown workload, point or scenario, or a point that belongs to another
    workload. With a scenario, every trust rule applies (compromise window, required scan, immutability,
    unavailable targets). Without one there is no incident, so the point is judged as of the workload's
    newest backup: job status, integrity, malware scan (A14), retention and target availability still
    apply; the compromise-window and fault-time rules cannot.
    """
    a = assumptions or DEFAULT_ASSUMPTIONS
    if workload_id not in dataset.workloads:
        raise ValueError(f"Unknown workload '{workload_id}'")
    points = dataset.points_for(workload_id)
    point = next((p for p in points if p.recovery_point_id == recovery_point_id), None)
    if point is None:
        owner = next((p.workload_id for p in dataset.recovery_points if p.recovery_point_id == recovery_point_id), None)
        if owner is None:
            raise ValueError(f"Unknown recovery point '{recovery_point_id}'")
        raise ValueError(f"Recovery point '{recovery_point_id}' belongs to {owner}, not {workload_id}")
    if scenario_id is not None:
        if scenario_id not in dataset.scenarios:
            raise ValueError(f"Unknown scenario '{scenario_id}'")
        scenario = dataset.scenarios[scenario_id]
    else:
        scenario = Scenario(
            scenario_id="AD_HOC_RESTORE",
            scenario_name="Ad-hoc controlled restore",
            description="No incident scenario: judged as of the workload's newest backup.",
            scenario_type="CONTROLLED_RESTORE",
            incident_time=points[0].created_time,
        )
    decisions = classify_workload_points(points, dataset.jobs, dataset.policies.get(workload_id), scenario,
                                         dataset.targets, a)
    d = next(x for x in decisions if x.point_id == recovery_point_id)
    return RestoreAssessment(
        workload_id=workload_id,
        recovery_point_id=recovery_point_id,
        scenario_id=scenario_id,
        trust_state=d.state,
        reasons=list(d.reasons),
        usable_copy_targets=[c.target_id for c in d.usable_copies],
        copy_issues=list(d.copy_issues),
    )
