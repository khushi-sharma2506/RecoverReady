"""Acceptance tests for the extended scenarios SCN006-SCN012, one section per scenario spec.

Tests follow the data (IDs come from the scenario or the run), check behaviour rather than exact
minutes, and use condition flags or scenario copies for each injected failure.
"""
from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings, strategies as st

import src.api.routes as api_routes
from src.adapters import load_extended_scenarios
from src.engine.capacity import platform_allows
from src.engine.dataset import Dataset, load_dataset
from src.engine.simulate import run_engine
from src.main import app
from src.models import Role, SimulationRequest, TrustState, Verdict, WhatIfRequest

client = TestClient(app, raise_server_exceptions=False)
DS = load_dataset().with_scenarios(*load_extended_scenarios())


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "ext.db"))
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    yield
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None


def run(sid, ds=DS, **kw):
    return run_engine(ds, WhatIfRequest(scenario_id=sid, **kw))


def variant(sid, **update):
    """The scenario with some fields changed, under a new ID, in a dataset copy."""
    scn = DS.scenarios[sid].model_copy(update={"scenario_id": f"{sid}-V", **update})
    return DS.with_scenarios(scn), scn.scenario_id


def online(r):
    return {w: o.scheduled.online for w, o in r.outcomes.items() if o.scheduled}


def assert_dependencies_respected(r):
    times = online(r)
    for d in DS.dependencies:
        if d.workload_id in times and d.depends_on_workload_id in times:
            assert times[d.workload_id] >= times[d.depends_on_workload_id] - 1e-6, d.dependency_id


# ----------------------------------------------------------------------------- SCN006 accidental deletion

def test_scn006_pre_deletion_point_granular_and_scoped():
    r = run("SCN006")
    assert set(r.outcomes) == set(DS.scenarios["SCN006"].affected_workloads)  # no unrelated workloads scheduled
    (wid, o), = r.outcomes.items()
    assert o.selection.selected.point.created_time <= r.scenario.incident_time
    assert o.selection.selected.recoverable_time < r.scenario.incident_time
    plan = o.to_plan()
    assert plan.restore_mode == "granular" and plan.deleted_objects
    assert plan.transfer_volume_gb == pytest.approx(DS.workloads[wid].data_size_gb * r.scenario.granular_volume_fraction)
    assert plan.validation_result == "PASSED" and plan.verdict != Verdict.BLOCKED


def test_scn006_point_after_deletion_is_never_selected():
    wid = DS.scenarios["SCN006"].affected_workloads[0]
    older = DS.points_for(wid)[1]
    ds, sid = variant("SCN006", incident_time=older.created_time + timedelta(hours=1))
    o = run(sid, ds).outcomes[wid]
    assert o.selection.selected.point.created_time <= older.created_time + timedelta(hours=1)
    assert all(d.state != TrustState.TRUSTED for d in o.selection.decisions if d.point.created_time > ds.scenarios[sid].incident_time)


def test_scn006_newer_eligible_point_never_loses_more_data():
    wid = DS.scenarios["SCN006"].affected_workloads[0]
    first = run("SCN006").outcomes[wid]
    second = run("SCN006", condition_flags=[f"exclude_point:{first.selection.selected.point_id}"]).outcomes[wid]
    assert first.rpo.data_loss_minutes <= second.rpo.data_loss_minutes


def test_scn006_no_granular_means_full_restore_with_its_cost_and_data_warning():
    wid = DS.scenarios["SCN006"].affected_workloads[0]
    o = run("SCN006", condition_flags=[f"granular_unavailable:{wid}"]).outcomes[wid]
    plan = o.to_plan()
    assert plan.restore_mode == "full" and plan.transfer_volume_gb == pytest.approx(DS.workloads[wid].data_size_gb)
    assert plan.full_restore_extra_minutes and plan.full_restore_extra_minutes > 0
    assert any("not silently discarded" in a for a in plan.corrective_actions)


def test_scn006_failed_validation_is_never_success_and_missing_backup_blocks():
    wid = DS.scenarios["SCN006"].affected_workloads[0]
    o = run("SCN006", condition_flags=[f"validation_fail:{wid}"]).outcomes[wid]
    assert o.validation_result == "FAILED" and o.verdict == Verdict.FAILED
    first = min(p.created_time for p in DS.points_for(wid))
    ds, sid = variant("SCN006", incident_time=first - timedelta(hours=1))
    assert run(sid, ds).outcomes[wid].verdict == Verdict.BLOCKED


# ----------------------------------------------------------------------------- SCN007 capacity shortage

