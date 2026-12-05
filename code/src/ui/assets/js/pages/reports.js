// Reports and audit: stored runs, the 15-section readiness report, downloads, and the hash-chained audit trail.
import { api, items } from "../api.js";
import { can } from "../state.js";
import { h, mount, pageHead, card, callout, errorBox, emptyState, dataTable, openDrawer, verdictBadge, badge, toast, fmtDate, fmtMinutes } from "../dom.js";
import { renderResults } from "./results.js";
import { refreshAuditStatus } from "../main.js";

export const title = "Reports and audit";
const AUDIT_PAGE = 50;

const sectionTitle = (key) => key.replace(/^\d+_/, "").replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase()).replace(/\bRpo\b/i, "RPO").replace(/\bRto\b/i, "RTO");

function brief(v) {
  if (v == null) return "—";
  if (Array.isArray(v)) return v.length && typeof v[0] !== "object" ? v.join(", ") : `${v.length} item(s)`;
  if (typeof v === "object") return Object.entries(v).map(([k, x]) => `${k}: ${typeof x === "object" ? JSON.stringify(x) : x}`).join("; ");
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

/** Render any report section generically: dict -> key/value, list of rows -> table, list of text -> list. */
function renderSection(value) {
  if (Array.isArray(value)) {
    if (!value.length) return h("p.muted", { text: "Nothing to report." });
    if (typeof value[0] !== "object") return h("ol.list-actions", null, value.map((x) => h("li", { text: String(x) })));
    const keys = Object.keys(value[0]).slice(0, 8);
    return dataTable(keys.map((k) => ({
      label: k.replace(/_/g, " "),
      num: typeof value[0][k] === "number",
      value: (r) => (k.endsWith("verdict") ? verdictBadge(r[k]) : /minutes$/.test(k) && typeof r[k] === "number" ? fmtMinutes(r[k]) : h("span.small", { text: brief(r[k]) })),
    })), value);
  }
  if (value && typeof value === "object") {
    return h("dl.kv", null, Object.entries(value).flatMap(([k, v]) => [
      h("dt", { text: k.replace(/_/g, " ") }),
      h("dd", null, k.endsWith("verdict") ? verdictBadge(v) : /minutes$/.test(k) && typeof v === "number" ? fmtMinutes(v)
        : Array.isArray(v) && v.length && typeof v[0] === "object" ? renderSection(v) : brief(v)),
    ]));
  }
  return h("p", { text: String(value ?? "—") });
}

export async function render(main, { params, ref, signal, navigate }) {
  let tab = params.tab === "audit" ? "audit" : "reports";
  const body = h("div");
  const tabs = h("div.segmented", { role: "tablist", "aria-label": "View" },
    [["reports", "Readiness reports"], ["audit", "Audit trail"]].map(([v, t]) => h("button", { type: "button", role: "tab", "aria-pressed": String(tab === v), "aria-selected": String(tab === v), text: t,
      on: { click: (e) => { tab = v; for (const b of e.target.parentNode.children) { b.setAttribute("aria-pressed", String(b === e.target)); b.setAttribute("aria-selected", String(b === e.target)); } history.replaceState(null, "", `#/reports?tab=${v}`); draw(); } } })));

  mount(main,
    pageHead("Prove & govern", "Reports and audit", "Every run produces a readiness report. Every action, allowed or refused, lands in a tamper-evident audit chain.", tabs),
    body);

  async function draw() { if (tab === "audit") await drawAudit(); else await drawReports(); }

  /* ---------- reports ---------- */
  async function drawReports() {
    mount(body, h("div.loading-line"));
    let sims;
    try { sims = items(await api.simulations({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))); }
    catch (err) { if (!signal.aborted) mount(body, errorBox(err)); return; }
    if (!sims.length) { mount(body, emptyState("No reports yet", "Run a scenario in the simulator; its report appears here.", "M7 3h7l5 5v13H7z")); return; }
    let selected = sims.find((x) => x.simulation_id === params.sim)?.simulation_id || sims[0].simulation_id;
    const list = h("div.pick-list", { role: "group", "aria-label": "Simulation runs" });
    const view = h("div.stack");
    const drawList = () => mount(list, sims.map((x) => h("button", { type: "button", "aria-pressed": String(x.simulation_id === selected),
      on: { click: () => { selected = x.simulation_id; history.replaceState(null, "", `#/reports?sim=${encodeURIComponent(selected)}`); drawList(); loadReport(); } } },
      h("span.nm", null, h("strong", { text: x.scenario_name }), h("span", { text: `${x.simulation_id} · ${fmtDate(x.created_at)}` })), verdictBadge(x.overall_verdict))));

    async function loadReport() {
      view.classList.add("is-refreshing");
      try {
        const rep = await api.report(selected, { signal });
        const ms = rep.management_summary || {};
        const breakdown = Object.entries(ms.verdict_breakdown || {});
        const sections = Object.entries(rep.sections || {}).sort((a, b) => parseInt(a[0], 10) - parseInt(b[0], 10));
        const sectionHost = h("div");
        let current = sections[0]?.[0];
        const nav = h("div.pick-list", { style: { "max-height": "none" } });
        const drawSection = () => {
          mount(nav, sections.map(([k]) => h("button", { type: "button", "aria-pressed": String(k === current), on: { click: () => { current = k; drawSection(); } } },
            h("span.nm", null, h("strong", { text: `${parseInt(k, 10)}. ${sectionTitle(k)}` })))));
          mount(sectionHost, renderSection(rep.sections[current]));
        };
        drawSection();
        const dl = (fmt, label) => h("a.btn.sm", { href: api.reportUrl(selected, fmt), download: "", rel: "noopener" }, label);
        mount(view,
          h("div.verdict-banner", { dataset: { tone: { Met: "good", "At risk": "warning", Failed: "serious", Blocked: "critical" }[ms.overall_verdict] || "neutral" } },
            h("div", null, verdictBadge(ms.overall_verdict, { lg: true })),
            h("div", null, h("h2", { text: `${ms.scenario_name} · ${ms.affected_workloads_count} workloads` }),
              h("p", { text: ms.bottleneck_summary || "" }),
              h("div.row", { style: { "margin-top": "8px" } }, breakdown.map(([v, n]) => h("span.chip", { text: `${v}: ${n}` })), h("span.chip", { text: `Critical path ${fmtMinutes(ms.critical_path_minutes)}` }))),
            h("div.ids", null, h("div.mono", { text: selected }),
              h("div.row", { style: { "margin-top": "8px", "justify-content": "flex-end" } }, dl("json", "JSON"), dl("html", "HTML"), dl("markdown", "Markdown")))),
          card("Report sections", "The full technical report, section by section.", h("div.split", null, nav, sectionHost)),
          h("details.card", null, h("summary", { style: { cursor: "pointer", "font-weight": "700" }, text: "Interactive results for this run" }),
            h("div", { style: { "margin-top": "14px" } }, renderResults(rep.result, { ref, navigate }))));
      } catch (err) {
        if (!signal.aborted) mount(view, errorBox(err));
      } finally { view.classList.remove("is-refreshing"); }
    }
    mount(body, h("div.split", null, h("div.card", { style: { padding: "12px" } }, h("p.small.muted", { style: { margin: "0 0 8px 4px" }, text: `${sims.length} stored run(s)` }), list), view));
    drawList();
    await loadReport();
  }

  /* ---------- audit ---------- */
  async function drawAudit() {
    mount(body, h("div.loading-line"));
    let data;
    try { data = await api.audit({ signal }); }
    catch (err) { if (!signal.aborted) mount(body, errorBox(err)); return; }
    const v = data.verification || {};
    const entries = data.entries || [];
    const actions = [...new Set(entries.map((e) => e.action))].sort();
    const outcomes = [...new Set(entries.map((e) => e.outcome))].sort();
    let fAction = "all", fOutcome = "all", q = "", page = 0;
    const tableHost = h("div");
    const outcomeTone = (o) => (/DENIED|REFUSED|BLOCKED|FAILED|VIOLATION/i.test(o) ? "critical" : /PENDING/i.test(o) ? "warning" : /REJECT/i.test(o) ? "neutral" : "good");

    const entryDrawer = (e) => openDrawer(`Audit entry #${e.seq}`,
      h("div.row", null, badge(e.outcome, outcomeTone(e.outcome), { lg: true }), h("span.chip", { text: e.action })),
      h("dl.kv", null,
        h("dt", { text: "When" }), h("dd", { text: fmtDate(e.timestamp) }),
        h("dt", { text: "Actor" }), h("dd", { text: `${e.actor} (${e.role})` }),
        h("dt", { text: "Resource" }), h("dd", { class: "mono", text: e.resource }),
        h("dt", { text: "Details" }), h("dd", { class: "mono", text: JSON.stringify(e.details || {}) }),
        h("dt", { text: "Previous hash" }), h("dd", { class: "hash", text: e.prev_hash }),
        h("dt", { text: "Entry hash" }), h("dd", { class: "hash", text: e.entry_hash })),
      callout("Each entry's hash covers its own fields and the previous entry's hash. Editing or deleting any entry breaks every hash after it, which verification detects.", "info"));

    const drawTable = () => {
      const needle = q.trim().toLowerCase();
      const rows = entries.filter((e) => (fAction === "all" || e.action === fAction) && (fOutcome === "all" || e.outcome === fOutcome)
        && (!needle || `${e.actor} ${e.resource} ${e.action}`.toLowerCase().includes(needle)));
      const pages = Math.max(1, Math.ceil(rows.length / AUDIT_PAGE));
      page = Math.min(page, pages - 1);
      mount(tableHost,
        dataTable([
          { label: "#", num: true, value: (e) => e.seq },
          { label: "When", value: (e) => fmtDate(e.timestamp) },
          { label: "Actor", value: (e) => h("div.cell-name", null, h("strong", { text: e.actor }), h("span", { text: e.role })) },
          { label: "Action", value: (e) => h("span.mono", { text: e.action }) },
          { label: "Resource", value: (e) => h("span.mono", { text: e.resource }) },
          { label: "Outcome", value: (e) => badge(e.outcome, outcomeTone(e.outcome)) },
          { label: "Entry hash", value: (e) => h("span.hash", { title: e.entry_hash, text: `${String(e.entry_hash).slice(0, 12)}…` }) },
        ], rows.slice(page * AUDIT_PAGE, (page + 1) * AUDIT_PAGE), { onRowClick: entryDrawer, caption: "Audit entries" }),
        h("div.pager", null,
          h("span", { text: `${rows.length ? page * AUDIT_PAGE + 1 : 0}–${Math.min(rows.length, (page + 1) * AUDIT_PAGE)} of ${rows.length}` }),
          h("button.btn.sm", { type: "button", disabled: page === 0, on: { click: () => { page -= 1; drawTable(); } } }, "Previous"),
          h("button.btn.sm", { type: "button", disabled: page >= pages - 1, on: { click: () => { page += 1; drawTable(); } } }, "Next")));
    };
    const sel = (label, opts, set) => h("select.select", { "aria-label": label, style: { width: "auto", height: "32px" }, on: { change: (e) => { set(e.target.value); page = 0; drawTable(); } } },
      h("option", { value: "all", text: `All ${label.toLowerCase()}s` }), opts.map((o) => h("option", { value: o, text: o })));
    const verifyBtn = h("button.btn.sm.gold", { type: "button", disabled: !can("verify_audit_log"), title: can("verify_audit_log") ? "Recompute every hash now" : "Backup engineers and recovery approvers can verify",
      on: { click: async () => {
        try {
          const r = await api.auditVerify({ signal });
          toast(r.valid ? `Chain intact: ${r.checked_entries} entries re-hashed` : `Chain broken at #${r.broken_at_seq}: ${r.reason}`, r.valid ? "info" : "error");
          refreshAuditStatus();
        } catch (err) { toast(err.message, "error"); }
      } } }, "Verify chain now");
    drawTable();
    mount(body, h("div.stack", null,
      h("div.verdict-banner", { dataset: { tone: v.valid ? "good" : "critical" } },
        h("div", null, badge(v.valid ? "Chain intact" : "Chain broken", v.valid ? "good" : "critical", { lg: true })),
        h("div", null, h("h2", { text: v.valid ? `${v.checked_entries} entries verified end to end` : `Tampering detected at entry #${v.broken_at_seq}` }),
          h("p", { text: v.valid ? "Every hash recomputes and links to the one before it." : v.reason || "" })),
        h("div.ids", null, h("div", { text: "Head hash" }), h("div.hash", { text: data.head_hash || "—" }), h("div", { style: { "margin-top": "8px" } }, verifyBtn))),
      card("Audit entries", `Newest first · ${data.total} in total. Refusals are recorded as well as approvals.`, tableHost,
        [sel("Action", actions, (x) => { fAction = x; }), sel("Outcome", outcomes, (x) => { fOutcome = x; }),
          h("input.input", { type: "search", placeholder: "Actor or resource", "aria-label": "Search audit", style: { width: "170px", height: "32px" }, on: { input: (e) => { q = e.target.value; page = 0; drawTable(); } } })])));
  }

  await draw();
}
