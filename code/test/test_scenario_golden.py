"""Golden tests for all 13 scenarios, Hypothesis invariants, plausibility checks, and 220-workload stress test."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings, strategies as st

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import src.api.routes as api_routes  # noqa: E402
from src.adapters import load_all_datasets, load_extended_scenarios  # noqa: E402
from src.engine import dataset_from_bundle, run_engine  # noqa: E402
from src.main import app  # noqa: E402
from src.models import RestoreRequest, Role, SimulationRequest, Verdict  # noqa: E402
from src.sandbox import execute_controlled_restore  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "golden.db"))
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    yield
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None


def _full_dataset():
    ds = dataset_from_bundle(load_all_datasets())
    return ds.with_scenarios(*load_extended_scenarios())


@pytest.mark.parametrize(
    "scenario_id,expected_type",
    [
        ("SCN001", "RANSOMWARE"),
        ("SCN002", "DATACENTER_FAILURE"),
        ("SCN003", "STORAGE_FAILURE"),
        ("SCN004", "NETWORK_OUTAGE"),
        ("SCN005", "DATABASE_CORRUPTION"),
        ("SCN006", "ACCIDENTAL_DELETION"),
        ("SCN007", "CAPACITY_SHORTAGE"),
        ("SCN008", "OCP_VM_LOSS"),
        ("SCN009", "RACK_LOSS"),
        ("SCN010", "MASS_CONCURRENT_RECOVERY"),
        ("SCN011", "IDENTITY_COMPROMISE"),
        ("SCN012", "RANSOMWARE"),
        ("SCN013", "REGIONAL_OUTAGE"),
    ],
)
def test_all_13_scenarios_end_to_end_golden(scenario_id: str, expected_type: str):
    ds = _full_dataset()
    assert ds.scenarios[scenario_id].scenario_type == expected_type

    resp = client.post("/api/v1/simulate", json={"scenario_id": scenario_id, "seed": 42})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["scenario_id"] == scenario_id
    assert body["simulation_only"] is True
    assert body["plausibility_passed"] is True, body["validation_warnings"]
    assert body["affected_workload_count"] == len(body["workload_plans"])
    assert (
        body["met_count"]
        + body["at_risk_count"]
        + body["failed_count"]
        + body["blocked_count"]
    ) == body["affected_workload_count"]


def test_scenario_specific_behaviours():
    ds = _full_dataset()

    # SCN001 Ransomware: WL008 blocked (no immutable point); recoverable workloads land only on TGT004
    r1 = run_engine(ds, SimulationRequest(scenario_id="SCN001")).to_result()
    assert next(p for p in r1.workload_plans if p.workload_id == "WL008").blocker == "NO_IMMUTABLE_POINT"
    for p in r1.workload_plans:
        if p.verdict != Verdict.BLOCKED:
            assert p.selected_target_id == "TGT004"

    # SCN006 Accidental Deletion: granular single-workload restore (WL006 only, reduced transfer volume)
    r6 = run_engine(ds, SimulationRequest(scenario_id="SCN006")).to_result()
    assert [p.workload_id for p in r6.workload_plans] == ["WL006"]
    assert r6.workload_plans[0].transfer_volume_gb == pytest.approx(90.0)  # 600 * 0.15
    assert r6.workload_plans[0].verdict != Verdict.BLOCKED

    # SCN007 Capacity Shortage: constrained storage produces CAPACITY_SHORTFALL blockers
    r7 = run_engine(ds, SimulationRequest(scenario_id="SCN007")).to_result()
    assert r7.blocked_count >= 1
    assert any(p.blocker == "CAPACITY_SHORTFALL" for p in r7.workload_plans)

    # SCN008 VM/K8s: Object Storage (TGT002) rejected as INCOMPATIBLE for the Kubernetes workload
    r8 = run_engine(ds, SimulationRequest(scenario_id="SCN008")).to_result()
    by_id8 = {p.workload_id: p for p in r8.workload_plans}
    tgt002_check = next(c for c in by_id8["WL020"].target_checks if c["target_id"] == "TGT002")
    assert tgt002_check["eligible"] is False
    assert any("can't run on Object Storage" in reason for reason in tgt002_check["reasons"])

    # SCN009 Rack Failure: co-located TGT001 unavailable, WL009 recovers before WL001 and WL002
    r9 = run_engine(ds, SimulationRequest(scenario_id="SCN009")).to_result()
    by_id9 = {p.workload_id: p for p in r9.workload_plans}
    assert by_id9["WL009"].wave < by_id9["WL001"].wave
    assert all(p.selected_target_id != "TGT001" for p in r9.workload_plans if p.selected_target_id)

    # SCN013 Regional Outage (India): all 11 India workloads evaluated, only US TGT003 eligible
    r13 = run_engine(ds, SimulationRequest(scenario_id="SCN013")).to_result()
    assert r13.affected_workload_count == 11
    for p in r13.workload_plans:
        if p.selected_target_id is not None:
            assert p.selected_target_id == "TGT003"

    # SCN010 Mass Concurrent Recovery: 20 organiser + 200 synthetic = 220 workloads, deterministic
    r10a = run_engine(ds, SimulationRequest(scenario_id="SCN010", seed=42)).to_result()
    r10b = run_engine(ds, SimulationRequest(scenario_id="SCN010", seed=42)).to_result()
    assert r10a.affected_workload_count == 220
    assert r10a.workload_plans == r10b.workload_plans  # schedule_stats also carries the wall-clock scheduler time
    assert r10a.plausibility_passed is True
    assert any(p.rto_breakdown.queue_minutes > 0 for p in r10a.workload_plans if p.verdict != Verdict.BLOCKED)


@given(
    bw_low=st.integers(min_value=50, max_value=400),
    bw_delta=st.integers(min_value=50, max_value=400),
)
@settings(max_examples=15, deadline=None)
def test_property_decreasing_bandwidth_never_improves_transfer_or_rto(bw_low: int, bw_delta: int):
    ds = _full_dataset()
    fast = run_engine(
        ds, SimulationRequest(scenario_id="SCN002", workload_ids=["WL001"], bandwidth_mbps_override=bw_low + bw_delta)
    ).outcomes["WL001"]
    slow = run_engine(
        ds, SimulationRequest(scenario_id="SCN002", workload_ids=["WL001"], bandwidth_mbps_override=bw_low)
    ).outcomes["WL001"]
    assert fast.scheduled is not None and slow.scheduled is not None
    assert slow.scheduled.components.transfer >= fast.scheduled.components.transfer
    assert slow.scheduled.components.total >= fast.scheduled.components.total


@given(cap_high=st.floats(min_value=3.0, max_value=20.0), cap_drop=st.floats(min_value=0.5, max_value=2.0))
@settings(max_examples=15, deadline=None)
def test_property_reducing_capacity_never_unblocks(cap_high: float, cap_drop: float):
    ds = _full_dataset()
    cap_low = max(0.1, round(cap_high - cap_drop, 2))
    high_res = run_engine(
        ds,
        SimulationRequest(
            scenario_id="SCN003",
            workload_ids=["WL004"],
            condition_flags=[f"available_tb:TGT003={cap_high:.2f}", "target_down:TGT001"],
        ),
    ).outcomes["WL004"]
    low_res = run_engine(
        ds,
        SimulationRequest(
            scenario_id="SCN003",
            workload_ids=["WL004"],
            condition_flags=[f"available_tb:TGT003={cap_low:.2f}", "target_down:TGT001"],
        ),
    ).outcomes["WL004"]
    if high_res.verdict == Verdict.BLOCKED:
        assert low_res.verdict == Verdict.BLOCKED


def test_property_dependency_ordering_and_sandbox_fk():
    ds = _full_dataset()
    run = run_engine(ds, SimulationRequest(scenario_id="SCN002"))
    for edge in ds.dependencies:
        if edge.depends_on_workload_id in run.outcomes and edge.workload_id in run.outcomes:
            pre = run.outcomes[edge.depends_on_workload_id].scheduled
            dep = run.outcomes[edge.workload_id].scheduled
            if pre is not None and dep is not None:
                assert dep.online >= pre.online

    # Database restore sandbox verifies foreign-key integrity
    bundle = load_all_datasets()
    ev, checks = execute_controlled_restore(
        RestoreRequest(
            workload_id="WL001",
            recovery_point_id="RP00001",
            target_id="TGT003",
            requested_by="qa-eng",
            approved_by="qa-approver",
            role=Role.BACKUP_ENGINEER,
            scenario_id="SCN005",
        ),
        workload=bundle.get_workload("WL001"),
        recovery_point=bundle.get_recovery_point("RP00001"),
        target=bundle.get_target("TGT003"),
        scenario=bundle.get_scenario("SCN005"),
    )
    assert ev.status == "COMPLETED"
    assert checks["database_validation"]["foreign_key_violations"] == 0
    assert checks["database_validation"]["passed"] is True