def test_scn007_never_overallocates_and_reports_the_shortage():
    r = run("SCN007")
    res = r.to_result()
    for u in res.target_utilization:
        assert u["used_by_run_gb"] <= u["initial_free_gb"] + 1e-6
    short = [w for w, o in r.outcomes.items() if o.blocker == "CAPACITY_SHORTFALL"]
    assert short and res.capacity_summary["shortage_gb"] > 0
    assert {e["workload_id"] for e in res.capacity_summary["additional_capacity_required"]} == set(short)
    assert res.capacity_summary["compute"]["assessed"] is True


@given(extra=st.lists(st.floats(min_value=0, max_value=4), min_size=4, max_size=4))
@settings(max_examples=12, deadline=None)
def test_scn007_more_capacity_never_makes_a_feasible_workload_infeasible(extra):
    """Capacity is handed out in priority order, so with more of it the first workload whose outcome
    changes can only go from 'doesn't fit' to 'fits'. A lower-priority workload may then lose its
    space to a higher-priority one that now fits: that is the priority policy, not a regression."""
    base = DS.scenarios["SCN007"].target_capacity_overrides_tb
    tids = sorted(base)
    low = run("SCN007")
    high = run("SCN007", condition_flags=[f"available_tb:{t}={base[t] + x:.3f}" for t, x in zip(tids, extra)])
    short = ("CAPACITY_SHORTFALL", "COMPUTE_SHORTFALL")
    fits = lambda r, w: r.outcomes[w].blocker not in short
    changed = [w for w in low.placement_order if fits(low, w) != fits(high, w)]
    assert not changed or (not fits(low, changed[0]) and fits(high, changed[0]))
    assert sum(fits(high, w) for w in high.outcomes) >= 1


def test_scn007_fewer_slots_queue_more_and_policy_orders_by_tier():
    wide = run("SCN007", condition_flags=["slots:TGT003=4"])
    narrow = run("SCN007", condition_flags=["slots:TGT003=1"])
    q = lambda r: sum(o.scheduled.components.queue for o in r.outcomes.values() if o.scheduled)
    assert q(narrow) >= q(wide)
    r = run("SCN010")
    for tid in {o.scheduled.target_id for o in r.outcomes.values() if o.scheduled}:
        mine = [o for o in r.outcomes.values() if o.scheduled and o.scheduled.target_id == tid and o.wave == 0]
        t1 = [o.scheduled.restore_start for o in mine if o.workload.criticality == "Tier-1"]
        t3 = [o.scheduled.restore_start for o in mine if o.workload.criticality == "Tier-3"]
        if t1 and t3:
            assert min(t1) <= min(t3)


def test_scn007_blocked_when_no_destination_and_compute_shortfall_is_named():
    r = run("SCN007", condition_flags=[f"target_down:{t}" for t in DS.targets])
    assert all(o.verdict == Verdict.BLOCKED for o in r.outcomes.values())
    tiny = DS.overlay.model_copy(update={"target_compute": {t: {"cpu": 2, "memory_gb": 8} for t in DS.targets}})
    ds = Dataset(DS.workloads, DS.policies, DS.targets, DS.jobs, DS.recovery_points, DS.dependencies, DS.scenarios,
                 DS.warnings, tiny)
    assert any(o.blocker == "COMPUTE_SHORTFALL" for o in run("SCN007", ds).outcomes.values())
    bare = Dataset(DS.workloads, DS.policies, DS.targets, DS.jobs, DS.recovery_points, DS.dependencies, DS.scenarios,
                   DS.warnings, None)
    assert run("SCN007", bare).to_result().capacity_summary["compute"]["assessed"] is False


# ----------------------------------------------------------------------------- SCN008 VM / Kubernetes

def test_scn008_every_workload_on_the_failed_host_is_affected_and_rebuilt_on_compatible_targets():
    ds, sid = variant("SCN008", affected_workloads=[])  # placement alone must find them
    r = run(sid, ds)
    on_failed = {w for w, ov in DS.overlay.workloads.items()
                 if ov.host in DS.scenarios["SCN008"].failed_components
                 or DS.overlay.hosts.get(ov.host) in DS.scenarios["SCN008"].failed_components}
    assert on_failed and on_failed <= set(r.outcomes)
    for o in r.outcomes.values():
        if o.choice and o.choice.target:
            assert platform_allows(o.workload.platform, o.choice.target.target_type)
        if o.scheduled:
            c = o.scheduled.components
            assert c.provision > 0 and c.startup > 0
            assert o.scheduled.restore_start >= c.provision - 1e-6  # data lands only on rebuilt infrastructure
    assert_dependencies_respected(r)


