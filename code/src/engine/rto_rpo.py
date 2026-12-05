"""RPO and RTO estimates, the recovery scheduler, Monte Carlo ranges and verdicts.

    RPO_est = incident_time - recoverable time of the selected point (A0: the job's start)
    RTO_est = T_queue + T_retrieve + V_transfer / Th_eff + T_restore + T_dep_wait + T_validate

Units: minutes, decimal GB, megabits per second. 1 GB = 8,000 megabits, so
V_transfer / Th_eff in minutes = GB x 8,000 / (Mbps x 60).

Verdicts (A5 = 0.8):
    Met      value <= 80% of the objective (and, for RTO, P90 <= objective)
    At risk  80% < value <= objective, or RTO P90 > objective
    Failed   value > objective
    Blocked  no feasible plan; the estimate is left empty
"""
from __future__ import annotations

import hashlib
import heapq
import random
import statistics
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import networkx as nx

from src.models import RtoBreakdown, Verdict

from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions

MEGABITS_PER_GB = 8000.0
COMPONENTS = ("queue", "retrieve", "transfer", "restore", "dep_wait", "validate")


# ---------------------------------------------------------------- verdicts

def verdict_for(value: Optional[float], objective: float, a: Assumptions = DEFAULT_ASSUMPTIONS,
                p90: Optional[float] = None) -> Verdict:
    if value is None:
        return Verdict.BLOCKED
    if value > objective:
        return Verdict.FAILED
    if value > a.met_threshold * objective or (p90 is not None and p90 > objective):
        return Verdict.AT_RISK
    return Verdict.MET


SEVERITY = {Verdict.MET: 0, Verdict.AT_RISK: 1, Verdict.FAILED: 2, Verdict.BLOCKED: 3}


def worst(verdicts: Iterable[Verdict]) -> Verdict:
    vs = list(verdicts)
    return max(vs, key=SEVERITY.__getitem__) if vs else Verdict.MET


# ---------------------------------------------------------------- RPO

@dataclass
class RpoEstimate:
    data_loss_minutes: Optional[float]
    objective_minutes: float
    verdict: Verdict
    recoverable_time: Optional[datetime]
    trace: List[str] = field(default_factory=list)


def estimate_rpo(recoverable_time: Optional[datetime], incident_time: datetime, rpo_minutes: float,
                 a: Assumptions = DEFAULT_ASSUMPTIONS) -> RpoEstimate:
    if recoverable_time is None:
        return RpoEstimate(None, rpo_minutes, Verdict.BLOCKED, None, ["RPO BLOCKED: no usable recovery point"])
    loss = max(0.0, (incident_time - recoverable_time).total_seconds() / 60.0)
    v = verdict_for(loss, rpo_minutes, a)
    basis = "job start" if a.recoverable_time_basis == "job_start" else "creation time"
    trace = [
        f"RPO_est = incident {incident_time:%Y-%m-%d %H:%M} - recoverable time {recoverable_time:%Y-%m-%d %H:%M} "
        f"({basis}, A0) = {loss:,.0f} min; objective {rpo_minutes:,.0f} min; "
        f"Met if <= {a.met_threshold * rpo_minutes:,.0f} (A5) -> {v.value}"
    ]
    return RpoEstimate(loss, rpo_minutes, v, recoverable_time, trace)


def structural_exposure_minutes(interval_hours: float) -> float:
    """Worst case data loss of a schedule for an incident at any moment: one full interval."""
    return interval_hours * 60.0


# ---------------------------------------------------------------- RTO components

def transfer_minutes(volume_gb: float, bandwidth_mbps: float, efficiency: float) -> float:
    effective = bandwidth_mbps * efficiency
    if effective <= 0:
        return float("inf")
    return volume_gb * MEGABITS_PER_GB / (effective * 60.0)


def restore_minutes(volume_gb: float, platform: str, a: Assumptions = DEFAULT_ASSUMPTIONS) -> float:
    per_100, fixed = a.restore_profiles.get(a.family(platform), a.restore_profiles["default"])
    return volume_gb / 100.0 * per_100 + fixed


def validate_minutes(platform: str, a: Assumptions = DEFAULT_ASSUMPTIONS) -> float:
    return a.validate_minutes.get(a.family(platform), a.validate_minutes["default"])


@dataclass
class RtoComponents:
    queue: float = 0.0
    retrieve: float = 0.0
    transfer: float = 0.0
    restore: float = 0.0
    dep_wait: float = 0.0
    validate: float = 0.0

    @property
    def total(self) -> float:
        return sum(getattr(self, c) for c in COMPONENTS)

    def as_dict(self) -> Dict[str, float]:
        return {c: getattr(self, c) for c in COMPONENTS}

    def largest(self) -> str:
        return max(COMPONENTS, key=lambda c: (getattr(self, c), -COMPONENTS.index(c)))


