"""P0 resilience engine: network routing, replication, backup chains, fault domains, dependency
semantics and the event log -- each proven by an observable consequence in a simulation."""
from __future__ import annotations

from datetime import timedelta

import networkx as nx
import pytest
from hypothesis import given, settings, strategies as st

from src.adapters import load_extended_scenarios
from src.engine.chains import ChainConditions, Chains
from src.engine.dataset import load_dataset
from src.engine.environment import fault_graph, propagate
from src.engine.simulate import run_engine
from src.models import BackupChain, BackupChains, ChainMember, Scenario, TrustState, Verdict, WhatIfRequest

DS = load_dataset().with_scenarios(*load_extended_scenarios())
INCIDENT = DS.scenarios["SCN001"].incident_time
WAN = "L-WAN-IN-US"


def run(sid, ds=DS, **kw):
    return run_engine(ds, WhatIfRequest(scenario_id=sid, **kw))


US_ONLY = ["target_down:TGT002", "target_down:TGT004"]  # leave only WL016's US copies as sources


def wan_transfer(*flags, **kw):
    """WL016 restored from its US copy into India (TGT001): a transfer that must cross the WAN."""
    return run("SCN005", workload_ids=["WL016"], target_id="TGT001", condition_flags=US_ONLY + list(flags), **kw).outcomes["WL016"]


def cut_off(o) -> bool:
    """The US copy could not be used: blocked, or an older point already on the destination restored
    instead (more data lost, no network crossed)."""
    base = wan_transfer()
    return o.blocker == "NO_NETWORK_PATH" or (
        o.route.get("kind") != "network" and o.rpo.data_loss_minutes > base.rpo.data_loss_minutes)


def custom(sid, **kw):
    scn = Scenario(scenario_id=sid, scenario_name=sid, description="test", scenario_type=kw.pop("scenario_type", "STORAGE_FAILURE"),
                   incident_time=INCIDENT, **kw)
    return DS.with_scenarios(scn), sid


# ----------------------------------------------------------------------------- network

def test_route_resolves_through_the_topology():
    o = wan_transfer()
    assert o.route["kind"] == "network" and WAN in o.route["links"] and o.route["primary"]
    assert o.scheduled.components.transfer > 0


def test_link_down_fails_over_to_an_alternate_route():
    base, alt = wan_transfer(), wan_transfer(f"link_down:{WAN}")
    assert alt.blocker is None and WAN not in alt.route["links"] and not alt.route["primary"]
    assert alt.route["failover_minutes"] > 0
    assert alt.scheduled.components.retrieve > base.scheduled.components.retrieve  # failover delay is paid


def test_vpn_backup_route_and_routing_failure():
    vpn = wan_transfer(f"link_down:{WAN}", "link_down:L-WAN-US-EU")
    assert "L-VPN-IN-US" in vpn.route["links"]
    assert vpn.scheduled.components.transfer > wan_transfer().scheduled.components.transfer  # 500 Mbps VPN
    for extra in ("vpn_failure:IN-VPN", "routing_misconfig:L-VPN-IN-US"):
        o = wan_transfer(f"link_down:{WAN}", "link_down:L-WAN-US-EU", extra)
        assert cut_off(o), extra
        assert any("RESELECT" in line for line in o.selection.trace) or o.blocker == "NO_NETWORK_PATH"


def test_dns_firewall_and_regional_partition():
    assert cut_off(wan_transfer("dns_outage"))
    assert cut_off(wan_transfer("firewall_deny:IN-MUM-FW"))
    part = wan_transfer("region_partition:India|US")
    assert part.blocker is None and WAN not in part.route["links"] and "L-VPN-IN-US" not in part.route["links"]


def test_degradation_slows_but_never_blocks():
    base = wan_transfer().scheduled.components.transfer
    for flag in (f"bandwidth_reduction:{WAN}=60", f"saturation:{WAN}=70", f"intermittent:{WAN}=0.5"):
        o = wan_transfer(flag)
        assert o.blocker is None and o.scheduled.components.transfer > base, flag
    lossy = wan_transfer(f"packet_loss:{WAN}=1", f"latency_spike:{WAN}=300")
    assert lossy.route["loss_pct"] > 0 and lossy.scheduled.components.transfer > base
    assert any("caps a transfer" in n for n in lossy.route["notes"])


def test_shared_link_bandwidth_is_shared():
    one = run("SCN005", workload_ids=["WL016"], target_id="TGT001").to_result().schedule_stats
    for link in one["peak_bandwidth"]:
        assert link["peak_mbps"] <= link["capacity_mbps"] + 1e-6


