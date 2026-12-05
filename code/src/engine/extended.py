"""Extended-scenario rules: infrastructure placement, granular restore, validation and run summaries.

Placement (racks, hosts, clusters, compute) comes from the synthetic infrastructure overlay, never from
the organisers' files; without an overlay every rule here falls back to what the seven files say and
the result says what could not be assessed.
"""
from __future__ import annotations

import statistics
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import networkx as nx

from src.models import InfrastructureOverlay, RecoveryTarget, Scenario, Workload

from .assumptions import Assumptions


# ---------------------------------------------------------------- infrastructure

def components_of(overlay: Optional[InfrastructureOverlay], workload_id: str) -> Dict[str, object]:
    """Where a workload runs: host, cluster, shared storage and the racks holding any of them."""
    if overlay is None or workload_id not in overlay.workloads:
        return {}
    w = overlay.workloads[workload_id]
    cluster = w.cluster or (overlay.hosts.get(w.host) if w.host else None)
    members = {m for m in [w.host, *w.shared_storage] if m}
    racks = sorted(r for r, inside in overlay.racks.items() if members & set(inside))
    return {"host": w.host, "cluster": cluster, "shared_storage": list(w.shared_storage), "racks": racks}


def failed_parts(overlay: Optional[InfrastructureOverlay], workload_id: str, failed: Set[str]) -> List[str]:
    c = components_of(overlay, workload_id)
    if not c:
        return []
    parts = [c["host"], c["cluster"], *c["shared_storage"], *c["racks"]]
    return sorted({p for p in parts if p and p in failed})


def affected_by_components(overlay: Optional[InfrastructureOverlay], failed: Set[str],
                           workload_ids: Iterable[str]) -> Dict[str, List[str]]:
    """Failed component -> every workload on it (a failed host takes all of its workloads)."""
    out: Dict[str, List[str]] = {}
    for wid in sorted(workload_ids):
        for part in failed_parts(overlay, wid, failed):
            out.setdefault(part, []).append(wid)
    return out


def colocated_targets(overlay: Optional[InfrastructureOverlay], failed: Set[str], target_ids: Iterable[str]) -> List[str]:
    """Backup repositories inside a failed rack: their copies are lost with it."""
    if overlay is None:
        return []
    ids = set(target_ids)
    return sorted({m for r in failed if r in overlay.racks for m in overlay.racks[r] if m in ids})


def needs_rebuild(overlay: Optional[InfrastructureOverlay], workload_id: str, scenario: Scenario,
                  failed: Set[str], a: Assumptions) -> bool:
    """A20: the workload's VM, host, cluster or rack failed, so its infrastructure is rebuilt first."""
    if failed_parts(overlay, workload_id, failed):
        return True
    return scenario.scenario_type in a.rebuild_scenario_types and not failed


def rebuild_minutes(platform: str, a: Assumptions) -> Tuple[float, float]:
    family = a.family(platform)
    return (a.provision_minutes.get(family, a.provision_minutes["default"]),
            a.startup_minutes.get(family, a.startup_minutes["default"]))


# ---------------------------------------------------------------- granular restore

def granular_decision(workload: Workload, scenario: Scenario, a: Assumptions) -> Tuple[Optional[str], Optional[str]]:
    """('granular' | 'full' | None, why). None when the scenario restores whole workloads anyway."""
    if scenario.granular_volume_fraction is None:
        return None, None
    family = a.family(workload.platform)
    if workload.workload_id in scenario.granular_unavailable:
        return "full", "granular restore is unavailable for this workload (failure injected), so the whole workload is restored"
    if scenario.granular_restore_available is False:
        return "full", "the backup product can't restore a single object in this scenario"
    if family not in a.granular_families:
        return "full", f"{workload.platform} ({family}) backups don't support object-level restore (A19)"
    return "granular", (f"only the deleted object(s) are restored ({scenario.granular_volume_fraction:.0%} of the data); "
                        f"{family} backups support object-level restore (A19)")


# ---------------------------------------------------------------- validation

def validation_checks(workload_id: str, blocked: bool, scenario: Scenario, overlay: Optional[InfrastructureOverlay],
                      extra_failures: Set[str], extra_volumes: Set[str], identity_dependent: bool,
                      clean_room: bool) -> Tuple[str, List[Dict[str, str]]]:
    """Simulated post-restore checks. Any FAILED check means the restore is not a success."""
    if blocked:
        return "NOT_RUN", []
    failed_data = workload_id in set(scenario.validation_failures) | extra_failures
    checks = [{"check": "integrity", "result": "FAILED" if failed_data else "PASSED",
               "detail": "restored data fails its consistency check (failure injected)" if failed_data
               else "checksums and consistency checks pass (simulated)"}]
    if clean_room:
        checks.append({"check": "malware_rescan", "result": "PASSED", "detail": "rescanned in the clean room (simulated)"})
    volumes = list(overlay.workloads[workload_id].persistent_volumes) if overlay and workload_id in overlay.workloads else []
    lost = workload_id in set(scenario.volume_unavailable) | extra_volumes
    if volumes or lost:
        checks.append({"check": "persistent_volume", "result": "FAILED" if lost else "PASSED",
                       "detail": "persistent volume unavailable: the application can't start on its data" if lost
                       else f"{', '.join(volumes)} attached and readable (simulated)"})
    if identity_dependent:
        checks.append({"check": "authentication", "result": "PASSED",
                       "detail": "users authenticate through the restored identity service (simulated)"})
    checks.append({"check": "application_health", "result": "FAILED" if (failed_data or lost) else "PASSED",
                   "detail": "health check fails" if (failed_data or lost) else "health endpoint responds (simulated)"})
    return ("FAILED" if any(c["result"] == "FAILED" for c in checks) else "PASSED"), checks


