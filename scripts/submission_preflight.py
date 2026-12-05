"""Automated RecoverReady submission preflight validator.

Runs structural, dataset, scenario-coverage, API smoke, reporting, and guardrail checks,
writing artifacts/reports/preflight.json and artifacts/reports/preflight.md.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
CODE_DIR = REPO_ROOT / "code"
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from fastapi.testclient import TestClient  # noqa: E402
import src.api.routes as api_routes  # noqa: E402
from src.adapters import EXPECTED_DATASET_FILES, load_all_datasets, load_extended_scenarios  # noqa: E402
from src.main import app  # noqa: E402
from src.models import Role  # noqa: E402


def run_preflight() -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def record(name: str, passed: bool, detail: str, mandatory: bool = True) -> None:
        checks.append(
            {
                "name": name,
                "passed": passed,
                "mandatory": mandatory,
                "detail": detail,
            }
        )

    # 1. Required repository files
    required_files = [
        "README.md",
        "Dockerfile",
        ".env.example",
        "submission.yaml",
        "code/requirements.txt",
        "code/src/main.py",
        "code/src/models.py",
        "code/src/api/routes.py",
        "code/src/persistence.py",
        "code/src/ui/index.html",
        "code/src/ui/assets/css/app.css",
        "code/src/ui/assets/js/main.js",
        "docs/SCENARIO_CATALOG.md",
        "docs/FINAL_AUDIT.md",
        "docs/Data and FAQs/data.zip",
        "artifacts/arch/architecture.svg",
        "artifacts/evidence/controlled_restores.json",
    ]
    missing = [f for f in required_files if not (REPO_ROOT / f).is_file()]
    record("required_files", len(missing) == 0, "All present" if not missing else f"Missing: {missing}")

    # 2. Placeholders removed
    placeholder_hits = []
    for f, marker in [
        ("README.md", "Replace this whole README"),
        ("Dockerfile", "HACKATHON-PLACEHOLDER"),
        ("code/src/README.md", "Delete this file"),
        ("code/test/README.md", "Delete this file"),
    ]:
        p = REPO_ROOT / f
        if p.is_file() and marker in p.read_text(encoding="utf-8", errors="replace"):
            placeholder_hits.append(f)
    record("no_code_placeholders", len(placeholder_hits) == 0, "Clean" if not placeholder_hits else f"Placeholders in: {placeholder_hits}")

    # 3. Advisory manual submission items (non-blocking warnings for preflight exit code or explicit report)
    demo_text = (REPO_ROOT / "artifacts/demo/DEMO.md").read_text(encoding="utf-8", errors="replace")
    has_demo_url = "<PASTE-YOUR-LINK-HERE>" not in demo_text
    record("demo_video_link", has_demo_url, "Demo URL set" if has_demo_url else "Manual step pending: paste demo URL into artifacts/demo/DEMO.md", mandatory=False)

    pptx_present = any((REPO_ROOT / "docs").glob("CodeItOn_LT_Demo_*.pptx"))
    record("presentation_deck", pptx_present, "Deck present" if pptx_present else "Manual step pending: create docs/CodeItOn_LT_Demo_UC02_Team06_2026.pptx", mandatory=False)

    # 4. Datasets & scenarios
    bundle = load_all_datasets()
    extended = load_extended_scenarios()
    record(
        "organiser_datasets",
        len(bundle.workloads) == 20 and len(bundle.scenarios) == 5 and len(EXPECTED_DATASET_FILES) == 7,
        f"{len(bundle.workloads)} workloads, {len(bundle.recovery_points)} RPs, {len(bundle.scenarios)} organiser scenarios",
    )
    record(
        "extended_scenarios",
        len(extended) == 6,
        f"{len(bundle.scenarios)} organiser + {len(extended)} extended packs = {len(bundle.scenarios) + len(extended)} scenarios",
    )

    # 5. Live API smoke checks across all 11 scenarios + restore + reports + audit
    with tempfile.TemporaryDirectory(prefix="rr-preflight-") as tmp:
        import os

        os.environ["RECOVERREADY_DB_PATH"] = str(Path(tmp) / "preflight.db")
        api_routes._STORE = None
        api_routes._AUDIT_LOG = None
        client = TestClient(app)

        health = client.get("/health")
        record("api_health", health.status_code == 200 and health.json().get("simulation_only") is True, str(health.json()))

        scns = client.get("/api/v1/scenarios?include_extended=true")
        record("api_scenarios_catalog", scns.status_code == 200 and scns.json()["total"] == 11, f"total={scns.json().get('total')}")

        sim_failures = []
        last_sim_id = None
        scn002_sim_id = None
        for sid in [s.scenario_id for s in bundle.scenarios] + [s.scenario_id for s in extended]:
            r = client.post("/api/v1/simulate", json={"scenario_id": sid, "seed": 42})
            if r.status_code != 200 or not r.json().get("plausibility_passed"):
                sim_failures.append(f"{sid}: status={r.status_code}")
            else:
                last_sim_id = r.json()["simulation_id"]
                if sid == "SCN002":
                    scn002_sim_id = last_sim_id
        record("simulate_all_11_scenarios", len(sim_failures) == 0, "All 11 scenarios simulated & plausibility-verified" if not sim_failures else f"Failures: {sim_failures}")

        rep = client.get(f"/api/v1/reports/{last_sim_id}/json") if last_sim_id else None
        record("report_generation", rep is not None and rep.status_code == 200 and len(rep.json().get("sections", {})) == 15, f"sections={len(rep.json().get('sections', {})) if rep else 0}")
        management = client.get(f"/api/v1/reports/{last_sim_id}/management/markdown") if last_sim_id else None
        record(
            "one_page_management_summary",
            management is not None and management.status_code == 200
            and "Management Summary" in management.text and len(management.text) < 2500,
            f"characters={len(management.text) if management else 0}",
        )

        rst = client.post(
            "/api/v1/restore",
            json={
                "workload_id": "WL001",
                "recovery_point_id": "RP00001",
                "target_id": "TGT003",
                "requested_by": "preflight-eng",
                "approved_by": "preflight-approver",
                "role": Role.BACKUP_ENGINEER.value,
                "scenario_id": "SCN002",
            },
        )
        record("controlled_restore_smoke", rst.status_code == 200 and rst.json().get("hash_match") is True, f"status={rst.json().get('status')}, hash_match={rst.json().get('hash_match')}")
        evidence_report = client.get(f"/api/v1/reports/{scn002_sim_id}/json") if scn002_sim_id else None
        evidence_items = (
            evidence_report.json().get("sections", {}).get("14_controlled_restore_evidence", [])
            if evidence_report is not None and evidence_report.status_code == 200 else []
        )
        record(
            "restore_evidence_in_report",
            rst.status_code == 200 and any(
                item.get("restore_id") == rst.json().get("restore_id") for item in evidence_items
            ),
            f"evidence_items={len(evidence_items)}",
        )

        aud = client.get("/api/v1/audit/verify")
        record("audit_chain_verify", aud.status_code == 200 and aud.json().get("valid") is True, str(aud.json()))

        api_routes._STORE = None
        api_routes._AUDIT_LOG = None

    mandatory_failed = [c for c in checks if c["mandatory"] and not c["passed"]]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": len(mandatory_failed) == 0,
        "mandatory_passed": sum(1 for c in checks if c["mandatory"] and c["passed"]),
        "mandatory_total": sum(1 for c in checks if c["mandatory"]),
        "advisory_warnings": [c["name"] for c in checks if not c["mandatory"] and not c["passed"]],
        "checks": checks,
    }

    out_dir = REPO_ROOT / "artifacts" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "preflight.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    md_lines = [
        "# RecoverReady Submission Preflight Report",
        "",
        f"Generated: `{report['generated_at']}` | Mandatory Passed: **{report['mandatory_passed']}/{report['mandatory_total']}**",
        "",
        "| Check | Mandatory | Status | Detail |",
        "|---|---|---|---|",
    ]
    for c in checks:
        status = "PASS" if c["passed"] else ("FAIL" if c["mandatory"] else "WARN")
        md_lines.append(f"| `{c['name']}` | {c['mandatory']} | **{status}** | {c['detail']} |")
    (out_dir / "preflight.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    result = run_preflight()
    print(json.dumps({"passed": result["passed"], "mandatory": f"{result['mandatory_passed']}/{result['mandatory_total']}", "advisory_warnings": result["advisory_warnings"]}, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