def test_timed_link_outage_stalls_then_resumes():
    base = wan_transfer()
    o = wan_transfer(f"link_outage:{WAN}=10-70")
    assert o.blocker is None and o.scheduled.components.transfer > base.scheduled.components.transfer
    kinds = {(e["kind"], e["subject"]) for e in run("SCN005", workload_ids=["WL016"], target_id="TGT001",
                                                      condition_flags=[f"link_outage:{WAN}=10-70"]).events}
    assert ("RESOURCE_RETURNS", WAN) in kinds


def test_mtu_mismatch_and_tls_failure_are_outages():
    assert cut_off(wan_transfer(f"mtu_mismatch:{WAN}", "connection_timeout:L-WAN-US-EU", "link_down:L-VPN-IN-US"))
    tls = wan_transfer("tls_failure:SW-IN-A1")  # the destination's own switch: only a copy already there works
    assert tls.blocker == "NO_NETWORK_PATH" or (tls.choice.source.target_id == "TGT001" and tls.route.get("kind") != "network")


@given(st.sets(st.sampled_from([l.link_id for l in DS.topology.links]), max_size=6))
@settings(max_examples=25, deadline=None)
def test_property_disconnected_route_never_transfers(down):
    o = wan_transfer(*[f"link_down:{l}" for l in sorted(down)])
    g = nx.MultiGraph()
    g.add_nodes_from(DS.topology.nodes)
    g.add_edges_from((l.a, l.b) for l in DS.topology.links if l.link_id not in down)
    att = DS.topology.attachments
    if o.scheduled is None:
        assert o.blocker == "NO_NETWORK_PATH" and not nx.has_path(g, att["TGT003"], att["TGT001"])
    elif o.route["kind"] == "network":  # data moved: over a live, connected path only
        assert not set(o.route["links"]) & down
        assert nx.has_path(g, att[o.choice.source.target_id], att["TGT001"])


@given(st.integers(min_value=0, max_value=80), st.integers(min_value=1, max_value=19))
@settings(max_examples=15, deadline=None)
def test_property_more_link_bandwidth_never_slower(cut, more):
    worse = wan_transfer(f"bandwidth_reduction:{WAN}={min(cut + more, 99)}").scheduled.components.transfer
    better = wan_transfer(f"bandwidth_reduction:{WAN}={cut}").scheduled.components.transfer
    assert better <= worse + 1e-6


# ----------------------------------------------------------------------------- replication

def replica_plans(r):
    return [o for o in r.outcomes.values() if o.choice and o.choice.source and o.choice.source.via == "replica"]


def test_replica_destination_is_explicit_and_completed_before_the_incident():
    r = run("SCN002")
    used = replica_plans(r)
    assert used
    for o in used:
        assert o.replica["destination"] == o.choice.source.target_id
        assert o.replica["completed"] <= r.scenario.incident_time.isoformat()
    assert r.to_result().replication_summary["basis"].startswith("replication map")


def test_replication_lag_failure_and_corruption_remove_replicas():
    wid = replica_plans(run("SCN002"))[0].workload.workload_id
    base = run("SCN002").outcomes[wid]
    lagged = run("SCN002", condition_flags=[f"replication_lag:{wid}=7200"]).outcomes[wid]  # 5 days: longer than the point is old
    assert lagged.verdict == Verdict.BLOCKED or lagged.rpo.data_loss_minutes >= base.rpo.data_loss_minutes
    assert any("after the incident" in i for d in lagged.selection.decisions for i in d.copy_issues)
    for flag in (f"replication_failed:{wid}", "replica_corrupt:TGT003", "replication_credentials_unavailable"):
        o = run("SCN002", condition_flags=[flag]).outcomes[wid]
        assert o.verdict == Verdict.BLOCKED or o.choice.source.via != "replica", flag  # only a direct copy can serve


def test_remote_region_unavailable_and_independent_replicas_survive():
    wid = replica_plans(run("SCN002"))[0].workload.workload_id
    assert run("SCN002", condition_flags=["region_down:US"]).outcomes[wid].verdict == Verdict.BLOCKED
    same = run("SCN002", condition_flags=["target_down:TGT002"]).outcomes[wid]  # another repository fails
    assert same.verdict == run("SCN002").outcomes[wid].verdict and same.choice.source.via == "replica"


def test_replicated_flag_alone_is_not_a_remote_copy():
    empty = DS.replication.model_copy(update={"replicas": []})
    from dataclasses import replace
    ds = replace(DS, replication=empty)
    o = run("SCN002", ds).outcomes
    assert all(not (x.choice and x.choice.source and x.choice.source.via.startswith("replica")) for x in o.values())
    assert any("no replica" in i for x in o.values() for d in x.selection.decisions[:1] for i in d.copy_issues)
    bare = replace(DS, replication=None)
    assert run("SCN002", bare).to_result().replication_summary["basis"].startswith("assumed (A10)")


