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
import time
from dataclasses import dataclass, field, replace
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
from .capacity import (
    CapacityLedger,
    TargetChoice,
    TargetLoad,
    choose_target,
    find_bottleneck,
    needs_clean_room,
    recovery_volume_gb,
)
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
    MEGABITS_PER_GB,
    RecoveryJob,
    RpoEstimate,
    ScheduledRecovery,
    estimate_rpo,
    exceed_target_probability,
    monte_carlo,
    restore_minutes,
    run_schedule,
    structural_exposure_minutes,
    to_breakdown,
    verdict_for,
    worst,
)
from .chains import ChainConditions, Chains
from .environment import Environment, common_mode_risks, fault_graph, propagate
from .extended import (
    capacity_summary,
    components_of,
    granular_decision,
    indirect_impacts,
    rebuild_minutes,
    schedule_stats,
)
from .business import service_levels, workload_business
from .network import Network, NetworkConditions, Route
from .third_party import ExternalConditions, assess_external
from .validators import platform_validation
from .reliability import score_simulation, score_workload
from .replication import ReplicationConditions, Replicas
from .reliability import score_simulation, score_workload
from .replication import lag_minutes as replication_lag
from .identity import assess_identity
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
    capacity_reduction_pct: Dict[str, float] = field(default_factory=dict)
    slots: Dict[str, int] = field(default_factory=dict)
    bandwidth: Dict[str, int] = field(default_factory=dict)
    validation_fail: Set[str] = field(default_factory=set)
    granular_unavailable: Set[str] = field(default_factory=set)
    config_missing: Set[str] = field(default_factory=set)
    image_missing: Set[str] = field(default_factory=set)
    volume_unavailable: Set[str] = field(default_factory=set)
    components_down: Set[str] = field(default_factory=set)
    vault_down: bool = False
    compromised: Set[str] = field(default_factory=set)
    net: NetworkConditions = field(default_factory=NetworkConditions)
    rep: ReplicationConditions = field(default_factory=ReplicationConditions)
    chain: ChainConditions = field(default_factory=ChainConditions)
    dependency_class: Dict[str, str] = field(default_factory=dict)  # dependency_id or "dependent->prerequisite" -> class
    identity_failures: Set[str] = field(default_factory=set)
    ext: ExternalConditions = field(default_factory=ExternalConditions)
    validation_check: Dict[str, Set[str]] = field(default_factory=dict)  # workload -> failing checks ("*" = data check)


DEPENDENCY_CLASSES = ("HARD", "SOFT", "OPTIONAL", "CONDITIONAL", "NETWORK", "IDENTITY", "STORAGE", "DATABASE",
                      "THIRD_PARTY", "INFRASTRUCTURE")
# Network injectors: outages make a path unusable, degradations make it slower (never the same thing).
_NET_SET = {"link_down": "down_links", "routing_misconfig": "down_links", "node_down": "down_nodes",
            "gateway_failure": "down_nodes", "vpn_failure": "down_nodes", "firewall_deny": "firewall_deny",
            "tls_failure": "tls_failed"}
_NET_NUMBER = {"bandwidth_reduction": "bandwidth_pct", "saturation": "utilization_pct", "latency_spike": "latency_ms",
               "jitter": "jitter_ms", "packet_loss": "loss_pct", "intermittent": "availability"}
_NET_BLACKHOLE = {"mtu_mismatch": "MTU mismatch black-holes full-size packets",
                  "connection_timeout": "connections time out"}


def _number(key: str, value: str) -> Tuple[str, float]:
    name, _, amount = value.partition("=")
    try:
        return name.strip(), float(amount)
    except ValueError:
        raise ValueError(f"{key} needs '<id>=<number>'") from None


_SET_FLAGS = {
    "granular_unavailable": "granular_unavailable",
    "config_missing": "config_missing", "image_missing": "image_missing", "volume_unavailable": "volume_unavailable",
    "component_down": "components_down", "credential_compromised": "compromised",
}
_TARGET_NUMBER_FLAGS = {"capacity_reduction": ("capacity_reduction_pct", float), "slots": ("slots", int),
                        "bandwidth": ("bandwidth", int)}


