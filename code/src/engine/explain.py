"""Plain-English explanations, built only from the engine's own results and the data.

No LLM and no canned answers: every sentence is assembled from numbers the engine computed, so it
changes whenever the inputs change.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from src.models import BackupPolicy, RecoveryTarget, Verdict, Workload

from .assumptions import DEFAULT_ASSUMPTIONS, Assumptions
from .rto_rpo import MEGABITS_PER_GB, RpoEstimate, RtoComponents
from .trust import PointDecision, Selection

COMPONENT_LABELS = {
    "provision": "rebuilding the infrastructure",
    "startup": "starting the application",
    "queue": "waiting for a free recovery slot",
    "retrieve": "retrieving the copy",
    "transfer": "transferring the data",
    "restore": "restore processing",
    "dep_wait": "waiting for dependencies",
    "validate": "validation",
}

BLOCKER_TEXT = {
    "INFRA_CONFIG_MISSING": "its VM or cluster definition can't be recreated",
    "IMAGE_UNAVAILABLE": "its container image can't be pulled",
    "COMPUTE_SHORTFALL": "no target has enough CPU or memory",
    "NO_TRUSTED_RECOVERY_CREDENTIAL": "no trusted recovery credential is available",
    "NO_APPROVAL_PATH": "recovery approvals can't be completed",
    "NO_RECOVERY_POINTS": "no backup exists",
    "NO_IMMUTABLE_POINT": "no immutable backup exists",
    "NO_TRUSTED_POINT": "no clean, trusted backup is available",
    "NO_AVAILABLE_COPY": "no trusted backup can be reached",
    "CAPACITY_SHORTFALL": "no target has enough free capacity",
    "NO_CLEAN_ROOM_TARGET": "no clean-room target is available",
    "NO_ELIGIBLE_TARGET": "no recovery target is eligible",
    "CIRCULAR_DEPENDENCY": "it is caught in a dependency cycle",
    "DEPENDENCY_BLOCKED": "a workload it depends on cannot be recovered",
}


def fmt_minutes(minutes: Optional[float]) -> str:
    if minutes is None:
        return "n/a"
    m = int(round(minutes))
    if m < 60:
        return f"{m} min"
    days, rem = divmod(m, 1440)
    hours, mins = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} d")
    if hours:
        parts.append(f"{hours} h")
    if mins and not days:
        parts.append(f"{mins} min")
    return " ".join(parts)


def explain_selection(sel: Selection, targets: Dict[str, RecoveryTarget]) -> str:
    if sel.selected is None:
        return f"Why: {sel.blocker_detail}."
    d = sel.selected
    where = ", ".join(f"{targets[c.target_id].target_name} ({c.target_id})" for c in d.usable_copies)
    text = f"Latest safe backup: {d.point_id} from {d.point.created_time:%d %b %H:%M} UTC, available on {where}."
    if sel.skipped_newer:
        skipped = "; ".join(f"{s.point_id}: {_short_reason(s)}" for s in sel.skipped_newer[:4])
        more = f" and {len(sel.skipped_newer) - 4} more" if len(sel.skipped_newer) > 4 else ""
        text += f" Skipped {len(sel.skipped_newer)} newer point(s): {skipped}{more}."
    return text


def _short_reason(d: PointDecision) -> str:
    if d.reasons and d.state.value != "Trusted":
        first = d.reasons[0].split(": ", 1)[-1]
        return f"{d.state.value.lower()} ({first})"
    return d.why_not()


def explain_rpo(rpo: RpoEstimate) -> str:
    if rpo.data_loss_minutes is None:
        return "RPO: blocked, no usable recovery point."
    text = (
        f"RPO {rpo.verdict.value}: recovering loses {fmt_minutes(rpo.data_loss_minutes)} of data "
        f"against an objective of {fmt_minutes(rpo.objective_minutes)}."
    )
    if rpo.verdict == Verdict.FAILED:
        text += " More bandwidth can't fix this; only a newer trusted copy can."
    return text


def explain_rto(c: Optional[RtoComponents], p90: Optional[float], objective: float, verdict: Verdict) -> str:
    if c is None:
        return "RTO: blocked, so no time estimate is given."
    big = c.largest()
    text = (
        f"RTO {verdict.value}: estimated {fmt_minutes(c.total)} against {fmt_minutes(objective)} "
        f"(modeled P90 {fmt_minutes(p90)}); most of it is {COMPONENT_LABELS[big]} ({fmt_minutes(getattr(c, big))})."
    )
    return text


def headline(workload: Workload, verdict: Verdict, sel: Selection, rpo: Optional[RpoEstimate],
             blocker: Optional[str], rto_total: Optional[float]) -> str:
    """One sentence a dashboard can lead with."""
    if verdict == Verdict.BLOCKED:
        reason = BLOCKER_TEXT.get(blocker or "", blocker or "the plan is infeasible")
        return f"Recovery blocked for {workload.workload_name}: {reason}."
    age = fmt_minutes(rpo.data_loss_minutes) if rpo else "n/a"
    if verdict == Verdict.MET:
        return f"Recovery ready for {workload.workload_name}: {age} of data lost, back in {fmt_minutes(rto_total)}."
    word = "at risk" if verdict == Verdict.AT_RISK else "delayed"
    return (
        f"Recovery {word} for {workload.workload_name}: the newest clean backup loses {age} (RPO "
        f"{fmt_minutes(workload.rpo_minutes)}), and recovery takes {fmt_minutes(rto_total)} (RTO {fmt_minutes(workload.rto_minutes)})."
    )


def rto_miss_impact(workload: Workload, rto_total: Optional[float], verdict: Verdict,
                    downstream: Iterable[str], workloads: Dict[str, Workload]) -> Optional[str]:
    """What a missed RTO means: overrun, who else stays down, who owns it."""
    if verdict not in (Verdict.FAILED, Verdict.BLOCKED, Verdict.AT_RISK):
        return None
    affected = sorted(downstream, key=lambda w: (workloads[w].criticality if w in workloads else "", w))
    names = [f"{workloads[w].workload_name} ({w}, {workloads[w].criticality})" for w in affected if w in workloads]
    if verdict == Verdict.BLOCKED:
        text = f"Impact: {workload.workload_name} cannot be recovered, so it stays down indefinitely."
    elif verdict == Verdict.AT_RISK:
        text = f"Impact: {workload.workload_name} is close to its {fmt_minutes(workload.rto_minutes)} RTO; any slip breaches it."
    else:
        overrun = (rto_total or 0) - workload.rto_minutes
        text = (
            f"Impact: {workload.workload_name} misses its {fmt_minutes(workload.rto_minutes)} RTO by "
            f"{fmt_minutes(overrun)}."
        )
    if names:
        text += f" {', '.join(names)} depend on it and stay down at least as long."
    text += f" Business owner: {workload.business_owner}."
    return text


def corrective_actions(
    workload: Workload,
    policy: Optional[BackupPolicy],
    sel: Selection,
    rpo: Optional[RpoEstimate],
    components: Optional[RtoComponents],
    rto_verdict: Verdict,
    target: Optional[RecoveryTarget],
    volume_gb: Optional[float],
    share_fraction: float,
    incident_minutes_from: Dict[str, float],
    blocker: Optional[str],
    a: Assumptions = DEFAULT_ASSUMPTIONS,
) -> List[str]:
    """Concrete, computed fixes. ``incident_minutes_from`` maps skipped point IDs to the data loss
    they would have given if trusted (used for the scan-in-isolation advice)."""
    w = workload.workload_id
    out: List[str] = []

    if blocker == "NO_IMMUTABLE_POINT" and policy is not None:
        out.append(f"{w}: enable immutability on {policy.policy_id} ({policy.policy_name}); no copy survives a ransomware attack today.")
    if blocker == "CAPACITY_SHORTFALL":
        out.append(f"{w}: free capacity on a compatible target or add one; see the shortfall in the trace.")
    if blocker in ("NO_TRUSTED_POINT", "NO_AVAILABLE_COPY", "NO_RECOVERY_POINTS"):
        out.append(f"{w}: create a verified, clean copy on a reachable target (replica or vault) before the next incident.")

    # Security first: say what a skipped, merely-unproven copy would have saved.
    for d in sel.skipped_newer:
        unproven = bool(d.reasons) and all(r.startswith(("T8 ", "T9 ")) for r in d.reasons)
        if unproven and d.usable_copies and d.point_id in incident_minutes_from and rpo and rpo.data_loss_minutes is not None:
            loss = incident_minutes_from[d.point_id]
            out.append(
                f"{w}: scan/verify {d.point_id} in isolation. If it proves clean, data loss drops from "
                f"{fmt_minutes(rpo.data_loss_minutes)} to {fmt_minutes(loss)}."
            )
            break

    if rpo and rpo.verdict in (Verdict.FAILED, Verdict.AT_RISK) and policy is not None:
        needed = workload.rpo_minutes * a.met_threshold
        if policy.interval_hours * 60 > workload.rpo_minutes:
            out.append(
                f"{w}: back up at least every {fmt_minutes(needed)} (policy {policy.policy_id} runs every "
                f"{policy.interval_hours:g} h against a {fmt_minutes(workload.rpo_minutes)} RPO)"
                + ("; add log backups for point-in-time recovery." if a.family(workload.platform) == "database" else ".")
            )

    if components is not None and rto_verdict in (Verdict.FAILED, Verdict.AT_RISK) and target is not None and volume_gb:
        budget = workload.rto_minutes * a.met_threshold
        other = components.total - components.transfer
        if other >= budget:
            big = max(("queue", "retrieve", "restore", "dep_wait", "validate"), key=lambda k: getattr(components, k))
            out.append(
                f"{w}: bandwidth alone can't meet the RTO: the other stages take {fmt_minutes(other)} against a "
                f"{fmt_minutes(budget)} target, led by {COMPONENT_LABELS[big]} ({fmt_minutes(getattr(components, big))})"
                + (f". Add recovery slots on {target.target_id} or recover lower-priority workloads elsewhere." if big == "queue" else ".")
            )
        else:
            needed_eff = volume_gb * MEGABITS_PER_GB / ((budget - other) * 60.0)
            needed_nominal = needed_eff / a.network_efficiency / max(share_fraction, 1e-9)
            if needed_nominal > target.bandwidth_mbps:
                out.append(
                    f"{w}: raise {target.target_id} bandwidth from {target.bandwidth_mbps:,} to about "
                    f"{needed_nominal:,.0f} Mbps to bring recovery within {fmt_minutes(budget)}."
                )
    return out
