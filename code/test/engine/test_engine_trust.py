from datetime import timedelta

from engine_factories import INCIDENT, make_job, make_point, make_policy, make_scenario, make_target

from src.engine.assumptions import Assumptions
from src.engine.simulate import classify_points_for_workload, run_engine
from src.engine.trust import classify_point, classify_workload_points, select_recovery_point
from src.models import SimulationRequest, TrustState


def _state(point, job=None, policy=None, scenario=None, a=None):
    state, reasons = classify_point(point, job or make_job(), policy or make_policy(), scenario or make_scenario(),
                                    a or Assumptions())
    return state, reasons


def test_clean_verified_point_is_trusted():
    state, reasons = _state(make_point())
    assert state == TrustState.TRUSTED
    assert reasons[0].startswith("T11")


def test_failed_job_beats_everything():
    state, reasons = _state(make_point(integrity="FAILED", malware="SUSPICIOUS"), job=make_job(status="FAILED"))
    assert state == TrustState.FAILED
    assert [r.split()[0] for r in reasons] == ["T1", "T2", "T7"]


def test_integrity_failure_is_corrupted():
    state, _ = _state(make_point(integrity="FAILED"))
    assert state == TrustState.CORRUPTED


def test_point_older_than_retention_is_expired():
    state, reasons = _state(make_point(created=INCIDENT - timedelta(days=31)), policy=make_policy(retention_days=30))
    assert state == TrustState.EXPIRED
    assert "30-day retention" in reasons[0]


def test_future_copy_is_untrusted():
    state, reasons = _state(make_point(created=INCIDENT + timedelta(minutes=1)))
    assert state == TrustState.UNTRUSTED
    assert any(r.startswith("T4") for r in reasons)


def test_point_inside_compromise_window_is_untrusted():
    compromise = INCIDENT.replace(hour=6, minute=3)
    point = make_point(created=INCIDENT.replace(hour=7, minute=0))
    state, reasons = _state(point, scenario=make_scenario(scenario_type="RANSOMWARE", compromise_start_time=compromise))
    assert state == TrustState.UNTRUSTED
    assert any(r.startswith("T5") for r in reasons)


def test_point_at_fault_time_is_untrusted_for_db_corruption():
    point = make_point(created=INCIDENT)
    assert _state(point)[0] == TrustState.TRUSTED
    state, reasons = _state(point, scenario=make_scenario(scenario_type="DATABASE_CORRUPTION"))
    assert state == TrustState.UNTRUSTED and any(r.startswith("T6") for r in reasons)


def test_suspicious_scan_is_untrusted_even_without_requirements():
    state, reasons = _state(make_point(malware="SUSPICIOUS"), a=Assumptions(require_clean_scan_always=False))
    assert state == TrustState.UNTRUSTED and reasons[0].startswith("T7")


def test_security_first_rejects_unscanned_points_by_default():
    point = make_point(malware="NOT_SCANNED")
    state, reasons = _state(point)
    assert state == TrustState.UNTRUSTED and "A14" in reasons[0]
    assert _state(point, a=Assumptions(require_clean_scan_always=False))[0] == TrustState.TRUSTED


def test_scenario_requirements_fire_their_rules():
    scenario = make_scenario(require_verified_integrity=True, require_immutable=True)
    state, reasons = _state(make_point(integrity="NOT_VERIFIED", immutable=False), scenario=scenario)
    assert state == TrustState.UNTRUSTED
    assert {r.split()[0] for r in reasons} == {"T8", "T10"}


def test_selection_skips_newer_bad_points_and_names_them():
    targets = {"TGTX1": make_target()}
    points = [
        make_point("RP3", created=INCIDENT - timedelta(hours=1), integrity="FAILED", job_id="J3"),
        make_point("RP2", created=INCIDENT - timedelta(hours=2), malware="SUSPICIOUS", job_id="J2"),
        make_point("RP1", created=INCIDENT - timedelta(hours=3), job_id="J1"),
    ]
    jobs = {j: make_job(j, start=p.created_time - timedelta(minutes=30), end=p.created_time) for j, p in
            zip(["J3", "J2", "J1"], points)}
    decisions = classify_workload_points(points, jobs, make_policy(), make_scenario(), targets)
    sel = select_recovery_point("WLX1", decisions, make_scenario())
    assert sel.selected.point_id == "RP1"
    assert [d.point_id for d in sel.skipped_newer] == ["RP3", "RP2"]
    assert sel.selected.point.trust_state == TrustState.TRUSTED


def test_trusted_point_without_reachable_copy_is_not_selected():
    targets = {"TGTX1": make_target(enabled=False)}
    decisions = classify_workload_points([make_point()], {"JOBX1": make_job()}, make_policy(), make_scenario(), targets)
    sel = select_recovery_point("WLX1", decisions, make_scenario())
    assert sel.selected is None and sel.blocker == "NO_AVAILABLE_COPY"


# ---- golden checks against the organisers' data (outcomes asserted here, never coded in the engine)

def test_payment_gateway_under_ransomware(dataset):
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    sel = run.outcomes["WL003"].selection
    assert sel.selected.point_id == "RP00323"
    skipped = {d.point_id: " ".join(d.reasons) for d in sel.skipped_newer}
    assert set(skipped) == {"RP00320", "RP00321", "RP00322"}
    assert "T2 CORRUPTED" in skipped["RP00320"] and "T5" in skipped["RP00320"]
    assert "T9" in skipped["RP00321"]
    assert "T8" in skipped["RP00322"]


def test_web_portal_has_no_immutable_point(dataset):
    run = run_engine(dataset, SimulationRequest(scenario_id="SCN001"))
    assert run.outcomes["WL008"].blocker == "NO_IMMUTABLE_POINT"


def test_never_selects_a_compromised_or_corrupted_point(dataset):
    for sid in dataset.scenarios:
        run = run_engine(dataset, SimulationRequest(scenario_id=sid))
        for o in run.outcomes.values():
            d = o.selection.selected
            if d is None:
                continue
            assert d.state == TrustState.TRUSTED
            assert d.point.integrity_status != "FAILED"
            assert d.point.malware_scan_status == "CLEAN"
            assert d.point.created_time <= run.scenario.incident_time
            if run.scenario.compromise_start_time:
                assert d.point.created_time < run.scenario.compromise_start_time


def test_every_point_gets_a_label_and_trace(dataset):
    points = classify_points_for_workload(dataset, "WL001", "SCN001")
    assert len(points) == len(dataset.points_for("WL001"))
    assert all(p.trust_state is not None and p.rule_trace for p in points)
    assert points == sorted(points, key=lambda p: p.created_time, reverse=True)
