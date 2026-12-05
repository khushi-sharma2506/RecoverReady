"""Technical and management reports from an explainable plan."""

import html
import json
from typing import Any


def _as_dict(value: Any) -> dict:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return value
    raise TypeError("plan and evidence must be dictionaries or Pydantic models")


def _normalized(plan: dict) -> dict:
    """Accept the shared plan schema while tolerating absent optional fields."""
    timing = plan.get("timing") or {}
    return {
        "status": str(plan.get("status", "UNKNOWN")),
        "workload_id": str(plan.get("workload_id", "UNKNOWN")),
        "scenario_id": str(plan.get("scenario_id", "UNKNOWN")),
        "selected_recovery_point_id": plan.get("selected_recovery_point_id"),
        "target_id": plan.get("target_id"),
        "rpo_met": plan.get("rpo_met"), "rto_met": plan.get("rto_met"),
        "data_loss_minutes": plan.get("data_loss_minutes"),
        "timing": timing,
        "reasons": plan.get("reasons") or [],
        "corrective_actions": plan.get("corrective_actions") or [],
        "recovery_sequence": plan.get("recovery_sequence") or [],
        "assumptions": plan.get("assumptions") or [],
    }


def _summary(plan: dict, evidence: dict | None) -> dict:
    return {
        "status": plan["status"], "workload_id": plan["workload_id"],
        "scenario_id": plan["scenario_id"], "recovery_point": plan["selected_recovery_point_id"],
        "recovery_target": plan["target_id"], "rpo_met": plan["rpo_met"],
        "rto_met": plan["rto_met"], "data_loss_minutes": plan["data_loss_minutes"],
        "estimated_rto_minutes": plan["timing"].get("estimated_rto_minutes"),
        "risks": (plan["reasons"] or ["No modeled blockers; perform a real exercise before production use."])[:3],
        "corrective_actions": (plan["corrective_actions"] or ["Continue periodic controlled recovery tests."])[:3],
        "controlled_restore_evidence": evidence.get("all_passed", "Not run") if evidence else "Not run",
    }


def generate_reports(plan: dict, evidence: dict | None = None) -> dict:
    original_plan = _as_dict(plan)
    evidence = _as_dict(evidence) if evidence is not None else None
    plan = _normalized(original_plan)
    summary = _summary(plan, evidence)
    technical = {"plan": original_plan, "controlled_restores": evidence}
    technical_md = (
        "# RecoverReady Technical Report\n\n"
        f"Status: **{plan['status']}** | Workload: {plan['workload_id']} | Scenario: {plan['scenario_id']}\n\n"
        f"Recovery point: {plan['selected_recovery_point_id'] or 'none'}; target: {plan['target_id'] or 'none'}\n\n"
        f"RPO met: {plan['rpo_met']}; RTO met: {plan['rto_met']}\n\n"
        "## Recovery sequence\n\n" + " → ".join(plan["recovery_sequence"]) + "\n\n"
        "## Risks\n\n" + "\n".join(f"- {r}" for r in summary["risks"]) + "\n\n"
        "## Corrective actions\n\n" + "\n".join(f"- {a}" for a in summary["corrective_actions"]) + "\n\n"
        "## Timing model\n\n```json\n" + json.dumps(plan["timing"], indent=2) + "\n```\n\n"
        "## Assumptions\n\n" + "\n".join(f"- {a}" for a in plan["assumptions"]) + "\n\n"
        "## Controlled restore evidence\n\n```json\n" + json.dumps(evidence, indent=2) + "\n```\n"
    )
    management_md = (
        "# RecoverReady Management Summary\n\n"
        f"**{summary['status']}** — {summary['workload_id']} under {summary['scenario_id']}.\n\n"
        f"Data loss: {summary['data_loss_minutes']} minutes (RPO met: {summary['rpo_met']}). "
        f"Estimated recovery: {summary['estimated_rto_minutes']} minutes (RTO met: {summary['rto_met']}).\n\n"
        f"Recovery point: {summary['recovery_point'] or 'none'}; location: {summary['recovery_target'] or 'none'}.\n\n"
        "## Risks\n\n" + "\n".join(f"- {r}" for r in summary["risks"]) + "\n\n"
        "## Next actions\n\n" + "\n".join(f"- {a}" for a in summary["corrective_actions"]) + "\n\n"
        f"Synthetic controlled restores passed: {summary['controlled_restore_evidence']}.\n"
    )
    management_html = (
        "<!doctype html><html lang='en'><meta charset='utf-8'><title>RecoverReady Management Summary</title>"
        "<style>body{font:15px system-ui;max-width:800px;margin:2rem auto;line-height:1.35}"
        "h1{font-size:1.5rem}strong{font-size:1.2rem}"
        "@page{size:A4;margin:12mm}@media print{body{margin:0;font-size:11pt}h2{font-size:13pt}}</style>"
        f"<h1>RecoverReady Management Summary</h1><p><strong>{html.escape(summary['status'])}</strong> — "
        f"{html.escape(summary['workload_id'])} under {html.escape(summary['scenario_id'])}</p>"
        f"<p>Data loss: {html.escape(str(summary['data_loss_minutes']))} minutes. "
        f"Estimated recovery: {html.escape(str(summary['estimated_rto_minutes']))} minutes.</p>"
        f"<p>RPO met: {html.escape(str(summary['rpo_met']))}; "
        f"RTO met: {html.escape(str(summary['rto_met']))}. "
        f"Recovery point: {html.escape(str(summary['recovery_point']))}; target: {html.escape(str(summary['recovery_target']))}.</p>"
        "<h2>Risks</h2><ul>"
        + "".join(f"<li>{html.escape(reason)}</li>" for reason in summary["risks"])
        + "</ul><h2>Next actions</h2><ul>"
        + "".join(f"<li>{html.escape(action)}</li>" for action in summary["corrective_actions"])
        + f"</ul><p>Synthetic controlled restores passed: {html.escape(str(summary['controlled_restore_evidence']))}.</p></html>"
    )
    technical_html = (
        "<!doctype html><html lang='en'><meta charset='utf-8'><title>RecoverReady Technical Report</title>"
        "<style>body{font:15px system-ui;max-width:950px;margin:2rem auto}pre{white-space:pre-wrap;word-break:break-word}</style>"
        "<h1>RecoverReady Technical Report</h1><pre>"
        + html.escape(json.dumps(technical, indent=2, default=str)) + "</pre></html>"
    )
    return {
        "technical_json": technical, "technical_markdown": technical_md, "technical_html": technical_html,
        "management_json": summary, "management_markdown": management_md,
        "management_html": management_html,
    }
