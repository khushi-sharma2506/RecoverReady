// Estate overview: inventory, policy exposure against RPO, targets, duties by role, recent runs.
import { api, items } from "../api.js";
import { state, ROLE_LABEL, can, isApprover, personaReason } from "../state.js";
import { h, mount, pageHead, card, errorBox, toast, dataTable, chartTableToggle, badge, verdictBadge, trustBadge, restoreBadge, openDrawer, tabs, fmtMinutes, fmtInt, fmt1, fmtGB, fmtDate, deviation, emptyState, reducedMotion } from "../dom.js";
import { refreshAuditStatus } from "../main.js";
import { objectiveChart } from "../charts.js";
import { scenarioPicker } from "./simulate.js";

export let title = "Estate overview";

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

/* ---------------- Approver persona: decision queue ---------------- */

const shortHash = (x) => (typeof x === "string" && x.length > 16 ? `${x.slice(0, 12)}…` : x || "—");
const sentence = (b) => String(b).replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

/** Per-render loader: newest stored run of a scenario (nearest evidence of simulated impact) and recovery-point trust. */
function makeEvidenceLoader(signal) {
  const runsP = api.simulations({ signal }).then((r) => items(r).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))).catch(() => []);
  const simCache = new Map(), ptCache = new Map();
  const sim = (scenarioId) => {
    if (!scenarioId) return Promise.resolve(null);
    if (!simCache.has(scenarioId)) {
      simCache.set(scenarioId, runsP.then((runs) => {
        const run = runs.find((x) => x.scenario_id === scenarioId);
        return run ? api.simulation(run.simulation_id, { signal }).catch(() => null) : null;
      }));
    }
    return simCache.get(scenarioId);
  };
  const points = (wl, scenarioId) => {
    const key = `${wl}|${scenarioId || ""}`;
    if (!ptCache.has(key)) ptCache.set(key, api.recoveryPoints(wl, scenarioId || undefined, { signal }).then((r) => items(r)).catch(() => null));
    return ptCache.get(key);
  };
  return { sim, points };
}

const fact = (label, value) => h("div.ap-fact", null, h("dt", { text: label }), h("dd", null, value));

const targetLine = (label, est, obj, verdict) => h("div.ap-obj", null,
  h("span.ap-obj-k", { text: label }),
  h("span.ap-obj-v.tnum", { text: `${fmtMinutes(est)} against ${fmtMinutes(obj)}` }),
  verdict ? verdictBadge(verdict) : null);

/** Slide a decided card out (transform + opacity only) before the queue is redrawn. */
function leave(el) {
  if (reducedMotion() || !el.animate) return Promise.resolve();
  const a = el.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(28px) scale(0.98)" }], { duration: 280, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" });
  return a.finished.catch(() => {});
}

