// Scenario simulator: pick a scenario, the engine runs at once, results explain every number.
import { api, items } from "../api.js";
import { state, can, setResult, ROLE_LABEL } from "../state.js";
import { h, mount, pageHead, card, callout, errorBox, toast, emptyState, fmtDate } from "../dom.js";
import { renderResults } from "./results.js";

export const title = "Scenario simulator";

const TYPE_LABEL = (t) => String(t || "").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

export function scenarioChips(sc) {
  const chips = [h("span.chip", { text: `${sc.affected_workloads?.length || 0} workloads` })];
  if (sc.required_target_type) chips.push(h("span.chip", { text: `Needs ${sc.required_target_type}` }));
  if (sc.unavailable_regions?.length) chips.push(h("span.chip.gold", { text: `${sc.unavailable_regions.join(", ")} down` }));
  if (sc.unavailable_targets?.length) chips.push(h("span.chip.gold", { text: `${sc.unavailable_targets.join(", ")} down` }));
  if (sc.require_immutable) chips.push(h("span.chip", { text: "Immutable only" }));
  if (sc.compromise_start_time) chips.push(h("span.chip.gold", { text: "Compromise window" }));
  return chips;
}

export function scenarioPicker(scenarios, selectedId, onPick) {
  const grid = h("div.scenario-grid", { role: "group", "aria-label": "Scenarios" });
  for (const sc of scenarios) {
    const btn = h("button.scenario-card", { type: "button", "aria-pressed": String(sc.scenario_id === selectedId),
      on: { click: () => {
        for (const b of grid.children) b.setAttribute("aria-pressed", String(b === btn));
        onPick(sc);
      } } },
      h("span.type", { text: TYPE_LABEL(sc.scenario_type) }),
      h("h3", { text: sc.scenario_name }),
      h("p", { text: sc.description }),
      h("div.meta", null, scenarioChips(sc)));
    grid.append(btn);
  }
  return grid;
}