def parse_conditions(flags: Sequence[str], dataset: Dataset) -> Conditions:
    c = Conditions()
    for raw in flags:
        key, _, value = raw.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "credential_vault_down":
            c.vault_down = True
            continue
        if key == "dns_outage":
            c.net.dns_down = True
            continue
        if key == "replication_credentials_unavailable":
            c.rep.credentials_unavailable = True
            continue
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
        elif key == "validation_fail":
            wid, _, check = value.partition("=")
            c.validation_fail.add(wid.strip())
            c.validation_check.setdefault(wid.strip(), set()).add(check.strip() or "*")
        elif key == "identity_failure":
            c.identity_failures.add(value.upper())
        elif c.ext.take(key, value):
            pass
        elif key in _SET_FLAGS:
            getattr(c, _SET_FLAGS[key]).add(value)
        elif key in _TARGET_NUMBER_FLAGS:
            name, kind = _TARGET_NUMBER_FLAGS[key]
            tid, _, amount = value.partition("=")
            try:
                number = kind(amount)
            except ValueError:
                raise ValueError(f"{key} needs '<target_id>=<number>'") from None
            if number < 0 or (key == "capacity_reduction" and number > 100):
                raise ValueError(f"{key} value out of range: {amount}")
            getattr(c, name)[tid.strip()] = number
        elif key in _NET_SET:
            getattr(c.net, _NET_SET[key]).add(value)
        elif key in _NET_BLACKHOLE:
            c.net.blackholed[value] = _NET_BLACKHOLE[key]
        elif key in _NET_NUMBER:
            name, number = _number(key, value)
            if key == "intermittent" and not 0 < number <= 1:
                raise ValueError("intermittent availability must be in (0, 1]")
            if key in ("bandwidth_reduction", "saturation", "packet_loss") and not 0 <= number < 100:
                raise ValueError(f"{key} percentage must be in [0, 100)")
            getattr(c.net, _NET_NUMBER[key])[name] = number
        elif key == "region_partition":
            a_, _, b_ = value.partition("|")
            if not b_:
                raise ValueError("region_partition needs '<region>|<region>'")
            c.net.partitions.add((a_.strip(), b_.strip()))
        elif key == "cross_region_congestion":
            try:
                c.net.cross_region_congestion_pct = float(value)
            except ValueError:
                raise ValueError("cross_region_congestion needs a percentage") from None
        elif key == "link_outage":
            lid, _, window = value.partition("=")
            try:
                t0, t1 = (float(x) for x in window.split("-", 1))
            except ValueError:
                raise ValueError("link_outage needs '<link_id>=<from>-<to>' in minutes") from None
            if t1 <= t0:
                raise ValueError("link_outage window must end after it starts")
            c.net.outages.append((lid.strip(), t0, t1))
        elif key == "replication_lag":
            name, number = _number(key, value)
            c.rep.lag_minutes[name] = number
        elif key == "replication_failed":
            c.rep.failed.add(value)
        elif key == "replica_corrupt":
            c.rep.corrupt.add(value)
        elif key == "chain_member_missing":
            c.chain.missing.add(value)
        elif key == "chain_member_corrupt":
            c.chain.corrupt.add(value)
        elif key == "log_gap":
            c.chain.log_gap.add(value)
        elif key == "dependency_class":
            dep, _, cls = value.rpartition("=")
            if cls.strip().upper() not in DEPENDENCY_CLASSES:
                raise ValueError(f"dependency_class must be one of {', '.join(DEPENDENCY_CLASSES)}")
            c.dependency_class[dep.strip()] = cls.strip().upper()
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
    restore_mode: Optional[str] = None
    restore_mode_reason: Optional[str] = None
    full_restore_extra_minutes: Optional[float] = None
    validation_result: Optional[str] = None
    validation_checks: List[Dict[str, str]] = field(default_factory=list)
    infrastructure: Dict[str, object] = field(default_factory=dict)
    route: Dict[str, object] = field(default_factory=dict)
    replica: Dict[str, object] = field(default_factory=dict)
    integrity_dimensions: Dict[str, str] = field(default_factory=dict)
    readiness: Dict[str, Optional[float]] = field(default_factory=dict)
    readiness_state: Optional[str] = None
    external_dependencies: List[Dict[str, object]] = field(default_factory=list)
    business: Dict[str, object] = field(default_factory=dict)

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
            restore_mode=self.restore_mode,
            restore_mode_reason=self.restore_mode_reason,
            full_restore_extra_minutes=self.full_restore_extra_minutes,
            deleted_objects=list(self.scenario.deleted_objects) if self.scenario else [],
            validation_result=self.validation_result,
            validation_checks=list(self.validation_checks),
            infrastructure=dict(self.infrastructure),
            route=dict(self.route),
            replica=dict(self.replica),
            integrity_dimensions=dict(self.integrity_dimensions),
            readiness=dict(self.readiness),
            readiness_state=self.readiness_state,
            external_dependencies=list(self.external_dependencies),
            business=dict(self.business),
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
    incident_details: Dict[str, object] = field(default_factory=dict)
    capacity_summary: Dict[str, object] = field(default_factory=dict)
    schedule_stats: Dict[str, object] = field(default_factory=dict)
    infrastructure_assessment: Dict[str, object] = field(default_factory=dict)
    identity_assessment: Dict[str, object] = field(default_factory=dict)
    indirect_impacts: List[Dict[str, object]] = field(default_factory=list)
    placement_order: List[str] = field(default_factory=list)  # priority order targets were handed out in
    fault_domains: Dict[str, object] = field(default_factory=dict)
    network_assessment: Dict[str, object] = field(default_factory=dict)
    replication_summary: Dict[str, object] = field(default_factory=dict)
    events: List[Dict[str, object]] = field(default_factory=list)
    business_services: List[Dict[str, object]] = field(default_factory=list)
    third_party_assessment: Dict[str, object] = field(default_factory=dict)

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
            incident_details=dict(self.incident_details),
            capacity_summary=dict(self.capacity_summary),
            schedule_stats=dict(self.schedule_stats),
            infrastructure_assessment=dict(self.infrastructure_assessment),
            identity_assessment=dict(self.identity_assessment),
            indirect_impacts=list(self.indirect_impacts),
            fault_domains=dict(self.fault_domains),
            network_assessment=dict(self.network_assessment),
            replication_summary=dict(self.replication_summary),
            events=list(self.events),
            business_services=list(self.business_services),
            third_party_assessment=dict(self.third_party_assessment),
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

    # replace() keeps every overlay (network, replication, chains, business, ...) and the data warnings
    expanded = replace(dataset, workloads=workloads, policies=policies, jobs=jobs, recovery_points=rps)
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
    cond = parse_conditions(list(scenario.failure_injections) + list(request.condition_flags), dataset)
    overlay = dataset.overlay
    failed = set(scenario.failed_components) | cond.components_down
    all_targets = {**dataset.targets, **{t.target_id: t for t in scenario.additional_targets}}
    identity = assess_identity(scenario, overlay, dataset.dependencies, set(dataset.workloads), set(all_targets),
                               cond.vault_down, sorted(cond.compromised), sorted(cond.identity_failures))
    # Fault domains: a failed rack / host / cluster / data centre fails what it contains, nothing beside it.
    fgraph = fault_graph(overlay, dataset.topology, dataset.workloads, all_targets)
    cause = propagate(fgraph, failed)
    by_component: Dict[str, List[str]] = {}
    for ent, root in sorted(cause.items()):
        if ent in dataset.workloads:
            by_component.setdefault(root, []).append(ent)
    run_ids = list(request.workload_ids or (list(scenario.affected_workloads) + extra_ids))
    if not request.workload_ids:  # a failed host, rack or identity service takes its workloads with it
        run_ids += sorted({w for ws in by_component.values() for w in ws} | set(identity.restore_ids) - set(run_ids))
    colocated = sorted(e for e in cause if e in all_targets)
    scn_extra: Dict[str, object] = {}
    if colocated:
        scn_extra["unavailable_targets"] = sorted(set(scenario.unavailable_targets) | set(colocated))
    for name, extra in (("granular_unavailable", cond.granular_unavailable), ("config_missing", cond.config_missing),
                        ("image_missing", cond.image_missing), ("volume_unavailable", cond.volume_unavailable),
                        ("validation_failures", cond.validation_fail)):
        if extra:
            scn_extra[name] = sorted(set(getattr(scenario, name)) | extra)
    if scn_extra:
        scenario = scenario.model_copy(update=scn_extra)
    if not run_ids:
        raise ValueError(f"Scenario '{scenario.scenario_id}' has no affected workloads to recover")
    unknown = [w for w in run_ids if w not in dataset.workloads]
    if unknown:
        raise ValueError(f"Unknown workload(s): {unknown}")
    if request.target_id and request.target_id not in all_targets:
        raise ValueError(f"Unknown target '{request.target_id}'")
    if isinstance(request, WhatIfRequest):
        bad_prio = sorted(w for w in request.priority_overrides if w not in dataset.workloads)
        if bad_prio:
            raise ValueError(f"Unknown workload(s) in priority_overrides: {bad_prio}")
        bad_tgt = sorted(t for t in (request.unavailable_targets_override or []) if t not in dataset.targets)
        if bad_tgt:
            raise ValueError(f"Unknown target(s) in unavailable_targets_override: {bad_tgt}")

    removed = list(cond.removed_edges)
    if isinstance(request, WhatIfRequest) and request.break_cycle_edge:
        removed.append(parse_edge(request.break_cycle_edge, dataset.dependencies))
    targets = apply_target_overrides(all_targets, request)
    for tid, tb in scenario.target_capacity_overrides_tb.items():
        if tid in targets:
            targets[tid] = targets[tid].model_copy(update={"available_tb": tb})
    for source, field_name, convert in (
        ({**scenario.target_capacity_reduction_pct, **cond.capacity_reduction_pct}, "available_tb",
         lambda t, pct: round(t.available_tb * (1 - pct / 100.0), 4)),
        ({**scenario.target_slot_overrides, **cond.slots}, "concurrent_recoveries", lambda t, n: int(n)),
        ({**scenario.target_bandwidth_overrides_mbps, **cond.bandwidth}, "bandwidth_mbps", lambda t, n: int(n)),
    ):
        for tid, value in source.items():
            if tid not in targets:
                raise ValueError(f"Unknown target '{tid}' in a capacity, slot or bandwidth override")
            targets[tid] = targets[tid].model_copy(update={field_name: convert(targets[tid], value)})
    for tid, tb in cond.available_tb.items():
        if tid not in targets:
            raise ValueError(f"Unknown target '{tid}' in available_tb flag")
        targets[tid] = targets[tid].model_copy(update={"available_tb": tb})
    workloads = {w: _objectives(dataset.workloads[w], request) for w in run_ids}

    graph = build_dependency_graph(dataset.dependencies, nodes=run_ids, removed=removed, extra=cond.added_edges)
    estate = build_dependency_graph(dataset.dependencies, removed=removed, extra=cond.added_edges)
    # Operational class per edge (A24, per-edge overrides from flags); the source dependency_type is kept.
    for g_ in (graph, estate):
        for u, v, d in g_.edges(data=True):
            base = a.dependency_class.get(d.get("dependency_type", ""), "HARD")
            cls = (cond.dependency_class.get(d.get("dependency_id", "")) or cond.dependency_class.get(f"{v}->{u}") or base)
            if base == "IDENTITY" and cls not in a.blocking_dependency_classes:
                cls = "IDENTITY"  # an identity prerequisite can't be skipped: authentication must work first
            d["dependency_class"] = cls
            d["blocking"] = cls in a.blocking_dependency_classes
    hard_graph = graph.edge_subgraph([(u, v) for u, v, d in graph.edges(data=True) if d["blocking"]]).copy()
    hard_graph.add_nodes_from(graph.nodes)
    hard_estate = estate.edge_subgraph([(u, v) for u, v, d in estate.edges(data=True) if d["blocking"]]).copy()
    hard_estate.add_nodes_from(estate.nodes)
    # A loop of blocking dependencies blocks a workload even when the other members are outside this run:
    # its chain of prerequisites never bottoms out. Soft loops only degrade.
    run_set = set(run_ids)
    cycles = [c for c in find_cycles(hard_estate) if run_set.intersection(c)]
    in_cycle = {n for c in cycles for n in c}
    cycle_blocked = blocked_by_cycles(hard_estate, cycles) & run_set
    waves = recovery_waves(hard_graph)
    wave_map = wave_of(waves)

    # 1. trust + selection. A target the scenario adds (a synthetic clean room) holds no backups,
    # so it is never a copy location, only a destination.
    added = {t.target_id for t in scenario.additional_targets}
    copy_targets = {tid: t for tid, t in targets.items() if tid not in added}
    replicas = Replicas(dataset.replication, cond.rep, {p.recovery_point_id: p.workload_id for p in dataset.recovery_points})
    chains = Chains(dataset.chains, cond.chain)
    point_index = {p.recovery_point_id: p for p in dataset.recovery_points}
    down_everywhere = set(scenario.unavailable_regions) | cond.down_regions
    net_cause = propagate(fgraph, failed | down_everywhere)
    net = Network(dataset.topology, cond.net, set(net_cause))

    def router(src: str, dst: str):
        return net.route(src, dst, targets[src].region, targets[dst].region)

    selections: Dict[str, Selection] = {}
    for wid in run_ids:
        points = [
            p.model_copy(update={"integrity_status": "FAILED"}) if p.recovery_point_id in cond.corrupted_points else p
            for p in dataset.points_for(wid)
        ]
        decisions = classify_workload_points(
            points, dataset.jobs, dataset.policies.get(wid), scenario, copy_targets, a,
            cond.down_targets | set(identity.inaccessible_repositories), cond.down_regions, cond.excluded_points,
            replicas, chains, point_index,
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
    rebuild = {w: w in cause or (scenario.scenario_type in a.rebuild_scenario_types and not failed) for w in run_ids}
    for wid in run_ids:
        sel = selections[wid]
        ov_w = overlay.workloads.get(wid) if overlay else None
        policy_w = dataset.policies.get(wid)
        if identity.blocker:
            blockers[wid] = (identity.blocker, identity.blocker_detail or "")
        elif identity.keys_unavailable and policy_w is not None and policy_w.encryption_enabled:
            blockers[wid] = ("ENCRYPTION_KEYS_UNAVAILABLE", f"its backups are encrypted and {identity.keys_unavailable}")
        elif wid in scenario.config_missing or (rebuild[wid] and ov_w is not None and not ov_w.config_backup):
            blockers[wid] = ("INFRA_CONFIG_MISSING", "its VM or cluster definition is not backed up, so the infrastructure can't be recreated")
        elif wid in scenario.image_missing or (rebuild[wid] and ov_w is not None and ov_w.image_available is False):
            blockers[wid] = ("IMAGE_UNAVAILABLE", "its container image can't be pulled, so the application can't be redeployed")
        elif sel.blocker == "NO_AVAILABLE_COPY" and req_type and all(dest_down):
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
            needs_down = sorted(p for p in (hard_estate.predecessors(wid) if wid in hard_estate else []) if p in cond.down_workloads)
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
        if sched_policy == "business_impact":
            b = dataset.business.workloads.get(wid) if dataset.business else None
            return (wave_map.get(wid, 0), (b.business_priority or 99) if b else 99, custom,
                    -(b.revenue_impact_per_hour if b else 0.0), wid)
        return (wave_map.get(wid, 0), custom, w.rto_minutes, wid)

    ledger = CapacityLedger(targets, overlay.target_compute if (overlay and scenario.assess_compute) else None)
    choices: Dict[str, TargetChoice] = {}
    volumes: Dict[str, float] = {}
    routes: Dict[str, Optional[Route]] = {}
    jobs: List[RecoveryJob] = []
    placement_order = sorted(run_ids, key=priority)
    for wid in placement_order:
        if wid in blockers:
            continue
        sel = selections[wid]
        ov_w = overlay.workloads.get(wid) if overlay else None
        demand = (ov_w.cpu, ov_w.memory_gb) if (ledger.compute_total and ov_w is not None) else None
        volumes[wid] = recovery_volume_gb(workloads[wid], sel.selected.point, a, scenario)
        choice = choose_target(workloads[wid], sel.selected, targets, scenario, ledger, a,
                               cond.down_targets, cond.down_regions, request.target_id, demand,
                               router if dataset.topology is not None else None)
        if choice.blocker == "NO_NETWORK_PATH":
            # The newest trusted point can't reach any eligible target over the network: fall back to the
            # next older usable point whose copy can (data loss grows, but recovery is still possible).
            older = [d for d in sel.decisions if d.usable and d.recoverable_time < sel.selected.recoverable_time]
            for d in older:
                alt = choose_target(workloads[wid], d, targets, scenario, ledger, a, cond.down_targets, cond.down_regions,
                                    request.target_id, demand, router)
                if not alt.blocker:
                    newer = [x for x in sel.decisions if x.recoverable_time > d.recoverable_time]
                    sel = Selection(wid, d, newer, sel.decisions, None, None, sel.trace + [
                        f"RESELECT {d.point_id}: {sel.selected.point_id} has no network path to an eligible target "
                        f"({choice.blocker_detail})"])
                    selections[wid] = sel
                    volumes[wid] = recovery_volume_gb(workloads[wid], d.point, a, scenario)
                    choice = alt
                    break
        choices[wid] = choice
        if choice.blocker:
            blockers[wid] = (choice.blocker, choice.blocker_detail or "")
            continue
        dest, src = choice.target, choice.source
        provision, startup = rebuild_minutes(workloads[wid].platform, a) if rebuild[wid] else (0.0, 0.0)
        route = router(src.target_id, dest.target_id)[0] if (dataset.topology is not None and src.target_id != dest.target_id) else None
        routes[wid] = route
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
            source_target_id=src.target_id,
            cross_region=targets[src.target_id].region != dest.region,
            provision=provision,
            startup=startup,
            route_caps=dict(route.link_caps) if route else {},
            flow_cap_mbps=route.flow_cap_mbps if route else float("inf"),
            failover=route.failover_minutes if route else 0.0,
        ))

    # 4. schedule
    started = time.perf_counter()
    scheduled, dep_blocked, sched_stats = run_schedule(
        jobs, graph, a, blocked=set(blockers), wan_mbps=scenario.cross_region_bandwidth_mbps, policy=sched_policy,
        min_streams=a.fair_share_min_streams, windows=net.outage_windows())
    scheduler_ms = (time.perf_counter() - started) * 1000.0
    for wid in sorted(dep_blocked):
        if wid not in blockers:
            bad = [p for p in hard_graph.predecessors(wid) if p in blockers or p in dep_blocked]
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
        identity_dependent = bool(identity.services) and bool(nx.ancestors(estate, wid) & set(identity.services)) \
            if identity.active and wid in estate else False
        soft_down = any(p in blockers for p in (graph.predecessors(wid) if wid in graph else [])
                        if not graph[p][wid]["blocking"] and graph[p][wid]["dependency_class"] != "OPTIONAL")
        validation, checks = platform_validation(
            w, blocker is not None, scenario, overlay, a, cond.validation_check,
            identity_dependent or (identity.active and wid in identity.services),
            identity.certificates_failed if identity.active else None, needs_clean_room(scenario, a), soft_down)
        if validation == "FAILED":
            verdict = Verdict.FAILED  # a restore that fails validation is never a success
        mode, mode_reason = granular_decision(w, scenario, a)
        full_extra = None
        if mode == "full" and sch is not None and sch.effective_mbps > 0 and scenario.granular_volume_fraction is not None:
            full = w.data_size_gb
            part = full * scenario.granular_volume_fraction
            full_extra = round((full - part) * MEGABITS_PER_GB / (sch.effective_mbps * 60.0)
                               + restore_minutes(full, w.platform, a) - restore_minutes(part, w.platform, a), 1)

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
        if validation == "FAILED":
            bad = ", ".join(c["check"] for c in checks if c["result"] == "FAILED")
            actions.append(f"{wid}: restored copy failed validation ({bad}); restore the next older trusted point or repair, then re-validate.")
        if mode == "full" and sel.selected is not None:
            actions.append(f"{wid}: a full restore rolls the whole workload back to {sel.selected.recoverable_time:%Y-%m-%d %H:%M} UTC; "
                           f"export or replay changes written since then so valid data is not silently discarded"
                           + (f" (granular restore would save {explain.fmt_minutes(full_extra)})." if full_extra else "."))
        if blocker == "INFRA_CONFIG_MISSING":
            actions.append(f"{wid}: back up the VM template / cluster manifests so the infrastructure can be recreated.")
        if blocker == "IMAGE_UNAVAILABLE":
            actions.append(f"{wid}: mirror the container image to a registry reachable from the recovery site.")
        if blocker in ("NO_TRUSTED_RECOVERY_CREDENTIAL", "NO_APPROVAL_PATH"):
            actions.append(f"{wid}: provision an approved break-glass recovery credential held outside the primary vault.")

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
        if mode:
            parts.append(f"Restore mode: {mode} ({mode_reason}).")
        if validation == "FAILED":
            parts.append("Validation FAILED: " + "; ".join(c["detail"] for c in checks if c["result"] == "FAILED") + ".")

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
        for c in checks:
            trace.append(f"VALIDATE {c['check']}: {c['result']} ({c['detail']})")
        if validation == "FAILED" and not blocker:
            trace.append("VERDICT Failed (post-restore validation failed)")
        else:
            trace.append(f"VERDICT {verdict.value} (worst of RPO {rpo.verdict.value} and RTO {rto_verdict.value})"
                         if not blocker else f"VERDICT {verdict.value}")
        infra = components_of(overlay, wid)
        if wid in cause:
            infra = {**infra, "failed_because": cause[wid]}
        if rebuild[wid] and sch is not None:
            infra = {**infra, "rebuilt": True, "provision_minutes": sch.components.provision,
                     "startup_minutes": sch.components.startup}

        outcomes[wid] = WorkloadOutcome(
            w, wave_map.get(wid, 0), sel, choice, sch, rpo, rpo.verdict, rto_verdict, verdict, p50, p90, exceed_prob,
            blocker, detail, exposure, flagged, bottleneck, " ".join(parts), impact, actions, trace, a, scenario,
            mode, mode_reason, full_extra, validation, checks, infra,
        )
        outcomes[wid].route = _route_dict(routes.get(wid), sch)
        outcomes[wid].replica = _replica_dict(replicas, sel, choice)
        outcomes[wid].integrity_dimensions = {
            "point_integrity": sel.selected.point.integrity_status if sel.selected else "no usable point",
            "chain_integrity": (sel.selected or (sel.decisions[0] if sel.decisions else None)).chain_status
            if (sel.selected or sel.decisions) else "UNKNOWN",
            "repository_access": (f"reachable: {choice.source.target_id} ({choice.source.via})" if choice and choice.source
                                  else "unreachable" if blocker else "not evaluated"),
            "restore_validation": validation,
        }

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
    decisions_all = [d for wid in run_ids for d in selections[wid].decisions]
    window = scenario.compromise_start_time
    run.incident_details = {
        "scenario_type": scenario.scenario_type,
        "incident_time": scenario.incident_time.isoformat(),
        "compromise_start_time": window.isoformat() if window else None,
        "deleted_objects": list(scenario.deleted_objects),
        "failed_components": sorted(failed),
        "identity_failures": list(identity.failures),
        "unavailable_regions": sorted(set(scenario.unavailable_regions) | cond.down_regions),
        "unavailable_targets": sorted(set(scenario.unavailable_targets) | cond.down_targets),
        "required_target_type": scenario.required_target_type,
        "synthetic_targets": [t.target_id for t in scenario.additional_targets],
        "synthetic_workloads": len(extra_ids),
        "condition_flags": list(request.condition_flags),
        "recovery_points": {
            "evaluated": len(decisions_all),
            "trusted": sum(1 for d in decisions_all if d.state == TrustState.TRUSTED),
            "inside_compromise_window": sum(1 for d in decisions_all if window and d.point.created_time >= window),
            "untrusted_or_unusable": sum(1 for d in decisions_all if not d.usable),
        },
    }
    compute_note = None
    if ledger.compute_total:
        compute_note = {"assessed": True, "source": overlay.source if overlay else None,
                        "per_target": {t: {"cpu_total": c[0], "memory_gb_total": c[1],
                                           "cpu_free": round(ledger.free_compute(t)[0], 1),
                                           "memory_gb_free": round(ledger.free_compute(t)[1], 1)}
                                       for t, c in sorted(ledger.compute_total.items())}}
    elif scenario.assess_compute:
        compute_note = {"assessed": False, "note": "compute feasibility can't be assessed: the dataset has no CPU/memory data"}
    run.capacity_summary = capacity_summary(choices, blockers, volumes, targets, a, compute_note)
    run.schedule_stats = schedule_stats(outcomes, volumes, sched_stats, len(dataset.workloads), len(run_ids),
                                        scheduler_ms, sched_policy, a, summary)
    if failed or scenario.scenario_type in a.rebuild_scenario_types or scenario.config_missing or scenario.image_missing \
            or scenario.volume_unavailable:
        run.infrastructure_assessment = {
            "overlay": overlay.source if overlay else "none: placement taken from the scenario's own lists",
            "failed_components": sorted(failed),
            "affected_by_component": by_component,
            "co_located_repositories_unavailable": colocated,
            "rebuilt_workloads": {w: {"provision_minutes": o.scheduled.components.provision,
                                      "startup_minutes": o.scheduled.components.startup}
                                  for w, o in outcomes.items() if rebuild[w] and o.scheduled},
            "missing_configs": sorted(scenario.config_missing),
            "missing_images": sorted(scenario.image_missing),
            "unavailable_volumes": sorted(scenario.volume_unavailable),
            "eligible_targets": {w: [c.target_id for c in ch.checks if c.eligible] for w, ch in choices.items()},
            "incompatible_targets": {w: {c.target_id: "; ".join(c.reasons) for c in ch.checks if "INCOMPATIBLE" in c.codes}
                                     for w, ch in choices.items() if any("INCOMPATIBLE" in c.codes for c in ch.checks)},
        }
    run.identity_assessment = identity.as_dict()
    run.placement_order = placement_order
    _readiness(outcomes, graph, a)
    cond.ext.dns_down = cond.ext.dns_down or cond.net.dns_down
    cond.ext.regions_down |= down_everywhere
    external = assess_external(dataset.third_party, cond.ext, set(run_ids))
    for wid, o in outcomes.items():
        o.external_dependencies = external.get(wid, [])
        if o.scheduled is None or not o.external_dependencies:
            continue
        biz = o.readiness.get("business_functionality")
        blocked_ext = [d for d in o.external_dependencies if d["effect"] == "BLOCKED_EXTERNAL"]
        degraded = [d for d in o.external_dependencies if d["effect"] == "DEGRADED"]
        waits = [d["full_function_after_minutes"] for d in blocked_ext + degraded if d["full_function_after_minutes"] is not None]
        if blocked_ext:
            o.readiness_state = "BLOCKED_EXTERNAL" if o.readiness_state != "NOT_READY" else o.readiness_state
            back = [d["full_function_after_minutes"] for d in blocked_ext]
            biz = None if biz is None or any(b is None for b in back) else max([biz] + back)
        elif degraded and o.readiness_state == "READY":
            o.readiness_state = "DEGRADED"
        if biz is not None and waits:
            biz = max([biz] + waits)
        o.readiness["business_functionality"] = round(biz, 1) if biz is not None else None
    for wid, o in outcomes.items():
        operational = o.readiness.get("business_functionality") if o.readiness_state not in ("NOT_READY", "BLOCKED") else None
        o.business = workload_business(dataset.business, wid, operational, o.scheduled is None)
    impacts = indirect_impacts(estate, run_ids, outcomes, dataset.workloads, a)
    ready_at = {w: (o.readiness.get("business_functionality") if o.readiness_state not in ("NOT_READY", "BLOCKED") else None)
                for w, o in outcomes.items()}
    ready_at.update({i["workload_id"]: i["available_at_minutes"] for i in impacts})
    run.business_services = service_levels(dataset.business, ready_at, set(ready_at))
    run.third_party_assessment = ({"providers": sorted({(d["provider_id"], d["status"], d["why"]) for ds_ in external.values() for d in ds_}),
                                   "responsibility": "external providers restore their own services; recovery waits on their estimate"}
                                  if dataset.third_party is not None else {})
    env = _environment(scenario, cause, net_cause, failed | down_everywhere, colocated, cond, identity, outcomes, fgraph)
    run.events = env.log()
    run.fault_domains = {
        "failed_roots": sorted(failed | down_everywhere),
        "propagated": {e: c for e, c in sorted(cause.items()) if e != c},
        "unaffected_note": "a failure only takes down what it contains (rack, host, cluster, storage); the rest of the region keeps running",
        "common_mode_risks": common_mode_risks(
            fgraph, [(w, c.target_id) for w in run_ids for d in selections[w].decisions[:1] for c in d.copies],
            {t.region for t in all_targets.values()} | {w.region for w in dataset.workloads.values()}),
        "overlay": overlay.source if overlay else None,
    }
    run.network_assessment = _network_dict(dataset.topology, net, cond, routes, outcomes)
    run.replication_summary = _replication_dict(replicas, selections, run_ids)
    run.indirect_impacts = impacts
    run.validation_warnings = validate_simulation_result(
        run.to_result(),
        capacity_by_target_gb={tid: t.available_tb * 1000.0 for tid, t in targets.items()},
    )
    # data-quality notes from loading that touch this run (its scenario, workloads or targets)
    names = set(run_ids) | set(targets) | {scenario.scenario_id}
    run.data_warnings = [w for w in dataset.warnings if names & set(re.findall(r"[\w.-]+", w))]
    return run