function approvalCard(r, ref, ev, { signal, onDecided }) {
  const wlRec = ref.workloads.find((w) => w.workload_id === r.workload_id);
  const target = ref.targets.find((t) => t.target_id === r.target_id);
  const scenario = ref.scenarios.find((x) => x.scenario_id === r.scenario_id);
  const self = r.requested_by === state.identity.actor;
  const ticket = r.checks?.ticket_id;
  const noApprove = !can("approve") ? personaReason("approve") : self ? "You raised this request. Four-eyes: a different person must decide." : "";

  const trustHost = h("div.ap-evidence", null, h("div.loading-line"));
  const simHost = h("div.ap-evidence", null, h("div.loading-line"));
  const actHost = h("div.ap-actions");
  const root = h("article.ap-card", { "aria-label": `Restore request ${r.restore_id}` });

  ev.points(r.workload_id, r.scenario_id).then((pts) => {
    if (signal.aborted) return;
    const p = pts?.find((x) => x.recovery_point_id === r.recovery_point_id);
    if (!r.scenario_id) {
      mount(trustHost, h("p.small.muted", { text: "No scenario was chosen, so trust rules were not evaluated against an incident. The guardrail still checks the point when the restore runs." }),
        p ? h("p.small", { text: `${p.recovery_point_id} · ${fmtDate(p.created_time)} · integrity ${p.integrity_status} · scan ${p.malware_scan_status}` }) : null);
    } else if (p) {
      mount(trustHost, h("div.row", null, trustBadge(p.trust_state), h("span.small.mono", { text: `${p.recovery_point_id} · ${fmtDate(p.created_time)}` })),
        h("ul.ap-trace", null, (p.rule_trace || []).map((t) => h("li", { text: t }))),
        h("p.small.muted", { text: `Integrity ${p.integrity_status} · scan ${p.malware_scan_status}${p.immutable ? " · immutable" : ""}` }));
    } else mount(trustHost, h("p.small.muted", { text: "Trust details for this point could not be loaded." }));
  });

  ev.sim(r.scenario_id).then((sim) => {
    if (signal.aborted) return;
    if (!r.scenario_id) { mount(simHost, h("p.small.muted", { text: "Ad hoc test restore with no incident scenario, so there is no simulated verdict." })); return; }
    const plan = sim?.workload_plans?.find((x) => x.workload_id === r.workload_id);
    if (!sim || !plan) { mount(simHost, h("p.small.muted", { text: `No stored simulation of ${r.scenario_id} covers ${r.workload_id}. An Operator can run one to produce RTO and RPO evidence.` })); return; }
    const differs = plan.selected_recovery_point_id && plan.selected_recovery_point_id !== r.recovery_point_id;
    mount(simHost,
      h("div.row", null, verdictBadge(plan.verdict), h("span.small.muted.mono", { text: sim.simulation_id })),
      targetLine("RPO", plan.rpo_estimated_minutes, plan.rpo_objective_minutes, plan.rpo_verdict),
      targetLine("RTO", plan.online_minutes, plan.rto_objective_minutes, plan.rto_verdict),
      plan.blocker ? h("p.small", null, h("strong", { text: "Blocker: " }), sentence(plan.blocker)) : null,
      h("p.small.muted", { text: `From the newest stored run of ${r.scenario_id}, which chose ${plan.selected_recovery_point_id || "no point"}${differs ? `, not the ${r.recovery_point_id} requested here` : ", the point requested here"}.` }));
  });

  const comment = h("textarea.input", { rows: 2, maxlength: 500, "aria-label": `Reason for the decision on ${r.restore_id}`, placeholder: "Reason (kept with the audit entry)" });
  const confirmBtn = h("button", { type: "button" });
  const msg = h("div.ap-msg", { "aria-live": "polite" });
  async function decide(decision) {
    confirmBtn.disabled = true;
    try {
      const res = await api.approveRestore(r.restore_id, { approved_by: state.identity.actor, approver_role: state.identity.role, decision, comment: comment.value.trim() || null }, { signal });
      toast(`${r.restore_id}: ${(res.status || "").replace(/_/g, " ").toLowerCase()}`, res.status === "BLOCKED" || res.status === "FAILED" ? "error" : "info");
      refreshAuditStatus();
      await leave(root);
      onDecided();
    } catch (err) {
      confirmBtn.disabled = false;
      mount(msg, errorBox(err));
    }
  }
  function choose(decision) {
    const approve = decision === "APPROVE";
    confirmBtn.className = approve ? "btn primary" : "btn danger";
    confirmBtn.textContent = approve ? "Confirm approval" : "Confirm rejection";
    confirmBtn.onclick = () => decide(decision);
    mount(msg);
    mount(actHost,
      h("div.ap-confirm", { role: "group", "aria-label": approve ? "Confirm approval" : "Confirm rejection" },
        h("p.ap-confirm-q", { text: approve ? `Approve ${r.restore_id}? It runs in an isolated sandbox on synthetic data, with hashes and checks recorded as evidence.` : `Reject ${r.restore_id}? The request is closed and the rejection is written to the audit trail.` }),
        comment,
        h("div.row", null, confirmBtn, h("button.btn", { type: "button", on: { click: showButtons } }, "Cancel")),
        msg));
    comment.focus();
  }
  function showButtons() {
    mount(actHost,
      h("div.row.ap-btns", null,
        h("button.btn.primary.lg", { type: "button", disabled: !!noApprove, title: noApprove || "Approve this restore", on: { click: () => choose("APPROVE") } }, "Approve"),
        h("button.btn.lg.ap-reject", { type: "button", disabled: !!noApprove, title: noApprove || "Reject this restore", on: { click: () => choose("REJECT") } }, "Reject")),
      noApprove ? h("p.small.ap-why", { text: noApprove }) : null);
  }
  showButtons();

  mount(root,
    h("header.ap-head", null,
      h("div", null,
        h("p.ap-id.mono", { text: r.restore_id }),
        h("h3", { text: `${r.workload_id} · ${wlRec?.workload_name || "Unknown workload"}` })),
      h("div.ap-head-r", null, restoreBadge(r.status), ticket ? h("span.chip.gold", { text: `Ticket ${ticket}` }) : null)),
    h("dl.ap-facts", null,
      fact("Requested by", `${r.requested_by} · ${fmtDate(r.created_at)}`),
      fact("Recovery point", h("span.mono", { text: r.recovery_point_id })),
      fact("Target", target ? `${target.target_name} (${target.target_id})${target.isolated ? ", isolated" : ""}` : r.target_id),
      fact("Scenario", scenario ? `${scenario.scenario_name} (${scenario.scenario_id})` : r.scenario_id || "None (ad hoc test)"),
      wlRec ? fact("Objectives", `RPO ${fmtMinutes(wlRec.rpo_minutes)} · RTO ${fmtMinutes(wlRec.rto_minutes)}`) : null),
    h("div.ap-cols", null,
      h("section", { "aria-label": "Recovery point trust" }, h("h4", { text: "Recovery point trust" }), trustHost),
      h("section", { "aria-label": "Simulated verdict" }, h("h4", { text: "Simulated verdict" }), simHost)),
    actHost);
  return root;
}

