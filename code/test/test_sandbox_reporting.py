"""Person 4 tests: restore proof and report generation, with no network needed."""

import json

from src.reporting import generate_reports
from src.sandbox import run_controlled_restores


PLAN = {
    "status": "AT_RISK", "workload_id": "WL001", "scenario_id": "SCN001",
    "selected_recovery_point_id": "RP00002", "target_id": "TGT004",
    "rpo_met": False, "rto_met": True, "data_loss_minutes": 1440.0,
    "timing": {"estimated_rto_minutes": 55.0},
    "reasons": ["RPO exceeded"],
    "corrective_actions": ["Increase backup frequency"],
    "recovery_sequence": ["WL009", "WL001"],
    "assumptions": ["Synthetic simulation only"],
}


def test_file_and_db_restore_evidence(tmp_path):
    evidence = run_controlled_restores(tmp_path)
    assert evidence["all_passed"]
    assert evidence["file_share"]["expected_file_count"] == 3
    assert evidence["file_share"]["source_sha256_manifest"] == evidence["file_share"]["sha256_manifest"]
    assert evidence["file_share"]["sha256_manifest"] == evidence["file_share"]["restored_sha256_manifest"]
    assert evidence["database"]["expected_row_count"] == evidence["database"]["restored_row_count"] == 3
    assert evidence["database"]["expected_rows_sha256"] == evidence["database"]["restored_rows_sha256"]
    assert evidence["file_share"]["duration_ms"] >= 0
    assert evidence["database"]["duration_ms"] >= 0
    assert json.loads((tmp_path / "controlled_restores.json").read_text())["all_passed"]


def test_reports_have_six_formats_and_evidence():
    evidence = run_controlled_restores()
    reports = generate_reports(PLAN, evidence)
    assert set(reports) == {
        "technical_json", "technical_markdown", "technical_html",
        "management_json", "management_markdown", "management_html",
    }
    assert reports["technical_json"]["plan"] == PLAN
    assert reports["technical_json"]["controlled_restores"]["all_passed"]
    assert reports["management_json"]["corrective_actions"] == ["Increase backup frequency"]
    assert "RPO exceeded" in reports["management_markdown"]
    assert "<html" in reports["management_html"]


def test_report_escapes_user_controlled_text():
    plan = {**PLAN, "reasons": ["<script>alert(1)</script>"], "data_loss_minutes": "<b>bad</b>"}
    html = generate_reports(plan)["management_html"]
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<b>bad</b>" not in html
