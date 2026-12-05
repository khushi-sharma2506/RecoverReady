"""P1: identity and secrets, platform validation, third-party services, business impact and partial recovery."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from src.adapters import load_extended_scenarios
from src.engine.dataset import load_dataset
from src.engine.simulate import run_engine
from src.models import Scenario, Verdict, WhatIfRequest

DS = load_dataset().with_scenarios(*load_extended_scenarios())
INCIDENT = DS.scenarios["SCN001"].incident_time


def run(sid, ds=DS, **kw):
    return run_engine(ds, WhatIfRequest(scenario_id=sid, **kw))


def with_identity(**update):
    ident = DS.overlay.identity.model_copy(update=update)
    return replace(DS, overlay=DS.overlay.model_copy(update={"identity": ident}))


def with_break_glass(**update):
    creds = [c.model_copy(update=update) if c.kind == "break_glass" else c for c in DS.overlay.identity.credentials]
    return with_identity(credentials=creds)


# ----------------------------------------------------------------------------- identity

def test_idp_outage_restores_identity_first_and_dependents_wait():
    r = run("SCN002", condition_flags=["identity_failure:IDP_OUTAGE"])
    ia = r.to_result().identity_assessment
    assert "WL009" in ia["identity_services"] and "WL009" in r.outcomes
    for w in ("WL001", "WL002"):
        assert r.outcomes[w].scheduled.online >= r.outcomes["WL009"].scheduled.online


def test_vault_down_uses_only_an_approved_isolated_break_glass_path():
    ok = run("SCN011").to_result().identity_assessment
    assert ok["trusted_recovery_credentials"] == ["break-glass-01"] and ok["break_glass"]["used"] == ["break-glass-01"]
    for ds, why in ((with_break_glass(authorized_by=["ciso"]), "two distinct authorisers"),
                    (with_break_glass(vault="CV-PRIMARY"), "not isolated"),
                    (with_break_glass(expires_at=INCIDENT - timedelta(days=1)), "expired"),
                    (with_identity(credentials=[c for c in DS.overlay.identity.credentials if c.kind != "break_glass"]), None)):
        r = run("SCN011", ds)
        assert all(o.blocker == "NO_TRUSTED_RECOVERY_CREDENTIAL" for o in r.outcomes.values())
        if why:
            assert why in r.to_result().identity_assessment["rejected_credentials"]["break-glass-01"]


def test_compromised_and_escalated_credentials_are_never_trusted():
    ia = run("SCN002", condition_flags=["identity_failure:PRIVILEGE_ESCALATION"]).to_result().identity_assessment
    assert {"recovery-admin", "backup-service"} <= set(ia["rejected_credentials"])
    assert "recovery-admin" not in ia["trusted_recovery_credentials"]


def test_kms_outage_blocks_encrypted_restores_unless_keys_are_escrowed():
    r = run("SCN002", condition_flags=["identity_failure:KMS_OUTAGE"])
    enc = [w for w in r.outcomes if DS.policies[w].encryption_enabled]
    assert enc and all(r.outcomes[w].blocker == "ENCRYPTION_KEYS_UNAVAILABLE" for w in enc)
    escrowed = run("SCN002", with_identity(key_escrow=True), condition_flags=["identity_failure:KMS_OUTAGE"])
    assert not any(o.blocker == "ENCRYPTION_KEYS_UNAVAILABLE" for o in escrowed.outcomes.values())


def test_expired_certificates_fail_authentication_of_identity_dependent_workloads():
    r = run("SCN002", condition_flags=["identity_failure:CERTIFICATE_EXPIRED"])
    o = r.outcomes["WL001"]  # depends on WL009 (Identity)
    auth = next(c for c in o.validation_checks if c["check"] == "authentication")
    assert auth["result"] == "FAILED" and o.verdict == Verdict.FAILED and o.readiness_state == "NOT_READY"


# ----------------------------------------------------------------------------- platform validation

def checks(o):
    return {c["check"]: c for c in o.validation_checks}


def test_each_platform_gets_its_own_validator_and_nothing_claims_to_have_executed():
    r = run("SCN002")
    expect = {"WL001": "database", "WL003": "filesystem", "WL020": "kubernetes"}
    for w, validator in expect.items():
        o = r.outcomes[w]
        assert {c["validator"] for c in o.validation_checks} >= {validator, "application"}
        assert all(c["method"] == "simulated" for c in o.validation_checks)
    ds, sid = scenario_for(["WL013"])
    assert any(c["validator"] == "postgresql" for c in run(sid, ds).outcomes["WL013"].validation_checks)


@pytest.mark.parametrize("wid,check", [("WL003", "sha256_hashes"), ("WL001", "integrity_check"),
                                       ("WL020", "service_connectivity"), ("WL002", "health_endpoint")])
def test_a_failed_check_is_never_a_successful_recovery(wid, check):
    o = run("SCN002", condition_flags=[f"validation_fail:{wid}={check}"]).outcomes[wid]
    assert checks(o)[check]["result"] == "FAILED" and o.validation_result == "FAILED" and o.verdict == Verdict.FAILED


def test_restored_data_alone_does_not_mean_the_application_works():
    o = run("SCN002", condition_flags=["validation_fail:WL001=integrity_check"]).outcomes["WL001"]
    assert checks(o)["health_endpoint"]["result"] == "FAILED"


def test_soft_dependency_down_degrades_dependency_check():
    flags = ["dependency_class:DEP002=SOFT"] + [f"corrupt_point:{p.recovery_point_id}" for p in DS.points_for("WL003")]
    o = run("SCN002", condition_flags=flags).outcomes["WL001"]
    assert checks(o)["dependencies_available"]["result"] == "DEGRADED" and o.validation_result == "PASSED"


# ----------------------------------------------------------------------------- third party

def scenario_for(workloads, **kw):
    scn = Scenario(scenario_id="T-P1", scenario_name="T-P1", description="test", scenario_type="STORAGE_FAILURE",
                   incident_time=INCIDENT, affected_workloads=workloads, **kw)
    return DS.with_scenarios(scn), "T-P1"


def ext(o, provider):
    return next(d for d in o.external_dependencies if d["provider_id"] == provider)


def test_mandatory_provider_outage_blocks_service_until_provider_returns():
    for flag in ("provider_outage:CERT-PROVIDER", "api_timeout:CERT-PROVIDER", "provider_tls_error:CERT-PROVIDER"):
        o = run("SCN002", condition_flags=[flag]).outcomes["WL009"]  # SCN011 also fails PKI, so use a clean identity
        assert ext(o, "CERT-PROVIDER")["effect"] == "BLOCKED_EXTERNAL" and o.readiness_state == "BLOCKED_EXTERNAL"
        assert o.readiness["business_functionality"] >= 240  # the provider's own estimate
        assert o.verdict != Verdict.BLOCKED  # technical recovery still happened; the provider isn't ours to restore


def test_rate_limit_and_optional_provider_only_degrade():
    o = run("SCN002", condition_flags=["rate_limit:PAY-NET"]).outcomes["WL003"]
    assert ext(o, "PAY-NET")["effect"] == "DEGRADED" and o.readiness_state == "DEGRADED"
    ds, sid = scenario_for(["WL015"])
    o = run(sid, ds, condition_flags=["provider_outage:MON-SAAS"]).outcomes["WL015"]
    assert ext(o, "MON-SAAS")["effect"] == "DEGRADED"


def test_fallback_provider_used_and_missing_when_it_is_down_too():
    ds, sid = scenario_for(["WL014"])
    o = run(sid, ds, condition_flags=["provider_outage:MAIL-SAAS"]).outcomes["WL014"]
    assert ext(o, "MAIL-SAAS")["effect"] == "DEGRADED" and "MAIL-BACKUP" in ext(o, "MAIL-SAAS")["why"]
    o = run(sid, ds, condition_flags=["provider_outage:MAIL-SAAS", "provider_outage:MAIL-BACKUP"]).outcomes["WL014"]
    assert ext(o, "MAIL-SAAS")["effect"] == "BLOCKED_EXTERNAL"


def test_queued_operations_restore_full_function_when_the_provider_returns():
    o = run("SCN002", condition_flags=["provider_outage:PAY-NET"]).outcomes["WL003"]
    d = ext(o, "PAY-NET")
    assert d["effect"] == "DEGRADED" and o.readiness["business_functionality"] >= d["provider_back_minutes"]


def test_regional_and_dns_outages_reach_external_providers():
    o = run("SCN002", condition_flags=["regional_provider_outage:Europe"]).outcomes["WL001"]
    assert ext(o, "SWIFT-GW")["status"] == "UNAVAILABLE"
    ds, sid = scenario_for(["WL012"])
    assert ext(run(sid, ds, condition_flags=["dns_outage"]).outcomes["WL012"], "DNS-PROVIDER")["effect"] == "BLOCKED_EXTERNAL"
    assert "external" in run("SCN002").to_result().third_party_assessment["responsibility"]


# ----------------------------------------------------------------------------- business impact

def test_partial_recovery_levels_are_ordered_and_minimum_viable_comes_first():
    res = run("SCN013").to_result()
    for svc in res.business_services:
        lv = [svc["levels"][k] for k in ("MINIMUM_VIABLE", "DEGRADED", "FULLY_OPERATIONAL")]
        reached = [x for x in lv if x is not None]
        assert reached == sorted(reached)
        assert svc["state"] in ("DOWN", "MINIMUM_VIABLE", "PARTIAL", "FULLY_OPERATIONAL")


def test_blocked_capability_caps_the_service_level_and_workarounds_count():
    res = run("SCN013").to_result()
    blocked = {p.workload_id for p in res.workload_plans if p.verdict == Verdict.BLOCKED}
    retail = next(s for s in res.business_services if s["service_id"] == "BS-RETAIL")
    if blocked & {"WL008", "WL011"}:
        assert retail["levels"]["FULLY_OPERATIONAL"] is None
    flags = [f"corrupt_point:{p.recovery_point_id}" for p in DS.points_for("WL002")]  # WL002 has a manual workaround
    r = run("SCN002", condition_flags=flags).to_result()
    retail = next(s for s in r.business_services if s["service_id"] == "BS-RETAIL")
    assert any("WL002 covered by its manual workaround" in n for n in retail["notes"])


def test_downtime_cost_and_tolerable_downtime():
    o = run("SCN002").outcomes["WL001"]
    b = DS.business.workloads["WL001"]
    t = o.readiness["business_functionality"]
    assert o.business["downtime_cost"] == pytest.approx(b.revenue_impact_per_hour * t / 60, abs=0.05)
    assert o.business["mtd_breached"] == (t > b.max_tolerable_downtime_minutes)


def test_business_impact_policy_orders_by_business_priority():
    r = run("SCN010", scheduling_policy="business_impact")
    prio = lambda w: (DS.business.workloads[w].business_priority or 99) if w in DS.business.workloads else 99
    by_wave = {}
    for w in r.placement_order:
        by_wave.setdefault(r.outcomes[w].wave, []).append(prio(w))
    assert all(v == sorted(v) for v in by_wave.values())
