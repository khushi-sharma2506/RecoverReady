// Dependencies: what has to be back before what, critical path and cycles.
import { api, items } from "../api.js";
import { state } from "../state.js";
import { h, mount, pageHead, card, callout, dataTable, openDrawer, chartTableToggle, fmtMinutes, fmtGB } from "../dom.js";
import { dependencyGraph, layerGraph } from "../charts.js";

export const title = "Dependencies";

export async function render(main, { params, ref, navigate, signal }) {
  let result = state.lastResult;
  if (!result) {
    // Fall back to the newest stored run so the critical path is shown after a reload too.
    try {
      const sims = items(await api.simulations({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
      if (sims[0]) result = await api.simulation(sims[0].simulation_id, { signal });
    } catch { /* the graph still renders without a run */ }
  }
  const deps = ref.dependencies;
  const byId = Object.fromEntries(ref.workloads.map((w) => [w.workload_id, w]));
  const involved = new Set(deps.flatMap((d) => [d.workload_id, d.depends_on_workload_id]));
  let scope = params.scope === "all" ? "all" : "linked";
  const types = [...new Set(deps.map((d) => d.dependency_type))].sort();
  let typeFilter = "all";

  const tierRank = (t) => { const m = /(\d+)/.exec(t || ""); return m ? Number(m[1]) : 9; };

  function nodeDrawer(id) {
    const w = byId[id] || { workload_id: id, workload_name: "Unknown workload" };
    const needs = deps.filter((d) => d.workload_id === id);
    const neededBy = deps.filter((d) => d.depends_on_workload_id === id);
    const plan = result?.workload_plans?.find((p) => p.workload_id === id);
    openDrawer(`${id} · ${w.workload_name}`,
      h("div.row", null, h("span.chip", { text: w.criticality || "—" }), h("span.chip", { text: w.platform || "—" }), plan ? h("span.chip", { text: `Wave ${plan.wave} in ${result.scenario_name}` }) : null),
      h("dl.kv", null,
        h("dt", { text: "RTO objective" }), h("dd", { text: fmtMinutes(w.rto_minutes) }),
        h("dt", { text: "Data size" }), h("dd", { text: fmtGB(w.data_size_gb) }),
        plan ? [h("dt", { text: "Online at" }), h("dd", { text: plan.online_minutes == null ? "Blocked" : `${fmtMinutes(plan.online_minutes)} after incident` }),
          h("dt", { text: "Waiting on prerequisites" }), h("dd", { text: fmtMinutes(plan.rto_breakdown?.dependency_wait_minutes) })] : null),
      h("section", null, h("h3", { text: `Needs (${needs.length})` }), needs.length ? dataTable([
        { label: "Prerequisite", value: (d) => `${d.depends_on_workload_id} · ${byId[d.depends_on_workload_id]?.workload_name || ""}` },
        { label: "Type", value: (d) => d.dependency_type },
        { label: "ID", value: (d) => h("span.mono", { text: d.dependency_id }) },
      ], needs) : h("p.muted", { text: "Nothing: can recover in the first wave." })),
      h("section", null, h("h3", { text: `Needed by (${neededBy.length})` }), neededBy.length ? dataTable([
        { label: "Dependent", value: (d) => `${d.workload_id} · ${byId[d.workload_id]?.workload_name || ""}` },
        { label: "Type", value: (d) => d.dependency_type },
        { label: "ID", value: (d) => h("span.mono", { text: d.dependency_id }) },
      ], neededBy) : h("p.muted", { text: "No workload waits on this one." })),
      h("button.btn.sm", { type: "button", on: { click: () => navigate("points", { wl: id }) } }, "Inspect recovery points"));
  }

  const graphHost = h("div");
  function draw() {
    const edgesAll = deps.filter((d) => typeFilter === "all" || d.dependency_type === typeFilter);
    const nodeIds = scope === "all" ? ref.workloads.map((w) => w.workload_id) : [...involved];
    const nodes = nodeIds.map((id) => {
      const w = byId[id] || {};
      return {
        id, name: w.workload_name || id, tierRank: tierRank(w.criticality),
        sub: `${w.criticality || "—"} · RTO ${fmtMinutes(w.rto_minutes)}`,
        tooltip: [
          { label: "Tier", value: w.criticality || "—" },
          { label: "Needs", value: String(edgesAll.filter((d) => d.workload_id === id).length) },
          { label: "Needed by", value: String(edgesAll.filter((d) => d.depends_on_workload_id === id).length) },
        ],
      };
    });
    const edges = edgesAll.map((d) => ({ from: d.depends_on_workload_id, to: d.workload_id }));
    const view = chartTableToggle(
      () => dependencyGraph(nodes, edges, { critical: result?.critical_path || [], cycles: result?.circular_dependencies || [], onSelect: (n) => nodeDrawer(n.id) }),
      () => dataTable([
        { label: "ID", value: (d) => h("span.mono", { text: d.dependency_id }) },
        { label: "Workload", value: (d) => `${d.workload_id} · ${byId[d.workload_id]?.workload_name || ""}` },
        { label: "Needs", value: (d) => `${d.depends_on_workload_id} · ${byId[d.depends_on_workload_id]?.workload_name || ""}` },
        { label: "Type", value: (d) => d.dependency_type },
      ], edgesAll, { onRowClick: (d) => nodeDrawer(d.workload_id), caption: "Dependencies" }));
    const scopeSeg = h("div.segmented", { role: "group", "aria-label": "Scope" },
      [["linked", "Linked workloads"], ["all", "All workloads"]].map(([v, t]) => h("button", { type: "button", "aria-pressed": String(scope === v), text: t, on: { click: () => { scope = v; draw(); } } })));
    const typeSel = h("select.select", { "aria-label": "Dependency type", style: { width: "auto", height: "32px" }, on: { change: (e) => { typeFilter = e.target.value; draw(); } } },
      h("option", { value: "all", text: "All types" }), types.map((t) => h("option", { value: t, selected: t === typeFilter, text: t })));
    const { inCycle } = layerGraph(nodes, edges);
    mount(graphHost, card("Recovery order", "Arrows run from a prerequisite to the workload that needs it. Hover a workload to trace its links; select it for details.",
      h("div.stack", null,
        inCycle.size ? callout(`${[...inCycle].join(", ")} depend on each other in a loop, so no safe order exists. Break one link in the What-if lab.`, "danger", "Circular dependency.") : null,
        view.body), [scopeSeg, typeSel, view.toggle]));
  }
  draw();

  const hubs = ref.workloads.map((w) => ({ w, n: deps.filter((d) => d.depends_on_workload_id === w.workload_id).length })).filter((x) => x.n).sort((a, b) => b.n - a.n).slice(0, 5);

  mount(main,
    pageHead("Investigate", "Dependencies", "A workload can only come online after everything it needs. This decides the recovery waves and the critical path."),
    h("div.stack", null,
      result ? callout(`Critical path from the latest run (${result.scenario_name}): ${(result.critical_path || []).join(" → ") || "—"}, ${fmtMinutes(result.critical_path_minutes)}. It is outlined in red.`, "info")
        : callout("Run a scenario to outline its critical path here.", "info"),
      graphHost,
      h("div.grid.grid-2", null,
        card("Most depended-on", "If one of these is late, everything after it is late.", hubs.length ? dataTable([
          { label: "Workload", value: (x) => `${x.w.workload_id} · ${x.w.workload_name}` },
          { label: "Tier", value: (x) => x.w.criticality },
          { label: "Needed by", num: true, value: (x) => x.n },
        ], hubs, { onRowClick: (x) => nodeDrawer(x.w.workload_id) }) : h("p.muted", { text: "No dependencies recorded." })),
        card("By type", null, dataTable([
          { label: "Dependency type", value: (t) => t },
          { label: "Links", num: true, value: (t) => deps.filter((d) => d.dependency_type === t).length },
        ], types)))));
  if (params.focus && byId[params.focus]) nodeDrawer(params.focus);
}
