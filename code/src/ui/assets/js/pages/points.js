// Backup trust: which recovery points can be trusted for a scenario, and the rule behind each verdict.
import { api, items } from "../api.js";
import { state } from "../state.js";
import { h, s, mount, pageHead, card, errorBox, dataTable, chartTableToggle, trustBadge, badge, openDrawer, withTooltip, toneIcon,
  fmtMinutes, fmtInt, fmt1, fmtGB, fmtDate, TONE_COLOR, TRUST_TONE } from "../dom.js";
import { responsive, TRUST_ORDER, trustStack } from "../charts.js";

export const title = "Backup trust";
const PAGE = 25;

function pointDrawer(pt) {
  openDrawer(`${pt.recovery_point_id} · ${pt.workload_id}`,
    h("div.row", null, trustBadge(pt.trust_state, { lg: true }), h("span.chip", { text: pt.backup_type }), h("span.chip", { text: pt.target_name || pt.target_id || "—" })),
    h("dl.kv", null,
      h("dt", { text: "Created" }), h("dd", { text: fmtDate(pt.created_time) }),
      h("dt", { text: "Size" }), h("dd", { text: fmtGB(pt.backup_size_gb) }),
      h("dt", { text: "Backup job" }), h("dd", { text: `${pt.job_id} · ${pt.job_status || "—"}` }),
      h("dt", { text: "Integrity" }), h("dd", { text: pt.integrity_status }),
      h("dt", { text: "Malware scan" }), h("dd", { text: pt.malware_scan_status }),
      h("dt", { text: "Copies" }), h("dd", { text: [pt.immutable ? "immutable" : "mutable", pt.replicated ? "replicated" : "not replicated", pt.isolated_copy ? "isolated copy" : "no isolated copy"].join(" · ") })),
    h("section", null, h("h3", { text: "Trust rules applied" }),
      h("ol.trace", null, (pt.rule_trace || []).map((r) => h("li", { dataset: { kind: pt.trust_state === "Trusted" ? "select" : /CORRUPT|FAILED/.test(r) ? "blocked" : "skip" }, text: r })))),
    h("p.small.muted", { text: "Rules T1–T12 are evaluated in order; the first that applies decides the state." }));
}

