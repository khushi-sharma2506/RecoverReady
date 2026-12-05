// Readiness report pieces shared by the simulator's final screen and the Reports page:
// section titles and renderer, the 15-section reader, download/share options and the printable report.
import { api } from "../api.js";
import { h, s, mount, dataTable, verdictBadge, fmtMinutes, fmtDate, toast, stagger, tabs } from "../dom.js";

export const SECTION_INTRO = {
  1: "The run in one paragraph: overall verdict, how many workloads miss an objective, the critical path and the main bottleneck.",
  2: "The incident being simulated and the rules it imposes on recovery.",
  3: "Which workloads are hit, grouped by verdict.",
  4: "Each affected workload with its verdict and the engine's explanation.",
  5: "Which recovery points were trusted, and why newer ones were skipped.",
  6: "The recovery point chosen for each workload.",
  7: "Which recovery targets each workload could use, and why the others were rejected.",
  8: "Recovery waves, the critical path and any circular dependencies.",
  9: "How the run loads each recovery target.",
  10: "Data loss for each workload against its RPO.",
  11: "Recovery time for each workload against its RTO, stage by stage.",
  12: "The shared constraint that delays recovery most.",
  13: "Changes that would close the gaps.",
  14: "Controlled restores performed for this scenario, with hash evidence.",
  15: "Every assumption behind the modelled numbers, and what the simulation does not cover.",
};

