import pytest
from engine_factories import make_scenario, make_target

from src.engine.assumptions import Assumptions
from src.engine.capacity import CapacityLedger, check_target, needs_clean_room, platform_allows
from src.engine.simulate import run_engine
from src.models import SimulationRequest, Workload


def workload(platform="Linux", size=500.0):
    return Workload(workload_id="WLX", workload_name="X", application="X", environment="Production",
                    platform=platform, criticality="Tier-1", data_size_gb=size, rpo_minutes=60, rto_minutes=120,
                    business_owner="Owner", region="R1")


def test_capacity_check_names_the_shortfall():
    t = make_target(available_tb=1.5)
    check = check_target(workload("SAP HANA", 2000), t, make_scenario(), 2000, CapacityLedger({t.target_id: t}))
    assert not check.eligible and check.codes == ["CAPACITY"]
    assert check.shortfall_gb == pytest.approx(700)


def test_ledger_shares_space_across_the_run():
    t = make_target(available_tb=1.0)
    ledger = CapacityLedger({t.target_id: t})
    ledger.reserve(t.target_id, 600)
    assert not check_target(workload(size=500), t, make_scenario(), 500, ledger).eligible


def test_clean_room_and_compatibility_rules():
    ransomware = make_scenario(scenario_type="RANSOMWARE")
    assert needs_clean_room(ransomware) and not needs_clean_room(make_scenario())
    t = make_target(isolated=False)
    check = check_target(workload(), t, ransomware, 10, CapacityLedger({t.target_id: t}))
    assert "NOT_CLEAN_ROOM" in check.codes
    assert not platform_allows("SAP HANA", "Object Storage")
    assert platform_allows("Linux", "Object Storage")
    assert platform_allows("SAP HANA", "Object Storage", Assumptions(compatibility={}))


def _capacity_run(dataset, *flags):
    scenario = make_scenario(scenario_id="T-CAP", affected_workloads=["WL004"], scenario_type="CAPACITY_SHORTAGE")
    return run_engine(dataset.with_scenarios(scenario), SimulationRequest(scenario_id="T-CAP", condition_flags=list(flags)))


def test_capacity_shortage_reroutes_then_blocks(dataset):
    # WL004 (SAP HANA, 2,000 GB) needs 2,200 GB with headroom; the DR site gets only 1.5 TB free
    rerouted = _capacity_run(dataset, "available_tb:TGT003=1.5")
    o = rerouted.outcomes["WL004"]
    assert o.choice.target.target_id == "TGT001"
    dr = next(c for c in o.choice.checks if c.target_id == "TGT003")
    assert dr.shortfall_gb == pytest.approx(700)

    blocked = _capacity_run(dataset, "available_tb:TGT003=1.5", "target_down:TGT001", "target_down:TGT004")
    o = blocked.outcomes["WL004"]
    assert o.blocker == "CAPACITY_SHORTFALL" and "700 GB" in o.blocker_detail
    assert o.scheduled is None
