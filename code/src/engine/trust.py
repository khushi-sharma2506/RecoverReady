"""Recovery-point trust: label every point and pick the newest safe, usable one.

Labels (the first category that matches wins; every rule that fired is kept in the trace):

    T1  FAILED     the backup job behind the point is missing or did not succeed
    T2  CORRUPTED  integrity check FAILED
    T3  EXPIRED    older than the policy's retention at the incident time
    T4  UNTRUSTED  created after the incident (a future copy)
    T5  UNTRUSTED  created inside the compromise window
    T6  UNTRUSTED  created at or after the fault time (e.g. database corruption)
    T7  UNTRUSTED  malware scan SUSPICIOUS
    T8  UNTRUSTED  integrity not VERIFIED while the scenario requires it
    T9  UNTRUSTED  malware scan not CLEAN while the scenario (or A14, security first) requires it
    T10 UNTRUSTED  not immutable while the scenario requires it
    T11 TRUSTED    nothing above fired
    T12 UNTRUSTED  excluded by a what-if flag
    T13 FAILED     its backup chain is BROKEN (a parent, base or required log is missing, corrupt,
                   expired or unreachable); a point with no chain manifest is UNKNOWN, not failed

Only TRUSTED points with a reachable copy are ever selected, so a compromised or corrupted point
can never be chosen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from src.models import (
    BackupJob,
    BackupPolicy,
    RecoveryPoint,
    RecoveryTarget,
    Scenario,
    TrustState,
)

from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from .chains import Chains
from .replication import Replicas

SUCCESS_STATUSES = frozenset({"SUCCESS"})


@dataclass(frozen=True)
class SourceCopy:
    target_id: str
    via: str  # "primary", "replica" or "isolated_copy"


@dataclass
class PointDecision:
    point: RecoveryPoint  # a copy with trust_state and rule_trace filled in
    state: TrustState
    reasons: List[str]
    recoverable_time: datetime
    copies: List[SourceCopy] = field(default_factory=list)
    usable_copies: List[SourceCopy] = field(default_factory=list)
    copy_issues: List[str] = field(default_factory=list)
    chain_status: str = "UNKNOWN"  # COMPLETE / BROKEN / UNKNOWN (kept apart from point integrity)
    chain_reasons: List[str] = field(default_factory=list)

    @property
    def point_id(self) -> str:
        return self.point.recovery_point_id

    @property
    def usable(self) -> bool:
        return self.state == TrustState.TRUSTED and bool(self.usable_copies)

    def why_not(self) -> str:
        if self.state != TrustState.TRUSTED:
            return "; ".join(self.reasons)
        if not self.usable_copies:
            return "trusted, but no reachable copy: " + "; ".join(self.copy_issues)
        return "usable"


@dataclass
class Selection:
    workload_id: str
    selected: Optional[PointDecision]
    skipped_newer: List[PointDecision]
    decisions: List[PointDecision]
    blocker: Optional[str] = None
    blocker_detail: Optional[str] = None
    trace: List[str] = field(default_factory=list)


def recoverable_time(point: RecoveryPoint, job: Optional[BackupJob], a: Assumptions) -> datetime:
    """A0: data in a point is as of its job's start (default) or its creation time."""
    if a.recoverable_time_basis == "job_start" and job is not None:
        return job.start_time
    return point.created_time


