"""End-to-end API, SCN002, persistence, restore, reporting, and guardrail tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import src.api.routes as api_routes  # noqa: E402
from src.main import app  # noqa: E402
from src.models import Role  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_sqlite_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_DB_PATH", str(tmp_path / "test_rr.db"))
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None
    yield
    api_routes._STORE = None
    api_routes._AUDIT_LOG = None
    api_routes._TICKETING = None


def test_ui_root_and_assets_served():
    res = client.get("/")
    assert res.status_code == 200
    assert "RecoverReady" in res.text or res.json().get("service") == "RecoverReady"
    json_root = client.get("/", headers={"Accept": "application/json"})
    assert json_root.status_code == 200
    assert json_root.json()["service"] == "RecoverReady"


def test_health_and_inventory_endpoints():
    health = client.get("/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["simulation_only"] is True
    assert h["watermark"] == "RR-SYNTHETIC"
    assert h["workloads"] == 20
    assert h["scenarios"] >= 5  # the zip has 5; a local data folder may add more
    assert h["targets"] == 4

    wls = client.get("/api/v1/workloads").json()
    assert wls["total"] == 20
    assert any(item["workload_id"] == "WL001" and item["policy"] is not None for item in wls["items"])

    scns = client.get("/api/v1/scenarios").json()
    assert scns["total"] == h["scenarios"]

    tgts = client.get("/api/v1/targets").json()
    assert tgts["total"] == 4

    deps = client.get("/api/v1/dependencies").json()
    assert deps["total"] == 12

    rps = client.get("/api/v1/recovery-points/WL001?scenario_id=SCN002").json()
    assert rps["workload_id"] == "WL001"
    assert rps["total"] > 0
    assert rps["items"][0]["trust_state"] is not None
    assert rps["items"][0]["target_id"] is not None

    history = client.get("/api/v1/backup-history/WL001").json()
    assert history["total"] > 0

    assert client.get("/api/v1/recovery-points/UNKNOWN").status_code == 404
    assert client.get("/api/v1/backup-history/UNKNOWN").status_code == 404


def test_scn002_end_to_end_what_if_restore_and_reports():
    # 1. Simulate SCN002 (Primary Data Center Failure)
    sim_resp = client.post("/api/v1/simulate", json={"scenario_id": "SCN002"})
    assert sim_resp.status_code == 200, sim_resp.text
    sim = sim_resp.json()
    assert sim["scenario_id"] == "SCN002"
    assert sim["simulation_only"] is True
    assert len(sim["workload_plans"]) == 8
    assert sim["target_utilization"]

    # 2. Verify persisted in list & get
    sims = client.get("/api/v1/simulations").json()
    assert any(s["simulation_id"] == sim["simulation_id"] for s in sims["items"])

    # 3. What-if: double bandwidth & concurrency on TGT003
    whatif_resp = client.post(
        "/api/v1/what-if",
        json={
            "scenario_id": "SCN002",
            "baseline_simulation_id": sim["simulation_id"],
            "target_id": "TGT003",
            "bandwidth_mbps_override": 2000,
            "concurrency_override": 8,
        },
    )
    assert whatif_resp.status_code == 200, whatif_resp.text
    whatif = whatif_resp.json()
    comp = whatif["comparison"]
    assert comp is not None
    assert comp["baseline_simulation_id"] == sim["simulation_id"]
    assert comp["modified_simulation_id"] == whatif["simulation_id"]
    assert len(comp["workload_deltas"]) == 8

    # 4. Controlled Restore: 2-step pending -> approve -> sandbox execute
    pending = client.post(
        "/api/v1/restore",
        json={
            "workload_id": "WL001",
            "recovery_point_id": "RP00001",
            "target_id": "TGT003",
            "requested_by": "app-owner-1",
            "role": Role.APP_OWNER.value,
            "scenario_id": "SCN002",
            "execute_immediately": False,
        },
        headers={"Idempotency-Key": "e2e-scn002-wl001"},
    )
    assert pending.status_code == 200, pending.text
    p_body = pending.json()
    assert p_body["status"] == "PENDING_APPROVAL"

    # Idempotency check returns exact same restore_id
    dup = client.post(
        "/api/v1/restore",
        json={
            "workload_id": "WL001",
            "recovery_point_id": "RP00001",
            "target_id": "TGT003",
            "requested_by": "app-owner-1",
            "role": Role.APP_OWNER.value,
            "scenario_id": "SCN002",
            "execute_immediately": False,
        },
        headers={"Idempotency-Key": "e2e-scn002-wl001"},
    )
    assert dup.status_code == 200
    assert dup.json()["restore_id"] == p_body["restore_id"]

    # Self-approval blocked
    self_app = client.post(
        f"/api/v1/restore/{p_body['restore_id']}/approve",
        json={
            "approved_by": "app-owner-1",
            "approver_role": Role.RECOVERY_APPROVER.value,
            "decision": "APPROVE",
        },
    )
    assert self_app.status_code == 403

    # Wrong role blocked
    wrong_role = client.post(
        f"/api/v1/restore/{p_body['restore_id']}/approve",
        json={
            "approved_by": "eng-2",
            "approver_role": Role.BACKUP_ENGINEER.value,
            "decision": "APPROVE",
        },
    )
    assert wrong_role.status_code == 403

    # Valid RecoveryApprover sign-off executes sandbox restore
    approved = client.post(
        f"/api/v1/restore/{p_body['restore_id']}/approve",
        json={
            "approved_by": "approver-1",
            "approver_role": Role.RECOVERY_APPROVER.value,
            "decision": "APPROVE",
        },
    )
    assert approved.status_code == 200, approved.text
    ev = approved.json()
    assert ev["status"] == "COMPLETED"
    assert ev["hash_match"] is True
    assert ev["sha256_before"] == ev["sha256_after"]
    assert ev["checks"]["database_validation"]["passed"] is True
    assert ev["audit_hash"]

    val = client.get(f"/api/v1/restore/{p_body['restore_id']}/validation")
    assert val.status_code == 200
    assert val.json()["hash_match"] is True

    # 5. Reports (JSON, HTML, Markdown)
    rep_json = client.get(f"/api/v1/reports/{sim['simulation_id']}/json")
    assert rep_json.status_code == 200
    assert "1_executive_summary" in rep_json.json()["sections"]
    assert "15_simulation_assumptions_and_limitations" in rep_json.json()["sections"]

    rep_html = client.get(f"/api/v1/reports/{sim['simulation_id']}/html")
    assert rep_html.status_code == 200
    assert "<html" in rep_html.text

    rep_md = client.get(f"/api/v1/reports/{sim['simulation_id']}/markdown")
    assert rep_md.status_code == 200
    assert "# RecoverReady Simulation Report" in rep_md.text

    # 6. Hash-chained audit log verification
    audit = client.get("/api/v1/audit")
    assert audit.status_code == 200
    assert audit.json()["total"] > 0
    assert audit.json()["verification"]["valid"] is True
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_rbac_and_simulation_only_api_guards(monkeypatch: pytest.MonkeyPatch):
    viewer_sim = client.post(
        "/api/v1/simulate",
        json={"scenario_id": "SCN001"},
        headers={"X-Role": Role.VIEWER.value, "X-Actor": "viewer-1"},
    )
    assert viewer_sim.status_code == 403

    monkeypatch.setenv("SIMULATION_ONLY", "false")
    blocked = client.post("/api/v1/simulate", json={"scenario_id": "SCN001"})
    assert blocked.status_code == 403


def test_all_five_scenarios_and_edge_cases():
    for sid in ("SCN001", "SCN002", "SCN003", "SCN004", "SCN005"):
        res = client.post("/api/v1/simulate", json={"scenario_id": sid})
        assert res.status_code == 200, f"{sid} failed: {res.text}"
        assert res.json()["scenario_id"] == sid

    # Zero bandwidth override rejected by FastAPI validation (422)
    zero_bw = client.post(
        "/api/v1/simulate",
        json={"scenario_id": "SCN002", "bandwidth_mbps_override": 0},
    )
    assert zero_bw.status_code == 422

    # Corrupted recovery point (RP00024 has integrity_status=FAILED in dataset or check dynamically)
    rps = client.get("/api/v1/recovery-points/WL001").json()["items"]
    failed_rp = next((r for r in rps if r["integrity_status"] == "FAILED"), None)
    if failed_rp:
        bad_restore = client.post(
            "/api/v1/restore",
            json={
                "workload_id": "WL001",
                "recovery_point_id": failed_rp["recovery_point_id"],
                "target_id": "TGT003",
                "requested_by": "eng-1",
                "approved_by": "approver-1",
                "role": Role.BACKUP_ENGINEER.value,
            },
        )
        assert bad_restore.status_code == 200
        assert bad_restore.json()["status"] == "BLOCKED"


def test_what_if_report_contains_comparison_and_invalid_baseline_has_no_side_effect():
    baseline = client.post("/api/v1/simulate", json={"scenario_id": "SCN002"}).json()
    before = client.get("/api/v1/simulations").json()["total"]
    invalid = client.post("/api/v1/what-if", json={
        "scenario_id": "SCN002", "baseline_simulation_id": "SIM-DOES-NOT-EXIST",
        "bandwidth_mbps_override": 1600,
    })
    assert invalid.status_code == 404
    assert client.get("/api/v1/simulations").json()["total"] == before

    modified = client.post("/api/v1/what-if", json={
        "scenario_id": "SCN002", "baseline_simulation_id": baseline["simulation_id"],
        "bandwidth_mbps_override": 1600,
    }).json()
    report = client.get(f"/api/v1/reports/{modified['simulation_id']}/json").json()
    comparison = report["sections"]["13_what_if_recommendations"]["comparison"]
    assert comparison["baseline_simulation_id"] == baseline["simulation_id"]
    management = client.get(f"/api/v1/reports/{modified['simulation_id']}/management/json")
    assert management.status_code == 200
    assert management.json()["comparison_summary"]


def test_report_refreshes_after_controlled_restore():
    simulation = client.post("/api/v1/simulate", json={"scenario_id": "SCN002"}).json()
    report_url = f"/api/v1/reports/{simulation['simulation_id']}"
    before = client.get(report_url + "/json").json()
    assert before["sections"]["14_controlled_restore_evidence"] == []

    restored = client.post("/api/v1/restore", json={
        "workload_id": "WL001", "recovery_point_id": "RP00001", "target_id": "TGT003",
        "requested_by": "engineer-1", "approved_by": "approver-2",
        "role": Role.BACKUP_ENGINEER.value, "scenario_id": "SCN002",
    })
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "COMPLETED"

    after = client.get(report_url + "/json").json()
    evidence = after["sections"]["14_controlled_restore_evidence"]
    assert any(item["restore_id"] == restored.json()["restore_id"] for item in evidence)
    summary = client.get(report_url + "/management/json").json()
    assert summary["validated_restores"] == 1
    html_report = client.get(report_url + "/management/html")
    assert html_report.status_code == 200
    assert "Management Summary" in html_report.text
    markdown_report = client.get(report_url + "/management/markdown")
    assert markdown_report.status_code == 200
    assert len(markdown_report.text) < 2500


def test_token_mode_rejects_spoofed_actor_and_role(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_AUTH_MODE", "token")
    monkeypatch.setenv("RECOVERREADY_ACTOR_TOKENS_JSON", '{"engineer-1":{"role":"BackupEngineer","token":"test-secret"}}')
    payload = {"scenario_id": "SCN002"}
    assert client.post("/api/v1/simulate", json=payload).status_code == 401
    headers = {"X-Actor": "engineer-1", "Authorization": "Bearer test-secret"}
    assert client.post("/api/v1/simulate", json=payload, headers=headers).status_code == 200
    assert client.post("/api/v1/simulate", json=payload, headers={**headers, "X-Role": "RecoveryApprover"}).status_code == 401


def test_token_mode_requires_independent_restore_approval(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RECOVERREADY_AUTH_MODE", "token")
    monkeypatch.setenv("RECOVERREADY_ACTOR_TOKENS_JSON", (
        '{"engineer-1":{"role":"BackupEngineer","token":"engineer-secret"},'
        '"approver-1":{"role":"RecoveryApprover","token":"approver-secret"}}'
    ))
    request = {
        "workload_id": "WL001", "recovery_point_id": "RP00001", "target_id": "TGT003",
        "scenario_id": "SCN002", "requested_by": "engineer-1",
        "role": Role.BACKUP_ENGINEER.value, "execute_immediately": False,
    }
    engineer_headers = {"Authorization": "Bearer engineer-secret", "Idempotency-Key": "token-restore-1"}
    direct = client.post("/api/v1/restore", json={**request, "execute_immediately": True,
        "approved_by": "approver-1"}, headers=engineer_headers)
    assert direct.status_code == 403

    pending = client.post("/api/v1/restore", json=request, headers=engineer_headers)
    assert pending.status_code == 200, pending.text
    restore_id = pending.json()["restore_id"]
    assert pending.json()["status"] == "PENDING_APPROVAL"
    collision = client.post("/api/v1/restore", json={**request, "target_id": "TGT001"},
        headers=engineer_headers)
    assert collision.status_code == 409

    approval = {"approved_by": "approver-1", "approver_role": Role.RECOVERY_APPROVER.value,
        "decision": "APPROVE"}
    assert client.post(f"/api/v1/restore/{restore_id}/approve", json=approval,
        headers={"Authorization": "Bearer engineer-secret"}).status_code == 401
    approved = client.post(f"/api/v1/restore/{restore_id}/approve", json=approval,
        headers={"Authorization": "Bearer approver-secret"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "COMPLETED"
    retry = client.post("/api/v1/restore", json=request, headers=engineer_headers)
    assert retry.status_code == 200
    assert retry.json()["restore_id"] == restore_id
    assert retry.json()["status"] == "COMPLETED"
