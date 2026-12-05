"""The engine plugged into the rest of the app: the API routes and the report generator."""
import pytest
from fastapi.testclient import TestClient

from src.engine import report_plan, run_engine
from src.main import app
from src.models import SimulationRequest
from src.reporting import generate_reports

client = TestClient(app)


def test_simulate_route_returns_the_engine_result_and_stores_it(dataset):
    response = client.post("/api/v1/simulate", json={"scenario_id": "SCN001"})
    assert response.status_code == 200, response.text
    body = response.json()
    pg = next(p for p in body["workload_plans"] if p["workload_id"] == "WL003")
    assert pg["selected_recovery_point_id"] == "RP00323"
    assert pg["rpo_estimated_minutes"] == pytest.approx(5785)
    stored = client.get(f"/api/v1/simulations/{body['simulation_id']}")
    assert stored.status_code == 200 and stored.json() == body
    assert client.get(f"/api/v1/reports/{body['simulation_id']}").json()["result"]["scenario_id"] == "SCN001"


def test_bad_inputs_get_a_400_not_a_crash(dataset):
    assert client.post("/api/v1/simulate", json={"scenario_id": "NOPE"}).status_code == 400
    bad_flag = {"scenario_id": "SCN001", "condition_flags": ["teleport:TGT004"]}
    assert client.post("/api/v1/what-if", json=bad_flag).status_code == 400


def test_report_plan_feeds_the_report_generator(dataset):
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    plan = report_plan(run, "WL003")
    assert plan["status"] == "FAILED" and plan["rpo_met"] is False
    assert plan["selected_recovery_point_id"] == "RP00323" and plan["target_id"] == "TGT004"
    assert plan["timing"]["estimated_rto_minutes"] == pytest.approx(run.outcomes["WL003"].scheduled.components.total, abs=0.01)
    assert {r["recovery_point_id"] for r in plan["rejected_points"]} == {"RP00320", "RP00321", "RP00322"}
    reports = generate_reports(plan)
    assert reports["management_json"]["recovery_point"] == "RP00323"
    assert reports["management_json"]["estimated_rto_minutes"] == plan["timing"]["estimated_rto_minutes"]
    assert "RPO exceeded" in reports["management_markdown"]


def test_blocked_workload_plan_has_no_timing_but_says_why(dataset):
    plan = report_plan(run_engine(dataset, SimulationRequest(scenario_id="SCN001")), "WL008")
    assert plan["status"] == "BLOCKED" and plan["rto_met"] is None
    assert plan["timing"]["estimated_rto_minutes"] is None
    assert plan["reasons"][0].startswith("Blocked (NO_IMMUTABLE_POINT)")
    assert plan["rejected_points"]


def test_report_plan_rejects_a_workload_outside_the_run(dataset):
    with pytest.raises(ValueError):
        report_plan(run_engine(dataset, SimulationRequest(scenario_id="SCN001")), "WL004")


def test_cycle_through_a_workload_outside_the_run_still_blocks(dataset):
    req = SimulationRequest(scenario_id="SCN003", workload_ids=["WL001"], condition_flags=["add_dependency:WL009->WL001"])
    o = run_engine(dataset, req).outcomes["WL001"]
    assert o.blocker == "CIRCULAR_DEPENDENCY"


def test_corrupt_point_flag_marks_the_point_corrupted(dataset):
    base = run_engine(dataset, SimulationRequest(scenario_id="SCN003", workload_ids=["WL001"])).outcomes["WL001"]
    chosen = base.selection.selected.point_id
    req = SimulationRequest(scenario_id="SCN003", workload_ids=["WL001"], condition_flags=[f"corrupt_point:{chosen}"])
    after = run_engine(dataset, req).outcomes["WL001"].selection
    assert after.selected is None or after.selected.point_id != chosen
    hit = next(d for d in after.decisions if d.point_id == chosen)
    assert hit.state.value == "Corrupted"


def test_data_loaded_by_the_adapters_gives_the_same_answer(dataset):
    """Soham's loader (src.adapters) and the engine's own loader must agree on every result."""
    from src.adapters import DatasetLoadError, load_all_datasets
    from src.engine import dataset_from_bundle

    try:
        bundle = load_all_datasets()
    except DatasetLoadError as exc:
        pytest.skip(f"adapters can't find the unzipped data here (set RECOVERREADY_DATA_DIR): {exc}")
    from src.engine.dataset import load_dataset

    req = SimulationRequest(scenario_id="SCN001")
    same_source = load_dataset(bundle.source_dir)  # both loaders read the same files
    a, b = run_engine(dataset_from_bundle(bundle), req).to_result(), run_engine(same_source, req).to_result()
    timeless = lambda r: r.model_dump(exclude={"schedule_stats": {"scheduler_execution_ms"}})  # wall-clock differs
    assert timeless(a) == timeless(b)
