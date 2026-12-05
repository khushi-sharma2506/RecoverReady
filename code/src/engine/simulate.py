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
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

import networkx as nx

from src.models import (
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    SimulationRequest,
    SimulationResult,
    Verdict,
    WhatIfRequest,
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
    critical_path,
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
    monte_carlo,
    schedule,
    structural_exposure_minutes,
    to_breakdown,
    verdict_for,
    worst,
)
from .trust import Selection, classify_workload_points, select_recovery_point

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
    blocker: Optional[str]
    blocker_detail: Optional[str]
    policy_exposure_minutes: Optional[float]
    policy_flagged: bool
    bottleneck: Optional[str]
    explanation: str
    impact: Optional[str]
    actions: List[str]
    trace: List[str]

    def to_plan(self) -> WorkloadRecoveryPlan:
        sel = self.selection.selected
        breakdown = to_breakdown(self.scheduled.components, self.p50 or 0.0, self.p90 or 0.0) if self.scheduled else None
        kwargs = dict(
            workload_id=self.workload.workload_id,
            workload_name=self.workload.workload_name,
            wave=self.wave,
            selected_recovery_point_id=sel.point_id if sel else None,
            selected_target_id=self.choice.target.target_id if self.choice and self.choice.target else None,
            rpo_estimated_minutes=round(self.rpo.data_loss_minutes, 2) if self.rpo.data_loss_minutes is not None else None,
            verdict=self.verdict,
            bottleneck=self.bottleneck,
            explanation=self.explanation,
            rule_trace=self.trace,
        )
        if breakdown is not None:
            kwargs["rto_breakdown"] = breakdown
        return WorkloadRecoveryPlan(**kwargs)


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

    @property
    def simulation_id(self) -> str:
        return f"SIM-{self.inputs_hash[:8].upper()}"

    def to_result(self) -> SimulationResult:
        return SimulationResult(
            simulation_id=self.simulation_id,
            inputs_hash=self.inputs_hash,
            scenario_id=self.scenario.scenario_id,
            overall_verdict=self.overall_verdict,
            circular_dependencies=self.cycles,
            recovery_waves=self.waves,
            critical_path=self.critical_path,
            workload_plans=[o.to_plan() for o in self.outcomes.values()],
            bottleneck_summary=self.bottleneck_summary,
            corrective_actions=self.corrective_actions,
            simulation_only=True,
        )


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


def run_engine(dataset: Dataset, request: Request, assumptions: Optional[Assumptions] = None) -> EngineRun:
    a = assumptions or DEFAULT_ASSUMPTIONS
    if request.scenario_id not in dataset.scenarios:
        raise ValueError(f"Unknown scenario '{request.scenario_id}'")
    scenario = dataset.scenarios[request.scenario_id]
    run_ids = list(request.workload_ids or scenario.affected_workloads)
    unknown = [w for w in run_ids if w not in dataset.workloads]
    if unknown:
        raise ValueError(f"Unknown workload(s): {unknown}")
    if request.target_id and request.target_id not in dataset.targets:
        raise ValueError(f"Unknown target '{request.target_id}'")

    cond = parse_conditions(request.condition_flags, dataset)
    removed = list(cond.removed_edges)
    if isinstance(request, WhatIfRequest) and request.break_cycle_edge:
        removed.append(parse_edge(request.break_cycle_edge, dataset.dependencies))
    targets = apply_target_overrides(dataset.targets, request)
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
    for wid in run_ids:
        sel = selections[wid]
        if sel.blocker:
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
    def priority(wid: str) -> Tuple:
        w = workloads[wid]
        return (wave_map.get(wid, 0), a.tier_rank.get(w.criticality, 99), w.rto_minutes, wid)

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
            volume_gb=recovery_volume_gb(workloads[wid], sel.selected.point, a),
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
        p50 = p90 = None
        if sch is not None:
            p50, p90 = monte_carlo(sch.components, a.monte_carlo_runs, a.monte_carlo_jitter, request.seed, wid)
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
            recovery_volume_gb(w, sel.selected.point if sel.selected else None, a), share_fraction,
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
                f"Policy exposure (separate from this incident): backups every {policy.interval_hours} h can lose up to "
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
            w, wave_map.get(wid, 0), sel, choice, sch, rpo, rpo.verdict, rto_verdict, verdict, p50, p90,
            blocker, detail, exposure, flagged, bottleneck, " ".join(parts), impact, actions, trace,
        )

    # 6. run-level views
    durations = {wid: o.scheduled.components.total - o.scheduled.components.dep_wait
                 for wid, o in outcomes.items() if o.scheduled is not None}
    path, path_minutes = critical_path(graph, durations)

    loads: List[TargetLoad] = []
    for tid, t in sorted(targets.items()):
        mine = [o for o in outcomes.values() if o.scheduled and o.scheduled.target_id == tid]
        busy = sum(o.scheduled.components.retrieve + o.scheduled.components.transfer + o.scheduled.components.restore for o in mine)
        loads.append(TargetLoad(tid, [o.workload.workload_id for o in mine], busy, t.concurrent_recoveries, t.bandwidth_mbps))
    hot = find_bottleneck(loads)
    if hot is None:
        summary = "No recovery could be scheduled: every workload is blocked."
    else:
        t = targets[hot.target_id]
        vol = sum(recovery_volume_gb(outcomes[w].workload, None, a) for w in hot.workloads)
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

    return EngineRun(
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
    )


def explain_severity(v: Verdict) -> int:
    return {Verdict.MET: 0, Verdict.AT_RISK: 1, Verdict.FAILED: 2, Verdict.BLOCKED: 3}[v]


def run_simulation(dataset: Dataset, request: Request, assumptions: Optional[Assumptions] = None) -> SimulationResult:
    return run_engine(dataset, request, assumptions).to_result()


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