def _route_dict(route: Optional[Route], sch: Optional[ScheduledRecovery]) -> Dict[str, object]:
    if route is None:
        return {"kind": "local" if sch else "none"}
    return {"kind": route.kind, "links": route.links, "primary": route.primary,
            "bottleneck_mbps": None if route.bottleneck_mbps == float("inf") else round(route.bottleneck_mbps, 1),
            "latency_ms": round(route.latency_ms, 1), "loss_pct": round(route.loss * 100, 3),
            "failover_minutes": route.failover_minutes, "notes": route.notes}


def _replica_dict(replicas: Replicas, sel: Selection, choice: Optional[TargetChoice]) -> Dict[str, object]:
    if not (sel.selected and choice and choice.source and choice.source.via.startswith("replica")):
        return {}
    if not replicas.explicit:
        return {"destination": choice.source.target_id, "basis": "assumed (A10): no replication map"}
    rec = next((r for r in replicas.by_point.get(sel.selected.point_id, [])
                if r.destination_repository == choice.source.target_id), None)
    if rec is None:
        return {}
    lag = replication_lag(rec, sel.selected.point.created_time)
    return {"destination": rec.destination_repository, "source": rec.source_repository, "type": rec.replication_type,
            "completed": rec.completion_time.isoformat() if rec.completion_time else None,
            "lag_minutes": round(lag, 1) if lag is not None else None, "integrity": rec.integrity_status}