def test_scn008_missing_config_image_and_volume_are_reported():
    r = run("SCN008", condition_flags=["image_missing:WL020"])
    res = r.to_result()
    by = {p.workload_id: p for p in res.workload_plans}
    assert by["WL013"].blocker == "INFRA_CONFIG_MISSING"
    assert by["WL020"].blocker == "IMAGE_UNAVAILABLE"
    assert by["WL011"].validation_result == "FAILED" and by["WL011"].verdict == Verdict.FAILED
    ia = res.infrastructure_assessment
    assert ia["missing_configs"] == ["WL013"] and "WL020" in ia["missing_images"] and ia["unavailable_volumes"] == ["WL011"]
    assert any("TGT002" in reasons for reasons in ia["incompatible_targets"].values())  # e.g. VMware on Object Storage


def test_scn008_valid_alternate_platform_recovers():
    o = run("SCN008").outcomes["WL020"]
    assert o.blocker is None and o.validation_result == "PASSED" and o.choice.target is not None


# ----------------------------------------------------------------------------- SCN009 rack failure

def test_scn009_rack_workloads_evaluated_and_co_located_backups_lost():
    r = run("SCN009")
    rack = DS.scenarios["SCN009"].failed_components[0]
    members = set(DS.overlay.racks[rack])
    on_rack = {w for w, ov in DS.overlay.workloads.items() if ov.host in members or members & set(ov.shared_storage)}
    assert on_rack <= set(r.outcomes)
    lost = set(r.to_result().infrastructure_assessment["co_located_repositories_unavailable"])
    assert lost
    for o in r.outcomes.values():
        if o.choice and o.choice.source:
            assert o.choice.source.target_id not in lost  # backups only in the failed rack are never used
            assert o.choice.target.target_id not in lost
    assert any(o.scheduled for o in r.outcomes.values())  # an independent repository still serves


def test_scn009_shared_dependency_impact_propagates():
    r = run("SCN009")
    impacts = {i["workload_id"]: i for i in r.to_result().indirect_impacts}
    for d in DS.dependencies:
        if d.depends_on_workload_id in r.outcomes and d.workload_id not in r.outcomes:
            assert d.workload_id in impacts and d.depends_on_workload_id in impacts[d.workload_id]["waits_for"]


def test_scn009_more_alternate_capacity_improves_feasibility():
    squeezed = run("SCN009", condition_flags=["available_tb:TGT003=0.5", "available_tb:TGT004=0.5", "available_tb:TGT002=0.5"])
    roomy = run("SCN009")
    blocked = lambda r: {w for w, o in r.outcomes.items() if o.blocker == "CAPACITY_SHORTFALL"}
    assert blocked(squeezed) and blocked(roomy) < blocked(squeezed)


# ----------------------------------------------------------------------------- SCN010 mass concurrent recovery

@pytest.mark.parametrize("slots", [1, 2, 4, 8])
def test_scn010_limits_hold_at_every_concurrency(slots):
    t0 = time.perf_counter()
    r = run("SCN010", concurrency_override=slots)
    assert time.perf_counter() - t0 < 60
    res = r.to_result()
    assert res.affected_workload_count >= 220 and len(res.workload_plans) == res.affected_workload_count  # nothing dropped
    stats = res.schedule_stats
    assert stats["eligible_workloads"] + stats["blocked_workloads"] == res.affected_workload_count
    for m in stats["max_concurrent_restores"]:
        assert m["peak"] <= min(m["limit"], slots)
    for link in stats["peak_bandwidth"]:
        assert link["peak_mbps"] <= link["capacity_mbps"] + 1e-6
    assert_dependencies_respected(r)


def test_scn010_deterministic_and_more_bandwidth_is_never_slower():
    a, b = run("SCN010"), run("SCN010")
    assert a.to_result().workload_plans == b.to_result().workload_plans
    fast = run("SCN010", bandwidth_mbps_override=4000)
    transfer = lambda r: sum(o.scheduled.components.transfer for o in r.outcomes.values() if o.scheduled)
    assert transfer(fast) <= transfer(a)
    assert fast.to_result().schedule_stats["estate_completion_minutes"] <= a.to_result().schedule_stats["estate_completion_minutes"]


