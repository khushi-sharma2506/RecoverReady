// Shared rendering of a SimulationResult: verdict, objective-vs-estimate, deviations, reasons, evidence.
import {
  h, s, mount, card, badge, verdictBadge, trustBadge, callout, openDrawer, dataTable, chartTableToggle,
  fmtMinutes, fmtInt, fmt1, fmtGB, fmtDate, deviation, VERDICT_TONE, toneIcon, humanBlocker,
} from "../dom.js";
import { objectiveChart, timelineChart, componentBar, verdictDistribution, utilisationList, metricValues, componentsFor } from "../charts.js";

const VERDICT_RANK = { Blocked: 3, Failed: 2, "At risk": 1, Met: 0 };

/** Split the engine's explanation into readable sentences without breaking times like "18:03 UTC." */
export function sentences(text) {
  return String(text || "").split(/(?<=[.)])\s+(?=[A-Z])/).map((x) => x.trim()).filter(Boolean);
}

/** One-line "why" for tables: the cause, not a restatement of the numbers. */
export function shortReason(p) {
  if (p.verdict === "Met") return "Meets both objectives";
  if (p.blocker) return `${humanBlocker(p.blocker)}.`;
  const parts = [];
  if (p.rpo_verdict && p.rpo_verdict !== "Met") {
    const rej = p.rejected_points || [];
    if (rej.length) {
      const why = String(rej[0].reason || "").split(";")[0].replace(/^T\d+\s+[A-Z_]+:\s*/, "").replace(/\s*\(.*\)\s*$/, "");
      parts.push(`Skipped ${rej.length} newer point(s): ${why}`);
    } else {
      parts.push("Backups are too far apart for the RPO");
    }
  }
  if (p.rto_verdict && p.rto_verdict !== "Met" && p.bottleneck) parts.push(`Slowest stage: ${p.bottleneck}`);
  return parts.join(" · ") || sentences(p.explanation)[0] || "—";
}

function traceKind(line) {
  if (/^SKIP\b/.test(line)) return "skip";
  if (/^SELECT\b|TARGET CHOSEN|: eligible$/.test(line)) return "select";
  if (/rejected|BLOCK/i.test(line)) return "blocked";
  if (/ = /.test(line)) return "formula";
  return null;
}

function devCell(estimate, objective) {
  if (estimate == null) return h("span.muted", { text: "—" });
  const d = deviation(estimate, objective);
  return h("span", { class: d.over ? "dev-over" : "dev-under", text: d.over ? `+${fmtMinutes(estimate - objective)}` : `−${fmtMinutes(objective - estimate)}` });
}

/* ---------- workload drawer: the full explanation ---------- */

