from datetime import timedelta

import networkx as nx
import pytest
from engine_factories import INCIDENT

from src.engine.assumptions import Assumptions
from src.engine.rto_rpo import (
    RecoveryJob,
    RtoComponents,
    _simulate,
    estimate_rpo,
    max_min_rates,
    monte_carlo,
    schedule,
    transfer_minutes,
    verdict_for,
    worst,
)
from src.models import Verdict


@pytest.mark.parametrize("mbps, transfer, total", [(100, 20.0, 28.0), (200, 10.0, 18.0)])
def test_fixture_example_reproduces_exactly(mbps, transfer, total):
    # 12 GB over the link at 80% efficiency, one free slot, no dependencies
    t = transfer_minutes(12, mbps, 0.8)
    assert t == pytest.approx(transfer)
    c = RtoComponents(queue=2, retrieve=1, transfer=t, restore=3, dep_wait=0, validate=2)
    assert c.total == pytest.approx(total)


@pytest.mark.parametrize(
    "value, expected",
    [(80.0, Verdict.MET), (80.01, Verdict.AT_RISK), (100.0, Verdict.AT_RISK), (100.01, Verdict.FAILED), (None, Verdict.BLOCKED)],
)
def test_verdict_boundaries(value, expected):
    assert verdict_for(value, 100.0) == expected


def test_p90_over_target_makes_it_at_risk():
    assert verdict_for(50.0, 100.0, p90=99.0) == Verdict.MET
    assert verdict_for(50.0, 100.0, p90=101.0) == Verdict.AT_RISK


def test_margin_is_an_assumption():
    assert verdict_for(85.0, 100.0, Assumptions(met_threshold=0.9)) == Verdict.MET


def test_worst_orders_blocked_above_failed():
    assert worst([Verdict.MET, Verdict.FAILED, Verdict.AT_RISK]) == Verdict.FAILED
    assert worst([Verdict.FAILED, Verdict.BLOCKED]) == Verdict.BLOCKED


def test_rpo_counts_from_job_start_by_default():
    start = INCIDENT - timedelta(minutes=30)
    rpo = estimate_rpo(start, INCIDENT, 120)
    assert rpo.data_loss_minutes == pytest.approx(30)
    assert rpo.verdict == Verdict.MET
    assert estimate_rpo(None, INCIDENT, 120).verdict == Verdict.BLOCKED


def test_monte_carlo_is_seeded_and_bounded():
    c = RtoComponents(retrieve=10, transfer=100, restore=20, validate=10)
    p50, p90 = monte_carlo(c, 1000, 0.2, seed=42, key="W")
    assert (p50, p90) == monte_carlo(c, 1000, 0.2, seed=42, key="W")
    assert monte_carlo(c, 1000, 0.2, seed=7, key="W") != (p50, p90)
    assert c.total * 0.8 <= p50 <= p90 <= c.total * 1.2


def _job(wid, volume, prio, slots=1, bw=800.0):
    return RecoveryJob(wid, "T", bw, slots, bw, "Disk", "Linux", volume, prio)


def test_second_job_queues_behind_the_first_on_one_slot():
    g = nx.DiGraph()
    g.add_nodes_from(["A", "B"])
    out, blocked = schedule([_job("A", 100, (1,)), _job("B", 100, (2,))], g)
    assert not blocked
    assert out["A"].components.queue == 0
    assert out["B"].components.queue == pytest.approx(out["A"].restore_finish)


def _tx(placed, i):
    return placed[i][3] - placed[i][2]


def test_bandwidth_is_shared_across_parallel_streams():
    jobs = [_job("A", 100, (1,), slots=2), _job("B", 100, (2,), slots=2)]
    one, _ = _simulate(jobs, {"T": 1}, Assumptions(), None, "tier_weighted")
    two, _ = _simulate(jobs, {"T": 2}, Assumptions(), None, "tier_weighted")
    assert _tx(two, 0) == pytest.approx(2 * _tx(one, 0))
    assert two[1][1] == 0 and one[1][1] == pytest.approx(one[0][4])


def test_freed_bandwidth_goes_to_the_jobs_still_transferring():
    """Small job finishes first; the big one then gets the whole link (processor sharing)."""
    a = Assumptions()
    jobs = [_job("A", 10, (1,), slots=2), _job("B", 100, (2,), slots=2)]
    placed, _ = _simulate(jobs, {"T": 2}, a, None, "tier_weighted")
    half_link = 100 * 8000 / (400 * a.network_efficiency * 60)
    full_link = 100 * 8000 / (800 * a.network_efficiency * 60)
    assert full_link < _tx(placed, 1) < half_link


def test_shared_links_and_slots_never_exceed_their_limits():
    a = Assumptions()
    jobs = [RecoveryJob(f"W{i}", f"T{i % 2}", 1000.0, 3, 600.0, "Disk", "Linux", 50.0 + 30 * i, (i,),
                        source_target_id="REPO", cross_region=i % 3 == 0) for i in range(12)]
    placed, stats = _simulate(jobs, {"T0": 3, "T1": 3}, a, 700.0, "tier_weighted")
    assert all(p[4] < float("inf") for p in placed)
    for link, peak in stats.link_peak_mbps.items():
        assert peak <= stats.link_capacity_mbps[link] + 1e-6, link
    assert all(stats.peak_concurrent[t] <= 3 for t in ("T0", "T1"))
    assert stats.link_peak_mbps["REPO"] == pytest.approx(600.0)  # the shared repository is the bottleneck


def test_max_min_rates_fill_the_tightest_link_first():
    rates = max_min_rates({1: ["A"], 2: ["A", "B"], 3: ["B"]}, {"A": 100.0, "B": 30.0})
    assert rates[2] == pytest.approx(15.0) and rates[3] == pytest.approx(15.0) and rates[1] == pytest.approx(85.0)


def test_extra_slots_never_worsen_the_weighted_finish():
    a = Assumptions()
    jobs = [_job(w, v, (i,), slots=1) for i, (w, v) in enumerate([("A", 300), ("B", 50), ("C", 200), ("D", 20)])]
    best = []
    for slots in range(1, 6):
        for j in jobs:
            j.target_slots = slots
        out, _ = schedule(jobs, nx.DiGraph())
        best.append(sum(o.restore_finish + o.components.validate for o in out.values()))
    assert all(later <= earlier + 1e-9 for earlier, later in zip(best, best[1:]))


def test_dependency_wait_and_blocked_prerequisite():
    g = nx.DiGraph([("A", "B")])  # B needs A
    jobs = [_job("A", 500, (1,), slots=2), _job("B", 10, (2,), slots=2)]
    out, _ = schedule(jobs, g)
    assert out["B"].components.dep_wait == pytest.approx(out["A"].online - out["B"].restore_finish)
    assert out["B"].online == pytest.approx(out["A"].online + out["B"].components.validate)
    out2, blocked = schedule([_job("B", 10, (2,))], g, blocked={"A"})
    assert "B" in blocked and "B" not in out2
