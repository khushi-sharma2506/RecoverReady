"""RPO and RTO estimates, the recovery scheduler, Monte Carlo ranges and verdicts.

    RPO_est = incident_time - recoverable time of the selected point (A0: the job's start)
    RTO_est = T_provision + T_queue + T_retrieve + V_transfer / Th_eff + T_restore + T_dep_wait + T_startup + T_validate
    (T_provision and T_startup are zero unless the scenario rebuilds the workload's infrastructure)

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
import random
import statistics
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import networkx as nx

from src.models import RtoBreakdown, Verdict

from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions

MEGABITS_PER_GB = 8000.0
COMPONENTS = ("provision", "queue", "retrieve", "transfer", "restore", "dep_wait", "startup", "validate")
# Only non-zero in scenarios that rebuild infrastructure (A22/A23); left out of traces when zero.
OPTIONAL_COMPONENTS = ("provision", "startup")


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
    provision: float = 0.0
    queue: float = 0.0
    retrieve: float = 0.0
    transfer: float = 0.0
    restore: float = 0.0
    dep_wait: float = 0.0
    startup: float = 0.0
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
        provision_minutes=round(c.provision, 1),
        queue_minutes=round(c.queue, 1),
        retrieve_minutes=round(c.retrieve, 1),
        transfer_minutes=round(c.transfer, 1),
        restore_minutes=round(c.restore, 1),
        dependency_wait_minutes=round(c.dep_wait, 1),
        startup_minutes=round(c.startup, 1),
        validate_minutes=round(c.validate, 1),
        total_minutes=round(c.total, 1),
        p50_minutes=round(p50, 1),
        p90_minutes=round(p90, 1),
        exceed_target_probability=exceed_prob,
    )


# ---------------------------------------------------------------- scheduler

WAN_LINK = "cross-region link"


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
    source_target_id: str = ""  # empty: a private source link (tests); same as target_id: one shared link
    cross_region: bool = False  # uses the scenario's capped cross-region link, if any
    provision: float = 0.0  # A22: rebuild infrastructure before data can land (no stream held)
    startup: float = 0.0  # A23: start the application after its prerequisites are online
    route_caps: Dict[str, float] = field(default_factory=dict)  # network links on its route -> Mbps
    flow_cap_mbps: float = float("inf")  # per-transfer cap on that route (loss and latency)
    failover: float = 0.0  # minutes to switch onto an alternate route before data moves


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


@dataclass
class ScheduleStats:
    """What the shared resources went through; every peak must stay within its limit."""
    streams: Dict[str, int]
    link_capacity_mbps: Dict[str, float]
    link_peak_mbps: Dict[str, float]
    peak_concurrent: Dict[str, int]
    slot_limit: Dict[str, int]
    policy: str


def _links(j: RecoveryJob) -> List[str]:
    links = [j.target_id]
    src = j.source_target_id or f"source of {j.workload_id}"
    if src != j.target_id:
        links.append(src)
    if j.cross_region:
        links.append(WAN_LINK)
    links += sorted(j.route_caps)
    if j.flow_cap_mbps < float("inf"):
        links.append(f"flow:{j.workload_id}")
    return links


def _caps(jobs: Sequence[RecoveryJob], wan_mbps: Optional[float]) -> Dict[str, float]:
    caps: Dict[str, float] = {}
    for j in jobs:
        caps[j.target_id] = j.target_bandwidth_mbps
        caps[j.source_target_id or f"source of {j.workload_id}"] = j.source_bandwidth_mbps
        for k, v in j.route_caps.items():
            caps[k] = min(caps.get(k, v), v)
        if j.flow_cap_mbps < float("inf"):
            caps[f"flow:{j.workload_id}"] = j.flow_cap_mbps
    if wan_mbps is not None:
        caps[WAN_LINK] = float(wan_mbps)
    return caps


def max_min_rates(flows: Dict[int, List[str]], caps: Dict[str, float]) -> Dict[int, float]:
    """Max-min fair Mbps per flow (progressive filling): the tightest link is split evenly among its
    flows, those flows are fixed, and the rest share what is left. No link ever exceeds its cap."""
    left = {l: max(caps.get(l, float("inf")), 0.0) for f in flows.values() for l in f}
    open_flows = {f: links for f, links in flows.items()}
    rates: Dict[int, float] = {}
    while open_flows:
        users: Dict[str, List[int]] = {}
        for f, links in open_flows.items():
            for l in links:
                users.setdefault(l, []).append(f)
        link = min(users, key=lambda l: (left[l] / len(users[l]), l))
        share = left[link] / len(users[link])
        for f in users[link]:
            rates[f] = share
            for l in open_flows.pop(f):
                left[l] = max(left[l] - share, 0.0)
    return rates


def _pick(queue: List[int], jobs: Sequence[RecoveryJob], running_tiers: Dict[str, int], ready: Set[int],
          policy: str, min_streams: int = 1) -> Optional[int]:
    """Next job for a free stream: highest priority that is ready; under fair_share (A24) a tier with
    waiting work and nothing running on this target goes first."""
    waiting = [i for i in queue if i in ready]
    if not waiting:
        return None
    if policy == "fair_share":
        starved = [i for i in waiting if running_tiers.get(jobs[i].tier, 0) < min_streams]
        if starved and len({jobs[i].tier for i in waiting}) > 1:
            return starved[0]
    return waiting[0]


def _simulate(jobs: Sequence[RecoveryJob], streams: Dict[str, int], a: Assumptions, wan_mbps: Optional[float],
              policy: str, min_streams: int = 1, windows: Sequence[Tuple[str, float, float]] = ()):
    """Discrete-event run of every recovery at once. Per job: provision (no stream), then on a stream
    retrieve, transfer (shared links, rates recomputed at every start/finish) and restore."""
    n = len(jobs)
    caps = _caps(jobs, wan_mbps)
    order = sorted(range(n), key=lambda i: jobs[i].priority)
    queues: Dict[str, List[int]] = {}
    for i in order:
        queues.setdefault(jobs[i].target_id, []).append(i)
    retrieve = [a.retrieve_minutes.get(j.source_type, a.default_retrieve_minutes) + j.failover for j in jobs]
    bounds = sorted({b for _l, t0, t1 in windows for b in (t0, t1)})
    restore = [restore_minutes(j.volume_gb, j.platform, a) for j in jobs]
    start, tx_start, tx_end, finish = ([float("inf")] * n for _ in range(4))
    ready: Set[int] = {i for i in range(n) if jobs[i].provision <= 0}
    active: Dict[int, List[float]] = {i: [0, jobs[i].provision] for i in range(n) if jobs[i].provision > 0}
    running: Dict[str, Dict[str, int]] = {t: {} for t in queues}
    slot_limit = {t: max(jobs[q[0]].target_slots, 1) for t, q in queues.items()}
    peak_link: Dict[str, float] = {l: 0.0 for l in caps}
    peak_run: Dict[str, int] = {t: 0 for t in queues}
    per_min = a.network_efficiency * 60.0
    t = 0.0
    while True:
        for tid, q in queues.items():
            while sum(running[tid].values()) < streams.get(tid, 1):
                i = _pick(q, jobs, running[tid], ready, policy, min_streams)
                if i is None:
                    break
                q.remove(i)
                start[i] = t
                active[i] = [1, retrieve[i]]
                running[tid][jobs[i].tier] = running[tid].get(jobs[i].tier, 0) + 1
            peak_run[tid] = max(peak_run[tid], sum(running[tid].values()))
        if not active:
            break
        moving = {i: _links(jobs[i]) for i, s in active.items() if s[0] == 2}
        now = {l: (0.0 if any(l == wl and t0 <= t < t1 for wl, t0, t1 in windows) else c) for l, c in caps.items()}
        rates = max_min_rates(moving, now)
        for l in peak_link:
            peak_link[l] = max(peak_link[l], sum(r for i, r in rates.items() if l in moving[i]))
        steps = [s[1] if s[0] != 2 else (s[1] / (rates[i] * per_min) if rates[i] > 0 else float("inf"))
                 for i, s in active.items()]
        dt = min(steps)
        nxt = next((b for b in bounds if b > t + 1e-9), None)
        if nxt is not None:
            dt = min(dt, nxt - t)  # a link goes down or comes back: rates change there
        if dt == float("inf"):  # only transfers with no bandwidth remain: they never finish
            break
        t += dt
        for i, s in list(active.items()):
            s[1] -= rates[i] * per_min * dt if s[0] == 2 else dt
            while i in active and s[1] <= 1e-9:
                s[0] += 1
                if s[0] == 1:  # provisioned: may now take a stream
                    del active[i]
                    ready.add(i)
                elif s[0] == 2:
                    tx_start[i], s[1] = t, jobs[i].volume_gb * MEGABITS_PER_GB
                elif s[0] == 3:
                    tx_end[i], s[1] = t, restore[i]
                else:
                    finish[i] = t
                    del active[i]
                    tier_runs = running[jobs[i].target_id]
                    tier_runs[jobs[i].tier] -= 1
    stats = ScheduleStats(dict(streams), caps, peak_link, peak_run, slot_limit, policy)
    return [(jobs[i], start[i], tx_start[i], tx_end[i], finish[i], retrieve[i], restore[i]) for i in range(n)], stats


def _weighted_finish(placed, a: Assumptions) -> Tuple[float, float]:
    weighted = sum(a.tier_weight.get(j.tier, 1.0) * (finish + validate_minutes(j.platform, a)) for j, *_r, finish, _rt, _rs in placed)
    makespan = max(p[4] for p in placed)
    return weighted, makespan


def run_schedule(jobs: Sequence[RecoveryJob], graph: nx.DiGraph, a: Assumptions = DEFAULT_ASSUMPTIONS,
                 blocked: Iterable[str] = (), wan_mbps: Optional[float] = None,
                 policy: str = "tier_weighted", min_streams: int = 1,
                 windows: Sequence[Tuple[str, float, float]] = ()) -> Tuple[Dict[str, ScheduledRecovery], Set[str], Optional[ScheduleStats]]:
    """Schedule every data restore at once, then bring workloads online in dependency order.

    * Each target runs up to ``concurrent_recoveries`` streams. A job takes a free stream in priority
      order (wave, tier, RTO) once its infrastructure is provisioned, and gives it back when its restore
      ends, so the next queued job starts then.
    * A transfer uses its destination link, its source repository link (once, if they are the same
      target) and, across regions, the scenario's capped cross-region link. Rates are max-min fair and
      recomputed whenever a transfer starts or ends, so bandwidth freed by one job goes to the others.
    * More streams are not always faster on a shared link, so for each target in turn the scheduler
      tries 1..slots streams and keeps the count with the lowest tier-weighted finish (A18).
    * Going online waits for every prerequisite in this run, then the application starts (A23) and is
      validated. A workload whose prerequisite is blocked is blocked too (second value).
    Times are minutes from the incident.
    """
    blocked_set: Set[str] = set(blocked)
    if not jobs:
        return {}, blocked_set, None
    tids = sorted({j.target_id for j in jobs})
    limit = {t: min(max(next(j.target_slots for j in jobs if j.target_id == t), 1),
                    sum(1 for j in jobs if j.target_id == t)) for t in tids}
    streams = {t: 1 for t in tids}
    tried: Dict[str, str] = {}
    for tid in tids:
        options = []
        for k in range(1, limit[tid] + 1):
            placed, stats = _simulate(jobs, {**streams, tid: k}, a, wan_mbps, policy, min_streams, windows)
            weighted, makespan = _weighted_finish(placed, a)
            options.append((weighted, makespan, k, placed, stats))
        streams[tid] = min(options, key=lambda o: (o[0], o[1], o[2]))[2]
        tried[tid] = f"tried 1-{limit[tid]}"
    placed, stats = _simulate(jobs, streams, a, wan_mbps, policy, min_streams, windows)

    restore: Dict[str, Tuple[float, float, RtoComponents, float, float, List[str]]] = {}
    job_of: Dict[str, RecoveryJob] = {}
    for j, st, txs, txe, fin, ret, rst in placed:
        tid = j.target_id
        slots = max(j.target_slots, 1)
        c = RtoComponents(provision=j.provision, queue=max(st - j.provision, 0.0), retrieve=ret,
                          transfer=(txe - txs) if fin < float("inf") else float("inf"), restore=rst,
                          startup=j.startup, validate=validate_minutes(j.platform, a))
        nominal = (j.volume_gb * MEGABITS_PER_GB / (c.transfer * 60.0 * a.network_efficiency)
                   if 0 < c.transfer < float("inf") else (min(j.target_bandwidth_mbps, j.source_bandwidth_mbps) if c.transfer == 0 else 0.0))
        links = _links(j)
        why = f"Streams: {streams[tid]} of {slots} slot(s) on {tid} in use; {tried[tid]}, lowest tier-weighted finish (A18)"
        trace = [why]
        if j.provision:
            trace.append(f"T_provision = {j.provision:,.1f} min: rebuild {a.family(j.platform)} infrastructure first (A22)")
        trace += [
            f"T_queue = {c.queue:,.1f} min: waits for a free stream on {tid} (priority by wave, tier, RTO; policy {stats.policy})",
            f"T_retrieve = {c.retrieve:,.1f} min for source type {j.source_type} (A2)",
            f"Th_eff = {nominal:,.0f} Mbps average max-min fair share of {', '.join(links)} "
            f"(recomputed as transfers start and end) x {a.network_efficiency} (A1) = {nominal * a.network_efficiency:,.0f} Mbps",
            f"V_transfer / Th_eff = {j.volume_gb:,.0f} GB x 8,000 / ({nominal * a.network_efficiency:,.0f} Mbps x 60) = {c.transfer:,.1f} min",
            f"T_restore = {c.restore:,.1f} min ({a.family(j.platform)} profile, A3)",
        ]
        if j.startup:
            trace.append(f"T_startup = {j.startup:,.1f} min: start the application once prerequisites are online (A23)")
        trace.append(f"T_validate = {c.validate:,.1f} min ({a.family(j.platform)} checks, A4)")
        restore[j.workload_id] = (st, fin, c, nominal, nominal * a.network_efficiency, trace)
        job_of[j.workload_id] = j

    result: Dict[str, ScheduledRecovery] = {}
    order = [n for n in nx.lexicographical_topological_sort(graph)] if nx.is_directed_acyclic_graph(graph) else sorted(graph.nodes)
    order += sorted(set(restore) - set(order))
    for wid in order:
        if wid not in restore:
            continue
        start, finish, c, share, eff, trace = restore[wid]
        # only blocking dependencies gate going online; soft ones leave the workload degraded instead
        prereqs = sorted(p for p in graph.predecessors(wid) if graph[p][wid].get("blocking", True)) if wid in graph else []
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
        online = finish + c.dep_wait + c.startup + c.validate
        if binding is not None and c.dep_wait > 0:
            trace.append(f"T_dep_wait = {c.dep_wait:,.1f} min: waits for {binding} online at {ready:,.1f} min")
        elif binding is not None:
            trace.append(f"T_dep_wait = 0 min: {binding} is online at {ready:,.1f} min, before this restore finishes")
        else:
            trace.append("T_dep_wait = 0 min: no prerequisite in this run")
        trace.append(
            "RTO_est = " + " + ".join(f"{getattr(c, k):,.1f}" for k in COMPONENTS if getattr(c, k) or k not in OPTIONAL_COMPONENTS)
            + f" = {c.total:,.1f} min"
        )
        result[wid] = ScheduledRecovery(wid, job_of[wid].target_id, c, start, finish, online, share, eff, binding, trace)
    return result, blocked_set - set(result), stats


def schedule(jobs: Sequence[RecoveryJob], graph: nx.DiGraph, a: Assumptions = DEFAULT_ASSUMPTIONS,
             blocked: Iterable[str] = ()) -> Tuple[Dict[str, ScheduledRecovery], Set[str]]:
    """``run_schedule`` without the resource statistics."""
    result, blocked_out, _ = run_schedule(jobs, graph, a, blocked)
    return result, blocked_out