export function openPlanDrawer(p, result) {
  const rto = metricValues(p, "rto");
  const rpo = metricValues(p, "rpo");
  const rtoDev = deviation(rto.estimate, rto.objective);
  const rpoDev = deviation(rpo.estimate, rpo.objective);
  const measured = p.rto_breakdown?.measured_fields || [];

  const objectiveCard = (label, v, dev, extra) => h("div.card", { style: { padding: "14px" } },
    h("div.row", { style: { "justify-content": "space-between" } }, h("strong", { text: label }), verdictBadge(v.verdict)),
    h("dl.kv", { style: { "margin-top": "10px" } },
      h("dt", { text: "Objective" }), h("dd", { text: fmtMinutes(v.objective) }),
      h("dt", { text: "Modelled" }), h("dd", { text: v.estimate == null ? "Blocked" : fmtMinutes(v.estimate) }),
      ...(extra || []),
      h("dt", { text: "Deviation" }), h("dd", { class: dev.over ? "dev-over" : dev.over === false ? "dev-under" : null, text: dev.text })));

  const body = [
    h("div.row", null, verdictBadge(p.verdict, { lg: true }), h("span.chip", { text: `Wave ${p.wave}` }), p.selected_target_id ? h("span.chip", { text: `Target ${p.selected_target_id}` }) : null),
    p.blocker ? callout(sentences(p.explanation).slice(0, 2).join(" "), "danger", `${humanBlocker(p.blocker)}.`) : null,
    h("div.grid.grid-2", null,
      objectiveCard("Recovery point (RPO)", rpo, rpoDev, [h("dt", { text: "Restore from" }), h("dd", { text: p.selected_recovery_point_id ? `${p.selected_recovery_point_id} · ${fmtDate(p.selected_recovery_point_time)}` : "None usable" })]),
      objectiveCard("Recovery time (RTO)", rto, rtoDev, [h("dt", { text: "P50 / P90" }), h("dd", { text: rto.p50 ? `${fmtMinutes(rto.p50)} / ${fmtMinutes(rto.p90)}` : "—" })])),
    p.reliability_score ? h("section", null,
      h("h3", { text: `Modeled reliability: ${p.reliability_score.value}/100 · ${p.reliability_score.band}` }),
      h("p.small.muted", { text: `${p.reliability_score.explanation} This is a readiness index, not a measured probability.` }),
      h("dl.kv", null, (p.reliability_score.components || []).flatMap((c) => [
        h("dt", { text: c.name }), h("dd", { text: `${c.earned}/${c.possible} · ${c.basis}` }),
      ]))) : null,
    h("section", null, h("h3", { text: "Why this result" }), h("div.explain", null, sentences(p.explanation).map((x) => h("p", { text: x })))),
    h("section", null, h("h3", { text: "Where the recovery time goes" }), componentBar(p.rto_breakdown),
      h("p.small.muted", { style: { "margin-top": "8px" }, text: measured.length ? `Measured from backup history: ${measured.join(", ")}. Other stages use documented assumptions.` : "All stages use documented assumptions (see Assumptions below the results)." })),
    h("section", null, h("h3", { text: "Timing and resources" }),
      h("dl.kv", null,
        h("dt", { text: "Data restore" }), h("dd", { text: p.restore_start_minutes == null ? "Not scheduled" : `${fmtMinutes(p.restore_start_minutes)} → ${fmtMinutes(p.restore_finish_minutes)} after incident` }),
        h("dt", { text: "Online at" }), h("dd", { text: fmtMinutes(p.online_minutes) }),
        h("dt", { text: "Effective bandwidth" }), h("dd", { text: p.effective_bandwidth_mbps ? `${fmtInt(p.effective_bandwidth_mbps)} Mbps` : "—" }),
        h("dt", { text: "Transfer volume" }), h("dd", { text: fmtGB(p.transfer_volume_gb) }),
        h("dt", { text: "Capacity needed" }), h("dd", { text: fmtGB(p.required_capacity_gb) }),
        h("dt", { text: "Slowest stage" }), h("dd", { text: p.bottleneck || "—" }))),
    restoreSection(p),
    p.corrective_actions?.length ? h("section", null, h("h3", { text: "What would fix it" }), h("ol.list-actions", null, p.corrective_actions.map((a) => h("li", { text: a })))) : null,
    p.rejected_points?.length ? h("section", null, h("h3", { text: "Newer recovery points that were skipped" }),
      dataTable([
        { label: "Point", value: (r) => h("span.mono", { text: r.recovery_point_id }) },
        { label: "Created", value: (r) => fmtDate(r.created_time) },
        { label: "Trust", value: (r) => trustBadge(r.trust_state) },
        { label: "Reason", value: (r) => r.reason },
      ], p.rejected_points)) : null,
    p.target_checks?.length ? h("section", null, h("h3", { text: "Target eligibility" }),
      dataTable([
        { label: "Target", value: (r) => h("span.mono", { text: r.target_id }) },
        { label: "Eligible", value: (r) => (r.eligible ? badge("Eligible", "good") : badge("Rejected", "neutral")) },
        { label: "Needs / free", num: true, value: (r) => `${fmtGB(r.required_gb)} / ${fmtGB(r.available_gb)}` },
        { label: "Reasons", value: (r) => (r.reasons?.length ? r.reasons.join("; ") : "—") },
      ], p.target_checks)) : null,
    p.rule_trace?.length ? h("section", null, h("h3", { text: "Rule trace" }),
      h("ol.trace", null, p.rule_trace.map((line) => h("li", { dataset: traceKind(line) ? { kind: traceKind(line) } : {}, text: line })))) : null,
    h("p.small.muted", { text: `Simulation ${result.simulation_id} · inputs ${String(result.inputs_hash || "").slice(0, 12)} · modelled estimate on synthetic data` }),
  ];
  openDrawer(`${p.workload_id} · ${p.workload_name}`, ...body);
}

/* ---------- extended scenarios: restore mode, validation, infrastructure ---------- */

const RESULT_TONE = { PASSED: "good", FAILED: "critical", NOT_RUN: "neutral" };