# ----------------------------------------------------------------------------- backup chains

def chain_run(*flags):
    ds, sid = custom("T-CHAIN", affected_workloads=["WL013"])
    return run(sid, ds, condition_flags=list(flags)).outcomes["WL013"]


def test_complete_chain_and_unknown_chain_stay_separate_from_point_integrity():
    o = chain_run()
    assert o.integrity_dimensions["chain_integrity"] == "COMPLETE"
    other = run("SCN001").outcomes["WL001"]
    assert other.integrity_dimensions["chain_integrity"] == "UNKNOWN"
    assert other.integrity_dimensions["point_integrity"] in ("VERIFIED", "no usable point")
    assert set(other.integrity_dimensions) == {"point_integrity", "chain_integrity", "repository_access", "restore_validation"}


def test_missing_or_corrupt_parent_breaks_the_chain():
    base = chain_run()
    chosen = base.selection.selected.point_id
    chain, member = Chains(DS.chains).member[chosen]
    for flag in (f"chain_member_missing:{member.parent}", f"chain_member_corrupt:{member.parent}"):
        o = chain_run(flag)
        assert o.selection.selected is None or o.selection.selected.point_id != chosen, flag
        broken = next(d for d in o.selection.decisions if d.point_id == chosen)
        assert broken.chain_status == "BROKEN" and broken.state == TrustState.FAILED
        assert any(r.startswith("T13") for r in broken.reasons)


def test_missing_transaction_log_blocks_point_in_time_recovery():
    o = chain_run("log_gap:WL013")
    assert o.verdict == Verdict.BLOCKED


def test_expired_member_and_unknown_completeness_unit():
    full = ChainMember(recovery_point_id="F1", role="FULL", checkpoint_time=INCIDENT - timedelta(days=60))
    inc = ChainMember(recovery_point_id="I1", role="INCREMENTAL", parent="F1", checkpoint_time=INCIDENT - timedelta(days=1))
    chains = Chains(BackupChains(chains=[BackupChain(chain_id="C", workload_id="W", members=[full, inc])]))
    point = DS.recovery_points[0].model_copy(update={"recovery_point_id": "I1"})
    status, why = chains.status(point, {}, set(), INCIDENT - timedelta(days=30))
    assert status == "BROKEN" and "past retention" in why[0]
    assert chains.status(DS.recovery_points[1], {}, set(), None)[0] == "UNKNOWN"


@given(st.sets(st.sampled_from([m.recovery_point_id for ch in DS.chains.chains for m in ch.members]), max_size=5))
@settings(max_examples=20, deadline=None)
def test_property_broken_chain_is_never_selected(missing):
    o = chain_run(*[f"chain_member_missing:{m}" for m in sorted(missing)])
    if o.selection.selected is not None:
        assert o.selection.selected.chain_status == "COMPLETE"


# ----------------------------------------------------------------------------- fault domains

def test_host_rack_cluster_storage_failures_propagate_only_to_what_they_contain():
    ov = DS.overlay
    on_host = {w for w, x in ov.workloads.items() if x.host == "HV-IN-03"}
    ds, sid = custom("T-HOST", failed_components=["HV-IN-03"])
    assert set(run(sid, ds).outcomes) == on_host
    ds, sid = custom("T-CLUSTER", failed_components=["OCP-IN"])
    assert set(run(sid, ds).outcomes) == {w for w, x in ov.workloads.items() if ov.hosts.get(x.host) == "OCP-IN"}
    ds, sid = custom("T-SAN", failed_components=["SAN-IN-02"])
    assert set(run(sid, ds).outcomes) == {w for w, x in ov.workloads.items() if "SAN-IN-02" in x.shared_storage}
    ds, sid = custom("T-RACK", failed_components=["RACK-IN-A1"])
    r = run(sid, ds)
    assert "WL008" not in r.outcomes  # same region, different rack: unaffected
    assert "TGT001" in r.to_result().infrastructure_assessment["co_located_repositories_unavailable"]


def test_data_centre_failure_cascades_to_network_and_repositories_but_not_other_sites():
    ds, sid = custom("T-DC", failed_components=["DC-IN-MUM"])
    res = run(sid, ds).to_result()
    down = set(res.network_assessment["devices_down_with_their_domain"])
    assert {"IN-MUM-CORE", "IN-MUM-GW", "SW-IN-A1"} <= down and "IN-PUN-CORE" not in down
    assert {"TGT001", "TGT002"} <= set(res.infrastructure_assessment["co_located_repositories_unavailable"])
    assert "TGT004" not in res.infrastructure_assessment["co_located_repositories_unavailable"]
    propagated = {e["subject"] for e in res.events if e["kind"] == "FAILURE_PROPAGATES"}
    assert {"RACK-IN-A1", "HV-IN-01", "IN-MUM-GW"} <= propagated


