// Scenario simulator: pick an incident and run it, then walk through what the engine did one step at a time,
// ending on the readiness report and its downloads.
import { api, items } from "../api.js";
import { state, can, setResult, ROLE_LABEL } from "../state.js";
import { h, s, mount, pageHead, card, callout, errorBox, toast, fmtDate, verdictBadge, reducedMotion } from "../dom.js";
import { walkthrough, STEPS } from "./walkthrough.js";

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

/** What the engine does on every run, in order. The server runs them in milliseconds; the screen ticks them off one by one. */
const ENGINE_STAGES = [
  "Load the synthetic inventory and the scenario's rules",
  "Assess the trust state of every recovery point",
  "Pick the newest trusted point for each workload",
  "Check which recovery targets are eligible",
  "Order workloads into dependency waves",
  "Schedule restores across slots and bandwidth",
  "Estimate RTO P50 and P90 with a seeded Monte Carlo",
  "Compare every workload with its RPO and RTO",
  "Write the readiness report and the audit entry",
];

const svgPath = (d, cls) => s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: cls || null }, s("path", { d }));

function engineScreen(sc, seed, onBack) {
  const fast = reducedMotion();
  const rows = ENGINE_STAGES.map((t) => h("li", { dataset: { state: "todo" } },
    h("span.mk", null, s("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, s("path", { d: "m3.5 8.5 3 3 6-7" }))),
    h("span", { text: t })));
  const status = h("p.run-status", { text: "Running on the server…" });
  const extra = h("div");
  const bar = h("span.run-bar-fill");
  const progress = () => bar.style.setProperty("transform", `scaleX(${Math.min(1, Math.max(0, (i - 1) / rows.length))})`);
  const el = h("section.theatre", { "aria-busy": "true" }, h("div.stage", null, h("div.engine", null,
    h("div.scene-copy", null,
      h("p.step-no", { text: "Running the engine" }),
      h("h2", { text: sc.scenario_name }),
      h("p", { text: `Seed ${seed}. The same inputs and seed always give the same answer.` }),
      h("div.run-bar", { "aria-hidden": "true" }, bar), status, extra),
    h("ol", { "aria-label": "Engine stages" }, rows))));
  let i = 0;
  const tick = () => {
    if (i > 0) rows[i - 1].dataset.state = "done";
    if (i < rows.length) rows[i].dataset.state = "active";
    i += 1;
    progress();
  };
  tick();
  const iv = setInterval(() => { if (i <= rows.length) tick(); }, 150);
  return {
    el,
    finish(elapsed) {
      return new Promise((resolve) => {
        const end = () => {
          clearInterval(iv);
          rows.forEach((r) => { r.dataset.state = "done"; });
          bar.style.setProperty("transform", "scaleX(1)");
          el.removeAttribute("aria-busy");
          status.textContent = `The server ran all ${rows.length} stages in ${elapsed} ms. Opening the walkthrough…`;
          setTimeout(resolve, fast ? 0 : 700);
        };
        if (fast) { end(); return; }
        const wait = () => (i > rows.length ? setTimeout(end, 120) : setTimeout(wait, 50));
        wait();
      });
    },
    fail(err) {
      clearInterval(iv);
      el.removeAttribute("aria-busy");
      rows.forEach((r) => { if (r.dataset.state === "active") r.dataset.state = "todo"; });
      status.textContent = "The run did not complete.";
      mount(extra, errorBox(err), h("button.btn", { type: "button", style: { "margin-top": "12px" }, on: { click: onBack } }, "Back to scenarios"));
    },
    stop() { clearInterval(iv); },
  };
}

export async function render(main, { params, ref, signal, navigate }) {
  const canRun = can("run_simulation");
  let selected = ref.scenarios.find((x) => x.scenario_id === (params.scenario || state.selectedScenario)) || null;
  let seed = 42;
  let runCtrl = null;
  let active = null;
  let engine = null;
  const host = h("div");

  mount(main,
    pageHead("Plan", "Scenario simulator", "Pick an incident and run it. The engine then shows you what it did, one step at a time, and ends on a readiness report you can download in several formats."),
    host);

  const phase = (p) => { main.dataset.phase = p; };
  const teardown = () => { active?.cleanup(); active = null; engine?.stop(); engine = null; };
  const toTop = () => { if (host.getBoundingClientRect().top < 0) host.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" }); };
  const remember = (sc) => {
    state.selectedScenario = sc.scenario_id;
    history.replaceState(null, "", `#/simulate?scenario=${encodeURIComponent(sc.scenario_id)}`);
  };

  /* ---------- 1. setup: pick a scenario, then run ---------- */
  function showSetup() {
    phase("setup");
    teardown();
    runCtrl?.abort();
    const launch = h("aside.card.launch", { "aria-live": "polite" });
    const drawLaunch = () => {
      if (!selected) {
        mount(launch,
          h("p.eyebrow", { text: "Step 2" }),
          h("h2", { text: "Run the simulation" }),
          h("p.launch-empty", { text: "Pick an incident to see its rules and run it. Nothing runs until you press the button." }),
          h("button.btn.primary.lg", { type: "button", disabled: true }, svgPath("M7 4v16l13-8z", "fill"), "Run simulation"));
        return;
      }
      const sc = selected;
      const last = state.lastResult?.scenario_id === sc.scenario_id ? state.lastResult : null;
      const seedInput = h("input.input", { type: "number", min: 0, max: 2147483647, value: seed, "aria-label": "Random seed",
        on: { change: (e) => { const v = Number.parseInt(e.target.value, 10); seed = Number.isFinite(v) && v >= 0 ? v : 42; e.target.value = seed; } } });
      mount(launch,
        h("p.eyebrow", { text: TYPE_LABEL(sc.scenario_type) }),
        h("h2", { text: sc.scenario_name }),
        h("p.lede", { text: sc.description }),
        h("dl.kv", null,
          h("dt", { text: "Incident" }), h("dd", { text: fmtDate(sc.incident_time) }),
          sc.compromise_start_time ? [h("dt", { text: "Compromised from" }), h("dd", { text: fmtDate(sc.compromise_start_time) })] : null,
          h("dt", { text: "Workloads hit" }), h("dd", { text: String(sc.affected_workloads?.length || "All") }),
          h("dt", { text: "Rules" }), h("dd", { text: [
            sc.required_target_type ? `restore to ${sc.required_target_type}` : null,
            sc.require_immutable ? "immutable only" : null,
            sc.require_verified_integrity ? "verified integrity" : null,
            sc.require_clean_malware_scan ? "clean scan" : null,
          ].filter(Boolean).join(" · ") || "standard trust rules" })),
        canRun
          ? h("button.btn.primary.lg", { type: "button", on: { click: run } }, svgPath("M7 4v16l13-8z", "fill"), "Run simulation")
          : h("button.btn.dark.lg", { type: "button", on: { click: replayStored } }, svgPath("M7 4v16l13-8z", "fill"), "Replay the latest stored run"),
        canRun ? h("label.launch-meta", null, h("span", { text: "Seed" }), seedInput, h("span.small.muted.note", { text: "P50 and P90 come from a seeded Monte Carlo." })) : null,
        !canRun ? callout(`${ROLE_LABEL[state.identity.role]} can watch stored runs but not run the engine. Switch role in the top bar to run one.`, "info", "Read-only role.") : null,
        last ? h("div.stack", { style: { gap: "8px", "padding-top": "14px", "border-top": "1px solid var(--hairline)" } },
          h("div.row", { style: { "justify-content": "space-between" } }, h("span.small.muted", null, "Your last run ", h("span.mono", { text: last.simulation_id })), verdictBadge(last.overall_verdict)),
          h("div.row", { style: { gap: "6px" } },
            h("button.btn.sm", { type: "button", on: { click: () => resume(last, 0) } }, "Replay walkthrough"),
            h("button.btn.sm", { type: "button", on: { click: () => resume(last, STEPS.length - 1) } }, "Open its report"))) : null);
    };
    mount(host, h("div.setup", null,
      card("Choose an incident", `Step 1 · ${ref.scenarios.length} scenarios from the synthetic inventory`,
        scenarioPicker(ref.scenarios, selected?.scenario_id, (sc) => { selected = sc; remember(sc); drawLaunch(); })),
      launch));
    drawLaunch();
  }

  /* ---------- 2. run: engine screen, then the walkthrough ---------- */
  async function run() {
    if (!selected || !canRun) return;
    teardown();
    runCtrl?.abort();
    const ctrl = new AbortController();
    runCtrl = ctrl;
    signal.addEventListener("abort", () => ctrl.abort(), { once: true });
    phase("run");
    engine = engineScreen(selected, seed, showSetup);
    mount(host, engine.el);
    toTop();
    const t0 = performance.now();
    try {
      const result = await api.simulate({ scenario_id: selected.scenario_id, seed }, { signal: ctrl.signal });
      const elapsed = Math.round(performance.now() - t0);
      setResult(result);
      const repP = api.report(result.simulation_id, { signal: ctrl.signal }).catch((err) => {
        if (!ctrl.signal.aborted) toast(`Report not loaded: ${err.message}`, "error");
        return null;
      });
      await engine.finish(elapsed);
      const rep = await repP;
      if (ctrl.signal.aborted) return;
      start(result, rep, { elapsedMs: elapsed });
    } catch (err) {
      if (ctrl.signal.aborted) return;
      engine?.fail(err);
      toast(err.message, "error");
    }
  }

  function start(result, rep, opts = {}) {
    teardown();
    phase("walk");
    const actions = [
      h("button.btn.sm.ghost", { type: "button", on: { click: showSetup } }, svgPath("M15 6l-6 6 6 6"), "All scenarios"),
      canRun && selected ? h("button.btn.sm", { type: "button", on: { click: run } }, "Run again") : null,
    ];
    active = walkthrough(result, rep, { ref, navigate, onReplay: true, onNew: showSetup, actions, ...opts });
    mount(host, active.el);
    active.align();
  }

  async function resume(result, startAt) {
    let rep = null;
    try { rep = await api.report(result.simulation_id, { signal }); } catch (err) { if (!signal.aborted) toast(`Report not loaded: ${err.message}`, "error"); }
    if (signal.aborted) return;
    start(result, rep, { startAt });
  }

  /** Viewers cannot run the engine: replay the newest stored run for the scenario instead. */
  async function replayStored() {
    if (!selected) return;
    try {
      const sims = items(await api.simulations({ signal })).filter((x) => x.scenario_id === selected.scenario_id)
        .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
      if (!sims.length) { toast("No stored run for this scenario yet. Someone with a simulation role has to run it first.", "error"); return; }
      const [result, rep] = await Promise.all([
        api.simulation(sims[0].simulation_id, { signal }),
        api.report(sims[0].simulation_id, { signal }).catch(() => null),
      ]);
      if (signal.aborted) return;
      start(result, rep, { stored: true });
    } catch (err) { if (!signal.aborted) toast(err.message, "error"); }
  }

  showSetup();
  return () => { runCtrl?.abort(); teardown(); delete main.dataset.phase; };
}
