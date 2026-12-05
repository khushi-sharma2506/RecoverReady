// Estate overview: inventory, policy exposure against RPO, targets, duties by role, recent runs.
import { api, items } from "../api.js";
import { state, ROLE_LABEL } from "../state.js";
import { h, mount, pageHead, card, dataTable, chartTableToggle, badge, verdictBadge, openDrawer, tabs, countUp, fmtMinutes, fmtInt, fmt1, fmtGB, fmtDate, deviation, emptyState } from "../dom.js";
import { objectiveChart } from "../charts.js";
import { scenarioPicker } from "./simulate.js";

export const title = "Estate overview";

const PERMISSION_LABEL = {
  view_inventory: "View inventory",
  view_reports: "View reports",
  view_audit_log: "View audit trail",
  run_simulation: "Run simulations",
  run_what_if: "Run what-if analysis",
  request_restore: "Request a controlled restore",
  approve_restore: "Approve a controlled restore",
  execute_restore: "Execute a restore",
  verify_audit_log: "Verify the audit chain",
};

const policyMinutes = (w) => (w.policy?.interval_hours ? w.policy.interval_hours * 60 : null);

function workloadDrawer(w, ref, navigate) {
  const deps = ref.dependencies;
  const needs = deps.filter((d) => d.workload_id === w.workload_id).map((d) => d.depends_on_workload_id);
  const neededBy = deps.filter((d) => d.depends_on_workload_id === w.workload_id).map((d) => d.workload_id);
  const pm = policyMinutes(w);
  const dev = deviation(pm, w.rpo_minutes);
  openDrawer(`${w.workload_id} · ${w.workload_name}`,
    h("div.row", null, h("span.chip", { text: w.criticality }), h("span.chip", { text: w.platform }), h("span.chip", { text: w.region }), h("span.chip", { text: w.environment })),
    h("dl.kv", null,
      h("dt", { text: "Application" }), h("dd", { text: w.application }),
      h("dt", { text: "Business owner" }), h("dd", { text: w.business_owner }),
      h("dt", { text: "Data size" }), h("dd", { text: fmtGB(w.data_size_gb) }),
      h("dt", { text: "RPO objective" }), h("dd", { text: fmtMinutes(w.rpo_minutes) }),
      h("dt", { text: "RTO objective" }), h("dd", { text: fmtMinutes(w.rto_minutes) }),
      h("dt", { text: "Backup policy" }), h("dd", { text: w.policy ? `${w.policy.policy_name} · every ${fmtMinutes(pm)} · ${w.policy.backup_type}` : "None" }),
      h("dt", { text: "Policy vs RPO" }), h("dd", { class: dev.over ? "dev-over" : "dev-under", text: pm ? (dev.over ? `Can lose up to ${fmtMinutes(pm)}: ${dev.text}` : "Backs up often enough") : "—" }),
      h("dt", { text: "Safeguards" }), h("dd", { text: w.policy ? [w.policy.immutability_enabled ? "immutable" : "not immutable", w.policy.encryption_enabled ? "encrypted" : "not encrypted", w.policy.verification_enabled ? "verified" : "not verified"].join(" · ") : "—" }),
      h("dt", { text: "Latest point" }), h("dd", { text: w.latest_recovery_point_id ? `${w.latest_recovery_point_id} · ${fmtDate(w.latest_recovery_point_time)} · ${w.latest_integrity_status} / ${w.latest_malware_scan_status}` : "None" }),
      h("dt", { text: "Needs" }), h("dd", { class: "mono", text: needs.join(", ") || "Nothing" }),
      h("dt", { text: "Needed by" }), h("dd", { class: "mono", text: neededBy.join(", ") || "Nothing" })),
    h("div.row", null,
      h("button.btn.sm", { type: "button", on: { click: () => navigate("points", { wl: w.workload_id }) } }, "Inspect recovery points"),
      h("button.btn.sm", { type: "button", on: { click: () => navigate("dependencies", { focus: w.workload_id }) } }, "Show dependencies")));
}

