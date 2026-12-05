// Controlled restore: request -> second-person approval -> isolated sandbox restore -> evidence.
import { api, items } from "../api.js";
import { state, can, onChange, isApprover, personaReason, currentPersona } from "../state.js";
import { h, mount, pageHead, card, callout, errorBox, toast, dataTable, openDrawer, closeDrawer, restoreBadge, badge, fmtDate, fmt1, emptyState } from "../dom.js";
import { refreshAuditStatus } from "../main.js";

export const title = "Controlled restore";

const CHECK_LABEL = {
  watermark: "Synthetic watermark present",
  sandbox_mode: "Isolated sandbox",
  restic_used: "Restic engine used",
  file_validation: "File checksums match",
  database_validation: "Database consistency",
  application_health: "Application health probe",
  all_passed: "All checks passed",
  point_trust: "Recovery point guardrail",
  ticket_id: "Change ticket",
};

/** Four-eyes stepper for one restore: Requested -> Approved by a different person -> Executed -> Evidence. */
export function fourEyes(ev) {
  const st = ev.status;
  const pending = st === "PENDING_APPROVAL", rejected = st === "REJECTED", done = st === "COMPLETED";
  const refused = !pending && !rejected && !done && !ev.approved_by;
  const failedRun = !pending && !rejected && !done && !!ev.approved_by;
  const word = st.toLowerCase().replace(/_/g, " ");
  const ICON = { done: "\u2713", fail: "\u2715", current: "\u25CF", todo: "\u25CB" };
  const step = (stateName, label, note) => h("li", { dataset: { state: stateName } },
    h("span.fe-ico", { "aria-hidden": "true", text: ICON[stateName] }),
    h("span.fe-txt", null, h("span.fe-lbl", { text: label }), note ? h("span.fe-note", { text: note }) : null));
  return h("ol.fe-steps", { "aria-label": `Four-eyes progress for ${ev.restore_id}` },
    step(refused ? "fail" : "done", "Requested", refused ? `Refused: ${word}` : `by ${ev.requested_by}`),
    step(refused ? "todo" : pending ? "current" : rejected ? "fail" : "done", rejected ? "Rejected" : "Approved by a different person",
      rejected ? "No restore ran" : pending ? `Waiting (not ${ev.requested_by})` : refused ? "" : `by ${ev.approved_by}`),
    step(done ? "done" : failedRun ? "fail" : "todo", "Executed", done ? "Isolated sandbox" : failedRun ? word : ""),
    step(done ? "done" : "todo", "Evidence", done ? (ev.hash_match ? "Hashes match" : "Hash mismatch") : ""));
}

const trustText = (p) => p.trust_state || "Not assessed";

const shortHash = (x) => (typeof x === "string" && /^[0-9a-f]{40,}$/i.test(x) ? `${x.slice(0, 12)}…` : x);

/** Turn one validation check into a readable verdict plus the facts behind it. */
function checkValue(key, v) {
  if (key === "restic_used") return h("span", { text: v ? "Yes" : "No: isolated Python sandbox used instead" });
  if (key === "point_trust" && v && typeof v === "object") {
    return h("span", null, v.approved ? badge("Approved point", "good") : badge("Refused", "critical"), " ", h("span.small", { text: `${v.trust_state || ""} · ${(v.rule_trace || [])[0] || ""}` }));
  }
  if (v === true) return badge("Pass", "good");
  if (v === false) return badge("Fail", "serious");
  if (v && typeof v === "object") {
    const passed = "passed" in v ? v.passed : v.status === "HEALTHY" ? true : v.status ? false : null;
    const facts = [];
    if ("expected_file_count" in v) facts.push(`${v.restored_file_count} of ${v.expected_file_count} files, ${v.restored_bytes} of ${v.expected_bytes} bytes`);
    if (v.source_manifest && v.restored_manifest) {
      const names = Object.keys(v.source_manifest);
      const same = names.filter((n) => v.source_manifest[n] === v.restored_manifest[n]).length;
      facts.push(`${same} of ${names.length} SHA-256 checksums identical`);
    }
    if ("expected_row_count" in v) facts.push(`${v.platform || "Database"}: ${v.restored_row_count} of ${v.expected_row_count} rows, integrity ${v.integrity_check}, row hash ${v.expected_rows_sha256 === v.restored_rows_sha256 ? "identical" : "different"}`);
    if ("applicable" in v && !v.applicable) facts.push("Not applicable to this platform");
    if (v.status) facts.push(`${v.service || "Service"} ${String(v.status).toLowerCase()}${v.watermark_verified ? ", watermark verified" : ""}`);
    if (!facts.length) facts.push(Object.entries(v).map(([k, x]) => `${k}: ${typeof x === "object" ? "…" : shortHash(x)}`).join(", "));
    return h("span", null, passed === null ? null : passed ? badge("Pass", "good") : badge("Fail", "serious"), " ", h("span.small", { text: facts.join(" · ") }));
  }
  return String(v ?? "—");
}