export async function render(main, { params, ref, signal, navigate }) {
  const canRun = can("run_simulation");
  let selected = ref.scenarios.find((x) => x.scenario_id === (params.scenario || state.selectedScenario)) || null;
  let runCtrl = null;
  let seed = 42;
  let auto = true;

  const resultsHost = h("div");
  const status = h("div", { "aria-live": "polite" });
  const detail = h("div");

  const runBtn = h("button.btn.primary", { type: "button", disabled: !canRun || !selected, on: { click: () => run() } },
    svgPlay(), "Run simulation");
  const seedInput = h("input.input", { type: "number", min: 0, max: 2147483647, value: seed, style: { width: "110px" }, "aria-label": "Random seed",
    on: { change: (e) => { const v = Number.parseInt(e.target.value, 10); seed = Number.isFinite(v) && v >= 0 ? v : 42; e.target.value = seed; } } });
  const autoBox = h("input", { type: "checkbox", checked: true, on: { change: (e) => { auto = e.target.checked; } } });

  function describe(sc) {
    if (!sc) { mount(detail); return; }
    mount(detail, h("dl.kv", { style: { "margin-top": "14px" } },
      h("dt", { text: "Incident time" }), h("dd", { text: fmtDate(sc.incident_time) }),
      sc.compromise_start_time ? [h("dt", { text: "Compromise from" }), h("dd", { text: `${fmtDate(sc.compromise_start_time)} (points after this are untrusted)` })] : null,
      h("dt", { text: "Affected workloads" }), h("dd", { class: "mono", text: (sc.affected_workloads || []).join(", ") || "All" }),
      h("dt", { text: "Recovery rules" }), h("dd", { text: [
        sc.required_target_type ? `restore to ${sc.required_target_type}` : null,
        sc.require_immutable ? "immutable copies only" : null,
        sc.require_verified_integrity ? "verified integrity" : null,
        sc.require_clean_malware_scan ? "clean malware scan" : null,
      ].filter(Boolean).join(" · ") || "Standard trust rules" })));
  }

  async function run() {
    if (!selected || !canRun) return;
    runCtrl?.abort();
    runCtrl = new AbortController();
    const ctrl = runCtrl;
    signal.addEventListener("abort", () => ctrl.abort(), { once: true });
    resultsHost.classList.add("is-refreshing");
    mount(status, h("div.loading-line"));
    runBtn.disabled = true;
    try {
      const t0 = performance.now();
      const result = await api.simulate({ scenario_id: selected.scenario_id, seed }, { signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      setResult(result);
      mount(resultsHost, renderResults(result, { ref, navigate }));
      mount(status, h("p.small.muted", { text: `Simulated ${result.workload_plans.length} workloads in ${Math.round(performance.now() - t0)} ms · saved as ${result.simulation_id} · recorded in the audit trail` }));
    } catch (err) {
      if (ctrl.signal.aborted) return;
      mount(status, errorBox(err));
      toast(err.message, "error");
    } finally {
      if (runCtrl === ctrl) { resultsHost.classList.remove("is-refreshing"); runBtn.disabled = !canRun || !selected; }
    }
  }

  /** Viewers cannot run the engine; show the latest stored run for the scenario instead. */
  async function showStored() {
    if (!selected) return;
    try {
      const sims = items(await api.simulations({ signal })).filter((x) => x.scenario_id === selected.scenario_id);
      sims.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
      if (!sims.length) { mount(resultsHost, emptyState("No stored run for this scenario", "Someone with a simulation role has to run it first.")); return; }
      const result = await api.simulation(sims[0].simulation_id, { signal });
      mount(status, h("p.small.muted", { text: `Showing the latest stored run from ${fmtDate(sims[0].created_at)} (read-only).` }));
      mount(resultsHost, renderResults(result, { ref, navigate }));
    } catch (err) { if (!signal.aborted) mount(resultsHost, errorBox(err)); }
  }

  function pick(sc) {
    selected = sc;
    state.selectedScenario = sc.scenario_id;
    history.replaceState(null, "", `#/simulate?scenario=${encodeURIComponent(sc.scenario_id)}`);
    describe(sc);
    runBtn.disabled = !canRun;
    if (canRun && auto) run();
    else if (!canRun) showStored();
  }

  mount(main,
    pageHead("Plan", "Scenario simulator", "Pick an incident. The engine applies the trust rules, schedules recovery across targets and dependencies, and compares every workload with its RPO and RTO."),
    h("div.stack", null,
      card("Choose a scenario", `${ref.scenarios.length} scenarios from the synthetic inventory`, h("div", null,
        scenarioPicker(ref.scenarios, selected?.scenario_id, pick),
        detail,
        h("div.row", { style: { "margin-top": "16px" } },
          runBtn,
          h("label.field", { style: { "flex-direction": "row", "align-items": "center", gap: "8px" } }, h("span", { text: "Seed" }), seedInput),
          h("label.check", null, autoBox, "Run as soon as I pick"),
          h("span.small.muted", { text: "The same inputs and seed always give the same result (P50/P90 come from a seeded Monte Carlo)." }))),
        !canRun ? callout(`${ROLE_LABEL[state.identity.role]} can view results but not run the engine. Switch role in the top bar to run one.`, "info", "Read-only role.") : null),
      status,
      resultsHost));

  describe(selected);
  if (selected) {
    if (state.lastResult?.scenario_id === selected.scenario_id) {
      mount(resultsHost, renderResults(state.lastResult, { ref, navigate }));
      mount(status, h("p.small.muted", { text: `Showing your last run ${state.lastResult.simulation_id}. Run again to refresh.` }));
    } else if (canRun) run();
    else showStored();
  } else {
    mount(resultsHost, emptyState("Pick a scenario to simulate", "Results appear here in about a second, with the reason behind every verdict.", "M7 4v16l13-8z"));
  }
  return () => runCtrl?.abort();
}

function svgPlay() {
  const svgEl = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svgEl.setAttribute("viewBox", "0 0 24 24");
  svgEl.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", "M7 4v16l13-8z");
  svgEl.append(p);
  return svgEl;
}
