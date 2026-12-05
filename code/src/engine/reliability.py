"""Transparent, deterministic recovery-readiness index for modeled results.

The number is an explanatory index, not an observed probability of recovery.  The
five weights sum to 100; a verdict cap prevents a failed or blocked plan from
being presented as ready merely because other checks passed.
"""

from __future__ import annotations

from math import floor, isfinite
from typing import Mapping, Sequence

from src.models import (
    ReliabilityComponent,
    ReliabilityScore,
    TrustState,
    Verdict,
    WorkloadRecoveryPlan,
)


_CAP = {Verdict.MET: 100, Verdict.AT_RISK: 79, Verdict.FAILED: 59, Verdict.BLOCKED: 20}
_BAND = {Verdict.MET: "Ready", Verdict.AT_RISK: "At risk", Verdict.FAILED: "Unreliable", Verdict.BLOCKED: "Blocked"}
_TIER_WEIGHT = {"Tier-1": 3, "Tier-2": 2, "Tier-3": 1}


def _round_half_up(value: float) -> int:
    return floor(value + 0.5)


def _objective_points(estimate: float | None, objective: int | None, possible: int) -> int:
    if estimate is None or objective is None or objective < 0 or not isfinite(estimate) or estimate < 0:
        return 0
    if objective == 0:
        return possible if estimate == 0 else 0
    if estimate == 0:
        return possible
    return min(possible, _round_half_up(possible * min(1.0, 0.8 * objective / estimate)))


def score_workload(plan: WorkloadRecoveryPlan) -> ReliabilityScore:
    """Score only facts exposed in the same plan; no hidden or hard-coded workload IDs."""
    selected = plan.selected_recovery_point_id is not None
    trusted = selected and plan.selected_point_trust_state == TrustState.TRUSTED
    target = plan.selected_target_id is not None
    dependency_ok = plan.blocker not in {"CIRCULAR_DEPENDENCY", "DEPENDENCY_BLOCKED"}
    components = [
        ReliabilityComponent(name="Trusted recovery point", earned=25 if trusted else 0, possible=25,
                             basis=f"{plan.selected_recovery_point_id or 'No point'}: {plan.selected_point_trust_state.value if plan.selected_point_trust_state else 'not trusted'}"),
        ReliabilityComponent(name="RPO fit", earned=_objective_points(plan.rpo_estimated_minutes, plan.rpo_objective_minutes, 25), possible=25,
                             basis=f"{plan.rpo_estimated_minutes} min modeled loss / {plan.rpo_objective_minutes} min objective"),
        ReliabilityComponent(name="RTO fit", earned=_objective_points(plan.online_minutes, plan.rto_objective_minutes, 25), possible=25,
                             basis=f"{plan.online_minutes} min modeled online time / {plan.rto_objective_minutes} min objective"),
        ReliabilityComponent(name="Eligible target", earned=15 if target else 0, possible=15,
                             basis=plan.selected_target_id or "No eligible target selected"),
        ReliabilityComponent(name="Dependency path", earned=10 if dependency_ok else 0, possible=10,
                             basis=plan.blocker if not dependency_ok else f"Scheduled in wave {plan.wave}"),
    ]
    raw = sum(component.earned for component in components)
    cap = _CAP[plan.verdict]
    value = _round_half_up(raw * cap / 100)
    weakest = min(components, key=lambda component: (component.earned / component.possible, -component.possible))
    explanation = f"{value}/100 from five modeled checks; weakest: {weakest.name} ({weakest.earned}/{weakest.possible})."
    if cap < 100:
        explanation += f" Scaled by the {plan.verdict.value} verdict (maximum {cap})."
    return ReliabilityScore(value=value, raw_value=raw, verdict_cap=cap,
                            band=_BAND[plan.verdict], components=components, explanation=explanation)


def score_simulation(plans: Sequence[WorkloadRecoveryPlan], criticality_by_id: Mapping[str, str],
                     overall_verdict: Verdict) -> ReliabilityScore:
    """Tier-weighted workload index, with a cap from the worst recovery verdict."""
    cap = _CAP[overall_verdict]
    if not plans:
        return ReliabilityScore(value=0, raw_value=0, verdict_cap=cap, band="Blocked",
                                explanation="No workload was assessed; no readiness score is available.")
    weights = [_TIER_WEIGHT.get(criticality_by_id.get(plan.workload_id, ""), 1) for plan in plans]
    raw = _round_half_up(sum((plan.reliability_score or score_workload(plan)).raw_value * weight
                             for plan, weight in zip(plans, weights)) / sum(weights))
    value = _round_half_up(raw * cap / 100)
    blocked = sum(plan.verdict == Verdict.BLOCKED for plan in plans)
    explanation = (f"{value}/100: weighted average of {len(plans)} workload component totals "
                   "(Tier-1 x3, Tier-2 x2, Tier-3 x1).")
    if cap < 100:
        explanation += f" Scaled by the worst workload verdict, {overall_verdict.value} (maximum {cap})."
    if blocked:
        explanation += f" {blocked} workload(s) blocked."
    return ReliabilityScore(value=value, raw_value=raw, verdict_cap=cap,
                            band=_BAND[overall_verdict], explanation=explanation)