export function evidenceDrawer(ev) {
  const checks = Object.entries(ev.checks || {});
  openDrawer(`Restore ${ev.restore_id}`,
    h("div.row", null, restoreBadge(ev.status, { lg: true }), ev.hash_match ? badge("Hashes match", "good") : ev.status === "COMPLETED" ? badge("Hash mismatch", "critical") : null, h("span.chip", { text: ev.sandbox_mode || "sandbox" })),
    fourEyes(ev),
    h("dl.kv", null,
      h("dt", { text: "Workload" }), h("dd", { text: ev.workload_id }),
      h("dt", { text: "Recovery point" }), h("dd", { class: "mono", text: ev.recovery_point_id }),
      h("dt", { text: "Target" }), h("dd", { text: ev.target_id }),
      h("dt", { text: "Scenario" }), h("dd", { text: ev.scenario_id || "Ad hoc" }),
      h("dt", { text: "Requested by" }), h("dd", { text: ev.requested_by }),
      h("dt", { text: "Approved by" }), h("dd", { text: ev.approved_by || "—" }),
      h("dt", { text: "Elapsed" }), h("dd", { text: ev.elapsed_seconds != null ? `${fmt1(ev.elapsed_seconds)} s` : "—" }),
      h("dt", { text: "Created" }), h("dd", { text: fmtDate(ev.created_at) })),
    checks.length ? h("section", null, h("h3", { text: "Validation checks" }), dataTable([
      { label: "Check", value: ([k]) => CHECK_LABEL[k] || k },
      { label: "Result", value: ([k, v]) => checkValue(k, v) },
    ], checks)) : null,
    ev.sha256_before || ev.sha256_after ? h("section", null, h("h3", { text: "Integrity proof" }), h("p", null, ev.hash_match ? badge("Before and after hashes are identical", "good") : ev.status === "COMPLETED" ? badge("Before and after hashes differ", "critical") : badge("Not compared yet", "info")), h("dl.kv", null,
      h("dt", { text: "SHA-256 before" }), h("dd", { class: "hash", text: ev.sha256_before || "—" }),
      h("dt", { text: "SHA-256 after" }), h("dd", { class: "hash", text: ev.sha256_after || "—" }))) : null,
    ev.logs?.length ? h("section", null, h("h3", { text: "Sandbox log" }), h("pre.logbox", { text: ev.logs.join("\n") })) : null,
    h("section", null, h("h3", { text: "Audit link" }), h("p.hash", { text: ev.audit_hash || "—" }), h("p.small.muted", { text: `Watermark ${ev.watermark}. This hash is the audit-trail entry that recorded the decision.` })));
}