def classify_point(
    point: RecoveryPoint,
    job: Optional[BackupJob],
    policy: Optional[BackupPolicy],
    scenario: Scenario,
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    excluded: Iterable[str] = (),
) -> Tuple[TrustState, List[str]]:
    """Return the label and every rule that fired, in rule order."""
    rp = point.recovery_point_id
    incident = scenario.incident_time
    fired: List[Tuple[TrustState, str]] = []

    if job is None:
        fired.append((TrustState.FAILED, f"T1 FAILED: backup job {point.job_id} not found in backup_history"))
    elif job.status not in SUCCESS_STATUSES:
        fired.append((TrustState.FAILED, f"T1 FAILED: backup job {job.job_id} status {job.status}"))

    if point.integrity_status.upper() in ("FAILED", "CORRUPTED"):
        fired.append((TrustState.CORRUPTED, f"T2 CORRUPTED: integrity_status {point.integrity_status}"))

    if policy is not None:
        oldest_kept = incident - timedelta(days=policy.retention_days)
        if point.created_time < oldest_kept:
            fired.append((
                TrustState.EXPIRED,
                f"T3 EXPIRED: created {point.created_time:%Y-%m-%d %H:%M}, older than the "
                f"{policy.retention_days}-day retention of {policy.policy_id}",
            ))

    if point.created_time > incident:
        fired.append((TrustState.UNTRUSTED, "T4 UNTRUSTED: created after the incident (future copy)"))
    if scenario.compromise_start_time is not None and point.created_time >= scenario.compromise_start_time:
        fired.append((
            TrustState.UNTRUSTED,
            f"T5 UNTRUSTED: created inside the compromise window "
            f"(from {scenario.compromise_start_time:%Y-%m-%d %H:%M} UTC)",
        ))
    if scenario.scenario_type in a.fault_at_incident_types and point.created_time >= incident:
        fired.append((TrustState.UNTRUSTED, f"T6 UNTRUSTED: created at or after the {scenario.scenario_type} fault time (A15)"))
    if point.malware_scan_status.upper() == "SUSPICIOUS":
        fired.append((TrustState.UNTRUSTED, "T7 UNTRUSTED: malware scan SUSPICIOUS"))
    if scenario.require_verified_integrity and point.integrity_status.upper() != "VERIFIED":
        fired.append((TrustState.UNTRUSTED, f"T8 UNTRUSTED: integrity {point.integrity_status}; scenario requires VERIFIED"))
    clean_required = scenario.require_clean_malware_scan or a.require_clean_scan_always
    if clean_required and point.malware_scan_status.upper() not in ("CLEAN", "SUSPICIOUS"):
        source = "scenario requires CLEAN" if scenario.require_clean_malware_scan else "security first requires CLEAN (A14)"
        fired.append((TrustState.UNTRUSTED, f"T9 UNTRUSTED: malware scan {point.malware_scan_status}; {source}"))
    if scenario.require_immutable and not point.immutable:
        fired.append((TrustState.UNTRUSTED, "T10 UNTRUSTED: not immutable; scenario requires immutable"))
    if rp in set(excluded):
        fired.append((TrustState.UNTRUSTED, "T12 UNTRUSTED: excluded by a what-if condition flag"))

    if not fired:
        return TrustState.TRUSTED, ["T11 TRUSTED: passed every trust rule"]
    order = [TrustState.FAILED, TrustState.CORRUPTED, TrustState.EXPIRED, TrustState.UNTRUSTED]
    state = min((s for s, _ in fired), key=order.index)
    return state, [msg for _, msg in fired]


def locate_copies(
    point: RecoveryPoint,
    job: Optional[BackupJob],
    targets: Dict[str, RecoveryTarget],
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    replicas: Optional[Replicas] = None,
    incident: Optional[datetime] = None,
    rejected: Optional[List[str]] = None,
) -> List[SourceCopy]:
    """Where copies of a point live: the job's target, its replicas and isolated copies (A11).

    Replicas come from the replication map when there is one: only a replication that COMPLETED
    before the incident with sound integrity counts, every other replica lands in ``rejected``.
    Without a map, A10 (a replica on the DR Storage target) is applied and labelled an assumption."""
    copies: List[SourceCopy] = []
    seen: Set[str] = set()

    def add(target_id: str, via: str) -> None:
        if target_id not in seen and target_id in targets:
            seen.add(target_id)
            copies.append(SourceCopy(target_id, via))

    if job is not None:
        add(job.target_id, "primary")
    if replicas is not None and replicas.explicit:
        records = replicas.by_point.get(point.recovery_point_id, [])
        if point.replicated and not records and rejected is not None:
            rejected.append("replicated=true but the replication map has no replica: no remote copy assumed")
        for r in records:
            why = replicas.usable(r, incident) if incident is not None else None
            if why is None:
                add(r.destination_repository, "replica")
            elif rejected is not None:
                rejected.append(why)
    elif point.replicated:
        for t in sorted(targets.values(), key=lambda t: t.target_id):
            if t.target_type == a.replica_target_type:
                add(t.target_id, "replica (assumed, A10)")
    if point.isolated_copy:
        for t in sorted(targets.values(), key=lambda t: t.target_id):
            if t.target_type == a.isolated_copy_target_type:
                add(t.target_id, "isolated_copy")
    return copies


def target_unavailable_reason(target: RecoveryTarget, scenario: Scenario, down_targets: Set[str], down_regions: Set[str]) -> Optional[str]:
    if not target.enabled:
        return f"{target.target_id} is disabled"
    if target.target_id in down_targets:
        return f"{target.target_id} is down in this scenario"
    if target.region in down_regions:
        return f"{target.target_id} is in {target.region}, which is down in this scenario"
    return None


