"""Recovery target checks: availability, clean room, platform compatibility and capacity.

Each check records why a target was rejected, so the explanation can name it. Free space is
tracked across the run by a ledger: workloads placed earlier take their share first.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set

from src.models import RecoveryPoint, RecoveryTarget, Scenario, Workload

from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from .trust import PointDecision, SourceCopy, target_unavailable_reason

GB_PER_TB = 1000.0  # decimal units, as in the data
MEGABITS_PER_GB = 8000.0


@dataclass
class TargetCheck:
    target_id: str
    eligible: bool
    reasons: List[str]
    required_gb: float
    available_gb: float
    codes: List[str] = field(default_factory=list)

    @property
    def shortfall_gb(self) -> float:
        return max(0.0, self.required_gb - self.available_gb)


@dataclass
class TargetChoice:
    target: Optional[RecoveryTarget]
    source: Optional[SourceCopy]
    checks: List[TargetCheck]
    runners_up: List[str] = field(default_factory=list)
    blocker: Optional[str] = None
    blocker_detail: Optional[str] = None
    trace: List[str] = field(default_factory=list)


class CapacityLedger:
    """Free space per target for one simulation run, in decimal GB."""

    def __init__(self, targets: Dict[str, RecoveryTarget]):
        self._free = {tid: t.available_tb * GB_PER_TB for tid, t in targets.items()}
        self._jobs: Dict[str, int] = {tid: 0 for tid in targets}

    def free_gb(self, target_id: str) -> float:
        return self._free[target_id]

    def jobs_on(self, target_id: str) -> int:
        return self._jobs[target_id]

    def reserve(self, target_id: str, gb: float) -> None:
        self._free[target_id] -= gb
        self._jobs[target_id] += 1


def recovery_volume_gb(
    workload: Workload,
    point: Optional[RecoveryPoint],
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    scenario: Optional[Scenario] = None,
) -> float:
    """A9: a full recovery moves the workload's whole data size (or granular object fraction)."""
    base = (
        point.backup_size_gb
        if (a.transfer_volume_basis == "backup_size" and point is not None)
        else workload.data_size_gb
    )
    if scenario is not None and scenario.granular_volume_fraction is not None:
        return max(0.1, round(base * scenario.granular_volume_fraction, 2))
    return base


def needs_clean_room(scenario: Scenario, a: Assumptions = DEFAULT_ASSUMPTIONS) -> bool:
    """A13: cyber scenarios must recover into an isolated (clean-room) target."""
    return scenario.scenario_type in a.clean_room_scenario_types


def platform_allows(platform: str, target_type: str, a: Assumptions = DEFAULT_ASSUMPTIONS) -> bool:
    allowed = a.compatibility.get(platform)
    return allowed is None or target_type in allowed


def check_target(
    workload: Workload,
    target: RecoveryTarget,
    scenario: Scenario,
    volume_gb: float,
    ledger: CapacityLedger,
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    down_targets: Set[str] = frozenset(),
    down_regions: Set[str] = frozenset(),
    forced_target_id: Optional[str] = None,
) -> TargetCheck:
    reasons: List[str] = []
    codes: List[str] = []

    def reject(code: str, text: str) -> None:
        codes.append(code)
        reasons.append(text)

    required = volume_gb * a.capacity_headroom
    free = ledger.free_gb(target.target_id)
    if forced_target_id and target.target_id != forced_target_id:
        reject("NOT_REQUESTED", f"not the requested target {forced_target_id}")
    unavailable = target_unavailable_reason(
        target, scenario, set(scenario.unavailable_targets) | set(down_targets), set(scenario.unavailable_regions) | set(down_regions)
    )
    if unavailable:
        reject("UNAVAILABLE", unavailable)
    if target.bandwidth_mbps <= 0:
        reject("INVALID_BANDWIDTH", f"bandwidth is {target.bandwidth_mbps} Mbps (must be > 0)")
    if target.concurrent_recoveries <= 0:
        reject("NO_SLOTS", f"concurrent recovery slots is {target.concurrent_recoveries} (must be > 0)")
    if scenario.required_target_type and target.target_type != scenario.required_target_type:
        reject("WRONG_TYPE", f"{target.target_type}, but the scenario requires {scenario.required_target_type}")
    if needs_clean_room(scenario, a) and not target.isolated:
        reject("NOT_CLEAN_ROOM", f"not isolated; {scenario.scenario_type} needs a clean-room target (A13)")
    if not platform_allows(workload.platform, target.target_type, a):
        allowed = ", ".join(a.compatibility[workload.platform])
        reject("INCOMPATIBLE", f"{workload.platform} can't run on {target.target_type} (A12 allows {allowed})")
    if free < required:
        reject(
            "CAPACITY",
            f"needs {required:,.0f} GB ({volume_gb:,.0f} GB x {a.capacity_headroom} headroom, A6), "
            f"has {max(free, 0):,.0f} GB free: short {required - max(free, 0):,.0f} GB"
        )
    return TargetCheck(target.target_id, not reasons, reasons, required, max(free, 0.0), codes)