export async function render(main, { params, ref, signal }) {
  const canRequest = can("requestRestore");
  const canApprove = can("approve");
  const requestWhy = personaReason("requestRestore");
  const approveWhy = personaReason("approve");
  const persona = currentPersona();
  const approverView = isApprover();
  const last = state.lastResult;
  let wlId = params.wl || last?.workload_plans?.find((p) => p.selected_recovery_point_id)?.workload_id || ref.workloads[0].workload_id;
  let scenarioId = params.scenario ?? last?.scenario_id ?? "";
  let points = [];

  const formMsg = h("div", { "aria-live": "polite" });
  const queueHost = h("div");
  const historyHost = h("div");
  const mineHost = h("div");
  const pointSel = h("select.select", { "aria-label": "Recovery point", disabled: !canRequest });
  const targetSel = h("select.select", { "aria-label": "Target", disabled: !canRequest },
    ref.targets.filter((t) => t.enabled).map((t) => h("option", { value: t.target_id, text: `${t.target_name} (${t.target_id}${t.isolated ? ", isolated" : ""})` })));
  const pointNote = h("div");

  const planFor = () => last?.scenario_id === scenarioId ? last.workload_plans.find((p) => p.workload_id === wlId) : null;

  async function loadPoints() {
    mount(pointNote, h("div.loading-line"));
    try {
      points = items(await api.recoveryPoints(wlId, scenarioId, { signal }));
      points.sort((a, b) => String(b.created_time).localeCompare(String(a.created_time)));
      const plan = planFor();
      const preferred = plan?.selected_recovery_point_id || points.find((p) => p.trust_state === "Trusted")?.recovery_point_id;
      mount(pointSel, points.slice(0, 200).map((p) => h("option", { value: p.recovery_point_id, selected: p.recovery_point_id === preferred, text: `${p.recovery_point_id} · ${fmtDate(p.created_time)} · ${trustText(p)}` })));
      const sc = ref.scenarios.find((x) => x.scenario_id === scenarioId);
      const fallback = ref.targets.find((t) => t.enabled && sc?.required_target_type && t.target_type === sc.required_target_type)
        || ref.targets.find((t) => t.enabled && t.isolated);
      if (plan?.selected_target_id) targetSel.value = plan.selected_target_id;
      else if (fallback) targetSel.value = fallback.target_id;
      notePoint();
    } catch (err) { mount(pointNote, errorBox(err)); }
  }

  function notePoint() {
    const p = points.find((x) => x.recovery_point_id === pointSel.value);
    if (!p) { mount(pointNote); return; }
    const plan = planFor();
    if (!p.trust_state) {
      mount(pointNote, callout("Trust has not been assessed for this point because no scenario is selected. Choose a scenario to preview it; the guardrail checks it again when you request.", "info", "Not assessed yet."));
      return;
    }
    mount(pointNote, p.trust_state === "Trusted"
      ? callout(`${p.recovery_point_id} passes the trust rules${plan?.selected_recovery_point_id === p.recovery_point_id ? " and is the point your simulation selected" : ""}.`, "info", "Approved point.")
      : callout(`${p.rule_trace?.[0] || "It fails the trust rules"}. The guardrail will refuse this request before it reaches an approver.`, "danger", `${trustText(p)} point.`));
  }

  async function submit(e) {
    e.preventDefault();
    if (!canRequest) return;
    const btn = e.submitter || e.target.querySelector("button[type=submit]");
    btn.disabled = true;
    mount(formMsg, h("div.loading-line"));
    try {
      const idem = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const ev = await api.restore({
        workload_id: wlId, recovery_point_id: pointSel.value, target_id: targetSel.value,
        requested_by: state.identity.actor, role: state.identity.role,
        scenario_id: scenarioId || null, execute_immediately: false,
      }, idem, { signal });
      if (ev.status === "PENDING_APPROVAL") {
        mount(formMsg, callout(`${ev.restore_id} is waiting for a recovery approver other than ${ev.requested_by}.`, "info", "Request logged."));
        toast(`Restore ${ev.restore_id} sent for approval`);
      } else {
        mount(formMsg, callout((ev.logs || []).join(" ") || "Refused by a guardrail.", "danger", `${ev.restore_id}: ${ev.status.toLowerCase()}.`));
      }
      refresh();
      refreshAuditStatus();
    } catch (err) {
      mount(formMsg, errorBox(err));
    } finally { btn.disabled = !canRequest; }
  }

  function decide(ev, lead) {
    const comment = h("textarea.input", { rows: 3, maxlength: 500, placeholder: "Reason for the decision (kept with the audit entry)" });
    const self = ev.requested_by === state.identity.actor;
    const act = async (decision) => {
      try {
        const res = await api.approveRestore(ev.restore_id, { approved_by: state.identity.actor, approver_role: state.identity.role, decision, comment: comment.value.trim() || null }, { signal });
        closeDrawer();
        toast(`${ev.restore_id}: ${res.status.replace(/_/g, " ").toLowerCase()}`);
        refresh();
        refreshAuditStatus();
        if (res.status !== "REJECTED") evidenceDrawer(res);
      } catch (err) { toast(err.message, "error"); }
    };
    openDrawer(`Approve ${ev.restore_id}?`,
      h("dl.kv", null,
        h("dt", { text: "Workload" }), h("dd", { text: ev.workload_id }),
        h("dt", { text: "Recovery point" }), h("dd", { class: "mono", text: ev.recovery_point_id }),
        h("dt", { text: "Target" }), h("dd", { text: ev.target_id }),
        h("dt", { text: "Requested by" }), h("dd", { text: ev.requested_by }),
        h("dt", { text: "Requested" }), h("dd", { text: fmtDate(ev.created_at) })),
      self ? callout("You requested this restore. A different person must approve it (four-eyes rule); the server will refuse your approval.", "danger", "Same person.") : null,
      callout("Approving runs the restore in an isolated sandbox on synthetic data and records hashes, checks and logs as evidence. No production system is touched.", "info"),
      h("label.field", null, h("span", { text: "Comment" }), comment),
      h("div.row", null,
        h("button.btn.primary", { type: "button", on: { click: () => act("APPROVE") } }, "Approve and run in sandbox"),
        h("button.btn", { type: "button", on: { click: () => act("REJECT") } }, "Reject")),
      lead ? h("p.small.muted", { text: "Both choices are final and recorded in the audit chain." }) : null);
  }

  async function refresh() {
    try {
      const all = items(await api.restores({ signal })).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
      const pending = all.filter((r) => r.status === "PENDING_APPROVAL");
      mount(queueHost, pending.length ? h("ul.queue", { "aria-label": "Pending approvals" }, pending.map((r) => {
        const self = r.requested_by === state.identity.actor;
        const why = !canApprove ? "Only an Approver can decide; switch persona to approve." : self ? "You raised this request; a different person must approve it (four-eyes)." : "";
        return h("li", { class: "rq" },
          h("div.rq-main", null,
            h("div.rq-top", null, h("strong.mono", { text: r.restore_id }), self ? badge("Your request", "info") : null),
            h("div.small", { text: `${r.workload_id} · ${r.recovery_point_id} → ${r.target_id}` }),
            h("div.small.muted", { text: `Requested by ${r.requested_by} · ${fmtDate(r.created_at)}${r.checks?.ticket_id ? ` · ticket ${r.checks.ticket_id}` : ""}` }),
            fourEyes(r)),
          h("div.queue-act", null,
            h("button.btn.sm.primary", { type: "button", disabled: !!why, title: why || undefined, on: { click: () => decide(r, true) } }, canApprove ? "Review and decide" : "Awaiting an Approver"),
            why ? h("div.small.muted.rq-why", { text: why }) : null));
      })) : emptyState("Nothing waiting for approval", approverView ? "No restores waiting. Switch to Operator to request one." : "New requests appear here within a few seconds."));
      const mine = all.filter((r) => r.requested_by === state.identity.actor).slice(0, 5);
      mount(mineHost, mine.length ? h("ul.mine", { "aria-label": "Your recent requests" }, mine.map((r) => h("li", null,
        h("button.linkish", { type: "button", on: { click: () => evidenceDrawer(r) } }, h("span.mono", { text: r.restore_id }), " ", restoreBadge(r.status)),
        h("span.small.muted", { text: ` ${r.workload_id} → ${r.target_id}` }),
        fourEyes(r)))) : emptyState("You have not requested a restore", "Use the form to request one."));
      mount(historyHost, all.length ? dataTable([
        { label: "Restore", value: (r) => h("span.mono", { text: r.restore_id }) },
        { label: "Status", value: (r) => restoreBadge(r.status) },
        { label: "Workload", value: (r) => r.workload_id },
        { label: "Point", value: (r) => h("span.mono", { text: r.recovery_point_id }) },
        { label: "Target", value: (r) => r.target_id },
        { label: "Requested / approved", value: (r) => `${r.requested_by} / ${r.approved_by || "—"}` },
        { label: "Hash match", value: (r) => (r.status === "COMPLETED" ? (r.hash_match ? badge("Match", "good") : badge("Mismatch", "critical")) : "—") },
        { label: "When", value: (r) => fmtDate(r.created_at) },
      ], all.slice(0, 50), { onRowClick: evidenceDrawer, caption: "Restore history" }) : emptyState("No restores yet", "Request one above to prove a backup really restores."));
    } catch (err) {
      if (!signal.aborted) mount(queueHost, errorBox(err));
    }
  }

  const wlSel = h("select.select", { "aria-label": "Workload", disabled: !canRequest, on: { change: (e) => { wlId = e.target.value; loadPoints(); } } },
    ref.workloads.map((w) => h("option", { value: w.workload_id, selected: w.workload_id === wlId, text: `${w.workload_id} · ${w.workload_name}` })));
  const scSel = h("select.select", { "aria-label": "Scenario", disabled: !canRequest, on: { change: (e) => { scenarioId = e.target.value; loadPoints(); } } },
    h("option", { value: "", text: "No incident (ad hoc test)" }), ref.scenarios.map((x) => h("option", { value: x.scenario_id, selected: x.scenario_id === scenarioId, text: `${x.scenario_name} (${x.scenario_id})` })));
  pointSel.addEventListener("change", notePoint);

  const requestNote = !canRequest ? callout(`${requestWhy} The form below is disabled; the server would answer 403.`, "info", `Not available to ${persona.label}.`) : null;
  const form = h("form.stack.restore-form", { on: { submit } },
    h("div.grid.grid-2", null, h("label.field", null, h("span", { text: "Scenario" }), scSel), h("label.field", null, h("span", { text: "Workload" }), wlSel)),
    h("label.field", null, h("span", { text: "Recovery point" }), pointSel),
    pointNote,
    h("label.field", null, h("span", { text: "Restore into" }), targetSel),
    h("div.row", null,
      h("button.btn.primary", { type: "submit", disabled: !canRequest }, "Request approval"),
      h("span.small.muted", { text: `Requested as ${state.identity.actor} (${persona.label})`, title: canRequest ? undefined : requestWhy })),
    formMsg);

  const stepsLegend = h("ol.steps", { "aria-label": "Restore workflow" },
    h("li", { dataset: { state: canRequest ? "current" : "" }, title: canRequest ? "You request" : requestWhy, text: "Request" }),
    h("li", { dataset: { state: canApprove ? "current" : "" }, title: canApprove ? "You decide" : approveWhy, text: "Approved by a different person" }),
    h("li", { text: "Executed in sandbox" }),
    h("li", { text: "Evidence and audit" }));
  const queueCard = card(approverView ? "Decision queue" : "Waiting for approval",
    canApprove ? "Review each request and approve or reject. You cannot approve your own." : approveWhy, queueHost);
  const requestCard = card("Request a restore", approverView ? "Read-only for Approvers." : "Only points that pass the trust rules can be restored.", h("div.stack", null, requestNote, form));
  const mineCard = card("Your requests", `Raised as ${state.identity.actor}.`, mineHost);
  const historyCard = card("Restore history and evidence", "Select a restore for its checks, hashes, sandbox log and audit link.", historyHost);

  mount(main,
    pageHead("Prove & govern", "Controlled restore", approverView
      ? "Decide on restore requests raised by Operators. Approving runs the restore in an isolated sandbox on synthetic data; you cannot approve your own request."
      : "Prove a backup really restores. Each restore runs in an isolated sandbox on synthetic data and needs a different person to approve it."),
    h("div.stack.restore-page", { dataset: { persona: persona.key } },
      stepsLegend,
      approverView
        ? [queueCard, historyCard, requestCard]
        : [h("div.grid.grid-2", null, requestCard, queueCard), mineCard, historyCard]));

  loadPoints();
  await refresh();
  const timer = setInterval(() => { if (!document.hidden) refresh(); }, 10000);
  const off = onChange((kind) => { if (kind === "identity") refresh(); });
  return () => { clearInterval(timer); off(); };
}
