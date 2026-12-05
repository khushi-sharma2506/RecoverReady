"""Technical and management reports from explainable simulation runs and plans."""

from __future__ import annotations

import html
import json
from typing import Any, Dict, List, Optional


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
        "rpo_met": plan.get("rpo_met"),
        "rto_met": plan.get("rto_met"),
        "data_loss_minutes": plan.get("data_loss_minutes"),
        "timing": timing,
        "reasons": plan.get("reasons") or [],
        "corrective_actions": plan.get("corrective_actions") or [],
        "recovery_sequence": plan.get("recovery_sequence") or [],
        "assumptions": plan.get("assumptions") or [],
        "reliability_score": plan.get("reliability_score"),
    }


def _summary(plan: dict, evidence: dict | None) -> dict:
    return {
        "status": plan["status"],
        "workload_id": plan["workload_id"],
        "scenario_id": plan["scenario_id"],
        "recovery_point": plan["selected_recovery_point_id"],
        "recovery_target": plan["target_id"],
        "rpo_met": plan["rpo_met"],
        "rto_met": plan["rto_met"],
        "data_loss_minutes": plan["data_loss_minutes"],
        "estimated_rto_minutes": plan["timing"].get("estimated_rto_minutes"),
        "reliability_score": plan.get("reliability_score"),
        "risks": (
            plan["reasons"]
            or ["No modeled blockers; perform a real exercise before production use."]
        )[:3],
        "corrective_actions": (
            plan["corrective_actions"]
            or ["Continue periodic controlled recovery tests."]
        )[:3],
        "controlled_restore_evidence": (
            evidence.get("all_passed", "Not run") if evidence else "Not run"
        ),
    }


def generate_reports(plan: dict, evidence: dict | None = None) -> dict:
    """Generate 6 report artifacts for a single workload plan (backwards-compatible)."""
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
        "## Recovery sequence\n\n"
        + " → ".join(plan["recovery_sequence"])
        + "\n\n"
        "## Risks\n\n"
        + "\n".join(f"- {r}" for r in summary["risks"])
        + "\n\n"
        "## Corrective actions\n\n"
        + "\n".join(f"- {a}" for a in summary["corrective_actions"])
        + "\n\n"
        "## Timing model\n\n```json\n"
        + json.dumps(plan["timing"], indent=2)
        + "\n```\n\n"
        "## Assumptions\n\n"
        + "\n".join(f"- {a}" for a in plan["assumptions"])
        + "\n\n"
        "## Controlled restore evidence\n\n```json\n"
        + json.dumps(evidence, indent=2)
        + "\n```\n"
    )
    management_md = (
        "# RecoverReady Management Summary\n\n"
        f"**{summary['status']}** — {summary['workload_id']} under {summary['scenario_id']}.\n\n"
        f"Data loss: {summary['data_loss_minutes']} minutes (RPO met: {summary['rpo_met']}). "
        f"Estimated recovery: {summary['estimated_rto_minutes']} minutes (RTO met: {summary['rto_met']}).\n\n"
        f"Recovery point: {summary['recovery_point'] or 'none'}; location: {summary['recovery_target'] or 'none'}.\n\n"
        + (f"Modeled reliability: {summary['reliability_score']['value']}/100 (readiness index, not a recovery probability).\n\n"
           if summary["reliability_score"] else "")
        + "## Risks\n\n"
        + "\n".join(f"- {r}" for r in summary["risks"])
        + "\n\n"
        "## Next actions\n\n"
        + "\n".join(f"- {a}" for a in summary["corrective_actions"])
        + "\n\n"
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
        + (f"<p>Modeled reliability: {html.escape(str(summary['reliability_score']['value']))}/100. "
           "This readiness index is not a recovery probability.</p>"
           if summary["reliability_score"] else "")
        + "<h2>Risks</h2><ul>"
        + "".join(f"<li>{html.escape(reason)}</li>" for reason in summary["risks"])
        + "</ul><h2>Next actions</h2><ul>"
        + "".join(f"<li>{html.escape(action)}</li>" for action in summary["corrective_actions"])
        + f"</ul><p>Synthetic controlled restores passed: {html.escape(str(summary['controlled_restore_evidence']))}.</p></html>"
    )
    technical_html = (
        "<!doctype html><html lang='en'><meta charset='utf-8'><title>RecoverReady Technical Report</title>"
        "<style>body{font:15px system-ui;max-width:950px;margin:2rem auto}pre{white-space:pre-wrap;word-break:break-word}</style>"
        "<h1>RecoverReady Technical Report</h1><pre>"
        + html.escape(json.dumps(technical, indent=2, default=str))
        + "</pre></html>"
    )
    return {
        "technical_json": technical,
        "technical_markdown": technical_md,
        "technical_html": technical_html,
        "management_json": summary,
        "management_markdown": management_md,
        "management_html": management_html,
    }