def best_source(
    decision: PointDecision, destination: RecoveryTarget, targets: Dict[str, RecoveryTarget]
) -> Optional[SourceCopy]:
    """Prefer a copy already on the destination; else the copy on the fastest source."""
    copies = decision.usable_copies
    if not copies:
        return None
    for c in copies:
        if c.target_id == destination.target_id:
            return c
    return max(copies, key=lambda c: (targets[c.target_id].bandwidth_mbps, c.target_id))


def link_mbps(source: SourceCopy, destination: RecoveryTarget, targets: Dict[str, RecoveryTarget]) -> float:
    """Nominal bandwidth of a recovery: the slower of source and destination."""
    return float(min(targets[source.target_id].bandwidth_mbps, destination.bandwidth_mbps))


def _estimated_minutes(volume_gb: float, source: SourceCopy, dest: RecoveryTarget, targets: Dict[str, RecoveryTarget],
                       ledger: CapacityLedger, a: Assumptions) -> float:
    retrieve = a.retrieve_minutes.get(targets[source.target_id].target_type, a.default_retrieve_minutes)
    mbps = link_mbps(source, dest, targets) * a.network_efficiency
    transfer = volume_gb * MEGABITS_PER_GB / (mbps * 60.0) if mbps > 0 else float("inf")
    waves_ahead = ledger.jobs_on(dest.target_id) // max(dest.concurrent_recoveries, 1)
    return retrieve + transfer * (1 + waves_ahead)


def choose_target(
    workload: Workload,
    decision: PointDecision,
    targets: Dict[str, RecoveryTarget],
    scenario: Scenario,
    ledger: CapacityLedger,
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    down_targets: Iterable[str] = (),
    down_regions: Iterable[str] = (),
    forced_target_id: Optional[str] = None,
) -> TargetChoice:
    """Pick the eligible destination with the earliest estimated finish and reserve its space."""
    volume = recovery_volume_gb(workload, decision.point, a, scenario)
    dt, dr = set(down_targets), set(down_regions)
    checks = [
        check_target(workload, t, scenario, volume, ledger, a, dt, dr, forced_target_id)
        for t in sorted(targets.values(), key=lambda t: t.target_id)
    ]
    trace = [
        f"TARGET {c.target_id}: " + ("eligible" if c.eligible else "rejected: " + "; ".join(c.reasons))
        for c in checks
    ]
    ranked = []
    for c in checks:
        if not c.eligible:
            continue
        dest = targets[c.target_id]
        src = best_source(decision, dest, targets)
        if src is None:
            continue
        ranked.append((_estimated_minutes(volume, src, dest, targets, ledger, a), dest.target_id, src))
    if not ranked:
        code, detail = _no_target_blocker(checks, workload)
        trace.append(f"TARGET BLOCKED {code}: {detail}")
        return TargetChoice(None, None, checks, [], code, detail, trace)
    ranked.sort(key=lambda r: (r[0], r[1]))
    _, chosen_id, src = ranked[0]
    ledger.reserve(chosen_id, volume * a.capacity_headroom)
    runners = [tid for _, tid, _ in ranked[1:]]
    trace.append(
        f"TARGET CHOSEN {chosen_id}: earliest estimated finish; source copy {src.target_id} ({src.via})"
        + (f"; runners-up {', '.join(runners)}" if runners else "")
    )
    return TargetChoice(targets[chosen_id], src, checks, runners, None, None, trace)


def _no_target_blocker(checks: Sequence[TargetCheck], workload: Workload) -> tuple:
    """Name the blocker. Capacity wins when space is the only thing stopping some target."""
    capacity_only = [c for c in checks if c.codes == ["CAPACITY"]]
    if capacity_only:
        best = min(capacity_only, key=lambda c: c.shortfall_gb)
        return (
            "CAPACITY_SHORTFALL",
            f"every usable target lacks space; closest is {best.target_id}, short {best.shortfall_gb:,.0f} GB",
        )
    if checks and all("NOT_CLEAN_ROOM" in c.codes or "UNAVAILABLE" in c.codes for c in checks):
        return "NO_CLEAN_ROOM_TARGET", "no isolated clean-room target is available for this recovery"
    return "NO_ELIGIBLE_TARGET", "every target was rejected: " + " | ".join(
        f"{c.target_id}: {'; '.join(c.reasons)}" for c in checks
    )


@dataclass
class TargetLoad:
    target_id: str
    workloads: List[str]
    busy_minutes: float
    slots: int
    bandwidth_mbps: float


def find_bottleneck(loads: Sequence[TargetLoad]) -> Optional[TargetLoad]:
    """The target with the most recovery work per slot is the bottleneck."""
    busy = [l for l in loads if l.workloads]
    if not busy:
        return None
    return max(busy, key=lambda l: (l.busy_minutes / max(l.slots, 1), l.target_id))
