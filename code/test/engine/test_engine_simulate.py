"""End-to-end engine checks: result shape, golden stories, metamorphic (anti-hard-coding) rules."""
import ast
import re
from pathlib import Path

import pytest
from engine_factories import make_scenario

from src.engine import run_engine, run_simulation
from src.engine.assumptions import Assumptions
from src.models import SimulationRequest, SimulationResult, Verdict, WhatIfRequest

ENGINE_DIR = Path(__file__).resolve().parents[2] / "src" / "engine"


def deletion(workload):
    return make_scenario(scenario_id=f"T-DEL-{workload}", affected_workloads=[workload])


def test_result_matches_the_api_contract(dataset):
    result = run_simulation(dataset, SimulationRequest(scenario_id="SCN001"))
    assert isinstance(result, SimulationResult)
    assert result.simulation_only is True
    assert {p.workload_id for p in result.workload_plans} == set(dataset.scenarios["SCN001"].affected_workloads)
    assert result.overall_verdict == Verdict.BLOCKED  # Web Portal has no immutable copy
    pg = next(p for p in result.workload_plans if p.workload_id == "WL003")
    assert (pg.selected_recovery_point_id, pg.selected_target_id) == ("RP00323", "TGT004")
    assert pg.rpo_estimated_minutes == pytest.approx(5785)
    b = pg.rto_breakdown
    parts = b.queue_minutes + b.retrieve_minutes + b.transfer_minutes + b.restore_minutes + b.dependency_wait_minutes + b.validate_minutes
    assert b.total_minutes == pytest.approx(parts, abs=0.05)
    assert b.p50_minutes <= b.p90_minutes
    assert pg.explanation and pg.rule_trace and result.bottleneck_summary
    blocked = next(p for p in result.workload_plans if p.workload_id == "WL008")
    assert blocked.verdict == Verdict.BLOCKED and blocked.rto_breakdown.total_minutes == 0


def test_same_inputs_same_answer_and_hash(dataset):
    a = run_simulation(dataset, SimulationRequest(scenario_id="SCN001"))
    b = run_simulation(dataset, SimulationRequest(scenario_id="SCN001"))
    timeless = {"schedule_stats": {"scheduler_execution_ms"}}  # the only wall-clock value in a result
    assert a.model_dump(exclude=timeless) == b.model_dump(exclude=timeless)
    c = run_simulation(dataset, SimulationRequest(scenario_id="SCN001", seed=7))
    assert c.inputs_hash != a.inputs_hash


def test_accidental_deletion_success_story(dataset):
    run = run_engine(dataset.with_scenarios(deletion("WL006")), SimulationRequest(scenario_id="T-DEL-WL006"))
    o = run.outcomes["WL006"]
    assert o.selection.selected.point_id == "RP00668"
    assert o.rpo.data_loss_minutes == pytest.approx(30)
    assert o.rpo_verdict == Verdict.MET
    assert o.policy_flagged  # weekly policy vs 2-hour RPO, reported separately


def test_security_first_prefers_an_older_clean_copy(dataset):
    """Virtual Desktop's newest copy was never scanned: security first picks the older clean one."""
    ds = dataset.with_scenarios(deletion("WL018"))
    secure = run_engine(ds, SimulationRequest(scenario_id="T-DEL-WL018")).outcomes["WL018"]
    assert secure.selection.skipped_newer[0].point.malware_scan_status == "NOT_SCANNED"
    assert secure.rpo_verdict == Verdict.FAILED
    assert any("in isolation" in a for a in secure.actions)
    relaxed = run_engine(ds, SimulationRequest(scenario_id="T-DEL-WL018"),
                         Assumptions(require_clean_scan_always=False)).outcomes["WL018"]
    assert relaxed.rpo.data_loss_minutes < secure.rpo.data_loss_minutes
    assert relaxed.rpo_verdict == Verdict.MET


def test_missed_rto_reports_impact_on_dependents(dataset):
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    impact = run.outcomes["WL001"].impact
    assert "misses its" in impact and "Mobile Banking" in impact and "Banking Operations" in impact


# ---- metamorphic rules: results must move with inputs, and only in the right direction

def _totals(run):
    return {w: o.scheduled.components.total for w, o in run.outcomes.items() if o.scheduled}


def _losses(run):
    return {w: o.rpo.data_loss_minutes for w, o in run.outcomes.items()}


def test_more_bandwidth_cuts_transfer_and_never_changes_data_loss(dataset):
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    fast = run_engine(dataset, SimulationRequest(scenario_id="SCN001", target_id="TGT004", bandwidth_mbps_override=1200))
    for w, t in _totals(base).items():
        assert _totals(fast)[w] <= t
        assert fast.outcomes[w].scheduled.components.transfer < base.outcomes[w].scheduled.components.transfer
    assert _losses(fast) == _losses(base)


def test_more_slots_never_increase_rto(dataset):
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    more = run_engine(dataset, SimulationRequest(scenario_id="SCN001", target_id="TGT004", concurrency_override=6))
    for w, t in _totals(base).items():
        assert _totals(more)[w] <= t + 1e-9


