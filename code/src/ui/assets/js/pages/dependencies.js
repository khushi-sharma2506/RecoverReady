// Dependencies: what has to be back before what, critical path and cycles.
import { api, items } from "../api.js";
import { state } from "../state.js";
import { h, s, mount, pageHead, card, callout, dataTable, openDrawer, chartTableToggle, countUp, toneIcon, fmtMinutes, fmtGB, fmtInt } from "../dom.js";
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
  const statsHost = h("div");
  let firstDraw = true;

  const legendItem = (swatch, label) => h("li.dep-key", null, swatch, h("span", { text: label }));
  const swatchSvg = (...kids) => s("svg", { viewBox: "0 0 36 12", width: 36, height: 12, "aria-hidden": "true" }, ...kids);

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
      () => {
        const el = dependencyGraph(nodes, edges, { critical: result?.critical_path || [], cycles: result?.circular_dependencies || [], onSelect: (n) => nodeDrawer(n.id) });
        const svg = el.querySelector?.('svg[role="img"]');
        const w = Number(svg?.getAttribute("width"));
        if (svg && w > 0) { svg.style.width = `${w}px`; svg.style.minWidth = `${w}px`; svg.style.height = "auto"; }
        return el;
      },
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
    const { inCycle, level } = layerGraph(nodes, edges);
    const levels = nodes.length ? Math.max(...level.values()) + 1 : 0;
    const cp = result?.critical_path || [];
    const arrowHead = (fill) => s("path", { d: "M28 2l6 4-6 4z", fill });
    const legend = h("ul.dep-legend", { "aria-label": "Graph key" },
      legendItem(swatchSvg(s("path", { d: "M2 6h26", stroke: "#9a918a", "stroke-width": 1.6, fill: "none" }), arrowHead("#9a918a")), "Prerequisite to dependent"),
      cp.length ? legendItem(swatchSvg(s("path", { d: "M2 6h26", stroke: "#d71e28", "stroke-width": 2.4, "stroke-dasharray": "6 4", fill: "none" }), arrowHead("#d71e28")), "Critical path (dashed red)") : null,
      inCycle.size ? legendItem(toneIcon("critical"), "Circular dependency (solid red)") : null);

    const counts = [
      [nodes.length, `Workloads shown (of ${ref.workloads.length})`],
      [edgesAll.length, typeFilter === "all" ? "Dependency links" : `${typeFilter} links`],
      [levels, "Recovery levels"],
    ];
    mount(statsHost, h("div.dep-stats", null,
      counts.map(([n, label]) => h("div.dep-stat", null, h("span.dep-num", { text: firstDraw ? "0" : fmtInt(n) }), h("span.dep-lab", { text: label }))),
      h("div.dep-stat", null, h("span.dep-num", { text: result ? fmtMinutes(result.critical_path_minutes) : "—" }), h("span.dep-lab", { text: result ? "Critical path length" : "Critical path (no run yet)" }))));
    if (firstDraw) statsHost.querySelectorAll(".dep-num").forEach((el, i) => { if (i < 3) countUp(el, counts[i][0], (n) => fmtInt(Math.max(0, Math.round(n))), 800, 80 * i); });
    firstDraw = false;

    mount(graphHost, card("Recovery order", "Arrows run from a prerequisite to the workload that needs it. Hover a workload to trace its links; select it for details.",
      h("div.stack", null,
        inCycle.size ? callout(`${[...inCycle].join(", ")} depend on each other in a loop, so no safe order exists. Break one link in the What-if lab.`, "danger", "Circular dependency.") : null,
        legend,
        h("p.dep-hint", { text: "Scroll sideways to see every level." }),
        view.body), [scopeSeg, typeSel, view.toggle]));
  }
  draw();

  const hubs = ref.workloads.map((w) => ({ w, n: deps.filter((d) => d.depends_on_workload_id === w.workload_id).length })).filter((x) => x.n).sort((a, b) => b.n - a.n).slice(0, 5);

  const pathNames = (result?.critical_path || []).map((id) => ({ id, name: byId[id]?.workload_name || "" }));
  const pathStrip = result && pathNames.length
    ? h("section.dep-path", { "aria-label": "Critical path" },
      h("div.dep-path-head", null, h("strong", { text: "Critical path" }), h("span.muted", { text: ` · ${result.scenario_name} · ${fmtMinutes(result.critical_path_minutes)} end to end · outlined in red below` })),
      h("ol.dep-steps", null, pathNames.map((p, i) => h("li.dep-step", null,
        i ? h("span.dep-arrow", { "aria-hidden": "true", text: "→" }) : null,
        h("button.dep-chip", { type: "button", title: p.name, on: { click: () => nodeDrawer(p.id) } }, h("span.mono", { text: p.id }), h("span.dep-chip-name", { text: p.name }))))))
    : result ? callout(`The latest run (${result.scenario_name}) has no critical path to outline.`, "info")
      : h("section.dep-path.empty", null,
        h("div", null, h("strong", { text: "No run yet." }), h("span.muted", { text: " Run a scenario and its critical path is outlined in red here." })),
        h("button.btn.primary.sm", { type: "button", on: { click: () => navigate("simulate") } }, "Run a scenario"));

  mount(main,
    pageHead("Investigate", "Dependencies", "A workload can only come online after everything it needs. This decides the recovery waves and the critical path."),
    h("div.stack.dep-page", null,
      statsHost,
      pathStrip,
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