function restoreSection(p) {
  const infra = p.infrastructure || {};
  const checks = p.validation_checks || [];
  if (!p.restore_mode && !checks.length && !Object.keys(infra).length) return null;
  return h("section", null, h("h3", { text: "Restore and validation" }),
    h("dl.kv", null,
      p.deleted_objects?.length ? [h("dt", { text: "Deleted" }), h("dd", { text: p.deleted_objects.join("; ") })] : null,
      p.restore_mode ? [h("dt", { text: "Restore mode" }), h("dd", { text: `${p.restore_mode}: ${p.restore_mode_reason || ""}` })] : null,
      p.full_restore_extra_minutes ? [h("dt", { text: "Cost of a full restore" }), h("dd", { text: `+${fmtMinutes(p.full_restore_extra_minutes)}` })] : null,
      p.validation_result ? [h("dt", { text: "Validation" }), h("dd", null, badge(p.validation_result, RESULT_TONE[p.validation_result] || "neutral"))] : null,
      infra.host ? [h("dt", { text: "Runs on" }), h("dd", { text: [infra.host, infra.cluster, ...(infra.racks || [])].filter(Boolean).join(" · ") })] : null,
      infra.rebuilt ? [h("dt", { text: "Rebuild" }), h("dd", { text: `provision ${fmtMinutes(infra.provision_minutes)}, start-up ${fmtMinutes(infra.startup_minutes)}` })] : null),
    checks.length ? dataTable([
      { label: "Check", value: (c) => c.check.replace(/_/g, " ") },
      { label: "Result", value: (c) => badge(c.result, RESULT_TONE[c.result] || "neutral") },
      { label: "Detail", value: (c) => c.detail },
    ], checks) : null);
}

function kvList(obj) {
  return h("dl.kv", null, Object.entries(obj)
    .filter(([, v]) => v != null && !(Array.isArray(v) && !v.length) && !(typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length))
    .flatMap(([k, v]) => [h("dt", { text: k.replace(/_/g, " ") }),
      h("dd", { class: typeof v === "object" ? "mono small" : null, text: typeof v === "object" ? JSON.stringify(v) : String(v) })]));
}

function extendedCard(result) {
  const blocks = [
    ["Incident", result.incident_details],
    ["Infrastructure", result.infrastructure_assessment],
    ["Identity and credentials", result.identity_assessment],
    ["Capacity", result.capacity_summary],
    ["Scheduling", result.schedule_stats],
  ].filter(([, v]) => v && Object.keys(v).length);
  const impacts = result.indirect_impacts || [];
  if (!blocks.length && !impacts.length) return null;
  return card("Extended assessment", "Incident inputs, infrastructure, identity, capacity and scheduling details behind these results.",
    h("div.stack", null,
      blocks.map(([title, v]) => h("details", null, h("summary", { style: { cursor: "pointer", "font-weight": "700" }, text: title }), kvList(v))),
      impacts.length ? h("details", null, h("summary", { style: { cursor: "pointer", "font-weight": "700" }, text: `Indirectly impacted workloads (${impacts.length})` }),
        dataTable([
          { label: "Workload", value: (i) => i.workload_id },
          { label: "Waits for", value: (i) => i.waits_for.join(", ") },
          { label: "Status", value: (i) => i.status },
          { label: "Available at", num: true, value: (i) => (i.available_at_minutes == null ? "—" : fmtMinutes(i.available_at_minutes)) },
        ], impacts)) : null));
}

/* ---------- the results view ---------- */

