"""Post-simulation plausibility and invariant validation checks."""

from __future__ import annotations

from typing import List

from src.models import SimulationResult, TrustState, Verdict


def validate_simulation_result(result: SimulationResult, *, capacity_by_target_gb: dict[str, float] | None = None) -> List[str]:
    """Return a list of plausibility warnings if any simulation invariant is violated."""
    warnings: List[str] = []
    by_id = {p.workload_id: p for p in result.workload_plans}

    for p in result.workload_plans:
        if p.verdict == Verdict.BLOCKED:
            if not p.blocker or not p.explanation:
                warnings.append(f"{p.workload_id}: BLOCKED workload missing blocker or explanation.")
            continue

        if p.selected_point_trust_state not in (None, TrustState.TRUSTED):
            warnings.append(f"{p.workload_id}: selected recovery point is not TRUSTED ({p.selected_point_trust_state}).")

        if p.restore_start_minutes is not None and p.online_minutes is not None:
            if p.online_minutes + 0.05 < p.restore_start_minutes:
                warnings.append(f"{p.workload_id}: online_minutes ({p.online_minutes}) < restore_start ({p.restore_start_minutes}).")

        b = p.rto_breakdown
        comp_sum = (
            b.provision_minutes
            + b.queue_minutes
            + b.retrieve_minutes
            + b.transfer_minutes
            + b.restore_minutes
            + b.dependency_wait_minutes
            + b.startup_minutes
            + b.validate_minutes
        )
        if abs(b.total_minutes - comp_sum) > 0.6:
            warnings.append(
                f"{p.workload_id}: RTO component sum ({comp_sum:.1f}) differs from total ({b.total_minutes:.1f})."
            )

        if p.rpo_estimated_minutes is not None and p.rpo_estimated_minutes < -0.01:
            warnings.append(f"{p.workload_id}: negative RPO ({p.rpo_estimated_minutes}).")

    if capacity_by_target_gb:
        for tu in result.target_utilization:
            tid = str(tu.get("target_id", ""))
            used = float(tu.get("used_by_run_gb", 0.0))
            avail = capacity_by_target_gb.get(tid)
            if avail is not None and used > avail + 0.5:
                warnings.append(f"{tid}: used_by_run_gb ({used}) exceeds available ({avail}).")

    # Verify aggregate verdict consistency
    if by_id and result.affected_workload_count != len(result.workload_plans):
        warnings.append("affected_workload_count mismatch with workload_plans length.")

    return warnings