def _stream_seed(seed: int, key: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{seed}:{key}".encode()).digest()[:8], "big")


def monte_carlo(
    components: RtoComponents,
    runs: int,
    jitter: float,
    seed: int,
    key: str = "",
) -> Tuple[float, float]:
    """Modeled P50/P90: each component scaled by uniform [1-j, 1+j].

    A modeled range for the assumptions we chose, not a measured probability.
    """
    rng = random.Random(_stream_seed(seed, key))
    base = components.as_dict()
    totals = sorted(
        sum(v * rng.uniform(1.0 - jitter, 1.0 + jitter) for v in base.values()) for _ in range(max(runs, 2))
    )
    deciles = statistics.quantiles(totals, n=10, method="inclusive")
    return statistics.median(totals), deciles[8]


def exceed_target_probability(
    components: RtoComponents,
    objective: float,
    runs: int,
    jitter: float,
    seed: int,
    key: str = "",
) -> float:
    """Modeled fraction of Monte Carlo trials whose RTO exceeds objective."""
    rng = random.Random(_stream_seed(seed, key))
    base = components.as_dict()
    exceeds = sum(
        1
        for _ in range(max(runs, 2))
        if sum(v * rng.uniform(1.0 - jitter, 1.0 + jitter) for v in base.values()) > objective
    )
    return round(exceeds / max(runs, 2), 4)


def to_breakdown(
    c: RtoComponents,
    p50: float,
    p90: float,
    exceed_prob: Optional[float] = None,
) -> RtoBreakdown:
    return RtoBreakdown(
        queue_minutes=round(c.queue, 1),
        retrieve_minutes=round(c.retrieve, 1),
        transfer_minutes=round(c.transfer, 1),
        restore_minutes=round(c.restore, 1),
        dependency_wait_minutes=round(c.dep_wait, 1),
        validate_minutes=round(c.validate, 1),
        total_minutes=round(c.total, 1),
        p50_minutes=round(p50, 1),
        p90_minutes=round(p90, 1),
        exceed_target_probability=exceed_prob,
    )


# ---------------------------------------------------------------- scheduler

@dataclass
class RecoveryJob:
    """One workload's recovery, ready to schedule onto its destination target."""
    workload_id: str
    target_id: str
    target_bandwidth_mbps: float
    target_slots: int
    source_bandwidth_mbps: float
    source_type: str
    platform: str
    volume_gb: float
    priority: Tuple
    tier: str = ""


@dataclass
class ScheduledRecovery:
    workload_id: str
    target_id: str
    components: RtoComponents
    restore_start: float
    restore_finish: float
    online: float
    share_mbps: float
    effective_mbps: float
    binding_dependency: Optional[str]
    trace: List[str] = field(default_factory=list)


def _place_on_target(tjobs: Sequence[RecoveryJob], k: int, a: Assumptions):
    """List-schedule one target's jobs (already in priority order) on k parallel streams."""
    share = tjobs[0].target_bandwidth_mbps / min(k, len(tjobs))
    free = [0.0] * k
    heapq.heapify(free)
    placed = []
    for j in tjobs:
        start = heapq.heappop(free)
        nominal = min(share, j.source_bandwidth_mbps)
        c = RtoComponents(
            queue=start,
            retrieve=a.retrieve_minutes.get(j.source_type, a.default_retrieve_minutes),
            transfer=transfer_minutes(j.volume_gb, nominal, a.network_efficiency),
            restore=restore_minutes(j.volume_gb, j.platform, a),
            validate=validate_minutes(j.platform, a),
        )
        finish = start + c.retrieve + c.transfer + c.restore
        heapq.heappush(free, finish)
        placed.append((j, start, finish, c, share, nominal))
    return placed


def _weighted_finish(placed, a: Assumptions) -> Tuple[float, float]:
    weighted = sum(a.tier_weight.get(j.tier, 1.0) * (finish + c.validate) for j, _, finish, c, _, _ in placed)
    makespan = max(finish for _, _, finish, _, _, _ in placed)
    return weighted, makespan


def schedule(jobs: Sequence[RecoveryJob], graph: nx.DiGraph, a: Assumptions = DEFAULT_ASSUMPTIONS,
             blocked: Iterable[str] = ()) -> Tuple[Dict[str, ScheduledRecovery], Set[str]]:
    """List-schedule data restores onto target slots, then bring workloads online in dependency order.

    * Jobs take the earliest free slot in priority order (wave, tier, RTO).
    * A target's bandwidth is split evenly across the streams it runs at once. More streams are not
      always faster on a bandwidth-bound link, so the scheduler tries 1..``concurrent_recoveries``
      streams and keeps the count with the lowest tier-weighted finish time (A18). Extra slots can
      therefore never make that objective worse.
    * Data restores ignore dependencies; going online waits for every prerequisite in this run.
    * A workload whose prerequisite is blocked is blocked too (returned in the second value).
    Times are minutes from the incident.
    """
    blocked_set: Set[str] = set(blocked)
    by_target: Dict[str, List[RecoveryJob]] = {}
    for j in jobs:
        by_target.setdefault(j.target_id, []).append(j)

    restore: Dict[str, Tuple[float, float, RtoComponents, float, float, List[str]]] = {}
    tid_of: Dict[str, str] = {}
    for tid in sorted(by_target):
        tjobs = sorted(by_target[tid], key=lambda j: j.priority)
        slots = max(tjobs[0].target_slots, 1)
        options = []
        for k in range(1, min(slots, len(tjobs)) + 1):
            placed = _place_on_target(tjobs, k, a)
            weighted, makespan = _weighted_finish(placed, a)
            options.append((weighted, makespan, k, placed))
        weighted, makespan, k, placed = min(options, key=lambda o: (o[0], o[1], o[2]))
        why = (
            f"Streams: {k} of {slots} slot(s) on {tid} in use; tried 1-{min(slots, len(tjobs))}, "
            f"{k} gives the lowest tier-weighted finish (A18)"
        )
        if k < min(slots, len(tjobs)):
            why += f"; more streams would split {tjobs[0].target_bandwidth_mbps:,.0f} Mbps further and delay higher tiers"
        for j, start, finish, c, share, nominal in placed:
            trace = [
                why,
                f"T_queue = {start:,.1f} min: waits for a free stream on {tid} (priority by wave, tier, RTO)",
                f"T_retrieve = {c.retrieve:,.1f} min for source type {j.source_type} (A2)",
                f"Th_eff = min({share:,.0f} Mbps share of {tid} [{j.target_bandwidth_mbps:,.0f} Mbps / {min(k, len(tjobs))} streams], "
                f"source {j.source_bandwidth_mbps:,.0f} Mbps) x {a.network_efficiency} (A1) = {nominal * a.network_efficiency:,.0f} Mbps",
                f"V_transfer / Th_eff = {j.volume_gb:,.0f} GB x 8,000 / ({nominal * a.network_efficiency:,.0f} Mbps x 60) = {c.transfer:,.1f} min",
                f"T_restore = {c.restore:,.1f} min ({a.family(j.platform)} profile, A3)",
                f"T_validate = {c.validate:,.1f} min ({a.family(j.platform)} checks, A4)",
            ]
            restore[j.workload_id] = (start, finish, c, share, nominal * a.network_efficiency, trace)
            tid_of[j.workload_id] = tid

    result: Dict[str, ScheduledRecovery] = {}
    order = [n for n in nx.lexicographical_topological_sort(graph)] if nx.is_directed_acyclic_graph(graph) else sorted(graph.nodes)
    order += sorted(set(restore) - set(order))
    for wid in order:
        if wid not in restore:
            continue
        start, finish, c, share, eff, trace = restore[wid]
        prereqs = sorted(p for p in graph.predecessors(wid)) if wid in graph else []
        bad = [p for p in prereqs if p in blocked_set or (p in restore and p not in result)]
        if bad:
            blocked_set.add(wid)
            continue
        ready = 0.0
        binding: Optional[str] = None
        for p in prereqs:
            if p in result and result[p].online > ready:
                ready, binding = result[p].online, p
        c.dep_wait = max(0.0, ready - finish)
        online = finish + c.dep_wait + c.validate
        if binding is not None and c.dep_wait > 0:
            trace.append(f"T_dep_wait = {c.dep_wait:,.1f} min: waits for {binding} online at {ready:,.1f} min")
        elif binding is not None:
            trace.append(f"T_dep_wait = 0 min: {binding} is online at {ready:,.1f} min, before this restore finishes")
        else:
            trace.append("T_dep_wait = 0 min: no prerequisite in this run")
        trace.append(
            "RTO_est = " + " + ".join(f"{getattr(c, k):,.1f}" for k in COMPONENTS) + f" = {c.total:,.1f} min"
        )
        result[wid] = ScheduledRecovery(wid, tid_of[wid], c, start, finish, online, share, eff, binding, trace)
    return result, blocked_set - set(result)