export async function render(main, { ref, signal, navigate }) {
  const wl = ref.workloads;
  const tiers = [...new Set(wl.map((w) => w.criticality))].sort();
  const totalPoints = wl.reduce((a, w) => a + (w.recovery_point_count || 0), 0);
  const latestIssues = wl.filter((w) => (w.latest_integrity_status && w.latest_integrity_status !== "VERIFIED") || (w.latest_malware_scan_status && w.latest_malware_scan_status !== "CLEAN")).length;
  const policyGaps = wl.filter((w) => policyMinutes(w) && policyMinutes(w) > w.rpo_minutes);
  const freeTb = ref.targets.reduce((a, t) => a + (t.enabled ? t.available_tb || 0 : 0), 0);
  const isolated = ref.targets.filter((t) => t.isolated).length;

  const tiles = h("div.grid.grid-4", null,
    h("div.card.tile.accent", null, h("div.label", { text: "Workloads in scope" }), countUp(h("div.value.tnum"), wl.length),
      h("div.foot", { text: tiers.map((t) => `${t}: ${wl.filter((w) => w.criticality === t).length}`).join(" · ") })),
    h("div.card.tile", null, h("div.label", { text: "Backup policy can't meet RPO" }), h("div.value.tnum", null, countUp(h("span"), policyGaps.length), h("small", { text: `of ${wl.length}` })),
      h("div.foot", { text: "Backup interval longer than the RPO objective, before any incident." })),
    h("div.card.tile", null, h("div.label", { text: "Recovery points" }), countUp(h("div.value.tnum"), totalPoints, (n) => fmtInt(n), 1200),
      h("div.foot", { text: latestIssues ? `${latestIssues} workload(s) whose newest point is unverified or flagged` : "Newest point verified and clean everywhere" })),
    h("div.card.tile", null, h("div.label", { text: "Recovery targets" }), h("div.value.tnum", null, countUp(h("span"), ref.targets.length), h("small", { text: `${fmt1(freeTb)} TB free` })),
      h("div.foot", { text: `${isolated} isolated clean-room target(s)` })));

  /* policy exposure chart: interval vs RPO, reusing the objective chart */
  const rows = wl.filter((w) => policyMinutes(w)).map((w) => {
    const pm = policyMinutes(w);
    const verdict = pm <= w.rpo_minutes ? "Met" : "Failed";
    return { ...w, rpo_objective_minutes: w.rpo_minutes, rpo_estimated_minutes: pm, rpo_verdict: verdict, verdict, wave: 0 };
  }).sort((a, b) => b.rpo_estimated_minutes / b.rpo_objective_minutes - a.rpo_estimated_minutes / a.rpo_objective_minutes);
  const select = (r) => workloadDrawer(wl.find((w) => w.workload_id === r.workload_id), ref, navigate);
  const exposureView = chartTableToggle(
    () => objectiveChart(rows, "rpo", { onSelect: select, estimateLabel: "Backup interval", objectiveLabel: "RPO objective" }),
    () => dataTable([
      { label: "Workload", value: (r) => h("div.cell-name", null, h("strong", { text: r.workload_id }), h("span", { text: r.workload_name })) },
      { label: "Policy", value: (r) => r.policy?.policy_name || "—" },
      { label: "Backup interval", num: true, value: (r) => fmtMinutes(r.rpo_estimated_minutes) },
      { label: "RPO objective", num: true, value: (r) => fmtMinutes(r.rpo_objective_minutes) },
      { label: "Gap", num: true, value: (r) => { const d = deviation(r.rpo_estimated_minutes, r.rpo_objective_minutes); return h("span", { class: d.over ? "dev-over" : "dev-under", text: d.text }); } },
    ], rows, { onRowClick: select, caption: "Backup interval versus RPO objective" }));
  const exposure = card("Backup frequency against RPO", "Worst case data loss from the policy alone. A run against a scenario adds trust and compromise rules on top.", exposureView.body, exposureView.toggle);

  /* inventory table */
  let tier = "all", query = "";
  const invHost = h("div");
  const drawInv = () => {
    const q = query.trim().toLowerCase();
    const list = wl.filter((w) => (tier === "all" || w.criticality === tier) && (!q || `${w.workload_id} ${w.workload_name} ${w.application} ${w.platform}`.toLowerCase().includes(q)));
    mount(invHost, dataTable([
      { label: "Workload", value: (w) => h("div.cell-name", null, h("strong", { text: w.workload_id }), h("span", { text: w.workload_name })) },
      { label: "Tier", value: (w) => w.criticality },
      { label: "Platform", value: (w) => w.platform },
      { label: "Region", value: (w) => w.region },
      { label: "Size", num: true, value: (w) => fmtGB(w.data_size_gb) },
      { label: "RPO", num: true, value: (w) => fmtMinutes(w.rpo_minutes) },
      { label: "RTO", num: true, value: (w) => fmtMinutes(w.rto_minutes) },
      { label: "Policy", value: (w) => (w.policy ? `${w.policy.policy_name}` : "—") },
      { label: "Immutable", value: (w) => (w.policy?.immutability_enabled ? badge("Yes", "good") : badge("No", "warning")) },
      { label: "Latest point", value: (w) => (w.latest_integrity_status === "VERIFIED" && w.latest_malware_scan_status === "CLEAN" ? badge("Verified, clean", "good") : badge(`${w.latest_integrity_status || "—"} / ${w.latest_malware_scan_status || "—"}`, "warning")) },
      { label: "Deps ↑/↓", num: true, value: (w) => `${w.upstream_dependencies}/${w.downstream_dependents}` },
    ], list, { onRowClick: (w) => workloadDrawer(w, ref, navigate), caption: "Workload inventory" }));
  };
  const tierSel = h("select.select", { "aria-label": "Tier", style: { width: "auto", height: "32px" }, on: { change: (e) => { tier = e.target.value; drawInv(); } } },
    h("option", { value: "all", text: "All tiers" }), tiers.map((t) => h("option", { value: t, text: t })));
  const search = h("input.input", { type: "search", placeholder: "Find workload", "aria-label": "Find workload", style: { width: "180px", height: "32px" }, on: { input: (e) => { query = e.target.value; drawInv(); } } });
  drawInv();

  /* targets */
  const targets = card("Recovery targets", "Where data can be restored, and how much room and bandwidth each has.", dataTable([
    { label: "Target", value: (t) => h("div.cell-name", null, h("strong", { text: t.target_name }), h("span", { text: `${t.target_id} · ${t.target_type} · ${t.region}` })) },
    { label: "Capacity used", value: (t) => { const pct = t.capacity_tb ? (t.used_tb / t.capacity_tb) * 100 : 0; return h("div", { style: { "min-width": "140px" } }, h("div.meter", { dataset: pct >= 95 ? { level: "critical" } : pct >= 80 ? { level: "warning" } : {} }, h("span", { style: { width: `${Math.min(100, pct)}%` } })), h("span.small.muted", { text: `${fmt1(pct)}% · ${fmt1(t.available_tb)} TB free` })); } },
    { label: "Bandwidth", num: true, value: (t) => `${fmtInt(t.bandwidth_mbps)} Mbps` },
    { label: "Slots", num: true, value: (t) => t.concurrent_recoveries },
    { label: "Safeguards", value: (t) => h("div.row", { style: { gap: "4px" } }, t.isolated ? h("span.chip", { text: "Isolated" }) : null, t.immutable ? h("span.chip", { text: "Immutable" }) : null, !t.enabled ? badge("Disabled", "neutral") : null) },
  ], ref.targets, { caption: "Recovery targets" }));

  /* separation of duties, straight from the server's role matrix */
  const roleNames = Object.keys(state.roles || {});
  const perms = Object.keys(PERMISSION_LABEL);
  const duties = card("Separation of duties", `You are acting as ${ROLE_LABEL[state.identity.role]}. The server checks this on every call and logs refusals.`,
    h("div.stack", null,
      h("div.table-wrap", null, h("table.data.matrix", null,
        h("thead", null, h("tr", null, h("th", { text: "Permission" }), roleNames.map((r) => h("th", { style: { "text-align": "center" }, class: r === state.identity.role ? "you" : null, text: ROLE_LABEL[r] || r })))),
        h("tbody", null, perms.map((p) => h("tr", null, h("td", { text: PERMISSION_LABEL[p] }),
          roleNames.map((r) => state.roles[r].has(p) ? h("td.yes", { "aria-label": "Allowed", text: "✓" }) : h("td.no", { "aria-label": "Not allowed", text: "—" }))))))),
      h("p.small.muted", { text: ref.fourEyes || "" })));

  const recentHost = h("div", null, h("div.loading-line"));
  const panels = {
    inventory: card("Workload inventory", "Select a workload for its policy, safeguards and dependencies.", invHost, [tierSel, search]),
    targets,
    duties,
    runs: card("Recent simulation runs", "Stored runs; every run is also written to the audit trail.", recentHost),
  };
  const panelHost = h("div");
  const showPanel = (v) => mount(panelHost, h("div.tab-panel", null, panels[v] || panels.inventory));
  const detailBar = tabs([["inventory", "Workload inventory", wl.length], ["targets", "Recovery targets", ref.targets.length], ["duties", "Separation of duties"], ["runs", "Recent runs"]],
    "inventory", showPanel, { label: "Estate details" });
  showPanel("inventory");
  mount(main,
    pageHead("Plan", "Estate overview", "What is protected, how often it is backed up, where it can be restored, and who may act on it."),
    h("div.stack", null,
      tiles,
      card("Simulate an incident", "Choose a scenario to open it in the simulator.", scenarioPicker(ref.scenarios, null, (sc) => navigate("simulate", { scenario: sc.scenario_id }))),
      exposure,
      h("div.stack", { style: { gap: "14px" } }, detailBar, panelHost)));

  try {
    const sims = items(await api.simulations({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))).slice(0, 6);
    mount(recentHost, sims.length ? dataTable([
      { label: "Run", value: (x) => h("span.mono", { text: x.simulation_id }) },
      { label: "Scenario", value: (x) => x.scenario_name },
      { label: "Verdict", value: (x) => verdictBadge(x.overall_verdict) },
      { label: "Workloads", num: true, value: (x) => x.workload_count },
      { label: "Critical path", num: true, value: (x) => fmtMinutes(x.critical_path_minutes) },
      { label: "When", value: (x) => fmtDate(x.created_at) },
    ], sims, { onRowClick: (x) => navigate("reports", { sim: x.simulation_id }), caption: "Recent runs" })
      : emptyState("No runs yet", "Pick a scenario above to run the first simulation."));
  } catch (err) {
    if (!signal.aborted) mount(recentHost, h("p.muted", { text: `Could not load runs: ${err.message}` }));
  }
}