def _readiness(outcomes: Dict[str, "WorkloadOutcome"], graph: nx.DiGraph, a: Assumptions) -> None:
    """Milestones: infrastructure online, data restored, service started, application operational (hard
    prerequisites ready and validated), business functionality (soft prerequisites ready too)."""
    def business(wid: str, seen: Set[str]) -> Optional[float]:
        o = outcomes[wid]
        if o.scheduled is None or wid in seen:
            return None
        t = o.scheduled.online
        for p in (graph.predecessors(wid) if wid in graph else []):
            d = graph[p][wid]
            if d.get("blocking", True) or d.get("dependency_class") == "OPTIONAL" or p not in outcomes:
                continue
            pt = business(p, seen | {wid})
            if pt is None:
                return None
            t = max(t, pt)
        return t

    for wid, o in outcomes.items():
        s_ = o.scheduled
        if s_ is None:
            o.readiness, o.readiness_state = {}, "BLOCKED"
            continue
        c = s_.components
        biz = business(wid, set())
        o.readiness = {
            "infrastructure_online": round(c.provision, 1),
            "data_restored": round(s_.restore_finish, 1),
            "service_started": round(s_.restore_finish + c.dep_wait + c.startup, 1),
            "application_operational": round(s_.online, 1),
            "business_functionality": round(biz, 1) if biz is not None else None,
        }
        o.readiness_state = ("NOT_READY" if o.validation_result == "FAILED" else "DEGRADED" if biz is None or biz > s_.online + 1e-6
                             else "READY")