# ---------------------------------------------------------------- run summaries

def capacity_summary(choices: Dict[str, object], blockers: Dict[str, Tuple[str, str]], volumes: Dict[str, float],
                     targets: Dict[str, RecoveryTarget], a: Assumptions, compute: Optional[Dict[str, object]]) -> Dict[str, object]:
    """Storage needed versus usable free space, and the extra capacity that would unblock each workload."""
    needed = {w: v * a.capacity_headroom for w, v in volumes.items()}
    usable: Set[str] = set()
    extra: List[Dict[str, object]] = []
    for wid, choice in choices.items():
        for c in choice.checks:
            if set(c.codes) <= {"CAPACITY", "COMPUTE"}:
                usable.add(c.target_id)
        if blockers.get(wid, ("",))[0] in ("CAPACITY_SHORTFALL", "COMPUTE_SHORTFALL"):
            near = [c for c in choice.checks if c.codes and set(c.codes) <= {"CAPACITY", "COMPUTE"}]
            if near:
                best = min(near, key=lambda c: (c.shortfall_gb, c.target_id))
                extra.append({"workload_id": wid, "target_id": best.target_id, "extra_gb": round(best.shortfall_gb, 1),
                              "codes": list(best.codes)})
    free = sum(targets[t].available_tb * 1000.0 for t in usable if t in targets)
    total = sum(needed.values())
    per_target: Dict[str, float] = {}
    for e in extra:
        per_target[e["target_id"]] = round(per_target.get(e["target_id"], 0.0) + e["extra_gb"], 1)
    return {
        "aggregate_required_gb": round(total, 1),
        "usable_free_gb": round(free, 1),
        "shortage_gb": round(max(0.0, total - free), 1),
        "headroom_factor": a.capacity_headroom,
        "additional_capacity_required": extra,
        "additional_capacity_by_target_gb": per_target,
        "compute": compute or {"assessed": False, "note": "compute feasibility not assessed: no CPU/memory data for this run"},
    }


def schedule_stats(outcomes: Dict[str, object], volumes: Dict[str, float], stats, total_workloads: int, run_count: int,
                   elapsed_ms: float, policy: str, a: Assumptions, bottleneck: str) -> Dict[str, object]:
    sched = [o.scheduled for o in outcomes.values() if o.scheduled is not None]
    queues = [s.components.queue for s in sched]
    online = sorted(s.online for s in sched)
    links = []
    if stats is not None:
        for link, peak in sorted(stats.link_peak_mbps.items()):
            cap = stats.link_capacity_mbps.get(link, 0.0)
            links.append({"link": link, "peak_mbps": round(peak, 1), "capacity_mbps": round(cap, 1),
                          "utilization_pct": round(100.0 * peak / cap, 1) if cap else None})
    rules = {
        "tier_weighted": "wave, then criticality tier (A16), then RTO; A18 picks the stream count per target",
        "rto_first": "wave, then tightest RTO, then tier",
        "size_first": "wave, then smallest data size, then tier",
        "fair_share": f"tier_weighted, but every waiting tier keeps at least {a.fair_share_min_streams} stream per target (A23)",
    }
    return {
        "policy": policy,
        "policy_rule": rules.get(policy, policy),
        "bandwidth_model": "max-min fair share of destination, source repository and cross-region links, recomputed "
                           "whenever a transfer starts or ends; streams released when a restore ends",
        "total_workloads": total_workloads,
        "affected_workloads": run_count,
        "eligible_workloads": len(sched),
        "blocked_workloads": run_count - len(sched),
        "average_queue_minutes": round(statistics.mean(queues), 1) if queues else None,
        "max_queue_minutes": round(max(queues), 1) if queues else None,
        "total_transferred_gb": round(sum(volumes[w] for w, o in outcomes.items() if o.scheduled is not None), 1),
        "peak_bandwidth": links,
        "max_concurrent_restores": [{"target_id": t, "peak": stats.peak_concurrent[t], "limit": stats.slot_limit[t],
                                     "streams_used": stats.streams.get(t)} for t in sorted(stats.peak_concurrent)] if stats else [],
        "estate_completion_minutes": round(online[-1], 1) if online else None,
        "rto_p50_minutes": round(statistics.median(online), 1) if online else None,
        "rto_p90_minutes": round(statistics.quantiles(online, n=10, method="inclusive")[8], 1) if len(online) > 1 else (round(online[0], 1) if online else None),
        "scheduler_execution_ms": round(elapsed_ms, 1),
        "bottleneck": bottleneck,
    }


def indirect_impacts(estate, run_ids: Sequence[str], outcomes: Dict[str, object], workloads: Dict[str, Workload],
                     a: Assumptions) -> List[Dict[str, object]]:
    """Workloads outside this run that still can't serve users until a failed prerequisite is back."""
    run = set(run_ids)
    out = []
    for wid in sorted(n for n in estate.nodes if n not in run and n in workloads):
        failed_prereqs = sorted(p for p in nx.ancestors(estate, wid) if p in run)
        if not failed_prereqs:
            continue
        blocked = [p for p in failed_prereqs if outcomes[p].scheduled is None]
        ready = max((outcomes[p].scheduled.online for p in failed_prereqs if outcomes[p].scheduled), default=0.0)
        validate = a.validate_minutes.get(a.family(workloads[wid].platform), a.validate_minutes["default"])
        out.append({
            "workload_id": wid,
            "waits_for": failed_prereqs,
            "status": "unavailable: a prerequisite cannot be recovered" if blocked else "degraded until prerequisites are online",
            "available_at_minutes": None if blocked else round(ready + validate, 1),
        })
    return out