export const sectionNo = (key) => parseInt(key, 10);
export const sectionTitle = (key) => String(key).replace(/^\d+_/, "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase())
  .replace(/\brpo\b/i, "RPO").replace(/\brto\b/i, "RTO");
export const sortedSections = (rep) => Object.entries(rep?.sections || {}).sort((a, b) => sectionNo(a[0]) - sectionNo(b[0]));
export const sectionByNo = (rep, n) => sortedSections(rep).find(([k]) => sectionNo(k) === n) || null;

/**
 * Corrective actions as a list of strings. Section 13 is a plain list from older servers and
 * { corrective_actions, comparison } from newer ones, so accept both and fall back to the result.
 */
export function reportActions(rep, result = rep?.result) {
  const s13 = sectionByNo(rep, 13)?.[1];
  const fromReport = Array.isArray(s13) ? s13 : s13?.corrective_actions;
  const list = Array.isArray(fromReport) && fromReport.length ? fromReport : result?.corrective_actions;
  if (!Array.isArray(list)) return [];
  return list.map((a) => (typeof a === "string" ? a : a?.action || a?.summary || JSON.stringify(a)));
}

/** Critical path workload IDs; newer management summaries carry only the minutes. */
export function criticalPath(rep) {
  const ms = rep?.management_summary || {};
  const path = ms.critical_path || rep?.result?.critical_path || sectionByNo(rep, 1)?.[1]?.critical_path;
  return Array.isArray(path) ? path : [];
}

export function brief(v) {
  if (v == null) return "—";
  if (Array.isArray(v)) return v.length && typeof v[0] !== "object" ? v.join(", ") : `${v.length} item(s)`;
  if (typeof v === "object") return Object.entries(v).map(([k, x]) => `${k}: ${typeof x === "object" ? JSON.stringify(x) : x}`).join("; ");
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

const label = (k) => k.replace(/_/g, " ");

/** Render any report section: dict -> key/value, list of rows -> table, list of text -> numbered list. */
export function renderSection(value) {
  if (Array.isArray(value)) {
    if (!value.length) return h("p.muted", { text: "Nothing to report for this run." });
    if (typeof value[0] !== "object") return h("ol.list-actions", null, value.map((x) => h("li", { text: String(x) })));
    const keys = Object.keys(value[0]).slice(0, 8);
    return dataTable(keys.map((k) => ({
      label: label(k),
      num: typeof value[0][k] === "number",
      value: (r) => (k.endsWith("verdict") ? verdictBadge(r[k]) : /minutes$/.test(k) && typeof r[k] === "number" ? fmtMinutes(r[k]) : h("span.small", { text: brief(r[k]) })),
    })), value);
  }
  if (value && typeof value === "object") {
    return h("dl.kv", null, Object.entries(value).flatMap(([k, v]) => [
      h("dt", { text: label(k) }),
      h("dd", null, k.endsWith("verdict") ? verdictBadge(v) : /minutes$/.test(k) && typeof v === "number" ? fmtMinutes(v)
        : Array.isArray(v) && v.length ? renderSection(v) : brief(v)),
    ]));
  }
  return h("p", { text: String(value ?? "—") });
}

/* ---------- section reader: table of contents + one animated section at a time ---------- */

export function sectionReader(rep, startNo) {
  const sections = sortedSections(rep);
  if (!sections.length) return h("p.muted", { text: "This report has no sections." });
  let idx = Math.max(0, sections.findIndex(([k]) => sectionNo(k) === startNo));
  const toc = h("ol.toc", { "aria-label": "Report sections" });
  const body = h("div.reader-body", { "aria-live": "polite" });
  const draw = (focus = false) => {
    mount(toc, sections.map(([k], i) => h("li", null, h("button", { type: "button", "aria-current": String(i === idx), on: { click: () => { idx = i; draw(true); } } },
      h("span.n", { text: String(sectionNo(k)).padStart(2, "0") }), h("span", { text: sectionTitle(k) })))));
    idx = Math.min(Math.max(idx, 0), sections.length - 1); // clamp: a stale click must not index past the ends
    const [key, value] = sections[idx];
    const n = sectionNo(key);
    const panel = h("div.tab-panel.stack", { style: { gap: "14px" } },
      h("p.eyebrow", { text: `Section ${n} of ${sections.length}` }),
      h("h3", { text: sectionTitle(key) }),
      SECTION_INTRO[n] ? h("p.intro", { text: SECTION_INTRO[n] }) : null,
      renderSection(value),
      h("div.reader-nav", null,
        h("button.btn.sm", { type: "button", disabled: idx === 0, on: { click: () => { idx -= 1; draw(true); } } }, idx > 0 ? `← ${sectionTitle(sections[idx - 1][0])}` : "← Previous"),
        h("button.btn.sm", { type: "button", disabled: idx === sections.length - 1, on: { click: () => { idx += 1; draw(true); } } }, idx < sections.length - 1 ? `${sectionTitle(sections[idx + 1][0])} →` : "Next →")));
    mount(body, panel);
    if (focus && body.getBoundingClientRect().top < 120) body.scrollIntoView({ block: "start", behavior: "smooth" });
  };
  draw();
  return h("div.reader", null, toc, body);
}

/* ---------- exports ---------- */

const round1 = (v) => (typeof v === "number" ? Math.round(v * 10) / 10 : v);

/** Spreadsheet cell: quoted when needed, and text that a spreadsheet would run as a formula is neutralised. */
function csvCell(v) {
  if (v === null || v === undefined) return "";
  if (typeof v === "number") return String(v);
  let t = String(v);
  if (/^[=+\-@\t\r]/.test(t)) t = `'${t}`;
  return /[",\n\r]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
}

export function workloadCsv(result) {
  const cols = [
    ["workload_id", (p) => p.workload_id],
    ["workload_name", (p) => p.workload_name],
    ["wave", (p) => p.wave],
    ["verdict", (p) => p.verdict],
    ["rpo_objective_minutes", (p) => p.rpo_objective_minutes],
    ["rpo_modelled_minutes", (p) => round1(p.rpo_estimated_minutes)],
    ["rpo_deviation_minutes", (p) => (p.rpo_estimated_minutes == null ? null : round1(p.rpo_estimated_minutes - p.rpo_objective_minutes))],
    ["rpo_verdict", (p) => p.rpo_verdict],
    ["rto_objective_minutes", (p) => p.rto_objective_minutes],
    ["rto_modelled_minutes", (p) => (p.verdict === "Blocked" ? null : round1(p.rto_breakdown?.total_minutes))],
    ["rto_p50_minutes", (p) => (p.verdict === "Blocked" ? null : round1(p.rto_breakdown?.p50_minutes))],
    ["rto_p90_minutes", (p) => (p.verdict === "Blocked" ? null : round1(p.rto_breakdown?.p90_minutes))],
    ["rto_deviation_minutes", (p) => (p.verdict === "Blocked" ? null : round1(p.rto_breakdown?.total_minutes - p.rto_objective_minutes))],
    ["rto_verdict", (p) => p.rto_verdict],
    ["recovery_point_id", (p) => p.selected_recovery_point_id],
    ["recovery_point_time", (p) => p.selected_recovery_point_time],
    ["target_id", (p) => p.selected_target_id],
    ["online_minutes", (p) => round1(p.online_minutes)],
    ["slowest_stage", (p) => p.bottleneck],
    ["blocker", (p) => p.blocker],
    ["explanation", (p) => p.explanation],
  ];
  const lines = [cols.map(([k]) => k).join(",")];
  for (const p of result.workload_plans || []) lines.push(cols.map(([, f]) => csvCell(f(p))).join(","));
  return `${lines.join("\r\n")}\r\n`;
}

export function summaryText(rep) {
  const ms = rep.management_summary || {};
  const recs = reportActions(rep);
  const mix = Object.entries(ms.verdict_breakdown || {}).map(([v, n]) => `${v} ${n}`).join(", ");
  return [
    `RecoverReady readiness report: ${ms.scenario_name} (${rep.simulation_id})`,
    `Overall verdict: ${ms.overall_verdict}. ${ms.affected_workloads_count} workloads affected (${mix}).`,
    `Critical path: ${criticalPath(rep).join(" -> ") || "none"}, ${fmtMinutes(ms.critical_path_minutes)}.`,
    `Bottleneck: ${ms.bottleneck_summary || "none"}`,
    recs.length ? "Top actions:" : null,
    ...recs.slice(0, 5).map((r, i) => `${i + 1}. ${r}`),
    "Modelled estimate on synthetic data. No production system was contacted.",
  ].filter(Boolean).join("\n");
}

function saveText(text, filename, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = h("a", { href: url, download: filename, hidden: true });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

/** The whole report laid out for paper; shown only while printing. */
export function printableReport(rep) {
  const ms = rep.management_summary || {};
  return h("div.print-report", null,
    h("p.pr-kicker", { text: "RecoverReady · Recovery readiness report" }),
    h("h1", { text: ms.scenario_name || rep.simulation_id }),
    h("p.pr-meta", { text: `${rep.simulation_id} · inputs ${String(rep.result?.inputs_hash || "").slice(0, 16)} · overall verdict ${ms.overall_verdict} · printed ${fmtDate(new Date().toISOString())}` }),
    h("div.pr-rule"),
    sortedSections(rep).map(([k, v]) => h("section", null,
      h("h2", { text: `${sectionNo(k)}. ${sectionTitle(k)}` }),
      renderSection(v))),
    h("p.pr-foot", { text: "Simulation only. Modelled estimates from synthetic inventory; no production system was contacted and no real restore was performed." }));
}

export function printReport(rep) {
  document.querySelector(".print-report")?.remove();
  const el = printableReport(rep);
  document.body.append(el);
  document.body.classList.add("has-print-report");
  const done = () => {
    el.remove();
    document.body.classList.remove("has-print-report");
    window.removeEventListener("afterprint", done);
  };
  window.addEventListener("afterprint", done);
  setTimeout(() => window.print(), 60);
}

const DL_ICON = "M12 4v11M7 10l5 5 5-5M5 20h14";
const COPY_ICON = "M9 9h10v11H9zM5 15V4h10";
const PRINT_ICON = "M7 9V4h10v5M7 17H5v-6h14v6h-2M7 14h10v6H7z";

/** Download and share options for one report. */
export function downloadOptions(rep) {
  const id = rep.simulation_id;
  const base = `recoverready-${id}`;
  const options = [
    { primary: true, fmt: "PDF", title: "Print or PDF", desc: "Formatted report for sign-off. In the print dialog, choose Save as PDF.", icon: PRINT_ICON,
      run: () => printReport(rep) },
    { fmt: "HTML", title: "Web page", desc: "Standalone report with no scripts, served by the API.", href: api.reportUrl(id, "html") },
    { fmt: "MD", title: "Markdown", desc: "For tickets, wikis and pull requests.", href: api.reportUrl(id, "markdown") },
    { fmt: "JSON", title: "Full data", desc: "The complete result and all 15 sections, machine-readable.", href: api.reportUrl(id, "json") },
    { fmt: "CSV", title: "Spreadsheet", desc: "One row per workload: objectives, modelled values, deviations, reasons.",
      run: () => { saveText(workloadCsv(rep.result || {}), `${base}-workloads.csv`, "text/csv;charset=utf-8"); toast(`Saved ${base}-workloads.csv`); } },
    { fmt: "TEXT", title: "Copy summary", desc: "The executive summary as plain text, ready to paste into email or chat.", icon: COPY_ICON,
      run: async () => {
        try { await navigator.clipboard.writeText(summaryText(rep)); toast("Executive summary copied to the clipboard."); }
        catch { saveText(summaryText(rep), `${base}-summary.txt`, "text/plain;charset=utf-8"); toast("Clipboard unavailable, so the summary was saved as a text file."); }
      } },
  ];
  const cards = options.map((o) => {
    const inner = [
      h("span.fmt", null, o.fmt, s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: o.icon || DL_ICON }))),
      h("strong", { text: o.title }),
      h("span.d", { text: o.desc }),
    ];
    return o.href
      ? h(`a.dl-card${o.primary ? ".primary" : ""}`, { href: o.href, download: "", rel: "noopener" }, inner)
      : h(`button.dl-card${o.primary ? ".primary" : ""}`, { type: "button", on: { click: o.run } }, inner);
  });
  stagger(cards);
  return h("div.downloads", null, cards);
}

/** Tabs over the report: the 15-section reader and any extra panels the caller supplies. */
export function reportTabs(rep, { startSection, extra = [] } = {}) {
  const host = h("div");
  const panels = [["sections", "Report sections", sortedSections(rep).length, () => sectionReader(rep, startSection)], ...extra];
  const show = (v) => {
    const p = panels.find((x) => x[0] === v) || panels[0];
    mount(host, h("div.tab-panel", null, p[3]()));
  };
  const bar = tabs(panels.map(([v, t, c]) => [v, t, c]), panels[0][0], show, { label: "Report views" });
  show(panels[0][0]);
  return h("div.stack", null, bar, host);
}