def _environment(scenario: Scenario, cause: Dict[str, str], net_cause: Dict[str, str], roots: Set[str],
                 colocated: List[str], cond: "Conditions", identity, outcomes: Dict[str, "WorkloadOutcome"],
                 fgraph: nx.DiGraph) -> Environment:
    env = Environment()
    for r in sorted(roots):
        env.emit(0.0, "FAILURE_BEGINS", r, "injected by the scenario or a condition flag", "FAILED")
    for e, root in sorted({**net_cause, **cause}.items()):
        if e != root:
            env.emit(0.0, "FAILURE_PROPAGATES", e, f"inside failed {root}", "FAILED")
    for t in colocated:
        env.emit(0.0, "BACKUP_UNAVAILABLE", t, "repository lost with its failure domain", "FAILED")
    n = cond.net
    for x in sorted(n.down_links | n.down_nodes | set(n.blackholed) | n.tls_failed | n.firewall_deny):
        env.emit(0.0, "NETWORK_PATH_FAILED", x, n.blackholed.get(x, "outage injected"), "FAILED")
    for name in ("bandwidth_pct", "utilization_pct", "latency_ms", "jitter_ms", "loss_pct", "availability"):
        for x, v in sorted(getattr(n, name).items()):
            env.emit(0.0, "DEGRADATION_BEGINS", x, f"{name}={v:g}", "DEGRADED")
    if n.dns_down:
        env.emit(0.0, "FAILURE_BEGINS", "DNS", "name resolution outage", "FAILED")
    for pa, pb in sorted(n.partitions):
        env.emit(0.0, "FAILURE_BEGINS", f"{pa}|{pb}", "regional network partition", "FAILED")
    for lid, t0, t1 in sorted(n.outages):
        env.emit(t0, "FAILURE_BEGINS", lid, f"link outage until {t1:g} min", "FAILED")
        env.emit(t1, "RESOURCE_RETURNS", lid, "link back in service", "AVAILABLE")
    for f in identity.failures:
        env.emit(0.0, "FAILURE_BEGINS", f, "identity failure", "FAILED")
    for wid in sorted(outcomes):
        o = outcomes[wid]
        s_ = o.scheduled
        if s_ is None:
            env.emit(0.0, "RECOVERY_BLOCKED", wid, o.blocker or "not schedulable", "BLOCKED")
            continue
        c = s_.components
        if c.provision:
            env.emit(0.0, "INFRASTRUCTURE_REBUILD_STARTS", wid, f"{c.provision:g} min", "RECOVERING")
        env.emit(s_.restore_start, "RESOURCE_OCCUPIED", wid, f"stream on {s_.target_id}", "RECOVERING")
        tx0 = s_.restore_start + c.retrieve
        env.emit(tx0, "TRANSFER_STARTS", wid, f"{s_.effective_mbps:,.0f} Mbps average")
        env.emit(tx0 + c.transfer, "TRANSFER_ENDS", wid, "data on the target")
        env.emit(s_.restore_finish, "RESOURCE_RELEASED", wid, f"stream on {s_.target_id} free", "RESTORED")
        if c.dep_wait > 0:
            env.emit(s_.restore_finish + c.dep_wait, "DEPENDENCY_READY", wid, f"{s_.binding_dependency} online")
        if o.validation_result == "FAILED":
            env.emit(s_.online, "VALIDATION_FAILED", wid, "restored copy fails validation", "FAILED")
        else:
            env.emit(s_.online, "SERVICE_READY" if o.readiness_state == "READY" else "SERVICE_DEGRADED", wid,
                     "validated and online", "READY" if o.readiness_state == "READY" else "DEGRADED")
    return env