def test_disabling_the_only_vault_gives_an_explicit_blocker(dataset):
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN001", condition_flags=["target_down:TGT004"]))
    for o in run.outcomes.values():
        assert o.verdict == Verdict.BLOCKED and o.blocker and o.scheduled is None


def test_excluding_the_selected_point_picks_an_older_one(dataset):
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN001")).outcomes["WL003"]
    what_if = run_engine(dataset, SimulationRequest(scenario_id="SCN001", condition_flags=["exclude_point:RP00323"])).outcomes["WL003"]
    if what_if.selection.selected is not None:
        assert what_if.selection.selected.point.created_time < base.selection.selected.point.created_time
        assert what_if.rpo.data_loss_minutes > base.rpo.data_loss_minutes
    else:
        assert what_if.verdict == Verdict.BLOCKED


def test_tightening_the_rpo_below_the_loss_fails_it(dataset):
    ds = dataset.with_scenarios(deletion("WL006"))
    o = run_engine(ds, WhatIfRequest(scenario_id="T-DEL-WL006", rpo_target_override_minutes=20)).outcomes["WL006"]
    assert o.rpo_verdict == Verdict.FAILED


def test_closing_a_dependency_loop_blocks_the_cycle(dataset):
    req = SimulationRequest(scenario_id="SCN001", condition_flags=["add_dependency:WL009->WL001"])
    run = run_engine(dataset, req)
    assert ["WL001", "WL009"] in run.cycles
    assert run.outcomes["WL001"].blocker == "CIRCULAR_DEPENDENCY"
    assert run.outcomes["WL020"].blocker == "DEPENDENCY_BLOCKED"
    fixed = run_engine(dataset, WhatIfRequest(**req.model_dump(), break_cycle_edge="WL009->WL001"))
    assert fixed.cycles == []


def test_earlier_compromise_never_picks_a_newer_point(dataset):
    scn = dataset.scenarios["SCN001"]
    earlier = scn.model_copy(update={"scenario_id": "T-EARLY", "compromise_start_time": scn.compromise_start_time.replace(day=22)})
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    early = run_engine(dataset.with_scenarios(earlier), SimulationRequest(scenario_id="T-EARLY"))
    for w, o in early.outcomes.items():
        b = base.outcomes[w].selection.selected
        if o.selection.selected and b:
            assert o.selection.selected.point.created_time <= b.point.created_time


def test_unknown_inputs_are_rejected(dataset):
    with pytest.raises(ValueError):
        run_engine(dataset, SimulationRequest(scenario_id="NOPE"))
    with pytest.raises(ValueError):
        run_engine(dataset, SimulationRequest(scenario_id="SCN001", condition_flags=["teleport:TGT004"]))


# ---- no hard-coded answers in the engine source

ID_PATTERN = re.compile(r"\b(WL\d{3}|RP\d{5}|TGT\d{3}|SCN\d{3}|JOB\d{5}|POL\d{3}|DEP\d{3})\b")


def _non_doc_strings(tree):
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node


def test_engine_source_contains_no_data_ids():
    offenders = []
    for path in sorted(ENGINE_DIR.glob("*.py")):
        for node in _non_doc_strings(ast.parse(path.read_text(encoding="utf-8"))):
            if ID_PATTERN.search(node.value):
                offenders.append(f"{path.name}:{node.lineno}: {node.value!r}")
    assert not offenders, "hard-coded IDs in engine code:\n" + "\n".join(offenders)


def test_critical_path_is_the_real_timeline(dataset):
    """The path ends at the last workload online and its length is that online time, not a sum of overlaps."""
    run = run_simulation(dataset, SimulationRequest(scenario_id="SCN001"))
    online = {p.workload_id: p.online_minutes for p in run.workload_plans if p.verdict != Verdict.BLOCKED}
    assert run.critical_path[-1] == max(online, key=online.get)
    assert run.critical_path_minutes == pytest.approx(max(online.values()), abs=0.1)
    deps = {(d.workload_id, d.depends_on_workload_id) for d in dataset.dependencies}
    assert all((b, a) in deps for a, b in zip(run.critical_path, run.critical_path[1:]))


def test_required_target_type_down_is_a_target_blocker(dataset):
    vault_down = dataset.scenarios["SCN001"].model_copy(update={"scenario_id": "T-VAULT-DOWN", "unavailable_targets": ["TGT004"]})
    run = run_engine(dataset.with_scenarios(vault_down), SimulationRequest(scenario_id="T-VAULT-DOWN", workload_ids=["WL001"]))
    o = run.outcomes["WL001"]
    assert o.blocker == "NO_ELIGIBLE_TARGET" and "TGT004" in o.blocker_detail


def test_empty_scope_is_rejected(dataset):
    empty = dataset.scenarios["SCN003"].model_copy(update={"scenario_id": "T-EMPTY", "affected_workloads": []})
    with pytest.raises(ValueError, match="no affected workloads"):
        run_engine(dataset.with_scenarios(empty), SimulationRequest(scenario_id="T-EMPTY"))