def generate_simulation_reports(
    simulation_result: Any,
    scenario: Any,
    report_plans: List[Dict[str, Any]],
    *,
    dependencies: Optional[List[Dict[str, Any]]] = None,
    evidence_list: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Generate full 15-section simulation reports in JSON, Markdown, and HTML."""
    res = _as_dict(simulation_result)
    scn = _as_dict(scenario)
    plans = res.get("workload_plans", [])
    evidence_items = [_as_dict(e) for e in (evidence_list or [])]

    verdict_counts: Dict[str, int] = {}
    for p in plans:
        v = str(p.get("verdict", "Unknown"))
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    rpo_table = [
        {
            "workload_id": p["workload_id"],
            "workload_name": p["workload_name"],
            "selected_recovery_point_id": p.get("selected_recovery_point_id"),
            "data_loss_minutes": p.get("rpo_estimated_minutes"),
            "rpo_objective_minutes": p.get("rpo_objective_minutes"),
            "rpo_verdict": p.get("rpo_verdict"),
        }
        for p in plans
    ]
    rto_table = [
        {
            "workload_id": p["workload_id"],
            "workload_name": p["workload_name"],
            "target_id": p.get("selected_target_id"),
            "wave": p.get("wave"),
            "rto_objective_minutes": p.get("rto_objective_minutes"),
            "rto_verdict": p.get("rto_verdict"),
            "breakdown": p.get("rto_breakdown"),
            "restore_start_minutes": p.get("restore_start_minutes"),
            "restore_finish_minutes": p.get("restore_finish_minutes"),
            "online_minutes": p.get("online_minutes"),
        }
        for p in plans
    ]

    sections = {
        "1_executive_summary": {
            "simulation_id": res["simulation_id"],
            "scenario_id": res["scenario_id"],
            "scenario_name": res.get("scenario_name") or scn.get("scenario_name"),
            "overall_verdict": res["overall_verdict"],
            "reliability_score": res.get("reliability_score"),
            "affected_workloads_count": len(plans),
            "verdict_breakdown": verdict_counts,
            "critical_path": res.get("critical_path", []),
            "critical_path_minutes": res.get("critical_path_minutes"),
            "bottleneck_summary": res.get("bottleneck_summary", ""),
            "simulation_only": True,
        },
        "2_scenario_description": {
            "scenario_id": scn.get("scenario_id"),
            "scenario_name": scn.get("scenario_name"),
            "scenario_type": scn.get("scenario_type"),
            "description": scn.get("description"),
            "incident_time": scn.get("incident_time"),
            "compromise_start_time": scn.get("compromise_start_time"),
            "unavailable_regions": scn.get("unavailable_regions", []),
            "unavailable_targets": scn.get("unavailable_targets", []),
            "required_target_type": scn.get("required_target_type"),
            "incident_details": res.get("incident_details", {}),
        },
        "3_incident_impact": {
            "affected_workloads": scn.get("affected_workloads", []),
            "blocked_workloads": [p["workload_id"] for p in plans if p.get("verdict") == "Blocked"],
            "failed_workloads": [p["workload_id"] for p in plans if p.get("verdict") == "Failed"],
            "at_risk_workloads": [p["workload_id"] for p in plans if p.get("verdict") == "At risk"],
            "met_workloads": [p["workload_id"] for p in plans if p.get("verdict") == "Met"],
            "indirect_impacts": res.get("indirect_impacts", []),
            "infrastructure_assessment": res.get("infrastructure_assessment", {}),
            "identity_assessment": res.get("identity_assessment", {}),
        },
        "4_affected_workloads": [
            {
                "workload_id": p["workload_id"],
                "workload_name": p["workload_name"],
                "wave": p["wave"],
                "verdict": p["verdict"],
                "reliability_score": p.get("reliability_score"),
                "blocker": p.get("blocker"),
                "explanation": p["explanation"],
            }
            for p in plans
        ],
        "5_backup_trust_assessment": [
            {
                "workload_id": p["workload_id"],
                "selected_recovery_point_id": p.get("selected_recovery_point_id"),
                "rejected_points": p.get("rejected_points", []),
            }
            for p in plans
        ],
        "6_recovery_point_selection": [
            {
                "workload_id": p["workload_id"],
                "selected_recovery_point_id": p.get("selected_recovery_point_id"),
                "selected_recovery_point_time": p.get("selected_recovery_point_time"),
                "blocker": p.get("blocker"),
                "restore_mode": p.get("restore_mode"),
                "restore_mode_reason": p.get("restore_mode_reason"),
                "full_restore_extra_minutes": p.get("full_restore_extra_minutes"),
                "validation_result": p.get("validation_result"),
                "validation_checks": p.get("validation_checks", []),
            }
            for p in plans
        ],
        "7_recovery_target_eligibility": [
            {
                "workload_id": p["workload_id"],
                "selected_target_id": p.get("selected_target_id"),
                "target_checks": p.get("target_checks", []),
            }
            for p in plans
        ],
        "8_dependency_analysis": {
            "recovery_waves": res.get("recovery_waves", {}),
            "circular_dependencies": res.get("circular_dependencies", []),
            "critical_path": res.get("critical_path", []),
            "critical_path_minutes": res.get("critical_path_minutes"),
            "edges": dependencies or [],
        },
        "9_recovery_schedule": res.get("target_utilization", []),
        "10_rpo_analysis": rpo_table,
        "11_rto_analysis": rto_table,
        "12_bottleneck_analysis": {
            "summary": res.get("bottleneck_summary", ""),
            "target_utilization": res.get("target_utilization", []),
            "per_workload_bottleneck": [
                {"workload_id": p["workload_id"], "bottleneck": p.get("bottleneck")}
                for p in plans
            ],
            "capacity_summary": res.get("capacity_summary", {}),
            "schedule_stats": res.get("schedule_stats", {}),
        },
        "13_what_if_recommendations": {
            "corrective_actions": res.get("corrective_actions", []),
            "comparison": res.get("comparison"),
        },
        "14_controlled_restore_evidence": evidence_items,
        "15_simulation_assumptions_and_limitations": {
            "simulation_only": True,
            "watermark": "RR-SYNTHETIC",
            "assumptions": res.get("assumptions", {}),
            "limitations": [
                "All calculations operate on synthetic data and modeled transfer/restore profiles.",
                "RTO estimates reflect modeled discrete-event contention, not live production timings.",
                "Controlled restores execute inside isolated temporary clean-room directories.",
            ],
        },
    }

    md_lines = [
        f"# RecoverReady Simulation Report — {res['simulation_id']}",
        "",
        f"**Scenario:** {scn.get('scenario_id')} — {scn.get('scenario_name')} | **Overall Verdict:** {res['overall_verdict']} | **Mode:** SIMULATION_ONLY (RR-SYNTHETIC)",
        "",
        "## 1. Executive Summary",
        f"- Affected workloads: {len(plans)} ({json.dumps(verdict_counts)})",
        f"- Critical path: {' -> '.join(res.get('critical_path', [])) or 'N/A'} ({res.get('critical_path_minutes')} min)",
        f"- Bottleneck: {res.get('bottleneck_summary', '')}",
        f"- Modeled reliability score: {(res.get('reliability_score') or {}).get('value', 'N/A')}/100 (readiness index, not a recovery probability)",
        "",
        "## 2. Scenario Description",
        f"- Type: `{scn.get('scenario_type')}` | Incident time: `{scn.get('incident_time')}`",
        f"- Unavailable regions: {scn.get('unavailable_regions', [])} | Unavailable targets: {scn.get('unavailable_targets', [])}",
        f"- Description: {scn.get('description')}",
        "",
        "## 3. Incident Impact & 4. Affected Workloads",
        "| Workload | Wave | Selected RP | Target | RPO (est/obj min) | RTO (est/obj min) | Reliability | Verdict |",
        "|---|---:|---|---|---:|---:|---:|---|",
    ]
    for p in plans:
        rto_tot = p.get("rto_breakdown", {}).get("total_minutes", 0.0)
        md_lines.append(
            f"| {p['workload_id']} ({p['workload_name']}) | {p['wave']} | "
            f"{p.get('selected_recovery_point_id') or 'None'} | {p.get('selected_target_id') or 'None'} | "
            f"{p.get('rpo_estimated_minutes') if p.get('rpo_estimated_minutes') is not None else 'N/A'} / "
            f"{p.get('rpo_objective_minutes') if p.get('rpo_objective_minutes') is not None else 'N/A'} | "
            f"{rto_tot} / {p.get('rto_objective_minutes') if p.get('rto_objective_minutes') is not None else 'N/A'} | "
            f"{(p.get('reliability_score') or {}).get('value', 'N/A')}/100 | **{p['verdict']}** |"
        )
    extended = {k: res.get(k) for k in ("incident_details", "infrastructure_assessment", "identity_assessment",
                                         "capacity_summary", "schedule_stats", "indirect_impacts") if res.get(k)}
    modes = [f"- **{p['workload_id']}**: restore {p.get('restore_mode') or 'full workload'}"
             + (f" ({p.get('restore_mode_reason')})" if p.get("restore_mode_reason") else "")
             + f"; validation {p.get('validation_result') or 'n/a'}" for p in plans]
    md_lines.extend(["", "### Restore mode and validation", *modes])
    if extended:
        md_lines.extend(["", "### Extended assessment", "```json", json.dumps(extended, indent=2, default=str), "```"])
    md_lines.extend(
        [
            "",
            "## 5. Backup Trust Assessment & 6. Recovery-Point Selection",
        ]
    )
    for p in plans:
        md_lines.append(f"- **{p['workload_id']}**: selected `{p.get('selected_recovery_point_id') or 'NONE'}` — {p['explanation']}")
    md_lines.extend(
        [
            "",
            "## 7. Recovery-Target Eligibility",
            "```json",
            json.dumps(sections["7_recovery_target_eligibility"], indent=2),
            "```",
            "",
            "## 8. Dependency Analysis & 9. Recovery Schedule",
            f"- Recovery waves: `{json.dumps(res.get('recovery_waves', {}))}`",
            f"- Circular dependencies: `{json.dumps(res.get('circular_dependencies', []))}`",
            "",
            "## 10. RPO Analysis & 11. RTO Analysis",
            "```json",
            json.dumps({"rpo": rpo_table, "rto": rto_table}, indent=2),
            "```",
            "",
            "## 12. Bottleneck Analysis",
            res.get("bottleneck_summary", ""),
            "",
            "## 13. What-If Recommendations",
        ]
    )
    for act in res.get("corrective_actions", []):
        md_lines.append(f"- {act}")
    if res.get("comparison"):
        md_lines.extend(["", "### Baseline comparison", "```json", json.dumps(res["comparison"], indent=2), "```"])
    md_lines.extend(
        [
            "",
            "## 14. Controlled Restore Evidence",
            "```json",
            json.dumps(evidence_items, indent=2, default=str),
            "```",
            "",
            "## 15. Simulation Assumptions and Limitations",
            "- Synthetic simulation only (`SIMULATION_ONLY=true`, watermark `RR-SYNTHETIC`).",
            "- Modeled RTO estimates distinguish P50/P90 uncertainty ranges from measured timings.",
        ]
    )
    technical_md = "\n".join(md_lines)

    rows_html = "".join(
        "<tr>"
        f"<td>{html.escape(p['workload_id'])} — {html.escape(p['workload_name'])}</td>"
        f"<td>{p['wave']}</td>"
        f"<td>{html.escape(str(p.get('selected_recovery_point_id') or 'None'))}</td>"
        f"<td>{html.escape(str(p.get('selected_target_id') or 'None'))}</td>"
        f"<td>{html.escape(str(p.get('rpo_estimated_minutes') or 'N/A'))} / {html.escape(str(p.get('rpo_objective_minutes') or 'N/A'))}</td>"
        f"<td>{html.escape(str(p.get('rto_breakdown', {}).get('total_minutes', 0.0)))} / {html.escape(str(p.get('rto_objective_minutes') or 'N/A'))}</td>"
        f"<td>{html.escape(str((p.get('reliability_score') or {}).get('value', 'N/A')))}/100</td>"
        f"<td>{html.escape(str(p.get('validation_result') or 'n/a'))}</td>"
        f"<td><strong>{html.escape(p['verdict'])}</strong></td>"
        "</tr>"
        for p in plans
    )
    actions_html = "".join(
        f"<li>{html.escape(a)}</li>" for a in res.get("corrective_actions", [])
    )
    technical_html = (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        f"<title>RecoverReady Report — {html.escape(res['simulation_id'])}</title>"
        "<style>body{font:14px system-ui,sans-serif;max-width:1100px;margin:2rem auto;color:#0f172a;line-height:1.45}"
        "table{width:100%;border-collapse:collapse;margin:1rem 0}th,td{border:1px solid #cbd5e1;padding:6px 8px;text-align:left}"
        "th{background:#f1f5f9}.badge{display:inline-block;padding:2px 8px;border-radius:4px;background:#e2e8f0;font-weight:600}</style>"
        f"<h1>RecoverReady Cyber Recovery Report — {html.escape(res['simulation_id'])}</h1>"
        f"<p><span class='badge'>{html.escape(res['overall_verdict'])}</span> "
        f"Scenario: <strong>{html.escape(str(scn.get('scenario_id')))} ({html.escape(str(scn.get('scenario_name')))})</strong> | "
        f"Mode: <code>SIMULATION_ONLY</code></p>"
        f"<h2>1. Executive Summary &amp; Bottleneck</h2><p>{html.escape(res.get('bottleneck_summary', ''))}</p>"
        f"<h2>2–4. Affected Workloads, RPO &amp; RTO</h2>"
        "<table><thead><tr><th>Workload</th><th>Wave</th><th>Recovery Point</th><th>Target</th>"
        "<th>RPO (est/obj min)</th><th>RTO (est/obj min)</th><th>Reliability</th><th>Verdict</th></tr></thead>"
        "<th>RPO (est/obj min)</th><th>RTO (est/obj min)</th><th>Validation</th><th>Verdict</th></tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
        f"<h2>13. Recommendations</h2><ul>{actions_html}</ul>"
        "<h2>15. Assumptions &amp; Full JSON Appendix</h2>"
        f"<pre>{html.escape(json.dumps(sections, indent=2, default=str))}</pre></html>"
    )

    # Keep this genuinely short: the detailed tables and evidence belong in the technical report.
    completed = [e for e in evidence_items if e.get("status") == "COMPLETED" and e.get("hash_match")]
    management = {
        "simulation_id": res["simulation_id"],
        "scenario_id": res["scenario_id"],
        "scenario_name": res.get("scenario_name") or scn.get("scenario_name"),
        "overall_verdict": res["overall_verdict"],
        "reliability_score": res.get("reliability_score"),
        "affected_workloads_count": len(plans),
        "verdict_breakdown": verdict_counts,
        "critical_path_minutes": res.get("critical_path_minutes"),
        "bottleneck_summary": res.get("bottleneck_summary", ""),
        "top_actions": list(res.get("corrective_actions", []))[:3],
        "validated_restores": len(completed),
        "comparison_summary": (res.get("comparison") or {}).get("summary"),
        "simulation_only": True,
    }
    counts = ", ".join(f"{name}: {count}" for name, count in verdict_counts.items()) or "No workloads"
    management_md = "\n".join([
        "# RecoverReady Management Summary",
        "",
        f"**{management['overall_verdict']}** | {management['scenario_name']} ({management['scenario_id']})",
        f"**Modeled reliability:** {(management['reliability_score'] or {}).get('value', 'N/A')}/100. This is a readiness index, not a recovery probability.",
        "",
        f"**Impact:** {management['affected_workloads_count']} workloads; {counts}.",
        f"**Critical path:** {management['critical_path_minutes']} minutes.",
        f"**Main bottleneck:** {management['bottleneck_summary']}",
        f"**Validated synthetic restores:** {management['validated_restores']}.",
        "",
        "## Next actions",
        *(f"- {action}" for action in management["top_actions"]),
        *(["", f"**What-if change:** {management['comparison_summary']}"] if management["comparison_summary"] else []),
        "",
        "*All timings are modeled estimates from synthetic data; no production restore was performed.*",
    ])
    management_html = (
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        f"<title>RecoverReady Management Summary - {html.escape(str(management['simulation_id']))}</title>"
        "<style>@page{size:A4;margin:14mm}body{font:15px system-ui,sans-serif;max-width:760px;"
        "margin:2rem auto;line-height:1.4;color:#0f172a}h1{font-size:1.5rem}h2{font-size:1.1rem}"
        "li{margin:.35rem 0}small{color:#475569}@media print{body{margin:0;font-size:11pt}}</style>"
        "<h1>RecoverReady Management Summary</h1>"
        f"<p><strong>{html.escape(str(management['overall_verdict']))}</strong> - "
        f"{html.escape(str(management['scenario_name']))} "
        f"({html.escape(str(management['scenario_id']))})</p>"
        f"<p><strong>Modeled reliability:</strong> {(management['reliability_score'] or {}).get('value', 'N/A')}/100. "
        "This readiness index is not a recovery probability.</p>"
        f"<p><strong>Impact:</strong> {management['affected_workloads_count']} workloads; "
        f"{html.escape(counts)}.<br><strong>Critical path:</strong> "
        f"{html.escape(str(management['critical_path_minutes']))} minutes.<br>"
        f"<strong>Main bottleneck:</strong> {html.escape(str(management['bottleneck_summary']))}<br>"
        f"<strong>Validated synthetic restores:</strong> {management['validated_restores']}.</p>"
        "<h2>Next actions</h2><ol>"
        + "".join(f"<li>{html.escape(str(action))}</li>" for action in management["top_actions"])
        + "</ol>"
        + (f"<p><strong>What-if change:</strong> {html.escape(str(management['comparison_summary']))}</p>"
           if management["comparison_summary"] else "")
        + "<small>All timings are modeled estimates from synthetic data; no production restore was performed.</small></html>"
    )

    return {
        "simulation_id": res["simulation_id"],
        "technical_json": {"sections": sections, "result": res, "workload_plans": report_plans},
        "technical_markdown": technical_md,
        "technical_html": technical_html,
        "management_json": management,
        "management_markdown": management_md,
        "management_html": management_html,
        "result": res,
    }