def _network_dict(topology, net: Network, cond: "Conditions", routes: Dict[str, Optional[Route]],
                  outcomes: Dict[str, "WorkloadOutcome"]) -> Dict[str, object]:
    if topology is None:
        return {"topology": "none: transfers use direct links between targets (no network overlay)"}
    n = cond.net
    return {
        "topology": topology.source, "version": topology.version, "route_policy": topology.route_policy,
        "outages": sorted(n.down_links | n.down_nodes | set(n.blackholed) | n.tls_failed | n.firewall_deny)
                   + (["DNS"] if n.dns_down else []) + [f"{a}|{b} partition" for a, b in sorted(n.partitions)],
        "degradations": {name: dict(getattr(n, name)) for name in ("bandwidth_pct", "utilization_pct", "latency_ms",
                                                                    "jitter_ms", "loss_pct", "availability") if getattr(n, name)},
        "timed_outages": [{"link": l, "from": t0, "to": t1} for l, t0, t1 in n.outages],
        "devices_down_with_their_domain": sorted(x for x in net.failed if x in topology.nodes),
        "routes": {w: _route_dict(r, outcomes[w].scheduled) for w, r in sorted(routes.items()) if r is not None},
        "unreachable": {w: o.blocker_detail for w, o in sorted(outcomes.items()) if o.blocker == "NO_NETWORK_PATH"},
    }


