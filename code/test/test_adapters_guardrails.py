"""Offline unit tests for Person 2 modules: adapters and guardrails."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from src.adapters import (  # noqa: E402
    BackupPlatformAdapter,
    CmdbAdapter,
    DatasetLoadError,
    MockBackupPlatformAdapter,
    MockCmdbAdapter,
    MockTicketingAdapter,
    SyntheticAllowlistError,
    TicketingAdapter,
    load_all_datasets,
    validate_synthetic_endpoint,
)
from src.guardrails import (  # noqa: E402
    FourEyesApprovalError,
    GuardrailViolationError,
    HashChainedAuditLog,
    Permission,
    RBACAuthorizationError,
    SYNTHETIC_WATERMARK,
    SimulationOnlyViolationError,
    WatermarkValidationError,
    assert_non_production_target,
    authorize,
    enforce_simulation_only,
    get_role_permissions,
    has_permission,
    tag_synthetic_watermark,
    validate_four_eyes_approval,
    validate_restore_guardrails,
    verify_synthetic_watermark,
)
from src.models import RestoreRequest, Role  # noqa: E402


def test_load_all_seven_synthetic_datasets():
    bundle = load_all_datasets()
    assert bundle.watermark == SYNTHETIC_WATERMARK
    assert len(bundle.workloads) == 20
    assert len(bundle.backup_policies) == 20
    assert len(bundle.dependencies) == 12
    assert len(bundle.recovery_targets) == 4
    assert len(bundle.recovery_points) == 1499
    assert len(bundle.backup_history) == 1683
    assert {f"SCN00{i}" for i in range(1, 6)} <= {sc.scenario_id for sc in bundle.scenarios}  # the zip has 5; a local data folder may add more

    # Verify cross-CSV join: recovery_point -> job -> target
    target = bundle.resolve_target_for_recovery_point("RP00001")
    assert target is not None
    assert target.target_id == "TGT003"

    # Verify error_code empty string coerced to None
    job1 = bundle.get_job("JOB00001")
    assert job1 is not None
    assert job1.error_code is None


def test_load_missing_dir_raises(tmp_path: Path):
    with pytest.raises(DatasetLoadError):
        load_all_datasets(tmp_path / "does_not_exist")


def test_rest_adapters_and_allowlist(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATION_ONLY", "true")
    bundle = load_all_datasets()

    backup_api = MockBackupPlatformAdapter(bundle=bundle)
    cmdb_api = MockCmdbAdapter(bundle=bundle)
    itsm_api = MockTicketingAdapter()

    assert isinstance(backup_api, BackupPlatformAdapter)
    assert isinstance(cmdb_api, CmdbAdapter)
    assert isinstance(itsm_api, TicketingAdapter)

    assert len(backup_api.list_workloads()) == 20
    assert len(backup_api.list_recovery_points("WL001")) > 0
    sim_resp = backup_api.simulate_restore_job("WL001", "RP00001", "TGT004")
    assert sim_resp.status_code == 202
    assert sim_resp.watermark == SYNTHETIC_WATERMARK
    assert sim_resp.simulation_only is True

    assert len(cmdb_api.list_dependencies("WL001")) >= 2

    ticket = itsm_api.create_ticket(
        title="Simulated Ransomware Restore",
        workload_id="WL001",
        requested_by="alice",
        scenario_id="SCN001",
        approved_by="bob",
    )
    assert ticket.watermark == SYNTHETIC_WATERMARK
    updated = itsm_api.update_ticket_status(ticket.ticket_id, "APPROVED", "4-eyes OK")
    assert updated is not None
    assert updated.status == "APPROVED"

    # Allowlisted local/sandbox hosts succeed
    assert validate_synthetic_endpoint("http://localhost:8080/mock")
    assert validate_synthetic_endpoint("https://api.sandbox.local/v1")

    # External / production / disallowed scheme blocked
    with pytest.raises(SyntheticAllowlistError):
        MockBackupPlatformAdapter(
            bundle=bundle, endpoint_url="https://api.external-vendor.com/v1"
        )
    with pytest.raises(SyntheticAllowlistError):
        validate_synthetic_endpoint("https://production.localhost/api")
    with pytest.raises(SyntheticAllowlistError):
        validate_synthetic_endpoint("ftp://localhost/files")


def test_simulation_only_enforcement(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATION_ONLY", "true")
    enforce_simulation_only()

    monkeypatch.setenv("SIMULATION_ONLY", "false")
    with pytest.raises(SimulationOnlyViolationError):
        enforce_simulation_only()
    with pytest.raises(SyntheticAllowlistError):
        validate_synthetic_endpoint("mock://synthetic.recoverready.local/v1")


def test_rbac_four_roles(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATION_ONLY", "true")
    assert has_permission(Role.VIEWER, Permission.VIEW_INVENTORY)
    assert not has_permission(Role.VIEWER, Permission.RUN_SIMULATION)
    assert has_permission(Role.APP_OWNER, Permission.RUN_WHAT_IF)
    assert not has_permission(Role.APP_OWNER, Permission.EXECUTE_RESTORE)
    assert has_permission(Role.BACKUP_ENGINEER, Permission.EXECUTE_RESTORE)
    assert not has_permission(Role.BACKUP_ENGINEER, Permission.APPROVE_RESTORE)
    assert has_permission(Role.RECOVERY_APPROVER, Permission.APPROVE_RESTORE)

    authorize(Role.APP_OWNER, Permission.RUN_SIMULATION, actor="app1")
    with pytest.raises(RBACAuthorizationError):
        authorize(Role.VIEWER, Permission.EXECUTE_RESTORE, actor="viewer1")


def test_four_eyes_and_restore_guardrails(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATION_ONLY", "true")
    audit = HashChainedAuditLog()

    # Missing approver
    with pytest.raises(FourEyesApprovalError):
        validate_four_eyes_approval(
            RestoreRequest(
                workload_id="WL001",
                recovery_point_id="RP00001",
                target_id="TGT004",
                requested_by="alice",
                approved_by=None,
                role=Role.BACKUP_ENGINEER,
            ),
            audit_log=audit,
        )

    # Self-approval
    with pytest.raises(FourEyesApprovalError):
        validate_four_eyes_approval(
            RestoreRequest(
                workload_id="WL001",
                recovery_point_id="RP00001",
                target_id="TGT004",
                requested_by="alice",
                approved_by="ALICE",
                role=Role.BACKUP_ENGINEER,
            ),
            audit_log=audit,
        )

    # Viewer cannot request restore
    with pytest.raises(RBACAuthorizationError):
        validate_four_eyes_approval(
            RestoreRequest(
                workload_id="WL001",
                recovery_point_id="RP00001",
                target_id="TGT004",
                requested_by="viewer",
                approved_by="approver",
                role=Role.VIEWER,
            ),
            audit_log=audit,
        )

    # Wrong approver role
    with pytest.raises(RBACAuthorizationError):
        validate_four_eyes_approval(
            RestoreRequest(
                workload_id="WL001",
                recovery_point_id="RP00001",
                target_id="TGT004",
                requested_by="alice",
                approved_by="bob",
                role=Role.BACKUP_ENGINEER,
            ),
            approver_role=Role.BACKUP_ENGINEER,
            audit_log=audit,
        )

    # Valid dual-control restore with scenario guardrails
    bundle = load_all_datasets()
    scn = bundle.get_scenario("SCN001")  # Ransomware: requires Isolated Vault
    rp = bundle.get_recovery_point("RP00001")
    vault = bundle.get_target("TGT004")
    disk = bundle.get_target("TGT001")
    req = RestoreRequest(
        workload_id="WL001",
        recovery_point_id="RP00001",
        target_id="TGT004",
        requested_by="alice",
        approved_by="carol",
        role=Role.BACKUP_ENGINEER,
    )
    validate_restore_guardrails(
        req,
        recovery_point=rp,
        target=vault,
        scenario=scn,
        payload=tag_synthetic_watermark({"workload_id": "WL001"}),
        approver_role=Role.RECOVERY_APPROVER,
        audit_log=audit,
    )

    # Non-isolated target blocked for Ransomware
    with pytest.raises(GuardrailViolationError):
        validate_restore_guardrails(
            req,
            recovery_point=rp,
            target=disk,
            scenario=scn,
            approver_role=Role.RECOVERY_APPROVER,
            audit_log=audit,
        )

    assert audit.verify().valid is True


def test_watermark_check():
    tagged_dict = tag_synthetic_watermark({"id": 1})
    assert verify_synthetic_watermark(tagged_dict) == SYNTHETIC_WATERMARK

    tagged_bytes = tag_synthetic_watermark(b"synthetic-csv-data")
    assert verify_synthetic_watermark(tagged_bytes) == SYNTHETIC_WATERMARK

    with pytest.raises(WatermarkValidationError):
        verify_synthetic_watermark({"id": 1})

    with pytest.raises(WatermarkValidationError):
        verify_synthetic_watermark(
            {"watermark": SYNTHETIC_WATERMARK, "key": "-----BEGIN RSA PRIVATE KEY-----"}
        )


def test_hash_chained_audit_log_tamper_detection(tmp_path: Path):
    log_path = tmp_path / "audit.jsonl"
    log = HashChainedAuditLog(append_only_path=log_path)
    log.append(
        actor="alice",
        role=Role.BACKUP_ENGINEER,
        action="SIMULATE",
        resource="SCN001",
        outcome="ALLOWED",
    )
    log.append(
        actor="carol",
        role=Role.RECOVERY_APPROVER,
        action="APPROVE_RESTORE",
        resource="WL001",
        outcome="ALLOWED",
    )

    res = log.verify()
    assert res.valid is True
    assert res.checked_entries == 2

    # Reload from append-only file and verify
    reloaded = HashChainedAuditLog(append_only_path=log_path)
    assert reloaded.verify().valid is True

    # Tamper with an entry internally and confirm verify() catches it
    tampered = reloaded.entries[0].model_copy(update={"outcome": "DENIED"})
    reloaded._entries[0] = tampered
    tamper_res = reloaded.verify()
    assert tamper_res.valid is False
    assert bool(tamper_res) is False
    assert tamper_res.broken_at_seq == 0

    # Tamper directly on disk JSONL and confirm verify() catches it on reload
    raw_lines = log_path.read_text(encoding="utf-8").splitlines()
    raw_lines[1] = raw_lines[1].replace('"ALLOWED"', '"TAMPERED"')
    log_path.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")
    disk_reloaded = HashChainedAuditLog(append_only_path=log_path)
    disk_res = disk_reloaded.verify()
    assert disk_res.valid is False
    assert disk_res.broken_at_seq == 1


def test_additional_guardrail_and_adapter_edge_cases(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SIMULATION_ONLY", "true")
    bundle = load_all_datasets()
    assert verify_synthetic_watermark(bundle) == SYNTHETIC_WATERMARK

    backup_api = MockBackupPlatformAdapter(bundle=bundle)
    assert len(backup_api.list_scenarios()) == len(bundle.scenarios)
    assert backup_api.get_scenario("SCN001") is not None

    # Allow 'data-protection', block '/prod/'
    assert validate_synthetic_endpoint("http://localhost:8080/data-protection/v1")
    with pytest.raises(SyntheticAllowlistError):
        validate_synthetic_endpoint("http://localhost:8080/prod/v1")

    assert_non_production_target("TGT004-sandbox")
    with pytest.raises(SimulationOnlyViolationError):
        assert_non_production_target("prod-db-01")

    assert Permission.APPROVE_RESTORE in get_role_permissions(Role.RECOVERY_APPROVER)
    assert Permission.APPROVE_RESTORE not in get_role_permissions(Role.BACKUP_ENGINEER)
