"""Controlled-restore guardrails: only approved recovery points, strict approval, validated what-if inputs.

Recovery points are looked up through the API at run time, so these tests follow the data rather than
fixed IDs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import src.api.routes as api_routes  # noqa: E402
from src.engine import Assumptions, assess_restore_point, run_engine  # noqa: E402
from src.main import app  # noqa: E402
from src.models import Role, WhatIfRequest  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_sqlite_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "guardrails.db"))
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None
    yield
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None


def _points(workload_id: str, scenario_id: str) -> list:
    return client.get(f"/api/v1/recovery-points/{workload_id}?scenario_id={scenario_id}").json()["items"]


def _compromised_point(scenario_id: str = "SCN001") -> tuple[str, str]:
    """A point of an affected workload that the engine rejects for the compromise window (rule T5)."""
    scenario = next(s for s in client.get("/api/v1/scenarios").json()["items"] if s["scenario_id"] == scenario_id)
    for wid in scenario["affected_workloads"]:
        for p in _points(wid, scenario_id):
            if any(line.startswith("T5") for line in p["rule_trace"]):
                return wid, p["recovery_point_id"]
    pytest.skip("no point inside the compromise window in this data")


def _selected(scenario_id: str) -> tuple[str, str, str]:
    """A workload, recovery point and target the simulation itself recommends."""
    plans = client.post("/api/v1/simulate", json={"scenario_id": scenario_id}).json()["workload_plans"]
    plan = next(p for p in plans if p["selected_recovery_point_id"] and p["selected_target_id"])
    return plan["workload_id"], plan["selected_recovery_point_id"], plan["selected_target_id"]


def _restore(workload_id, point_id, target_id, **extra):
    body = {"workload_id": workload_id, "recovery_point_id": point_id, "target_id": target_id,
            "requested_by": "eng-1", "role": Role.BACKUP_ENGINEER.value, **extra}
    return client.post("/api/v1/restore", json=body)


def test_compromised_point_is_refused_even_with_four_eyes_approval():
    wid, rp = _compromised_point()
    target = next(t["target_id"] for t in client.get("/api/v1/targets").json()["items"] if t["isolated"])
    res = _restore(wid, rp, target, approved_by="approver-1", scenario_id="SCN001")
    assert res.status_code == 200, res.text
    ev = res.json()
    assert ev["status"] == "BLOCKED"
    assert ev["checks"]["point_trust"]["trust_state"] == "Untrusted"
    assert "compromise window" in ev["checks"]["blocked_reason"]


def test_compromised_point_is_refused_before_an_approval_ticket_exists():
    wid, rp = _compromised_point()
    target = next(t["target_id"] for t in client.get("/api/v1/targets").json()["items"] if t["isolated"])
    res = _restore(wid, rp, target, scenario_id="SCN001", execute_immediately=False)
    assert res.json()["status"] == "BLOCKED"  # not PENDING_APPROVAL
    actions = [e["action"] for e in client.get("/api/v1/audit").json()["entries"]]
    assert "RECOVERY_POINT_GUARDRAIL" in actions
    assert "CONTROLLED_RESTORE_REQUESTED" not in actions


def test_the_point_the_simulation_recommends_still_restores():
    wid, rp, target = _selected("SCN001")
    res = _restore(wid, rp, target, approved_by="approver-1", scenario_id="SCN001")
    assert res.json()["status"] == "COMPLETED", res.json()["checks"]
    assert res.json()["hash_match"] is True


def test_point_from_another_workload_is_rejected():
    workloads = [w["workload_id"] for w in client.get("/api/v1/workloads").json()["items"]]
    other_point = client.get(f"/api/v1/recovery-points/{workloads[1]}").json()["items"][0]["recovery_point_id"]
    res = _restore(workloads[0], other_point, "TGT003", approved_by="approver-1")
    assert res.status_code == 400
    assert "belongs to" in res.json()["detail"]


def test_approval_must_say_approve_or_reject():
    wid, rp, target = _selected("SCN002")
    pending = _restore(wid, rp, target, scenario_id="SCN002", execute_immediately=False).json()
    assert pending["status"] == "PENDING_APPROVAL"
    url = f"/api/v1/restore/{pending['restore_id']}/approve"
    approver = {"approved_by": "approver-1", "approver_role": Role.RECOVERY_APPROVER.value}

    assert client.post(url, json={**approver, "decision": "DENY"}).status_code == 422
    assert client.post(url, json=approver).status_code == 422  # no decision given
    assert client.get(f"/api/v1/restore/{pending['restore_id']}").json()["status"] == "PENDING_APPROVAL"

    rejected = client.post(url, json={**approver, "decision": " reject "})
    assert rejected.status_code == 200 and rejected.json()["status"] == "REJECTED"


def test_unknown_what_if_inputs_are_rejected():
    assert client.post("/api/v1/what-if", json={"scenario_id": "SCN001", "scheduling_policy": "teleport"}).status_code == 422
    assert client.post("/api/v1/what-if", json={"scenario_id": "SCN001", "priority_overrides": {"NOPE": 1}}).status_code == 400
    assert client.post("/api/v1/what-if", json={"scenario_id": "SCN001", "unavailable_targets_override": ["NOPE"]}).status_code == 400


def test_ad_hoc_restore_still_applies_scan_and_integrity_rules():
    ds = api_routes.get_dataset()
    suspicious = next(p for p in ds.recovery_points if p.malware_scan_status.upper() == "SUSPICIOUS")
    verdict = assess_restore_point(ds, suspicious.workload_id, suspicious.recovery_point_id)
    assert not verdict.approved and "SUSPICIOUS" in verdict.blocked_reason


def test_clean_room_override_uses_the_vault_type_assumption():
    ds = api_routes.get_dataset()
    req = WhatIfRequest(scenario_id="SCN003", require_clean_room_override=True)
    custom = Assumptions(isolated_copy_target_type="DR Storage")
    assert run_engine(ds, req, custom).scenario.required_target_type == "DR Storage"
    assert run_engine(ds, req).scenario.required_target_type == Assumptions().isolated_copy_target_type