def _replication_dict(replicas: Replicas, selections: Dict[str, Selection], run_ids: List[str]) -> Dict[str, object]:
    if not replicas.explicit:
        return {"basis": "assumed (A10): no replication map, replicas placed on the DR Storage target"}
    rejected: Dict[str, int] = {}
    for w in run_ids:
        for d in selections[w].decisions:
            for why in d.copy_issues:
                if why.startswith("replica") or "replication" in why:
                    key = why.split(": ", 1)[1].split(" (")[0] if ": " in why else why
                    key = "completed after the incident" if "after the incident" in key else key
                    rejected[key] = rejected.get(key, 0) + 1
    return {"basis": f"replication map ({replicas.map.source}, version {replicas.map.version})",
            "replica_records": sum(len(v) for v in replicas.by_point.values()), "rejected_replicas_by_reason": rejected}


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
        dataset.points_for(workload_id), dataset.jobs, dataset.policies.get(workload_id), scenario, dataset.targets, a,
        **_trust_context(dataset),
    )
    return [d.point for d in decisions]


def _trust_context(dataset: Dataset) -> Dict[str, object]:
    """Replication map and chain manifests with no injected faults, as the restore API sees them."""
    return {"replicas": Replicas(dataset.replication, None, {p.recovery_point_id: p.workload_id for p in dataset.recovery_points}),
            "chains": Chains(dataset.chains), "point_index": {p.recovery_point_id: p for p in dataset.recovery_points}}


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
                                         dataset.targets, a, **_trust_context(dataset))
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