def test_common_mode_risks_name_a_real_shared_domain():
    g = fault_graph(DS.overlay, DS.topology, DS.workloads, DS.targets)
    risks = run("SCN013").to_result().fault_domains["common_mode_risks"]
    assert risks
    for r in risks:
        assert r["shared_domain"] in nx.ancestors(g, r["workload_id"]) & nx.ancestors(g, r["repository"])


@given(st.sampled_from(sorted({p for p in fault_graph(DS.overlay, DS.topology, DS.workloads, DS.targets).nodes
                               if p.startswith(("RACK", "HV", "SAN", "DC", "K8S", "OCP"))})))
@settings(max_examples=15, deadline=None)
def test_property_shared_fault_domain_failure_reaches_every_dependent(domain):
    g = fault_graph(DS.overlay, DS.topology, DS.workloads, DS.targets)
    inside = {w for w in nx.descendants(g, domain) if w in DS.workloads}
    if not inside:
        return
    ds, sid = custom("T-FD", failed_components=[domain])
    assert set(run(sid, ds).outcomes) == inside
    assert set(propagate(g, [domain])) == nx.descendants(g, domain) | {domain}


# ----------------------------------------------------------------------------- dependency semantics

def test_default_policy_keeps_organiser_dependencies_blocking():
    r = run("SCN002")
    assert all(d["blocking"] for _u, _v, d in r.graph.edges(data=True))


def test_soft_dependency_degrades_instead_of_waiting():
    hard = run("SCN002").outcomes["WL001"]
    soft = run("SCN002", condition_flags=["dependency_class:DEP002=SOFT"]).outcomes["WL001"]  # WL001 -> WL003 (Application)
    assert soft.scheduled.online <= hard.scheduled.online + 1e-6
    wl003 = run("SCN002", condition_flags=["dependency_class:DEP002=SOFT"]).outcomes["WL003"].scheduled.online
    if wl003 > soft.scheduled.online:
        assert soft.readiness_state == "DEGRADED" and soft.readiness["business_functionality"] >= wl003
    r = soft.readiness
    assert r["data_restored"] <= r["service_started"] <= r["application_operational"]


def test_identity_prerequisite_cannot_be_downgraded():
    for cls in ("SOFT", "OPTIONAL"):
        r = run("SCN002", condition_flags=[f"dependency_class:DEP001={cls}"])  # WL001 -> WL009 (Identity)
        assert r.graph["WL009"]["WL001"]["dependency_class"] == "IDENTITY"
        assert r.outcomes["WL001"].scheduled.online >= r.outcomes["WL009"].scheduled.online


def test_blocked_soft_prerequisite_leaves_dependent_degraded_not_blocked():
    r = run("SCN002", condition_flags=["dependency_class:DEP002=SOFT"]
            + [f"corrupt_point:{p.recovery_point_id}" for p in DS.points_for("WL003")])
    assert r.outcomes["WL003"].verdict == Verdict.BLOCKED
    o = r.outcomes["WL001"]
    assert o.blocker is None and o.readiness_state == "DEGRADED" and o.readiness["business_functionality"] is None


# ----------------------------------------------------------------------------- events

def test_event_log_is_ordered_complete_and_deterministic():
    a = run("SCN009").to_result().events
    assert a == run("SCN009").to_result().events
    assert [e["t_minutes"] for e in a] == sorted(e["t_minutes"] for e in a)
    kinds = {e["kind"] for e in a}
    assert {"FAILURE_BEGINS", "FAILURE_PROPAGATES", "RESOURCE_OCCUPIED", "RESOURCE_RELEASED"} <= kinds
    for e in a:
        if e["kind"] == "RESOURCE_RELEASED":
            occupied = next(x for x in a if x["kind"] == "RESOURCE_OCCUPIED" and x["subject"] == e["subject"])
            assert occupied["t_minutes"] <= e["t_minutes"]


def test_scenarios_can_be_built_from_reusable_injectors():
    ds, sid = custom("T-COMBO", affected_workloads=["WL016"],
                     failure_injections=[f"link_down:{WAN}", "link_down:L-WAN-US-EU", "vpn_failure:IN-VPN"])
    o = run(sid, ds, target_id="TGT001", condition_flags=US_ONLY).outcomes["WL016"]
    assert cut_off(o)