/** Strip plot: one lane per trust state, points along time, compromise window shaded. */
function pointStrip(allPoints, scenario, days) {
  const end = scenario ? Date.parse(scenario.incident_time) : Math.max(...allPoints.map((p) => Date.parse(p.created_time)));
  const points = days ? allPoints.filter((p) => end - Date.parse(p.created_time) <= days * 86400e3) : allPoints;
  if (!points.length) return h("p.muted", { text: "No recovery points in this window." });
  return responsive((width) => {
    const left = width < 560 ? 84 : 110, right = 16, top = 28, lane = 34;
    const plotBottom = top + TRUST_ORDER.length * lane;
    const height = plotBottom + 24;
    const times = points.map((p) => Date.parse(p.created_time)).filter(Number.isFinite);
    const incident = scenario ? Date.parse(scenario.incident_time) : null;
    const compromise = scenario?.compromise_start_time ? Date.parse(scenario.compromise_start_time) : null;
    const t0 = Math.min(...times), t1 = Math.max(...times, incident || 0);
    const span = Math.max(t1 - t0, 3600e3);
    const x = (t) => left + ((t - t0) / span) * (width - left - right);
    const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": `${points.length} recovery points over time by trust state` });
    if (compromise && incident) {
      svg.append(s("rect", { x: x(compromise), y: top - 6, width: Math.max(2, x(incident) - x(compromise)), height: plotBottom - top + 6, fill: "var(--brand-gold-100)" }));
    }
    const ticks = Math.max(2, Math.min(7, Math.floor((width - left - right) / 90)));
    const grid = s("g", { class: "grid" });
    for (let i = 0; i <= ticks; i++) {
      const t = t0 + (span * i) / ticks;
      grid.append(s("line", { x1: x(t), x2: x(t), y1: top - 4, y2: plotBottom }));
      svg.append(s("text", { x: x(t), y: height - 6, "text-anchor": i === 0 ? "start" : i === ticks ? "end" : "middle", text: new Date(t).toLocaleString("en-GB", span < 4 * 86400e3 ? { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" } : { day: "2-digit", month: "short", timeZone: "UTC" }) }));
    }
    svg.prepend(grid);
    TRUST_ORDER.forEach((st, i) => {
      const cy = top + i * lane + lane / 2;
      svg.append(s("line", { x1: left, x2: width - right, y1: cy, y2: cy, stroke: "var(--hairline)" }));
      svg.append(s("text", { x: 0, y: cy + 4, class: "label-strong", text: st }));
    });
    if (incident) {
      svg.append(s("line", { x1: x(incident), x2: x(incident), y1: top - 6, y2: plotBottom, stroke: "var(--ink)", "stroke-width": 2 }));
      svg.append(s("text", { x: x(incident) - 4, y: top - 10, "text-anchor": "end", class: "label-strong", text: "Incident" }));
    }
    for (const p of points) {
      const lanei = TRUST_ORDER.indexOf(p.trust_state);
      if (lanei < 0) continue;
      const cy = top + lanei * lane + lane / 2;
      const g = s("g", { class: "mark" });
      g.append(s("circle", { cx: x(Date.parse(p.created_time)), cy, r: points.length > 60 ? 3.5 : 5, fill: TONE_COLOR[TRUST_TONE[p.trust_state]], stroke: "var(--surface)", "stroke-width": 1 }));
      withTooltip(g, p.recovery_point_id, [
        { label: "Created", value: fmtDate(p.created_time) },
        { label: "Trust", value: p.trust_state },
        { label: "Rule", value: (p.rule_trace?.[0] || "—").slice(0, 60) },
      ], () => pointDrawer(p));
      svg.append(g);
    }
    return h("div", null, svg, h("p.small.muted", { text: `Each dot is a recovery point (${points.length} shown). Lane = trust state; position = when it was taken.${compromise ? " Shaded band = compromise window." : ""}${incident ? " Black line = incident." : ""} Select a dot for its rule trace.` }));
  });
}

export async function render(main, { params, ref, signal }) {
  let wlId = ref.workloads.some((w) => w.workload_id === params.wl) ? params.wl : ref.workloads[0]?.workload_id;
  // Trust is always judged against an incident: the API leaves points unclassified without one.
  const pickScenario = (id) => (ref.scenarios.some((x) => x.scenario_id === id) ? id : null);
  let scenarioId = pickScenario(params.scenario) || pickScenario(state.selectedScenario) || ref.scenarios[0]?.scenario_id || "";
  let query = "";
  let ctrl = null;

  const listHost = h("div.pick-list", { role: "group", "aria-label": "Workloads" });
  // Stable section hosts: content is re-mounted into them when the workload or scenario changes.
  const secOverview = h("section.pts-sec", { "aria-label": "Trust overview" });
  const secTimeline = h("section.pts-sec", { "aria-label": "Recovery point timeline" });
  const secPoints = h("section.pts-sec", { "aria-label": "Recovery points" });
  const secJobs = h("section.pts-sec", { "aria-label": "Failed jobs" });
  const estateHost = h("section.pts-sec", { "aria-label": "Trust across workloads" });
  const detail = h("div.stack.pts-sections", null, secOverview, secTimeline, secPoints, secJobs, estateHost);

  const scenarioSel = h("select.select", { "aria-label": "Evaluate against scenario", on: { change: (e) => { scenarioId = e.target.value; state.selectedScenario = scenarioId; sync(); load(); loadEstate(); } } },
    ref.scenarios.map((x) => h("option", { value: x.scenario_id, selected: x.scenario_id === scenarioId, text: `${x.scenario_name} (${x.scenario_id})` })));

  const sync = () => history.replaceState(null, "", `#/points?wl=${encodeURIComponent(wlId)}${scenarioId ? `&scenario=${encodeURIComponent(scenarioId)}` : ""}`);

  function drawList() {
    const q = query.trim().toLowerCase();
    mount(listHost, ref.workloads.filter((w) => !q || `${w.workload_id} ${w.workload_name}`.toLowerCase().includes(q)).map((w) => {
      const ok = w.latest_integrity_status === "VERIFIED" && w.latest_malware_scan_status === "CLEAN";
      return h("button", { type: "button", "aria-pressed": String(w.workload_id === wlId), on: { click: () => { wlId = w.workload_id; sync(); drawList(); load(); } } },
        h("span.nm", null, h("strong", { text: w.workload_id }), h("span", { text: w.workload_name })),
        h("span.wl-state", { title: ok ? "Newest point verified and clean" : "Newest point needs attention", dataset: { tone: ok ? "good" : "warning" } }, toneIconSmall(ok ? "good" : "warning"), h("span", { text: ok ? "Clean" : "Check" })));
    }));
  }

  async function load() {
    ctrl?.abort();
    const mine = (ctrl = new AbortController());
    signal.addEventListener("abort", () => mine.abort(), { once: true });
    detail.classList.add("is-refreshing");
    try {
      const [pts, hist] = await Promise.all([api.recoveryPoints(wlId, scenarioId, { signal: mine.signal }), api.backupHistory(wlId, { signal: mine.signal })]);
      if (mine.signal.aborted) return;
      drawDetail(items(pts), items(hist));
    } catch (err) {
      if (!mine.signal.aborted) mount(detail, errorBox(err));
    } finally {
      if (ctrl === mine) detail.classList.remove("is-refreshing");
    }
  }

  function drawDetail(points, jobs) {
    const w = ref.workloads.find((x) => x.workload_id === wlId);
    const scenario = ref.scenarios.find((x) => x.scenario_id === scenarioId) || null;
    const counts = Object.fromEntries(TRUST_ORDER.map((k) => [k, points.filter((p) => p.trust_state === k).length]));
    const sorted = [...points].sort((a, b) => String(b.created_time).localeCompare(String(a.created_time)));
    const newestTrusted = sorted.find((p) => p.trust_state === "Trusted");
    const ref0 = scenario ? Date.parse(scenario.incident_time) : Date.parse(sorted[0]?.created_time);
    const loss = newestTrusted ? (ref0 - Date.parse(newestTrusted.created_time)) / 60000 : null;

    const mix = h("div.segbar", { role: "img", "aria-label": TRUST_ORDER.map((k) => `${k} ${counts[k]}`).join(", ") });
    for (const k of TRUST_ORDER) {
      if (!counts[k]) continue;
      const tone = TRUST_TONE[k];
      const seg = h("div", { style: { background: TONE_COLOR[tone], flex: `${counts[k]} 1 0` }, class: tone === "critical" ? null : "dark-text", text: counts[k] });
      withTooltip(seg, k, [{ label: "Points", value: String(counts[k]) }, { label: "Share", value: `${fmtInt((counts[k] / points.length) * 100)}%` }]);
      mix.append(seg);
    }

    let filter = "all", page = 0;
    const tableHost = h("div");
    const drawTable = () => {
      const rows = sorted.filter((p) => filter === "all" || p.trust_state === filter);
      const pages = Math.max(1, Math.ceil(rows.length / PAGE));
      page = Math.min(page, pages - 1);
      const slice = rows.slice(page * PAGE, page * PAGE + PAGE);
      mount(tableHost,
        dataTable([
          { label: "Point", value: (p) => h("span.mono", { text: p.recovery_point_id }) },
          { label: "Created", value: (p) => fmtDate(p.created_time) },
          { label: "Type", value: (p) => p.backup_type },
          { label: "Size", num: true, value: (p) => fmtGB(p.backup_size_gb) },
          { label: "Integrity", value: (p) => p.integrity_status },
          { label: "Malware", value: (p) => p.malware_scan_status },
          { label: "Immutable", value: (p) => (p.immutable ? "Yes" : "No") },
          { label: "Stored on", value: (p) => p.target_id || "—" },
          { label: "Trust", value: (p) => trustBadge(p.trust_state) },
          { label: "Deciding rule", value: (p) => h("span.small", { text: p.rule_trace?.[0] || "—" }) },
        ], slice, { onRowClick: pointDrawer, caption: "Recovery points" }),
        h("div.pager", null,
          h("span", { text: `${rows.length ? page * PAGE + 1 : 0}–${Math.min(rows.length, (page + 1) * PAGE)} of ${rows.length}` }),
          h("button.btn.sm", { type: "button", disabled: page === 0, on: { click: () => { page -= 1; drawTable(); } } }, "Previous"),
          h("button.btn.sm", { type: "button", disabled: page >= pages - 1, on: { click: () => { page += 1; drawTable(); } } }, "Next")));
    };
    const filterSeg = h("div.segmented", { role: "group", "aria-label": "Filter by trust" },
      ["all", ...TRUST_ORDER].map((f) => h("button", { type: "button", "aria-pressed": String(f === filter), text: f === "all" ? "All" : `${f} ${counts[f]}`,
        on: { click: (e) => { filter = f; page = 0; for (const b of e.target.parentNode.children) b.setAttribute("aria-pressed", String(b === e.target)); drawTable(); } } })));
    drawTable();

    const ok = jobs.filter((j) => j.status === "SUCCESS").length;
    const failed = jobs.filter((j) => j.status !== "SUCCESS").sort((a, b) => String(b.start_time).localeCompare(String(a.start_time)));
    const avgDur = jobs.length ? jobs.reduce((a, j) => a + (j.duration_minutes || 0), 0) / jobs.length : 0;

    let windowDays = scenario ? 14 : 0;
    const windowSeg = h("div.segmented", { role: "group", "aria-label": "Time window" },
      [[14, "14 days"], [90, "90 days"], [0, "All"]].map(([d, t]) => h("button", { type: "button", "aria-pressed": String(d === windowDays), text: t,
        on: { click: (e) => { windowDays = d; for (const b of e.target.parentNode.children) b.setAttribute("aria-pressed", String(b === e.target)); stripView.redraw(); } } })));
    const stripView = chartTableToggle(() => pointStrip(points, scenario, windowDays), () => dataTable([
      { label: "Trust state", value: (k) => trustBadge(k) },
      { label: "Points", num: true, value: (k) => counts[k] },
      { label: "Newest", value: (k) => fmtDate(sorted.find((p) => p.trust_state === k)?.created_time) },
    ], TRUST_ORDER, { caption: "Trust state summary" }));

    mount(secOverview,
      h("div.stack", null,
        h("div.grid.grid-3", null,
          h("div.card.tile.accent", null, h("div.label", { text: "Newest trusted point" }), h("div.value", { text: newestTrusted ? newestTrusted.recovery_point_id : "None" }),
            h("div.foot", { text: newestTrusted ? fmtDate(newestTrusted.created_time) : "Nothing passes the trust rules" })),
          h("div.card.tile", null, h("div.label", { text: scenario ? "Data lost if restored from it" : "Age at newest backup" }), h("div.value.tnum", { text: loss == null ? "—" : fmtMinutes(loss) }),
            h("div.foot", { class: loss != null && loss > w.rpo_minutes ? "dev-over" : null, text: `RPO objective ${fmtMinutes(w.rpo_minutes)}${loss != null && loss > w.rpo_minutes ? " · exceeded" : ""}` })),
          h("div.card.tile", null, h("div.label", { text: "Backup job success" }), h("div.value.tnum", null, `${fmt1(jobs.length ? (ok / jobs.length) * 100 : 0)}%`, h("small", { text: `${ok}/${jobs.length}` })),
            h("div.foot", { text: `Average job ${fmtMinutes(avgDur)} · ${failed.length} failed or warned` }))),
        card(`Trust mix · ${w.workload_id} ${w.workload_name}`, scenario ? `Evaluated against ${scenario.scenario_name}: points inside the compromise window are untrusted.` : "Standing trust, with no incident applied.",
          h("div.stack", null, mix, h("div.row", null, TRUST_ORDER.map((k) => h("span.badge", { dataset: { tone: TRUST_TONE[k] } }, toneIcon(TRUST_TONE[k]), `${k} · ${counts[k]}`)))))));
    mount(secTimeline, card("Recovery point timeline", scenario ? "Window ends at the incident." : "Window ends at the newest point.", stripView.body, [windowSeg, stripView.toggle]));
    mount(secPoints, card(`Recovery points · ${points.length}`, "Newest first. Select a point for its full rule trace.", tableHost, filterSeg));
    mount(secJobs, card(`Failed and warning backup jobs · ${failed.length}`, `Gaps here widen the data-loss window.${failed.length > 12 ? ` Showing the 12 most recent of ${failed.length}.` : ""}`, failed.length ? dataTable([
      { label: "Job", value: (j) => h("span.mono", { text: j.job_id }) },
      { label: "Started", value: (j) => fmtDate(j.start_time) },
      { label: "Status", value: (j) => badge(j.status, j.status === "FAILED" ? "serious" : "warning") },
      { label: "Error", value: (j) => j.error_code || "—" },
      { label: "Target", value: (j) => j.target_id },
    ], failed.slice(0, 12), { caption: "Failed jobs" }) : h("p.muted", { text: "Every backup job succeeded." })));
  }

  /** Estate view for a scenario: trust mix of each affected workload (bounded to the scenario's scope). */
  async function loadEstate() {
    const scenario = ref.scenarios.find((x) => x.scenario_id === scenarioId);
    if (!scenario) { mount(estateHost); estateHost.hidden = true; return; }
    estateHost.hidden = false;
    const ids = (scenario.affected_workloads?.length ? scenario.affected_workloads : ref.workloads.map((w) => w.workload_id)).slice(0, 40);
    mount(estateHost, card("Trust across the scenario's workloads", `Recovery points per workload under ${scenario.scenario_name}.`, h("div.loading-line")));
    try {
      const results = await Promise.all(ids.map((id) => api.recoveryPoints(id, scenarioId, { signal })));
      const rows = results.map((r, i) => {
        const w = ref.workloads.find((x) => x.workload_id === ids[i]) || { workload_name: "" };
        const counts = {};
        for (const p of items(r)) counts[p.trust_state] = (counts[p.trust_state] || 0) + 1;
        return { workload_id: ids[i], workload_name: w.workload_name, counts };
      });
      const view = chartTableToggle(() => trustStack(rows, { onSelect: (r) => { wlId = r.workload_id; sync(); drawList(); load(); window.scrollTo({ top: 0, behavior: "smooth" }); } }),
        () => dataTable([{ label: "Workload", value: (r) => `${r.workload_id} · ${r.workload_name}` }, ...TRUST_ORDER.map((k) => ({ label: k, num: true, value: (r) => r.counts[k] || 0 }))], rows, { caption: "Trust per workload" }));
      mount(estateHost, card("Trust across the scenario's workloads", `Recovery points per workload under ${scenario.scenario_name}. Select a bar to inspect that workload.`, view.body, view.toggle));
    } catch (err) {
      if (!signal.aborted) mount(estateHost, errorBox(err));
    }
  }

  const search = h("input.input", { type: "search", placeholder: "Find workload", "aria-label": "Find workload", on: { input: (e) => { query = e.target.value; drawList(); } } });
  const pinned = h("div.card.pts-list", null, search, listHost);
  mount(main,
    pageHead("Investigate", "Backup trust", "A backup only counts if it can be trusted. See which recovery points pass the trust rules for an incident, and exactly which rule rejected the rest."),
    h("div.stack", null,
      h("div.card.pts-scenario", null,
        h("label.field", null, h("span", { text: "Evaluate against" }), scenarioSel),
        h("p.small.muted", { text: "Rules T1–T12 judge job success, integrity, malware scan, immutability, expiry and the compromise window." })),
      h("div.split", null,
        pinned,
        detail)));
  drawList();
  await load();
  loadEstate();
  return () => { ctrl?.abort(); };
}

function toneIconSmall(tone) {
  const i = toneIcon(tone);
  i.setAttribute("width", "16");
  i.setAttribute("height", "16");
  i.querySelector("path").style.fill = TONE_COLOR[tone];
  return i;
}
