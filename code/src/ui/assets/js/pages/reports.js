// Reports and audit: stored runs, the 15-section readiness report, downloads, and the hash-chained audit trail.
import { api, items } from "../api.js";
import { can } from "../state.js";
import { h, mount, pageHead, card, callout, errorBox, emptyState, dataTable, openDrawer, verdictBadge, badge, toast, tabs, fmtDate, fmtMinutes } from "../dom.js";
import { renderResults } from "./results.js";
import { downloadOptions, reportTabs, printReport } from "./report-kit.js";
import { refreshAuditStatus } from "../main.js";

export const title = "Reports and audit";
const AUDIT_PAGE = 50;

export async function render(main, { params, ref, signal, navigate }) {
  let tab = params.tab === "audit" ? "audit" : "reports";
  const body = h("div.rp-body");
  const runSlot = h("div.rp-run");
  const viewTabs = tabs([["reports", "Readiness reports"], ["audit", "Audit trail"]], tab, (v) => {
    tab = v;
    history.replaceState(null, "", `#/reports?tab=${v}`);
    draw();
  }, { label: "View" });
  const pin = h("div.rp-pin", null, viewTabs, runSlot);

  mount(main,
    pageHead("Prove & govern", "Reports and audit", "Every run produces a readiness report. Every action, allowed or refused, lands in a tamper-evident audit chain."),
    h("div.stack.reports-page", null, pin, body));

  async function draw() {
    mount(runSlot);
    runSlot.hidden = true;
    if (tab === "audit") await drawAudit(); else await drawReports();
    body.firstElementChild?.classList.add("tab-panel");
  }

  /* ---------- reports ---------- */
  async function drawReports() {
    mount(body, h("div.loading-line"));
    let sims;
    try { sims = items(await api.simulations({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))); }
    catch (err) { if (!signal.aborted) mount(body, errorBox(err)); return; }
    if (!sims.length) { mount(body, emptyState("No reports yet", "Run a scenario in the simulator; its report appears here.", "M7 3h7l5 5v13H7z")); return; }
    let selected = sims.find((x) => x.simulation_id === params.sim)?.simulation_id || sims[0].simulation_id;
    const sel = h("select.select.rp-select", { "aria-label": "Simulation run", on: { change: (e) => { selected = e.target.value; history.replaceState(null, "", `#/reports?sim=${encodeURIComponent(selected)}`); loadReport(); } } },
      sims.map((x) => h("option", { value: x.simulation_id, selected: x.simulation_id === selected, text: `${x.scenario_name} · ${x.simulation_id} · ${fmtDate(x.created_at)} · ${x.overall_verdict}` })));
    const verdictSlot = h("span.rp-verdict");
    let curRep = null;
    const sumHost = h("section.rp-sec", { "aria-label": "Summary" });
    const readHost = h("section.rp-sec", { "aria-label": "Report sections" });
    const dlHost = h("section.rp-sec", { "aria-label": "Downloads" });
    const printBtn = h("button.btn.sm.gold", { type: "button", disabled: true, on: { click: () => curRep && printReport(curRep) } }, "Print / PDF");
    const allBtn = h("button.btn.sm", { type: "button", on: { click: () => dlHost.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" }) } }, "All formats");
    runSlot.hidden = false;
    mount(runSlot,
      h("label.rp-run-pick", null, h("span.small.muted", { text: `Run · ${sims.length} stored, newest first` }), sel),
      verdictSlot, h("div.rp-actions", null, printBtn, allBtn));

    async function loadReport() {
      sumHost.classList.add("is-refreshing");
      try {
        const rep = await api.report(selected, { signal });
        curRep = rep;
        printBtn.disabled = false;
        const ms = rep.management_summary || {};
        const breakdown = Object.entries(ms.verdict_breakdown || {});
        mount(verdictSlot, verdictBadge(ms.overall_verdict));
        mount(sumHost,
          h("div.verdict-banner", { dataset: { tone: { Met: "good", "At risk": "warning", Failed: "serious", Blocked: "critical" }[ms.overall_verdict] || "neutral" } },
            h("div", null, verdictBadge(ms.overall_verdict, { lg: true })),
            h("div", null, h("h2", { text: `${ms.scenario_name} · ${ms.affected_workloads_count} workloads` }),
              h("p", { text: ms.bottleneck_summary || "" }),
              ms.reliability_score ? h("p", { text: `Modeled reliability ${ms.reliability_score.value}/100 · ${ms.reliability_score.band} (readiness index)` }) : null,
              h("div.row.vb-chips", null, breakdown.map(([v, n]) => h("span.chip", { text: `${v}: ${n}` })), h("span.chip", { text: `Critical path ${fmtMinutes(ms.critical_path_minutes)}` }))),
            h("div.ids", null, h("div.mono", { text: selected }), h("div", { text: fmtDate(sims.find((x) => x.simulation_id === selected)?.created_at) }))));
        mount(readHost, card("Readiness report", "The full technical report, section by section.",
          reportTabs(rep, { extra: [["results", "Interactive results", null, () => renderResults(rep.result, { ref, navigate })]] })));
        mount(dlHost, card("Download or share", "Six formats from the same report. Nothing leaves this machine unless you send it.", downloadOptions(rep)));
      } catch (err) {
        if (!signal.aborted) mount(sumHost, errorBox(err));
      } finally { sumHost.classList.remove("is-refreshing"); }
    }
    mount(body, h("div.stack.rp-sections", null, sumHost, readHost, dlHost));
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
    const chainSec = h("section.rp-sec", { "aria-label": "Chain status" },
      h("div.verdict-banner", { dataset: { tone: v.valid ? "good" : "critical" } },
        h("div", null, badge(v.valid ? "Chain intact" : "Chain broken", v.valid ? "good" : "critical", { lg: true })),
        h("div", null, h("h2", { text: v.valid ? `${v.checked_entries} entries verified end to end` : `Tampering detected at entry #${v.broken_at_seq}` }),
          h("p", { text: v.valid ? "Every hash recomputes and links to the one before it." : v.reason || "" })),
        h("div.ids", null, h("div", { text: "Head hash" }), h("div.hash", { text: data.head_hash || "—" }), h("div.verify-wrap", null, verifyBtn))));
    const entriesSec = h("section.rp-sec", { "aria-label": "Audit trail" },
      card("Audit entries", `Newest first · ${data.total} in total. Refusals are recorded as well as approvals.`, tableHost,
        [sel("Action", actions, (x) => { fAction = x; }), sel("Outcome", outcomes, (x) => { fOutcome = x; }),
          h("input.input", { type: "search", placeholder: "Actor or resource", "aria-label": "Search audit", style: { width: "170px", height: "32px" }, on: { input: (e) => { q = e.target.value; page = 0; drawTable(); } } })]));
    mount(body, h("div.stack.rp-sections", null, chainSec, entriesSec));
  }

  await draw();
  return () => {};
}
