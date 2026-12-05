// What-if lab: move a lever, the engine re-runs, and the comparison shows what changed and why.
import { api } from "../api.js";
import { state, can, setResult, ROLE_LABEL } from "../state.js";
import { h, mount, pageHead, card, callout, errorBox, emptyState, dataTable, chartTableToggle, verdictBadge, toneIcon, countUp, stagger, fmtMinutes, fmtInt, debounce } from "../dom.js";
import { whatIfDumbbell } from "../charts.js";
import { renderResults, openPlanDrawer } from "./results.js";

export const title = "What-if lab";

const POLICIES = [
  { id: "tier_weighted", label: "Tier first", hint: "Highest tier recovers first (default)." },
  { id: "rto_first", label: "Tightest RTO first", hint: "Shortest recovery objective goes first." },
  { id: "size_first", label: "Smallest first", hint: "Small restores clear the queue early." },
  { id: "fair_share", label: "Fair share", hint: "Tier first, but every waiting tier keeps a stream per target (A23)." },
  { id: "business_impact", label: "Business impact", hint: "Order by business priority (revenue, regulatory and customer impact)." },
];

export async function render(main, { params, ref, signal, navigate }) {
  const allowed = can("run_what_if");
  const regions = [...new Set(ref.targets.map((t) => t.region))].sort();
  let scenario = ref.scenarios.find((x) => x.scenario_id === params.scenario) || ref.scenarios[0];
  let baselineId = params.baseline || null;
  let ctrl = null;
  let lastModified = null;

  const lever = {};
  function resetLevers() {
    Object.assign(lever, {
      bandwidth: null, bandwidthTarget: "", concurrency: null, cleanRoomTb: null,
      unavailableTargets: [...(scenario.unavailable_targets || [])],
      unavailableRegions: [...(scenario.unavailable_regions || [])],
      requireCleanRoom: "default", policy: "tier_weighted", rpoOverride: null, rtoOverride: null,
      prioritise: new Set(), breakEdge: "",
    });
  }
  resetLevers();

  function body() {
    const b = { scenario_id: scenario.scenario_id, scheduling_policy: lever.policy };
    if (baselineId) b.baseline_simulation_id = baselineId;
    if (lever.bandwidth) b.bandwidth_mbps_override = lever.bandwidth;
    if (lever.concurrency) b.concurrency_override = lever.concurrency;
    if ((lever.bandwidth || lever.concurrency) && lever.bandwidthTarget) b.target_id = lever.bandwidthTarget;
    if (lever.cleanRoomTb != null) b.clean_room_capacity_tb_override = lever.cleanRoomTb;
    const sameList = (a, c) => a.length === c.length && a.every((x) => c.includes(x));
    if (!sameList(lever.unavailableTargets, scenario.unavailable_targets || [])) b.unavailable_targets_override = lever.unavailableTargets;
    if (!sameList(lever.unavailableRegions, scenario.unavailable_regions || [])) b.unavailable_regions_override = lever.unavailableRegions;
    if (lever.requireCleanRoom !== "default") b.require_clean_room_override = lever.requireCleanRoom === "yes";
    if (lever.rpoOverride) b.rpo_target_override_minutes = lever.rpoOverride;
    if (lever.rtoOverride) b.rto_target_override_minutes = lever.rtoOverride;
    if (lever.prioritise.size) b.priority_overrides = Object.fromEntries([...lever.prioritise].map((id) => [id, -1]));
    if (lever.breakEdge) b.break_cycle_edge = lever.breakEdge;
    return b;
  }

  const status = h("div.wi-status", { "aria-live": "polite" });
  const secBefore = h("div.wi-sec");
  const secDeltas = h("div.wi-sec");
  const secWhy = h("div.wi-sec");
  const out = h("div.wi-out.stack", null, secBefore, secDeltas, secWhy);
  const leversHost = h("div");

  /** How many levers currently differ from the scenario as shipped (policy counts only when not the default). */
  function activeCount() {
    const ignore = new Set(["scenario_id", "baseline_simulation_id", "scheduling_policy"]);
    return Object.keys(body()).filter((k) => !ignore.has(k)).length + (lever.policy !== "tier_weighted" ? 1 : 0);
  }
  const changedChip = h("span.wi-chip", { "aria-live": "polite" });
  const resetBtn = h("button.btn.sm", { type: "button", disabled: true, on: { click: () => { resetLevers(); drawLevers(); run(); } } }, "Reset levers");
  function refreshChanged() {
    const n = activeCount();
    changedChip.textContent = n ? `${n} lever${n === 1 ? "" : "s"} changed` : "No levers changed";
    changedChip.classList.toggle("is-on", n > 0);
    resetBtn.disabled = !allowed || n === 0;
  }

  async function run() {
    if (!allowed) return;
    ctrl?.abort();
    const mine = (ctrl = new AbortController());
    signal.addEventListener("abort", () => mine.abort(), { once: true });
    out.classList.add("is-refreshing");
    mount(status, h("div.loading-line"));
    try {
      const t0 = performance.now();
      const res = await api.whatIf(body(), { signal: mine.signal });
      if (mine.signal.aborted) return;
      lastModified = res;
      setResult(res);
      if (res.circular_dependencies?.length && !leversHost.querySelector("[data-cycle]")) drawLevers();
      drawComparison(res);
      mount(status, h("p.small.muted", { text: `Re-simulated in ${Math.round(performance.now() - t0)} ms · ${res.simulation_id} compared with ${res.comparison?.baseline_simulation_id} · recorded in the audit trail` }));
    } catch (err) {
      if (mine.signal.aborted) return;
      mount(status, errorBox(err));
    } finally {
      if (ctrl === mine) out.classList.remove("is-refreshing");
    }
  }
  const rerunSoon = debounce(run, 350);
  const rerun = () => { refreshChanged(); rerunSoon(); };

  function drawComparison(res) {
    const cmp = res.comparison || {};
    const deltas = cmp.workload_deltas || [];
    const improved = deltas.filter((d) => (d.rto_delta_minutes ?? 0) < 0 || (d.rpo_delta_minutes ?? 0) < 0).length;
    const degraded = deltas.filter((d) => (d.rto_delta_minutes ?? 0) > 0 || (d.rpo_delta_minutes ?? 0) > 0).length;
    const planById = Object.fromEntries((res.workload_plans || []).map((p) => [p.workload_id, p]));
    const select = (d) => planById[d.workload_id] && openPlanDrawer(planById[d.workload_id], res);
    const delta = (v) => (v == null ? "—" : v === 0 ? "0" : h("span", { class: v < 0 ? "dev-under" : "dev-over", text: `${v < 0 ? "−" : "+"}${fmtMinutes(Math.abs(v))}` }));

    const view = chartTableToggle(() => whatIfDumbbell(deltas, { onSelect: select }), () => dataTable([
      { label: "Workload", value: (d) => h("div.cell-name", null, h("strong", { text: d.workload_id }), h("span", { text: d.workload_name })) },
      { label: "Verdict", value: (d) => h("span.row", { style: { gap: "4px" } }, verdictBadge(d.baseline_verdict), "→", verdictBadge(d.modified_verdict)) },
      { label: "RPO before", num: true, value: (d) => fmtMinutes(d.baseline_rpo_minutes) },
      { label: "RPO after", num: true, value: (d) => fmtMinutes(d.modified_rpo_minutes) },
      { label: "RPO change", num: true, value: (d) => delta(d.rpo_delta_minutes) },
      { label: "RTO before", num: true, value: (d) => fmtMinutes(d.baseline_rto_minutes) },
      { label: "RTO after", num: true, value: (d) => fmtMinutes(d.modified_rto_minutes) },
      { label: "RTO change", num: true, value: (d) => delta(d.rto_delta_minutes) },
      { label: "Target", value: (d) => (d.baseline_target_id === d.modified_target_id ? d.modified_target_id || "—" : `${d.baseline_target_id || "—"} → ${d.modified_target_id || "—"}`) },
    ], deltas, { onRowClick: select, caption: "What-if workload changes" }));

    const verdictChanges = cmp.status_changes?.length || 0;
    const unchanged = !improved && !degraded && !verdictChanges;
    const stat = (n, label, tone) => h("div.wi-stat", { dataset: { tone } },
      h("div.wi-stat-num", null, countUp(h("span", { "aria-hidden": "true" }), n), h("span.sr-only", { text: String(n) })),
      h("div.wi-stat-label", null, toneIcon(tone), label));
    const stats = stagger([
      stat(improved, "improved", improved ? "good" : "neutral"),
      stat(degraded, "worse", degraded ? "serious" : "neutral"),
      stat(verdictChanges, verdictChanges === 1 ? "verdict change" : "verdict changes", verdictChanges ? "warning" : "neutral"),
    ]);
    const sameBottleneck = (cmp.bottleneck_before || "") === (cmp.bottleneck_after || "");
    const samePath = (cmp.critical_path_before || []).join() === (cmp.critical_path_after || []).join();
    const path = (a) => (a || []).join(" → ") || "—";

    mount(secBefore,
      h("div.verdict-banner.wi-banner", { dataset: { tone: improved && !degraded ? "good" : degraded ? "serious" : "neutral" } },
        h("div.row", null, verdictBadge(cmp.baseline_verdict, { lg: true }), h("span", { text: "→", "aria-label": "becomes" }), verdictBadge(cmp.modified_verdict, { lg: true })),
        h("div", null,
          h("h2", { text: unchanged ? "No workload changed" : "What your changes did" }),
          h("p", { text: unchanged ? (activeCount() ? "Your levers did not change any workload's RTO, RPO or verdict." : "Turn on a lever above to compare against the baseline.") : (cmp.summary || "") }),
          cmp.reliability_score_delta != null ? h("p", { text: `Modeled reliability: ${cmp.baseline_reliability_score}/100 → ${cmp.modified_reliability_score}/100 (${cmp.reliability_score_delta >= 0 ? "+" : ""}${cmp.reliability_score_delta}). Readiness index, not a probability.` }) : null,
          h("div.wi-stats", null, stats)),
        h("div.ids", null, h("div.mono", { text: res.simulation_id }), h("div", { text: `baseline ${cmp.baseline_simulation_id}` }),
          h("div.row", { style: { "margin-top": "8px", "justify-content": "flex-end" } },
            h("button.btn.sm.gold", { type: "button", on: { click: () => navigate("reports", { sim: res.simulation_id }) } }, "Open report")))));
    mount(secDeltas,
      card("RTO before and after", "Hollow dot = baseline, filled dot = with your changes. Select a workload for its full explanation.", view.body, view.toggle));
    mount(secWhy, h("div.stack", null,
      h("div.grid.grid-2", null,
        card("Bottleneck", sameBottleneck ? "Unchanged by your levers." : null, sameBottleneck
          ? h("p.wi-plain", { text: cmp.bottleneck_after || "—" })
          : h("dl.kv", null,
            h("dt", { text: "Before" }), h("dd", { text: cmp.bottleneck_before || "—" }),
            h("dt", { text: "After" }), h("dd", { text: cmp.bottleneck_after || "—" }))),
        card("Plan changes", null, h("dl.kv", null,
          samePath
            ? [h("dt", { text: "Critical path" }), h("dd", { text: `${path(cmp.critical_path_after)} (unchanged)` })]
            : [h("dt", { text: "Critical path before" }), h("dd", { text: path(cmp.critical_path_before) }),
              h("dt", { text: "Critical path after" }), h("dd", { text: path(cmp.critical_path_after) })],
          h("dt", { text: "Verdict changes" }), h("dd", { text: cmp.status_changes?.join("; ") || "None" }),
          h("dt", { text: "Targets now eligible" }), h("dd", { text: cmp.newly_eligible_targets?.join(", ") || "None" }),
          h("dt", { text: "Targets now ineligible" }), h("dd", { text: cmp.newly_ineligible_targets?.join(", ") || "None" })))),
      h("p.section-title", { text: "Modified run in detail" }),
      h("div.wi-detail", null, renderResults(res, { ref, compact: true }))));
  }

  /* ---------- levers ---------- */
  /** Start a lever from today's value (chosen target, or the largest across targets) so enabling it changes nothing until moved. */
  const currentOf = (field) => {
    const pool = lever.bandwidthTarget ? ref.targets.filter((t) => t.target_id === lever.bandwidthTarget) : ref.targets.filter((t) => t.enabled);
    return Math.max(...pool.map((t) => Number(t[field]) || 0));
  };

  function sliderLever(titleText, hint, { min, max, step, fmt, get, set, initial }) {
    const enabled = h("input", { type: "checkbox", checked: get() != null, disabled: !allowed });
    const output = h("output", { text: get() != null ? fmt(get()) : "Off" });
    const range = h("input", { type: "range", min, max, step, value: get() ?? min, disabled: !allowed || get() == null, "aria-label": titleText });
    const box = h("div.lever.wi-lever", { class: get() != null ? "is-on" : "" });
    const paint = () => range.style.setProperty("--pct", `${((Number(range.value) - min) / (max - min)) * 100}%`);
    paint();
    enabled.addEventListener("change", () => {
      range.disabled = !enabled.checked;
      box.classList.toggle("is-on", enabled.checked);
      if (enabled.checked && initial) range.value = String(Math.min(max, Math.max(min, initial())));
      paint();
      set(enabled.checked ? Number(range.value) : null);
      output.textContent = enabled.checked ? fmt(Number(range.value)) : "Off";
      rerun();
    });
    range.addEventListener("input", () => { paint(); output.textContent = fmt(Number(range.value)); });
    range.addEventListener("change", () => { set(Number(range.value)); rerun(); });
    box.append(h("label.check", null, enabled, h("h3", { text: titleText })), h("p", { text: hint }), h("div.range-row", null, range, output));
    return box;
  }

  function drawLevers() {
    const affected = ref.workloads.filter((w) => !scenario.affected_workloads?.length || scenario.affected_workloads.includes(w.workload_id));
    const scenarioSel = h("select.select", { "aria-label": "Scenario", disabled: !allowed, on: { change: (e) => {
      scenario = ref.scenarios.find((x) => x.scenario_id === e.target.value);
      baselineId = null;
      resetLevers();
      history.replaceState(null, "", `#/what-if?scenario=${encodeURIComponent(scenario.scenario_id)}`);
      drawLevers();
      run();
    } } }, ref.scenarios.map((x) => h("option", { value: x.scenario_id, selected: x.scenario_id === scenario.scenario_id, text: `${x.scenario_name} (${x.scenario_id})` })));

    const policySeg = h("div.segmented", { role: "group", "aria-label": "Recovery order" }, POLICIES.map((p) =>
      h("button", { type: "button", title: p.hint, disabled: !allowed, "aria-pressed": String(lever.policy === p.id), text: p.label,
        on: { click: (e) => { lever.policy = p.id; for (const b of e.target.parentNode.children) b.setAttribute("aria-pressed", String(b === e.target)); rerun(); } } })));

    const targetSel = h("select.select", { "aria-label": "Apply to target", disabled: !allowed, on: { change: (e) => { lever.bandwidthTarget = e.target.value; if (lever.bandwidth || lever.concurrency) rerun(); } } },
      h("option", { value: "", text: "Every target" }), ref.targets.map((t) => h("option", { value: t.target_id, selected: t.target_id === lever.bandwidthTarget, text: `${t.target_name} (${t.target_id})` })));

    const checks = (list, selected, label, onToggle) => h("div.check-grid", null, list.map((it) => h("label.check", null,
      h("input", { type: "checkbox", disabled: !allowed, checked: selected.includes?.(it.id) ?? selected.has(it.id), on: { change: (e) => { onToggle(it.id, e.target.checked); rerun(); } } }),
      h("span", { text: it.label }))));

    const toggleIn = (arr) => (id, on) => { const i = arr.indexOf(id); if (on && i < 0) arr.push(id); if (!on && i >= 0) arr.splice(i, 1); };

    const cleanSel = h("select.select", { "aria-label": "Clean-room requirement", disabled: !allowed, on: { change: (e) => { lever.requireCleanRoom = e.target.value; rerun(); } } },
      [["default", "As the scenario says"], ["yes", "Require a clean-room target"], ["no", "Allow any eligible target"]].map(([v, t]) => h("option", { value: v, selected: lever.requireCleanRoom === v, text: t })));

    const numInput = (label, get, set) => h("label.field", null, h("span", { text: label }),
      h("input.input", { type: "number", min: 1, step: 1, placeholder: "Per-workload objective", disabled: !allowed, value: get() ?? "",
        on: { change: (e) => { const v = Number.parseInt(e.target.value, 10); set(Number.isFinite(v) && v > 0 ? v : null); e.target.value = get() ?? ""; rerun(); } } }));

    const cycles = (lastModified?.circular_dependencies || []).map((c) => new Set(c));
    const cycleEdges = ref.dependencies.filter((d) => cycles.some((c) => c.has(d.workload_id) && c.has(d.depends_on_workload_id)));

    const group = (title, sub, ...kids) => h("section.wi-group", null,
      h("div.wi-group-head", null, h("h3", { text: title }), sub ? h("p", { text: sub }) : null), ...kids);

    mount(leversHost, h("div.wi-levers", null,
      group("Start from", "Pick the incident and the order in which workloads recover.",
        h("div.grid.grid-2", null,
          h("label.field", null, h("span", { text: "Scenario" }), scenarioSel),
          h("div.field", null, h("span", { text: "Recovery order" }), policySeg))),
      group("Capacity", "Switch a lever on, then drag. The engine re-runs when you release.",
      h("div.grid.grid-3", null,
        sliderLever("Bandwidth", "Override link speed (Mbps) for the chosen targets.", { min: 100, max: 10000, step: 100, fmt: (v) => `${fmtInt(v)} Mbps`, get: () => lever.bandwidth, set: (v) => { lever.bandwidth = v; }, initial: () => currentOf("bandwidth_mbps") }),
        sliderLever("Parallel recoveries", "Recovery slots per target.", { min: 1, max: 12, step: 1, fmt: (v) => `${v} slot${v === 1 ? "" : "s"}`, get: () => lever.concurrency, set: (v) => { lever.concurrency = v; }, initial: () => currentOf("concurrent_recoveries") }),
        sliderLever("Clean-room capacity", "Free space on every isolated target (TB).", { min: 0, max: 50, step: 0.5, fmt: (v) => `${v} TB`, get: () => lever.cleanRoomTb, set: (v) => { lever.cleanRoomTb = v; }, initial: () => Math.max(0, ...ref.targets.filter((t) => t.isolated).map((t) => t.available_tb || 0)) })),
      h("label.field.wi-inline", null, h("span", null, "Bandwidth and slot changes apply to ", h("span.hint", { text: "(one target, or all)" })), targetSel)),
      group("Availability", "Take recovery targets or whole regions out of service.",
        h("div.grid.grid-2", null,
          h("div.lever", null, h("h4", { text: "Targets out of service" }), checks(ref.targets.map((t) => ({ id: t.target_id, label: `${t.target_id} · ${t.target_type}` })), lever.unavailableTargets, "targets", toggleIn(lever.unavailableTargets))),
          h("div.lever", null, h("h4", { text: "Regions out of service" }), checks(regions.map((r) => ({ id: r, label: r })), lever.unavailableRegions, "regions", toggleIn(lever.unavailableRegions))))),
      group("Rules and objectives", "Change the clean-room rule or set one objective for every workload.",
        h("div.grid.grid-3", null,
          h("label.field", null, h("span", { text: "Clean-room rule" }), cleanSel),
          numInput("RPO objective for all (min)", () => lever.rpoOverride, (v) => { lever.rpoOverride = v; }),
          numInput("RTO objective for all (min)", () => lever.rtoOverride, (v) => { lever.rtoOverride = v; }))),
      group("Recover these first", "Moves the chosen workloads to the front of their wave. Prerequisites still come first.",
        checks(affected.map((w) => ({ id: w.workload_id, label: `${w.workload_id} · ${w.workload_name}` })), lever.prioritise, "priority", (id, on) => (on ? lever.prioritise.add(id) : lever.prioritise.delete(id)))),
      cycleEdges.length ? group("Circular dependency", "These workloads depend on each other. Choose one link to ignore.",
        h("label.field", { dataset: { cycle: "1" } }, h("span", { text: "Break a circular dependency" }),
          h("select.select", { disabled: !allowed, on: { change: (e) => { lever.breakEdge = e.target.value; rerun(); } } },
            h("option", { value: "", text: "Keep every dependency" }),
            cycleEdges.map((d) => h("option", { value: d.dependency_id, selected: lever.breakEdge === d.dependency_id, text: `${d.workload_id} needs ${d.depends_on_workload_id} (${d.dependency_id})` }))))) : null,
      h("p.small.muted", { text: "Every run is saved and recorded in the audit trail." })));
    refreshChanged();
  }

  const secLevers = h("div.wi-sec.wi-sec-first", null, card("Levers", "Each change re-runs the engine against the same baseline.", leversHost, [changedChip, resetBtn]));
  const stack = h("div.stack", null,
    !allowed ? callout(`${ROLE_LABEL[state.identity.role]} cannot run what-if analysis. Application owners and backup engineers can.`, "info", "Read-only role.") : null,
    secLevers, h("div.wi-status-host", null, status), out);
  mount(main,
    pageHead("Plan", "What-if lab", "Change capacity, availability, objectives or recovery order and see, workload by workload, what gets better or worse and why."),
    stack);
  drawLevers();
  if (allowed) run();
  else {
    mount(secBefore, emptyState("What-if analysis needs a planning role", "Switch to Application owner or Backup engineer in the top bar."));
  }
  return () => { ctrl?.abort(); };
}