export function renderResults(result, { ref, navigate, compact = false } = {}) {
  const plans = result.workload_plans || [];
  const onSelect = (p) => openPlanDrawer(p, result);
  const tone = VERDICT_TONE[result.overall_verdict] || "neutral";
  const missed = plans.filter((p) => p.verdict !== "Met").length;
  const met = plans.length - missed;
  const blocked = plans.filter((p) => p.verdict === "Blocked");

  const worst = (metric) => plans
    .map((p) => ({ p, v: metricValues(p, metric) }))
    .filter((x) => x.v.estimate != null && x.v.objective)
    .sort((a, b) => b.v.estimate / b.v.objective - a.v.estimate / a.v.objective)[0];
  const wRto = worst("rto"), wRpo = worst("rpo");

  const headline = !plans.length ? "No workloads were modelled"
    : !missed ? `All ${plans.length} workloads meet RPO and RTO`
    : met === 0 ? `None of the ${plans.length} workloads meet their objectives`
    : `${missed} of ${plans.length} workloads miss an objective`;
  const banner = h("div.verdict-banner.rr-hero", { dataset: { tone } },
    h("div.rr-hero-top", null, verdictBadge(result.overall_verdict, { lg: true }), h("span.rr-scn", { text: result.scenario_name })),
    h("h2", { text: headline }),
    h("p", { text: compact || !missed ? (result.bottleneck_summary || "No shared bottleneck.") : "The overall verdict is the worst workload verdict. The shared bottleneck and the fixes are further down." }),
    h("div.rr-hero-foot", null,
      navigate ? h("div.row.rr-actions", null,
        h("button.btn.sm.gold", { type: "button", on: { click: () => navigate("reports", { sim: result.simulation_id }) } }, "Open report"),
        h("button.btn.sm", { type: "button", on: { click: () => navigate("what-if", { scenario: result.scenario_id, baseline: result.simulation_id }) } }, "Try a what-if")) : null,
      h("div.ids", null, h("span.mono", { text: result.simulation_id }), h("span", { text: `inputs ${String(result.inputs_hash || "").slice(0, 12)}` }))));

  const tiles = h("div.grid.grid-4", null,
    h("div.card.tile.accent", null, h("div.label", { text: "Meeting both objectives" }),
      h("div.value.tnum", null, h("span", { dataset: { countTo: String(met) }, text: String(met) }), h("small", { text: `of ${plans.length}` })),
      h("div.foot", { text: blocked.length ? `${blocked.length} blocked outright` : "No workload is blocked" })),
    h("div.card.tile", null, h("div.label", { text: "Critical path to full recovery" }),
      h("div.value.tnum", { text: fmtMinutes(result.critical_path_minutes) }),
      h("div.foot", { text: result.critical_path?.length ? result.critical_path.join(" → ") : "—" })),
    h("div.card.tile", null, h("div.label", { text: "Largest RTO overrun" }),
      h("div.value.tnum", { text: wRto ? (wRto.v.estimate > wRto.v.objective ? `${fmt1(wRto.v.estimate / wRto.v.objective)}×` : "None") : "—" }),
      h("div.foot", { text: wRto ? `${wRto.p.workload_id}: ${fmtMinutes(wRto.v.estimate)} vs ${fmtMinutes(wRto.v.objective)} objective` : "No scheduled workloads" })),
    h("div.card.tile", null, h("div.label", { text: "Largest data-loss exposure" }),
      h("div.value.tnum", { text: wRpo ? fmtMinutes(wRpo.v.estimate) : "—" }),
      h("div.foot", { text: wRpo ? `${wRpo.p.workload_id} against a ${fmtMinutes(wRpo.v.objective)} RPO` : "No usable recovery point" })));

  const reliability = result.reliability_score;
  const reliabilityCard = reliability ? card("Modeled reliability score", "A transparent readiness index, not a measured recovery probability.",
    h("div.row", null,
      h("strong.value.tnum", { text: `${reliability.value}/100` }),
      h("span.chip", { text: reliability.band }),
      h("p.small.muted", { text: reliability.explanation }))) : null;

  const cycles = result.circular_dependencies || [];
  const mix = card("Verdict mix", "Overall verdict is the worst workload verdict.", h("div.stack", null,
    verdictDistribution(plans),
    cycles.length ? callout(cycles.map((c) => c.join(" → ")).join("; "), "danger", "Circular dependency:") : null));

  /* objective vs estimate: chart/table, sort, and (unless locked to one metric) an RTO/RPO switch */
  const sortPlans = (sortBy, metric) => {
    const list = [...plans];
    if (sortBy === "overrun") {
      list.sort((a, b) => {
        const va = metricValues(a, metric), vb = metricValues(b, metric);
        const ra = va.estimate == null ? Infinity : va.estimate / va.objective;
        const rb = vb.estimate == null ? Infinity : vb.estimate / vb.objective;
        return rb - ra;
      });
    } else if (sortBy === "wave") list.sort((a, b) => a.wave - b.wave || a.workload_id.localeCompare(b.workload_id));
    else list.sort((a, b) => a.workload_id.localeCompare(b.workload_id));
    return list;
  };
  const buildObjectives = (initial, locked, title, sub) => {
    let metric = initial;
    let sortBy = "overrun";
    const objTable = () => dataTable([
      { label: "Workload", value: (p) => h("div.cell-name", null, h("strong", { text: p.workload_id }), h("span", { text: p.workload_name })) },
      { label: "Objective", num: true, value: (p) => fmtMinutes(metricValues(p, metric).objective) },
      { label: "Modelled", num: true, value: (p) => { const v = metricValues(p, metric); return v.estimate == null ? "Blocked" : fmtMinutes(v.estimate); } },
      ...(metric === "rto" ? [{ label: "P50 / P90", num: true, value: (p) => (p.verdict === "Blocked" ? "—" : `${fmtMinutes(p.rto_breakdown.p50_minutes)} / ${fmtMinutes(p.rto_breakdown.p90_minutes)}`) }] : []),
      { label: "Deviation", num: true, value: (p) => { const v = metricValues(p, metric); return devCell(v.estimate, v.objective); } },
      { label: "Verdict", value: (p) => verdictBadge(metricValues(p, metric).verdict) },
    ], sortPlans(sortBy, metric), { onRowClick: onSelect, caption: `${metric.toUpperCase()} objective versus modelled` });
    const objView = chartTableToggle(() => objectiveChart(sortPlans(sortBy, metric), metric, { onSelect }), objTable);
    const metricSwitch = locked ? null : h("div.segmented", { role: "group", "aria-label": "Metric" },
      ["rto", "rpo"].map((m) => h("button", { type: "button", "aria-pressed": String(m === metric), text: m.toUpperCase(),
        on: { click: (e) => { metric = m; for (const b of e.target.parentNode.children) b.setAttribute("aria-pressed", String(b === e.target)); objView.redraw(); } } })));
    const sortSelect = h("select.select", { "aria-label": locked ? `Sort ${metric.toUpperCase()}` : "Sort", style: { width: "auto", height: "32px" },
      on: { change: (e) => { sortBy = e.target.value; objView.redraw(); } } },
      h("option", { value: "overrun", text: "Largest deviation first" }), h("option", { value: "wave", text: "By recovery wave" }), h("option", { value: "id", text: "By workload" }));
    return card(title, sub, objView.body, [metricSwitch, sortSelect, objView.toggle]);
  };
  const objSub = "Black tick = objective. Dot = modelled result. The line between them is the deviation.";
  const objectives = buildObjectives("rto", false, "Objectives versus modelled results", objSub);

  /* timeline */
  const tlTable = () => dataTable([
    { label: "Workload", value: (p) => p.workload_id },
    { label: "Wave", num: true, value: (p) => p.wave },
    ...componentsFor(plans).map((c) => ({ label: c.label, num: true, value: (p) => (p.verdict === "Blocked" ? "—" : fmtMinutes(p.rto_breakdown[c.key])) })),
    { label: "Online at", num: true, value: (p) => fmtMinutes(p.online_minutes) },
    { label: "RTO objective", num: true, value: (p) => fmtMinutes(p.rto_objective_minutes) },
  ], plans, { onRowClick: onSelect, caption: "Recovery timeline" });
  const tlView = chartTableToggle(() => timelineChart(plans, { onSelect }), tlTable);
  const timeline = card("Recovery timeline", "Each bar is one workload's path from incident to online, split into stages.", tlView.body, tlView.toggle);

  /* main results table with filter + search */
  let filter = "all";
  let query = "";
  const tableHost = h("div");
  const drawTable = () => {
    const q = query.trim().toLowerCase();
    const rows = plans
      .filter((p) => filter === "all" || p.verdict === filter)
      .filter((p) => !q || `${p.workload_id} ${p.workload_name}`.toLowerCase().includes(q))
      .sort((a, b) => VERDICT_RANK[b.verdict] - VERDICT_RANK[a.verdict] || a.wave - b.wave);
    mount(tableHost, rows.length ? dataTable([
      { label: "Workload", value: (p) => h("div.cell-name", null, h("strong", { text: p.workload_id }), h("span", { text: p.workload_name })) },
      { label: "Verdict", value: (p) => verdictBadge(p.verdict) },
      { label: "RPO objective", num: true, value: (p) => fmtMinutes(p.rpo_objective_minutes) },
      { label: "RPO modelled", num: true, value: (p) => (p.rpo_estimated_minutes == null ? "—" : fmtMinutes(p.rpo_estimated_minutes)) },
      { label: "RPO deviation", num: true, value: (p) => devCell(p.rpo_estimated_minutes, p.rpo_objective_minutes) },
      { label: "RTO objective", num: true, value: (p) => fmtMinutes(p.rto_objective_minutes) },
      { label: "RTO modelled", num: true, value: (p) => (p.verdict === "Blocked" ? "Blocked" : fmtMinutes(p.rto_breakdown.total_minutes)) },
      { label: "RTO deviation", num: true, value: (p) => devCell(p.verdict === "Blocked" ? null : p.rto_breakdown.total_minutes, p.rto_objective_minutes) },
      { label: "Why", value: (p) => h("span.small.why", { text: shortReason(p) }) },
    ], rows, { onRowClick: onSelect, caption: "Workload results" }) : h("p.muted", { text: "No workloads match this filter." }));
  };
  const filterBtns = h("div.segmented", { role: "group", "aria-label": "Filter by verdict" },
    ["all", "Blocked", "Failed", "At risk", "Met"].map((f) => h("button", { type: "button", "aria-pressed": String(f === filter),
      text: f === "all" ? `All ${plans.length}` : `${f} ${plans.filter((p) => p.verdict === f).length}`,
      on: { click: (e) => { filter = f; for (const b of e.target.parentNode.children) b.setAttribute("aria-pressed", String(b === e.target)); drawTable(); } } })));
  const search = h("input.input", { type: "search", placeholder: "Find workload", "aria-label": "Find workload", style: { width: "180px", height: "32px" },
    on: { input: (e) => { query = e.target.value; drawTable(); } } });
  drawTable();
  const table = card("Workload results", "Select a row for the full explanation, rule trace and fixes.", tableHost, [filterBtns, search]);

  /* waves + target load */
  const waves = Object.entries(result.recovery_waves || {}).sort((a, b) => Number(a[0]) - Number(b[0]));
  const byId = Object.fromEntries(plans.map((p) => [p.workload_id, p]));
  const waveStrip = h("div.wave-strip", null, waves.map(([w, ids]) => h("div.wave", null, h("h4", { text: `Wave ${w}` }),
    ids.map((id) => {
      const p = byId[id];
      const item = h("button.item", { type: "button", style: { width: "100%", cursor: "pointer", "text-align": "left" }, on: { click: () => p && onSelect(p) } },
        h("span", null, h("strong", { text: id }), " ", h("span.small.muted", { text: p?.workload_name || "" })),
        p ? toneIconBadge(p.verdict) : null);
      return item;
    }))));
  const util = (result.target_utilization || []).filter((t) => t.assigned_workloads?.length || t.used_by_run_gb);
  const lower = h("div.grid.grid-2", null,
    card("Recovery waves", "Prerequisites recover before the workloads that need them.", waveStrip),
    card("Target load", "Capacity used by this run and time each target is busy.", util.length ? utilisationList(util) : h("p.muted", { text: "No target was used: every workload is blocked." })));

  const actions = result.corrective_actions || [];
  const actionItem = (a) => {
    const m = /^(WL\d+):\s*([\s\S]*)$/.exec(a);
    return m ? h("li", null, h("strong.mono", { text: `${m[1]} ` }), m[2]) : h("li", { text: a });
  };
  const fixes = card("Bottleneck and corrective actions", null, h("div.stack", null,
    callout(result.bottleneck_summary || "No shared bottleneck.", "info", "Bottleneck:"),
    actions.length ? h("ol.list-actions", null, actions.map(actionItem)) : h("p.muted", { text: "No corrective action needed." })));

  const assumptions = h("details.card", null,
    h("summary", { style: { cursor: "pointer", "font-weight": "700" }, text: "Assumptions used (A0–A23)" }),
    h("p.small.muted", { style: { margin: "8px 0 12px" }, text: "Every modelled number traces back to these documented defaults or to measured backup history." }),
    h("dl.kv", null, Object.entries(result.assumptions || {}).flatMap(([k, v]) => [h("dt", { class: "mono", text: k }), h("dd", { class: "mono", text: typeof v === "object" ? JSON.stringify(v) : String(v) })])));

  const root = h("div.stack.rr-results", null,
    banner, reliabilityCard, tiles,
    compact ? null : mix,
    objectives,
    table,
    compact ? null : timeline,
    compact ? null : lower,
    compact ? null : fixes,
    compact ? null : extendedCard(result),
    compact ? null : assumptions);
  countUp(root);
  return root;
}

/** Tween the headline count once; the final value is already in the DOM, so nothing is lost if this is skipped. */
function countUp(root) {
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  for (const el of root.querySelectorAll("[data-count-to]")) {
    const to = Number(el.dataset.countTo);
    if (!Number.isFinite(to) || to < 1) continue;
    const t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / 700);
      el.textContent = String(Math.round(to * (1 - (1 - k) ** 3)));
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
}

function toneIconBadge(verdict) {
  const tone = VERDICT_TONE[verdict] || "neutral";
  return h("span.badge", { dataset: { tone }, title: verdict }, toneIcon(tone), verdict);
}

export { VERDICT_RANK };