async function renderApprover(main, { ref, signal, navigate }) {
  title = "Approvals";
  const queueHost = h("div.ap-queue", null, h("div.loading-line"));
  const decidedHost = h("div");
  const auditHost = h("div", null, h("div.loading-line"));
  const countEl = h("span.ap-count.tnum", { text: "…" });
  const pinAudit = h("span.ap-pin-audit", { "aria-live": "polite" }, h("span.small.ap-pin-lbl", { text: "Audit chain: checking…" }));

  async function loadAudit() {
    try {
      const v = await api.auditVerify({ signal });
      mount(pinAudit, h("span.small.ap-pin-lbl", { text: "Audit chain" }), v.valid ? badge("Verified", "good") : badge("Broken", "critical"));
      mount(auditHost,
        h("div.row", null, v.valid ? badge("Chain verified", "good", { lg: true }) : badge("Chain broken", "critical", { lg: true }),
          h("span.small", { text: v.valid ? `${fmtInt(v.checked_entries)} entries checked · head ${shortHash(v.head_hash)}` : `${v.reason || "Verification failed"}${v.broken_at_seq != null ? ` at entry ${v.broken_at_seq}` : ""}` })),
        h("p.small.muted", { text: "Every approval and rejection is appended to this hash-chained trail." }));
    } catch (err) { if (!signal.aborted) { mount(auditHost, errorBox(err)); mount(pinAudit, h("span.small.ap-pin-lbl", { text: "Audit chain" }), badge("Unavailable", "warning")); } }
  }

  async function load() {
    const ev = makeEvidenceLoader(signal);
    try {
      const all = items(await api.restores({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
      const pending = all.filter((r) => r.status === "PENDING_APPROVAL");
      const decided = all.filter((r) => r.status !== "PENDING_APPROVAL").slice(0, 6);
      countEl.textContent = String(pending.length);
      mount(queueHost, pending.length
        ? pending.map((r, i) => { const c = approvalCard(r, ref, ev, { signal, onDecided: () => { load(); loadAudit(); } }); c.style.setProperty("--i", String(i)); return c; })
        : emptyState("No restores waiting", "Switch to Operator to request one.", "M5 12l4 4 10-10"));
      mount(decidedHost, decided.length ? dataTable([
        { label: "Restore", value: (r) => h("span.mono", { text: r.restore_id }) },
        { label: "Outcome", value: (r) => restoreBadge(r.status) },
        { label: "Workload", value: (r) => r.workload_id },
        { label: "Requested / decided by", value: (r) => `${r.requested_by} / ${r.approved_by || "—"}` },
        { label: "When", value: (r) => fmtDate(r.created_at) },
      ], decided, { onRowClick: () => navigate("restore"), caption: "Recently decided restores" }) : emptyState("Nothing decided yet", "Approved and rejected restores will be listed here."));
    } catch (err) {
      if (!signal.aborted) mount(queueHost, errorBox(err));
    }
  }

  const pin = h("div.ov-pin.ap-pin", { role: "group", "aria-label": "Queue summary" },
    h("div.ap-pill", { "aria-live": "polite" }, countEl, h("span", { text: " waiting for your decision" })), pinAudit);
  const secQueue = h("section.ap-queue-wrap.ov-sec", { "aria-label": "Decision queue" }, queueHost);
  const secDecided = h("div.ov-sec", null,
    h("div.grid.grid-2.ap-below", null,
      card("Recently decided", "Newest outcomes across all requesters.", decidedHost),
      card("Audit chain", "Integrity of the decision record.", auditHost)));
  mount(main,
    h("div.ov-story", null,
      pageHead("Decide", "Approvals", "Each pending restore with the evidence you need to decide. You cannot approve a request you raised."),
      pin, secQueue, secDecided));
  await Promise.all([load(), loadAudit()]);
}

/* ---------------- Operator persona: estate readiness ---------------- */

export async function render(main, ctx) {
  if (isApprover()) return renderApprover(main, ctx);
  return renderOperator(main, ctx);
}

async function renderOperator(main, { ref, signal, navigate }) {
  title = "Estate overview";
  const wl = ref.workloads;
  const tiers = [...new Set(wl.map((w) => w.criticality))].sort();
  const totalPoints = wl.reduce((a, w) => a + (w.recovery_point_count || 0), 0);
  const latestIssues = wl.filter((w) => (w.latest_integrity_status && w.latest_integrity_status !== "VERIFIED") || (w.latest_malware_scan_status && w.latest_malware_scan_status !== "CLEAN")).length;
  const policyGaps = wl.filter((w) => policyMinutes(w) && policyMinutes(w) > w.rpo_minutes);
  const freeTb = ref.targets.reduce((a, t) => a + (t.enabled ? t.available_tb || 0 : 0), 0);
  const isolated = ref.targets.filter((t) => t.isolated).length;

  const n = wl.length;
  const tierCounts = tiers.map((t) => [t, wl.filter((w) => w.criticality === t).length]);
  const gapPct = n ? (policyGaps.length / n) * 100 : 0;
  /* pinned KPI strip: compact, stays under the header while the sections scroll beneath it */
  const kpi = (label, value, small) => h("div.ov-kpi", null, h("span.ov-kpi-l", { text: label }), h("span.ov-kpi-v.tnum", null, value, small ? h("small", { text: ` ${small}` }) : null));
  const pin = h("div.ov-pin", { role: "group", "aria-label": "Key figures" },
    kpi("Workloads", String(n)),
    kpi("Interval over RPO", String(policyGaps.length), `of ${n}`),
    kpi("Recovery points", fmtInt(totalPoints)),
    kpi("Targets", String(ref.targets.length), `${fmt1(freeTb)} TB free`));

  /* section 1 detail: the explanation behind each pinned number */
  const detail = card("Readiness at a glance", "What sits behind the key figures above.",
    h("dl.ov-detail", null,
      h("div", null, h("dt", { text: "Workloads in scope" }), h("dd.ov-tiers", null, tierCounts.map(([t, c]) => h("span.ov-tier", null, h("b", { text: String(c) }), ` ${t}`)))),
      h("div", null, h("dt", { text: "Backup interval exceeds RPO" }),
        h("dd", null, `${policyGaps.length} of ${n} workloads. Policy interval is longer than the RPO objective, before any incident.`,
          h("div.meter.ov-meter", { dataset: gapPct >= 50 ? { level: "critical" } : gapPct > 0 ? { level: "warning" } : {}, "aria-hidden": "true" }, h("span", { style: { width: `${gapPct}%` } })))),
      h("div", null, h("dt", { text: "Recovery points" }), h("dd", { text: latestIssues ? `${fmtInt(totalPoints)} stored. ${latestIssues} of ${n} workloads have a newest point that is unverified or flagged` : `${fmtInt(totalPoints)} stored. Newest point verified and clean everywhere` })),
      h("div", null, h("dt", { text: "Recovery targets" }), h("dd", { text: `${ref.targets.length} targets, ${fmt1(freeTb)} TB free, ${isolated} isolated clean-room target${isolated === 1 ? "" : "s"}` }))));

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
  const invHost = h("div.ov-inv");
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
      { label: "Needs / needed by", num: true, value: (w) => `${w.upstream_dependencies}/${w.downstream_dependents}` },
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
  const myHost = h("div", null, h("div.loading-line"));
  api.restores({ signal }).then((r) => {
    const mine = items(r).filter((x) => x.requested_by === state.identity.actor).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))).slice(0, 8);
    mount(myHost, mine.length ? dataTable([
      { label: "Restore", value: (x) => h("span.mono", { text: x.restore_id }) },
      { label: "Status", value: (x) => restoreBadge(x.status) },
      { label: "Workload", value: (x) => x.workload_id },
      { label: "Point", value: (x) => h("span.mono", { text: x.recovery_point_id }) },
      { label: "Decided by", value: (x) => x.approved_by || (x.status === "PENDING_APPROVAL" ? "Waiting for an approver" : "—") },
      { label: "When", value: (x) => fmtDate(x.created_at) },
    ], mine, { onRowClick: () => navigate("restore"), caption: "My restore requests" })
      : emptyState("No restore requests yet", "Pick a recovery point on the Controlled restore page to prove a backup restores."));
  }).catch((err) => { if (!signal.aborted) mount(myHost, errorBox(err)); });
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
  const secReady = h("section.ov-sec", { "aria-label": "Readiness" }, detail,
    card("My restore requests", `Restores raised by ${state.identity.actor}. A different person must approve each one.`, myHost,
      h("button.btn.sm", { type: "button", on: { click: () => navigate("restore") } }, "Open controlled restore")));
  const secSim = h("section.ov-sec.ov-center", { "aria-label": "Simulate an incident" },
    card("Simulate an incident", "Pick a scenario to open it in the simulator.", scenarioPicker(ref.scenarios, null, (sc) => navigate("simulate", { scenario: sc.scenario_id }))));
  const secRpo = h("section.ov-sec", { "aria-label": "Backup frequency against RPO" }, exposure);
  const secInv = h("section.ov-sec", { "aria-label": "Inventory, targets and duties" }, h("div.stack", { style: { gap: "14px" } }, detailBar, panelHost));
  mount(main,
    pageHead("Plan", "Estate overview", "What is protected, how often it is backed up, where it can be restored, and who may act on it.",
      [h("button.btn.primary", { type: "button", disabled: !can("simulate"), title: personaReason("simulate") || "Open the simulator", on: { click: () => navigate("simulate") } }, "Run a simulation"),
        h("button.btn.ov-secondary", { type: "button", disabled: !can("whatif"), title: personaReason("whatif") || "Change an assumption and compare", on: { click: () => navigate("what-if") } }, "Open the what-if lab")]),
    h("div.ov-story", null, pin, secReady, secSim, secRpo, secInv));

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