def usable_copies(
    copies: Sequence[SourceCopy],
    targets: Dict[str, RecoveryTarget],
    scenario: Scenario,
    down_targets: Set[str],
    down_regions: Set[str],
) -> Tuple[List[SourceCopy], List[str]]:
    ok: List[SourceCopy] = []
    issues: List[str] = []
    for c in copies:
        t = targets[c.target_id]
        reason = target_unavailable_reason(t, scenario, down_targets, down_regions)
        if (reason is None and scenario.required_target_type and scenario.restrict_sources_to_required_type
                and t.target_type != scenario.required_target_type):
            reason = f"{c.target_id} is {t.target_type}; scenario requires {scenario.required_target_type}"
        if reason is None:
            ok.append(c)
        else:
            issues.append(reason)
    if not copies:
        issues.append("no copy location recorded")
    return ok, issues


def classify_workload_points(
    points: Sequence[RecoveryPoint],
    jobs: Dict[str, BackupJob],
    policy: Optional[BackupPolicy],
    scenario: Scenario,
    targets: Dict[str, RecoveryTarget],
    a: Assumptions = DEFAULT_ASSUMPTIONS,
    down_targets: Iterable[str] = (),
    down_regions: Iterable[str] = (),
    excluded_points: Iterable[str] = (),
    replicas: Optional[Replicas] = None,
    chains: Optional[Chains] = None,
    point_index: Optional[Dict[str, RecoveryPoint]] = None,
) -> List[PointDecision]:
    """Classify every point of one workload, newest first."""
    down_t = set(scenario.unavailable_targets) | set(down_targets)
    down_r = set(scenario.unavailable_regions) | set(down_regions)
    excluded = set(excluded_points)
    decisions: List[PointDecision] = []
    ordered = sorted(points, key=lambda p: (p.created_time, p.recovery_point_id), reverse=True)
    for p in ordered:
        job = jobs.get(p.job_id)
        state, reasons = classify_point(p, job, policy, scenario, a, excluded)
        chain_status, chain_reasons = "UNKNOWN", ["no chain manifest for this point: chain completeness can't be proven"]
        if chains is not None:
            oldest = scenario.incident_time - timedelta(days=policy.retention_days) if policy else None
            chain_status, chain_reasons = chains.status(p, point_index or {}, down_t, oldest)
            if chain_status == "BROKEN":
                msg = "T13 FAILED: backup chain BROKEN: " + "; ".join(chain_reasons)
                reasons = [msg] if state == TrustState.TRUSTED else reasons + [msg]
                state = TrustState.FAILED
        rejected: List[str] = []
        copies = locate_copies(p, job, targets, a, replicas, scenario.incident_time, rejected)
        ok, issues = usable_copies(copies, targets, scenario, down_t, down_r)
        issues = rejected + issues
        labelled = p.model_copy(update={"trust_state": state, "rule_trace": list(reasons)})
        decisions.append(PointDecision(labelled, state, reasons, recoverable_time(p, job, a), copies, ok, issues,
                                       chain_status, chain_reasons))
    return decisions


def _blocker(decisions: Sequence[PointDecision], scenario: Scenario) -> Tuple[str, str]:
    if not decisions:
        return "NO_RECOVERY_POINTS", "the workload has no recovery points at all"
    if scenario.require_immutable and not any(d.point.immutable for d in decisions):
        return "NO_IMMUTABLE_POINT", f"none of its {len(decisions)} points is immutable, and the scenario requires immutability"
    trusted = [d for d in decisions if d.state == TrustState.TRUSTED]
    if not trusted:
        return "NO_TRUSTED_POINT", f"all {len(decisions)} points are failed, corrupted, expired or untrusted"
    issues = sorted({i for d in trusted for i in d.copy_issues})
    return "NO_AVAILABLE_COPY", f"{len(trusted)} trusted point(s), but no reachable copy: " + "; ".join(issues)


def select_recovery_point(workload_id: str, decisions: Sequence[PointDecision], scenario: Scenario) -> Selection:
    """Newest usable point; every newer point that was skipped keeps its reasons."""
    trace: List[str] = []
    skipped: List[PointDecision] = []
    selected: Optional[PointDecision] = None
    for d in decisions:
        if d.usable:
            selected = d
            break
        skipped.append(d)

    if selected is None:
        code, detail = _blocker(decisions, scenario)
        trace.append(f"SELECT BLOCKED {code}: {detail}")
        return Selection(workload_id, None, skipped, list(decisions), code, detail, trace)

    for d in skipped:
        trace.append(f"SKIP {d.point_id} ({d.point.created_time:%Y-%m-%d %H:%M}): {d.why_not()}")
    src = ", ".join(f"{c.target_id} ({c.via})" for c in selected.usable_copies)
    trace.append(f"SELECT {selected.point_id} ({selected.point.created_time:%Y-%m-%d %H:%M}): newest trusted point; copies at {src}")
    return Selection(workload_id, selected, skipped, list(decisions), None, None, trace)