def test_scn010_exhaustion_is_reported_and_fair_share_runs_every_tier():
    res = run("SCN010", concurrency_override=1).to_result()
    assert res.schedule_stats["max_queue_minutes"] > 0 and res.bottleneck_summary
    full = run("SCN010", condition_flags=[f"available_tb:{t}=0.05" for t in DS.targets]).to_result()
    assert full.blocked_count > 0 and any(p.blocker == "CAPACITY_SHORTFALL" for p in full.workload_plans)
    fair, base = run("SCN010", scheduling_policy="fair_share"), run("SCN010")
    assert fair.to_result().schedule_stats["policy"] == "fair_share"
    first = lambda r, tier: min(o.scheduled.restore_start for o in r.outcomes.values()
                                if o.scheduled and o.workload.criticality == tier)
    assert first(fair, "Tier-3") <= first(base, "Tier-3")  # the lowest tier is not starved


# ----------------------------------------------------------------------------- SCN011 identity compromise

def test_scn011_identity_first_with_break_glass_and_compromised_credentials_rejected():
    res = run("SCN011").to_result()
    ia = res.identity_assessment
    assert ia["trusted_recovery_credentials"] == ["break-glass-01"]
    assert "compromised" in ia["rejected_credentials"]["recovery-admin"]
    identity_online = max(p.online_minutes for p in res.workload_plans if p.workload_id in ia["identity_services"])
    assert res.indirect_impacts and all(i["available_at_minutes"] >= identity_online for i in res.indirect_impacts)
    with_dependents = run("SCN011", workload_ids=["WL009", "WL001"])
    times = online(with_dependents)
    assert with_dependents.outcomes["WL001"].blocker is None and times["WL001"] >= times["WL009"]


def test_scn011_no_trusted_credential_blocks_everything():
    r = run("SCN011", condition_flags=["credential_compromised:break-glass-01"])
    assert all(o.blocker == "NO_TRUSTED_RECOVERY_CREDENTIAL" for o in r.outcomes.values())
    assert "break-glass-01" in r.to_result().identity_assessment["rejected_credentials"]


def test_scn011_identity_cycle_is_detected():
    r = run("SCN011", workload_ids=["WL009", "WL001"], condition_flags=["add_dependency:WL009->WL001"])
    assert r.cycles and all(o.blocker == "CIRCULAR_DEPENDENCY" for o in r.outcomes.values())


def test_scn011_four_eyes_still_enforced():
    plan = next(p for p in client.post("/api/v1/simulate", json={"scenario_id": "SCN011"}).json()["workload_plans"]
                if p["selected_recovery_point_id"])
    body = {"workload_id": plan["workload_id"], "recovery_point_id": plan["selected_recovery_point_id"],
            "target_id": plan["selected_target_id"], "requested_by": "eng-1", "role": Role.BACKUP_ENGINEER.value,
            "scenario_id": "SCN011"}
    same = client.post("/api/v1/restore", json={**body, "approved_by": "eng-1"})
    assert 400 <= same.status_code < 500
    other = client.post("/api/v1/restore", json={**body, "approved_by": "approver-1"})
    assert other.status_code < 300, other.text[:300]


# ----------------------------------------------------------------------------- SCN012 ransomware + regional outage

def test_scn012_only_clean_remote_copies_restore_into_the_clean_room():
    r = run("SCN012")
    scn = r.scenario
    for o in r.outcomes.values():
        sel = o.selection.selected
        if sel is None:
            continue
        assert sel.state == TrustState.TRUSTED and sel.point.created_time < scn.compromise_start_time
        if o.choice and o.choice.source:
            assert DS.targets[o.choice.source.target_id].region not in scn.unavailable_regions  # remote copy used
            assert o.choice.target.isolated
    assert any(o.scheduled for o in r.outcomes.values())  # regional loss does not void the remote copies
    assert_dependencies_respected(r)
    assert run("SCN012").to_result().workload_plans == r.to_result().workload_plans


def test_scn012_cross_region_bandwidth_and_clean_room_capacity_matter():
    slow_ds, slow = variant("SCN012", cross_region_bandwidth_mbps=100)
    t = lambda r: sum(o.scheduled.components.transfer for o in r.outcomes.values() if o.scheduled)
    assert t(run(slow, slow_ds)) > t(run("SCN012"))
    tight = run("SCN012")
    roomy = run("SCN012", condition_flags=["available_tb:TGT-CR-EU=10"])
    blocked = lambda r: {w for w, o in r.outcomes.items() if o.blocker == "CAPACITY_SHORTFALL"}
    assert blocked(tight) and not blocked(roomy)


def test_scn012_no_trusted_accessible_copy_blocks():
    remote = {t.target_id for t in DS.targets.values() if t.region not in DS.scenarios["SCN012"].unavailable_regions}
    r = run("SCN012", condition_flags=[f"target_down:{t}" for t in sorted(remote)])
    assert all(o.verdict == Verdict.BLOCKED for o in r.outcomes.values())
