"""The readiness index must be explained by inputs and stay aligned with verdicts."""

from src.engine import compare_results, run_engine
from src.engine.reliability import score_workload
from src.models import SimulationRequest, Verdict


def test_reliability_components_and_verdict_limits(dataset):
    result = run_engine(dataset, SimulationRequest(scenario_id="SCN001")).to_result()
    assert result.reliability_score.band == "Blocked"
    assert result.reliability_score.value <= 20
    for plan in result.workload_plans:
        score = plan.reliability_score
        assert score is not None
        assert sum(part.possible for part in score.components) == 100
        assert sum(part.earned for part in score.components) == score.raw_value
        assert all(0 <= part.earned <= part.possible and part.basis for part in score.components)
        assert 0 <= score.value <= score.verdict_cap <= 100
        assert "not a recovery probability" in score.methodology
        if plan.verdict == Verdict.BLOCKED:
            assert score.band == "Blocked"


def test_reliability_moves_with_bandwidth_and_point_integrity(dataset):
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN001")).to_result()
    faster = run_engine(dataset, SimulationRequest(
        scenario_id="SCN001", target_id="TGT004", bandwidth_mbps_override=1200,
    )).to_result()
    assert faster.reliability_score.value >= base.reliability_score.value
    comparison = compare_results(base, faster)
    assert comparison.reliability_score_delta == faster.reliability_score.value - base.reliability_score.value
    before = {p.workload_id: p for p in base.workload_plans}
    after = {p.workload_id: p for p in faster.workload_plans}
    for wid in before:
        if before[wid].verdict != Verdict.BLOCKED:
            assert after[wid].reliability_score.value >= before[wid].reliability_score.value

    original = run_engine(dataset, SimulationRequest(scenario_id="SCN003", workload_ids=["WL001"])).to_result()
    chosen = original.workload_plans[0].selected_recovery_point_id
    corrupted = run_engine(dataset, SimulationRequest(
        scenario_id="SCN003", workload_ids=["WL001"], condition_flags=[f"corrupt_point:{chosen}"],
    )).to_result()
    assert corrupted.workload_plans[0].selected_recovery_point_id != chosen
    assert corrupted.reliability_score.value < original.reliability_score.value


def test_cycle_caps_score_and_reports_explain_it(dataset):
    result = run_engine(dataset, SimulationRequest(
        scenario_id="SCN003", workload_ids=["WL001", "WL009"],
        condition_flags=["add_dependency:WL009->WL001"],
    )).to_result()
    assert result.circular_dependencies
    assert result.reliability_score.band == "Blocked"
    assert result.reliability_score.value <= 20
    assert all(p.reliability_score.band == "Blocked" for p in result.workload_plans)


def test_nonfinite_timing_cannot_inflate_the_score(dataset):
    plan = run_engine(dataset, SimulationRequest(scenario_id="SCN003", workload_ids=["WL001"])).to_result().workload_plans[0]
    invalid = plan.model_copy(update={"rpo_estimated_minutes": float("nan")})
    scored = score_workload(invalid)
    assert next(c for c in scored.components if c.name == "RPO fit").earned == 0
